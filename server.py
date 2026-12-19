#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LumenDraft — local web app + single-worker job queue for Word / PPT generation."""
import argparse
import json
import mimetypes
import os
import re
import ssl
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import uuid
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import bgstore
import gate as gate_mod
import generator
import render_docx
import render_pptx

DATA_DIR = os.path.join(BASE_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)

GATE = None
LOGIN_FAILS = {}
LOGIN_LOCK = threading.Lock()
LOGIN_WINDOW = 300
LOGIN_MAX_FAILS = 5
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
}
APP_CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
           "script-src 'self'; connect-src 'self'; font-src 'self' data:; object-src 'none'; "
           "base-uri 'self'; form-action 'self'; frame-ancestors 'none'")
LOGIN_CSP = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
             "img-src data:; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
JOBS_FILE = os.path.join(DATA_DIR, "jobs.json")
DEFAULT_OUT_DIR = os.path.join(BASE_DIR, "output")
STATIC_DIR = os.path.join(BASE_DIR, "static")
os.makedirs(DEFAULT_OUT_DIR, exist_ok=True)

COND = threading.Condition()
JOBS = {}
SEQ = 0
STOP = False
WORKER = None


# ----------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------
def now():
    return time.time()


def safe_name(s, limit=40):
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", str(s or ""))
    s = re.sub(r"\s+", " ", s).strip(" .")
    if not s:
        s = "未命名"
    if len(s) > limit:
        s = s[:limit].rstrip(" .")
    return s or "未命名"


def initial_title(text):
    s = re.sub(r"\s+", " ", text or "").strip()
    part = re.split(r"[。！？!?；;\n]", s)[0][:28].strip(" ，,；;：:")
    return part or "队列任务"


def resolve_output_root(value):
    value = str(value or "").strip()
    if not value:
        return DEFAULT_OUT_DIR
    value = os.path.expanduser(value)
    if not os.path.isabs(value):
        value = os.path.join(BASE_DIR, value)
    return os.path.abspath(value)


def _snapshot():
    out = []
    with COND:
        for j in JOBS.values():
            jj = dict(j)
            llm = dict(jj.get("llm") or {})
            llm.pop("api_key", None)  # API key stays in memory only
            jj["llm"] = llm
            out.append(jj)
        seq = SEQ
    return {"seq": seq, "jobs": out}


def _save():
    data = _snapshot()
    tmp = JOBS_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, JOBS_FILE)
    except Exception as e:
        print("[warn] save jobs failed:", e, flush=True)


def load_jobs():
    global SEQ, JOBS
    if not os.path.exists(JOBS_FILE):
        return
    try:
        with open(JOBS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        SEQ = int(data.get("seq") or 0)
        for j in data.get("jobs") or []:
            if not isinstance(j, dict) or not j.get("id"):
                continue
            if j.get("status") == "running":
                j["status"] = "queued"
                j["stage"] = "重新排队"
                j["started_at"] = None
            j.setdefault("formats", ["word", "ppt"])
            j.setdefault("files", [])
            j.setdefault("llm", {})
            j.setdefault("output_root", DEFAULT_OUT_DIR)
            j.setdefault("source", {})
            j.setdefault("step", 0)
            j.setdefault("background_id", "theme")
            j.setdefault("bg_scope", "global")
            j.setdefault("bg_word", True)
            j.setdefault("bg_ppt", True)
            j.setdefault("engine", "llm")
            JOBS[j["id"]] = j
    except Exception as e:
        print("[warn] load jobs failed:", e, flush=True)


def public_job(j, queued_pos):
    return {
        "id": j["id"],
        "title": j.get("title") or "队列任务",
        "preview": re.sub(r"\s+", " ", j.get("text") or "")[:70],
        "formats": j.get("formats") or ["word", "ppt"],
        "status": j.get("status") or "queued",
        "stage": j.get("stage") or "",
        "message": j.get("message") or "",
        "warning": j.get("warning") or "",
        "error": j.get("error") or "",
        "created_at": j.get("created_at"),
        "started_at": j.get("started_at"),
        "finished_at": j.get("finished_at"),
        "output_dir": j.get("output_dir") or "",
        "files": j.get("files") or [],
        "source": j.get("source") or {},
        "engine": j.get("engine") or "llm",
        "step": j.get("step", 0),
        "background": {
            "id": j.get("background_id") or "theme",
            "name": bgstore.get_name(j.get("background_id") or "theme"),
            "scope": j.get("bg_scope") or "global",
            "word": bool(j.get("bg_word", True)),
            "ppt": bool(j.get("bg_ppt", True)),
        },
        "position": queued_pos.get(j["id"]) if j.get("status") == "queued" else None,
        "can_promote": bool(j.get("status") == "queued" and queued_pos.get(j["id"], 1) > 1),
    }


def jobs_payload():
    with COND:
        queued = sorted([j for j in JOBS.values() if j.get("status") == "queued"],
                        key=lambda x: (x.get("order", 0), x.get("created_at", 0)))
        queued_pos = {j["id"]: i + 1 for i, j in enumerate(queued)}
        allj = list(JOBS.values())
        def sort_key(j):
            st = j.get("status")
            if st == "running":
                return (0, j.get("started_at") or 0)
            if st == "queued":
                return (1, j.get("order", 0))
            return (2, -(j.get("finished_at") or j.get("created_at") or 0))
        allj.sort(key=sort_key)
        out = [public_job(j, queued_pos) for j in allj]
        counts = {"queued": 0, "running": 0, "done": 0, "error": 0}
        for j in allj:
            st = j.get("status")
            if st in counts:
                counts[st] += 1
        return {"jobs": out, "counts": counts, "output_root": DEFAULT_OUT_DIR,
                "queue_length": len(queued)}


# ----------------------------------------------------------------------------
# worker
# ----------------------------------------------------------------------------
def update_job(jid, persist=True, **fields):
    with COND:
        j = JOBS.get(jid)
        if not j:
            return None
        j.update(fields)
        COND.notify_all()
    if persist:
        _save()


def _looks_like_json_file(path):
    return os.path.splitext(path)[1].lower() in (".docx", ".pptx", ".json", ".txt")


def process_job(jid):
    with COND:
        j = JOBS[jid]
        text = j.get("text") or ""
        kw_prompt = j.get("prompt") or generator.DEFAULT_KEYWORD_PROMPT
        struct_prompt = j.get("structure_prompt") or generator.DEFAULT_STRUCTURE_PROMPT
        formats = list(j.get("formats") or ["word", "ppt"])
        llm_cfg = dict(j.get("llm") or {})
        output_root = resolve_output_root(j.get("output_root"))
        bg_id = j.get("background_id") or "theme"
        bg_scope = j.get("bg_scope") or "global"
        bg_word = bool(j.get("bg_word", True))
        bg_ppt = bool(j.get("bg_ppt", True))
        engine = j.get("engine") or "llm"

    warns = []
    use_llm = (engine != "local")
    if use_llm and not generator.llm_available(llm_cfg):
        warns.append("未检测到有效的 LLM 配置，已自动使用本地提炼")
        use_llm = False
    update_job(jid, stage="① 提炼关键词…", message="", step=1)
    kw_info, w1, src_kw = generator.extract_keywords(text, prompt=kw_prompt, llm_cfg=llm_cfg, use_llm=use_llm)
    if w1:
        warns.append(w1)
    update_job(jid, stage="② 生成成稿结构…", title=kw_info.get("title") or "队列任务",
               warning=" ".join(warns), message="关键词：" + "、".join(kw_info.get("keywords") or []),
               step=2)

    st, w2, src_st = generator.build_structure(text, kw_info, prompt=struct_prompt, llm_cfg=llm_cfg, use_llm=use_llm)
    if w2:
        warns.append(w2)
    st = generator.normalize_structure(st, text, kw_info)
    title = str(st.get("title") or kw_info.get("title") or "核心内容").strip()
    safe_title = safe_name(title, 38)

    # ----- background resolution -----
    use_word_bg = bool(bg_id != "theme" and (bg_scope == "global" or (bg_scope == "custom" and bg_word)))
    use_ppt_bg = bool(bg_id != "theme" and (bg_scope == "global" or (bg_scope == "custom" and bg_ppt)))
    bg_path = bgstore.get_path(bg_id) if (use_word_bg or use_ppt_bg) else None
    if (use_word_bg or use_ppt_bg) and (not bg_path or not os.path.isfile(bg_path)):
        warns.append("所选背景已不存在，已回退到默认暗金主题")
        use_word_bg = use_ppt_bg = False

    os.makedirs(output_root, exist_ok=True)
    out_dir = os.path.join(output_root, "%s_%s" % (jid, safe_title))
    os.makedirs(out_dir, exist_ok=True)

    # 原文 + 关键词/结构快照
    try:
        with open(os.path.join(out_dir, "原文.txt"), "w", encoding="utf-8") as f:
            f.write(text)
    except Exception:
        pass
    meta = {
        "id": jid,
        "title": title,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "keywords": kw_info,
        "engine": engine,
        "background": {"id": bg_id, "name": bgstore.get_name(bg_id),
                       "scope": bg_scope, "word": use_word_bg, "ppt": use_ppt_bg},
        "source": {"keywords": src_kw, "structure": src_st},
        "warnings": warns,
        "structure": st,
    }
    with open(os.path.join(out_dir, "关键词与结构.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    files = [{"name": "原文.txt", "kind": "txt", "size": os.path.getsize(os.path.join(out_dir, "原文.txt"))},
             {"name": "关键词与结构.json", "kind": "json",
              "size": os.path.getsize(os.path.join(out_dir, "关键词与结构.json"))}]

    if "word" in formats:
        update_job(jid, stage="③ 生成 Word…", warning=" ".join(warns), message="", step=3)
        fp = os.path.join(out_dir, safe_title + "_核心内容.docx")
        render_docx.render_docx(st, fp, background=bg_path if use_word_bg else None)
        files.append({"name": os.path.basename(fp), "kind": "docx", "size": os.path.getsize(fp)})
    if "ppt" in formats:
        update_job(jid, stage="④ 生成 PPT…", warning=" ".join(warns), message="", step=4)
        fp = os.path.join(out_dir, safe_title + "_核心内容.pptx")
        render_pptx.render_pptx(st, fp, background=bg_path if use_ppt_bg else None)
        files.append({"name": os.path.basename(fp), "kind": "pptx", "size": os.path.getsize(fp)})

    files.sort(key=lambda x: {"docx": 0, "pptx": 1, "json": 2, "txt": 3}.get(x["kind"], 9))
    update_job(jid, status="done", stage="已完成", step=5, title=title, output_dir=out_dir,
               files=files, finished_at=now(), warning=" ".join(warns),
               source={"keywords": src_kw, "structure": src_st})


def worker_loop():
    while True:
        with COND:
            while not STOP and not any(j.get("status") == "queued" for j in JOBS.values()):
                COND.wait(timeout=1.0)
            if STOP:
                return
            queued = [j for j in JOBS.values() if j.get("status") == "queued"]
            job = min(queued, key=lambda x: (x.get("order", 0), x.get("created_at", 0)))
            jid = job["id"]
            job["status"] = "running"
            job["started_at"] = now()
            job["stage"] = "准备中"
            job["message"] = ""
            job["step"] = 0
            COND.notify_all()
        _save()
        try:
            process_job(jid)
        except Exception as e:
            traceback.print_exc()
            update_job(jid, status="error", stage="失败", error=("%s: %s" % (type(e).__name__, e))[:1200],
                       finished_at=now())


# ----------------------------------------------------------------------------
# create job
# ----------------------------------------------------------------------------
def create_jobs(body):
    global SEQ
    texts = body.get("texts")
    if not isinstance(texts, list):
        texts = [body.get("text")] if body.get("text") else []
    texts = [str(t).strip() for t in texts if str(t or "").strip()]
    if not texts:
        raise ValueError("文本不能为空")
    prompt = str(body.get("prompt") or generator.DEFAULT_KEYWORD_PROMPT)
    struct_prompt = str(body.get("structure_prompt") or generator.DEFAULT_STRUCTURE_PROMPT)
    formats = [f for f in (body.get("formats") or []) if f in ("word", "ppt")]
    if not formats:
        formats = ["word", "ppt"]
    formats = [f for f in ("word", "ppt") if f in formats]
    raw_llm = body.get("llm") if isinstance(body.get("llm"), dict) else {}
    llm = {
        "base_url": str(raw_llm.get("base_url") or "").strip(),
        "api_key": str(raw_llm.get("api_key") or "").strip(),
        "model": str(raw_llm.get("model") or "").strip(),
        "temperature": raw_llm.get("temperature", 0.4),
    }
    raw_bg = body.get("background") if isinstance(body.get("background"), dict) else {}
    bg_id = str(raw_bg.get("id") or "theme").strip()
    if bg_id != "theme" and not bgstore.get_path(bg_id):
        bg_id = "theme"
    bg_scope = "custom" if str(raw_bg.get("scope") or "global") == "custom" else "global"
    bg_word = bool(raw_bg.get("word", True))
    bg_ppt = bool(raw_bg.get("ppt", True))
    if bg_id == "theme":
        bg_scope, bg_word, bg_ppt = "global", True, True
    elif bg_scope == "custom" and not (bg_word or bg_ppt):
        bg_scope, bg_word, bg_ppt = "global", True, True
    engine = str(body.get("engine") or "llm").strip().lower()
    if engine not in ("llm", "local"):
        engine = "llm"
    output_root = resolve_output_root(body.get("output_dir"))
    os.makedirs(output_root, exist_ok=True)

    created = []
    with COND:
        base_order = max([j.get("order", 0) for j in JOBS.values()] or [0])
        for i, text in enumerate(texts):
            SEQ += 1
            jid = uuid.uuid4().hex[:8]
            while jid in JOBS:
                jid = uuid.uuid4().hex[:8]
            job = {
                "id": jid,
                "seq": SEQ,
                "order": base_order + 1 + i,
                "title": initial_title(text),
                "text": text,
                "prompt": prompt,
                "structure_prompt": struct_prompt,
                "formats": formats,
                "llm": dict(llm),
                "output_root": output_root,
                "background_id": bg_id,
                "bg_scope": bg_scope,
                "bg_word": bg_word,
                "bg_ppt": bg_ppt,
                "engine": engine,
                "status": "queued",
                "stage": "等待中",
                "step": 0,
                "message": "",
                "warning": "",
                "error": "",
                "created_at": now(),
                "started_at": None,
                "finished_at": None,
                "output_dir": "",
                "files": [],
                "source": {},
            }
            JOBS[jid] = job
            created.append(jid)
        COND.notify_all()
    _save()
    return created


def promote_job(jid):
    with COND:
        j = JOBS.get(jid)
        if not j:
            raise KeyError("任务不存在")
        if j.get("status") != "queued":
            raise RuntimeError("只有排队中的任务可以插队")
        queued = [x for x in JOBS.values() if x.get("status") == "queued" and x["id"] != jid]
        if queued:
            j["order"] = min(x.get("order", 0) for x in queued) - 1
        else:
            j["order"] = j.get("order", 0)
        COND.notify_all()
    _save()
    return True


def delete_job(jid):
    with COND:
        j = JOBS.get(jid)
        if not j:
            raise KeyError("任务不存在")
        if j.get("status") == "running":
            raise RuntimeError("任务正在运行，暂时不能移除")
        del JOBS[jid]
        COND.notify_all()
    _save()
    return True


# ----------------------------------------------------------------------------
# HTTP
# ----------------------------------------------------------------------------
class QuietThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (ssl.SSLError, ConnectionError, BrokenPipeError, TimeoutError)):
            return
        super().handle_error(request, client_address)


class Handler(BaseHTTPRequestHandler):
    server_version = "LumenDraft/1.0"
    _tls_warn_at = 0.0

    def log_message(self, fmt, *args):
        # 只输出干净的单行访问日志；过滤 TLS 握手等二进制噪声
        if getattr(self, "_tls_mismatch", False):
            return
        try:
            msg = fmt % args if args else str(fmt)
        except Exception:
            msg = str(fmt)
        msg = "".join(ch if (32 <= ord(ch) < 127 or ch == "\t") else " " for ch in str(msg))
        msg = re.sub(r"\s+", " ", msg).strip()[:400]
        if not msg:
            return
        # 队列轮询（每 1.5 秒一次）成功日志不刷屏；失败/其他接口照常记录
        if re.search(r'"GET /api/jobs HTTP/1\.[01]" 200\b', msg):
            return
        try:
            sys.stdout.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), msg))
            sys.stdout.flush()
        except Exception:
            pass

    def parse_request(self):
        raw = getattr(self, "raw_requestline", b"") or b""
        # 浏览器用 https:// 访问纯 HTTP 端口时会先发 TLS ClientHello（0x16 0x03）
        if len(raw) >= 3 and raw[0] == 0x16 and raw[1] == 0x03:
            self._tls_mismatch = True
            self.close_connection = True
            now = time.time()
            if now - Handler._tls_warn_at > 8:
                Handler._tls_warn_at = now
                try:
                    sys.stdout.write("[%s] 收到 HTTPS/TLS 握手，但当前端口是纯 HTTP，已忽略并返回 400。请改用 http:// 访问，或配置 SSL_CERTFILE / SSL_KEYFILE 启用 HTTPS。\n" % time.strftime("%H:%M:%S"))
                    sys.stdout.flush()
                except Exception:
                    pass
            try:
                body = ("LumenDraft: this port speaks plain HTTP.\n"
                        "Use http:// instead, enable TLS with SSL_CERTFILE/SSL_KEYFILE, "
                        "or terminate HTTPS at a reverse proxy.\n").encode("utf-8")
                self.send_response_only(400, "HTTPS request to HTTP port")
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)
            except Exception:
                pass
            return False
        return BaseHTTPRequestHandler.parse_request(self)

    # ---- responses ----
    def _send(self, status, body, content_type="application/json; charset=utf-8", headers=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        # 禁止浏览器 / CDN / Cloudflare 缓存 HTML、JS、CSS 与接口响应，避免新旧资源错配
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("CDN-Cache-Control", "no-store")
        self.send_header("Cloudflare-CDN-Cache-Control", "no-store")
        self.send_header("Pragma", "no-cache")
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)
        hdrs = dict(headers or {})
        if content_type.startswith("text/html") and "Content-Security-Policy" not in hdrs:
            hdrs["Content-Security-Policy"] = APP_CSP
        for k, v in hdrs.items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionError):
            pass

    def _json(self, obj, status=200, headers=None):
        self._send(status, json.dumps(obj, ensure_ascii=False), headers=headers)

    def _error(self, status, msg):
        self._json({"ok": False, "error": msg}, status)

    # ---- access gate / request security ----
    def _cookie(self, name):
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            k, _, v = part.strip().partition("=")
            if k == name:
                return urllib.parse.unquote(v.strip())
        return ""

    def _is_https(self):
        if isinstance(self.connection, ssl.SSLSocket):
            return True
        proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        return proto == "https" or (self.headers.get("X-Forwarded-Ssl") or "").strip().lower() in ("on", "1")

    def _authed(self):
        return GATE is not None and GATE.check_session(self._cookie(gate_mod.SESSION_COOKIE))

    def _client_ip(self):
        ip = (self.headers.get("CF-Connecting-IP") or "").strip()
        if not ip:
            ip = (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        return ip or (self.client_address[0] if self.client_address else "unknown")

    def _allowed_hosts(self):
        hosts = set()
        for h in (self.headers.get("Host"), self.headers.get("X-Forwarded-Host")):
            if h:
                hosts.add(h.split(",")[0].strip().lower())
        for item in (os.environ.get("ALLOWED_ORIGINS") or "").split(","):
            item = item.strip()
            if item:
                try:
                    hosts.add(urllib.parse.urlparse(item).netloc.lower() if "://" in item else item.lower())
                except Exception:
                    pass
        hosts.discard("")
        return hosts

    def _netloc_allowed(self, value):
        try:
            netloc = urllib.parse.urlparse(value).netloc.lower()
        except Exception:
            return False
        return bool(netloc) and netloc in self._allowed_hosts()

    def _origin_ok(self):
        # 阻止跨站请求 / CSRF：带 Origin 的请求必须同源；
        # 写请求缺少 Origin 时再检查 Referer；普通 GET 顶层跳转不因外站 Referer 被拒。
        hosts = self._allowed_hosts()
        origin = (self.headers.get("Origin") or "").strip()
        if origin:
            if origin.lower() == "null":
                return False
            try:
                netloc = urllib.parse.urlparse(origin).netloc.lower()
            except Exception:
                return False
            return bool(netloc) and netloc in hosts
        if getattr(self, "command", "") in ("POST", "DELETE", "PUT", "PATCH"):
            ref = (self.headers.get("Referer") or "").strip()
            if ref:
                try:
                    netloc = urllib.parse.urlparse(ref).netloc.lower()
                except Exception:
                    return False
                return bool(netloc) and netloc in hosts
        return True

    def _serve_login(self):
        try:
            with open(os.path.join(STATIC_DIR, "login.html"), "rb") as f:
                data = f.read()
        except Exception as e:
            return self._send(500, "登录页面加载失败", "text/plain; charset=utf-8")
        self._send(200, data, "text/html; charset=utf-8", {"Content-Security-Policy": LOGIN_CSP})

    def _auth_cookie_header(self, token, max_age):
        cookie = "%s=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=%d" % (
            gate_mod.SESSION_COOKIE, urllib.parse.quote(token), int(max_age))
        if self._is_https():
            cookie += "; Secure"
        return cookie

    def _handle_login(self):
        try:
            body = self._read_json()
        except ValueError as e:
            return self._error(400, str(e))
        pwd = body.get("password") if isinstance(body, dict) else None
        if not isinstance(pwd, str) or not pwd:
            return self._json({"ok": False, "error": "请输入访问密码", "code": "PASSWORD_REQUIRED"}, 400)
        ip = self._client_ip()
        now = time.time()
        with LOGIN_LOCK:
            rec = [t for t in LOGIN_FAILS.get(ip, []) if now - t < LOGIN_WINDOW]
            if rec:
                LOGIN_FAILS[ip] = rec
            else:
                LOGIN_FAILS.pop(ip, None)
            if len(rec) >= LOGIN_MAX_FAILS:
                retry = max(1, int(LOGIN_WINDOW - (now - rec[0])))
                return self._json({"ok": False, "error": "密码尝试次数过多，请 %d 秒后再试" % retry,
                                   "code": "RATE_LIMITED", "retry_after": retry}, 429,
                                  headers={"Retry-After": str(retry)})
        ok = GATE is not None and GATE.verify(pwd)
        if not ok:
            with LOGIN_LOCK:
                rec = [t for t in LOGIN_FAILS.get(ip, []) if now - t < LOGIN_WINDOW]
                rec.append(now)
                LOGIN_FAILS[ip] = rec
            return self._json({"ok": False, "error": "密码错误，请重新输入", "code": "BAD_PASSWORD"}, 401)
        with LOGIN_LOCK:
            LOGIN_FAILS.pop(ip, None)
        token = GATE.issue_session()
        return self._json({"ok": True, "expires_in": GATE.session_seconds}, 200,
                          headers={"Set-Cookie": self._auth_cookie_header(token, GATE.session_seconds)})

    def _logout(self):
        return self._json({"ok": True}, 200,
                          headers={"Set-Cookie": self._auth_cookie_header("", 0)})

    def _read_json(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except Exception:
            n = 0
        if n > 30 * 1024 * 1024:
            raise ValueError("请求体过大")
        raw = self.rfile.read(n) if n else b"{}"
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            raise ValueError("请求不是合法 JSON")

    def _serve_file(self, path, content_type=None, download_name=None):
        if not os.path.isfile(path):
            self._error(404, "文件不存在")
            return
        with open(path, "rb") as f:
            data = f.read()
        headers = {}
        if download_name:
            headers["Content-Disposition"] = "attachment; filename*=UTF-8''" + urllib.parse.quote(download_name)
        self._send(200, data, content_type or mimetypes.guess_type(path)[0] or "application/octet-stream", headers)

    def _serve_static(self, rel):
        rel = rel.lstrip("/")
        full = os.path.abspath(os.path.join(STATIC_DIR, rel))
        if not full.startswith(os.path.abspath(STATIC_DIR) + os.sep) and full != os.path.abspath(STATIC_DIR):
            self._error(403, "禁止访问")
            return
        if not os.path.isfile(full):
            self._error(404, "未找到")
            return
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self._serve_file(full, ctype)

    def _open_path(self, path):
        path = os.path.abspath(path)
        if not os.path.isdir(path):
            return False
        try:
            if sys.platform == "darwin":
                subprocess.Popen(["open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif os.name == "nt":
                os.startfile(path)  # type: ignore
            else:
                subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except Exception:
            return False

    # ---- GET ----
    def do_OPTIONS(self):
        # 不输出任何 CORS 允许头；跨域预检直接拒绝
        self._error(403, "不允许跨域请求")

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(parsed.path)
        qs = urllib.parse.parse_qs(parsed.query)
        try:
            if not self._origin_ok():
                return self._error(403, "已阻止跨域请求")
            if path == "/api/auth/status":
                return self._json({"ok": True, "authenticated": self._authed()})
            if path.startswith("/api/"):
                if not self._authed():
                    return self._json({"ok": False, "error": "未登录或会话已过期", "code": "AUTH_REQUIRED"}, 401)
            elif not self._authed():
                # 未认证时任何非 API 路径都只返回登录弹窗，不泄露应用页面或静态资源
                return self._serve_login()
            if path in ("/", "/index.html", "/login"):
                if path == "/login" and self._authed():
                    return self._serve_login()
                self._serve_file(os.path.join(STATIC_DIR, "index.html"), "text/html; charset=utf-8")
            elif path.startswith("/static/"):
                self._serve_static(path[len("/static/"):])
            elif path == "/api/config":
                env_cfg = generator.resolve_llm_config(None)
                self._json({
                    "ok": True,
                    "output_root": DEFAULT_OUT_DIR,
                    "llm_env": {
                        "available": bool(env_cfg["base_url"] and env_cfg["model"]),
                        "base_url": env_cfg["base_url"],
                        "model": env_cfg["model"],
                        "has_key": bool(env_cfg["api_key"]),
                    },
                    "default_keyword_prompt": generator.DEFAULT_KEYWORD_PROMPT,
                    "default_structure_prompt": generator.DEFAULT_STRUCTURE_PROMPT,
                    "version": "1.0",
                })
            elif path == "/api/backgrounds":
                self._json({"ok": True, "backgrounds": bgstore.list_backgrounds()})
            elif re.match(r"^/api/backgrounds/([A-Za-z0-9_\-]+)/(image|thumb)$", path):
                mb = re.match(r"^/api/backgrounds/([A-Za-z0-9_\-]+)/(image|thumb)$", path)
                bg_id, kind = mb.group(1), mb.group(2)
                p = bgstore.get_path(bg_id) if kind == "image" else bgstore.get_thumb_path(bg_id)
                if (not p or not os.path.isfile(p)) and bg_id == "theme" and kind == "image":
                    p = os.path.join(BASE_DIR, "assets", "bg_cover.png")
                if not p or not os.path.isfile(p):
                    return self._error(404, "背景不存在")
                self._serve_file(p, None)
            elif path == "/api/jobs":
                self._json({"ok": True, **jobs_payload()})
            elif re.match(r"^/api/jobs/([A-Za-z0-9]+)/download$", path):
                jid = re.match(r"^/api/jobs/([A-Za-z0-9]+)/download$", path).group(1)
                name = (qs.get("name") or [""])[0]
                with COND:
                    j = JOBS.get(jid)
                    if not j:
                        return self._error(404, "任务不存在")
                    out_dir = j.get("output_dir") or ""
                    names = [f.get("name") for f in (j.get("files") or [])]
                if not name or name not in names or "/" in name or "\\" in name or name.startswith("."):
                    return self._error(404, "文件不在该任务的产物清单中")
                full = os.path.join(out_dir, name)
                self._serve_file(full, None, download_name=name)
            else:
                self._error(404, "接口不存在")
        except Exception as e:
            traceback.print_exc()
            self._error(500, str(e))

    # ---- POST ----
    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(parsed.path)
        try:
            if not self._origin_ok():
                return self._error(403, "已阻止跨域请求")
            if path == "/api/auth/login":
                return self._handle_login()
            if path == "/api/auth/logout":
                return self._logout()
            if not self._authed():
                return self._json({"ok": False, "error": "未登录或会话已过期", "code": "AUTH_REQUIRED"}, 401)
            body = self._read_json()
            if path == "/api/prefs/theme":
                mode = body.get("theme") if isinstance(body, dict) else ""
                if mode not in ("auto", "light", "dark"):
                    return self._error(400, "主题参数无效（支持 auto / light / dark）")
                cookie = "ld_theme=%s; Path=/; Max-Age=31536000; SameSite=Lax" % mode
                if self._is_https():
                    cookie += "; Secure"
                return self._json({"ok": True, "theme": mode}, 200, headers={"Set-Cookie": cookie})
            if path == "/api/llm/test":
                raw_llm = body.get("llm") if isinstance(body, dict) and isinstance(body.get("llm"), dict) else {}
                cfg = generator.resolve_llm_config(raw_llm)
                if not (cfg["base_url"] and cfg["model"]):
                    self._json({"ok": True, "configured": False, "available": False,
                                "error": "未配置接口地址或模型"})
                    return
                t0 = time.time()
                try:
                    reply = generator.call_llm(cfg, [
                        {"role": "user", "content": "请只回复：OK"}
                    ], timeout=25, max_tokens=16)
                    self._json({"ok": True, "configured": True, "available": True,
                                "model": cfg["model"], "latency_ms": int((time.time() - t0) * 1000),
                                "reply": (reply or "").strip()[:60]})
                except Exception as e:
                    self._json({"ok": True, "configured": True, "available": False,
                                "model": cfg["model"], "latency_ms": int((time.time() - t0) * 1000),
                                "error": str(e)[:300]})
                return
            if path == "/api/backgrounds":
                try:
                    item = bgstore.add_background(body.get("filename"), body.get("data"))
                except ValueError as e:
                    return self._error(400, str(e))
                except MemoryError:
                    return self._error(413, "图片过大，服务器内存不足，请压缩或降低分辨率后重试")
                except Exception as e:
                    traceback.print_exc()
                    return self._error(500, "背景处理失败：%s" % e)
                self._json({"ok": True, "item": item, "backgrounds": bgstore.list_backgrounds()})
                return
            if path == "/api/jobs":
                try:
                    ids = create_jobs(body)
                except ValueError as e:
                    return self._error(400, str(e))
                payload = jobs_payload()
                self._json({"ok": True, "created": ids, **payload})
            elif re.match(r"^/api/jobs/([A-Za-z0-9]+)/promote$", path):
                jid = re.match(r"^/api/jobs/([A-Za-z0-9]+)/promote$", path).group(1)
                try:
                    promote_job(jid)
                except KeyError as e:
                    return self._error(404, str(e))
                except RuntimeError as e:
                    return self._error(409, str(e))
                self._json({"ok": True, **jobs_payload()})
            elif re.match(r"^/api/jobs/([A-Za-z0-9]+)/open$", path):
                jid = re.match(r"^/api/jobs/([A-Za-z0-9]+)/open$", path).group(1)
                with COND:
                    j = JOBS.get(jid)
                    out_dir = j.get("output_dir") if j else ""
                    root = j.get("output_root") if j else ""
                target = out_dir or root or DEFAULT_OUT_DIR
                if not os.path.isdir(target):
                    os.makedirs(target, exist_ok=True)
                ok = self._open_path(target)
                self._json({"ok": ok, "path": target, "error": None if ok else "打开目录失败"})
            elif path == "/api/open-output":
                target = resolve_output_root(body.get("output_dir")) if isinstance(body, dict) else DEFAULT_OUT_DIR
                os.makedirs(target, exist_ok=True)
                ok = self._open_path(target)
                self._json({"ok": ok, "path": target, "error": None if ok else "打开目录失败"})
            else:
                self._error(404, "接口不存在")
        except Exception as e:
            traceback.print_exc()
            self._error(500, str(e))

    # ---- DELETE ----
    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(parsed.path)
        if not self._origin_ok():
            return self._error(403, "已阻止跨域请求")
        if not self._authed():
            return self._json({"ok": False, "error": "未登录或会话已过期", "code": "AUTH_REQUIRED"}, 401)
        mb = re.match(r"^/api/backgrounds/([A-Za-z0-9_\-]+)$", path)
        if mb:
            try:
                bgstore.delete_background(mb.group(1))
                self._json({"ok": True, "backgrounds": bgstore.list_backgrounds()})
            except KeyError as e:
                self._error(404, str(e))
            except ValueError as e:
                self._error(400, str(e))
            except Exception as e:
                traceback.print_exc()
                self._error(500, str(e))
            return
        m = re.match(r"^/api/jobs/([A-Za-z0-9]+)$", path)
        if not m:
            return self._error(404, "接口不存在")
        try:
            delete_job(m.group(1))
            self._json({"ok": True, **jobs_payload()})
        except KeyError as e:
            self._error(404, str(e))
        except RuntimeError as e:
            self._error(409, str(e))
        except Exception as e:
            traceback.print_exc()
            self._error(500, str(e))


def main():
    global WORKER, STOP, GATE
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8799)
    ap.add_argument("--open", action="store_true", help="open browser on start")
    ap.add_argument("--ssl-cert", default=os.environ.get("SSL_CERTFILE", ""),
                    help="PEM 证书路径；与 --ssl-key 同时提供时启用 HTTPS")
    ap.add_argument("--ssl-key", default=os.environ.get("SSL_KEYFILE", ""),
                    help="PEM 私钥路径；与 --ssl-cert 同时提供时启用 HTTPS")
    args = ap.parse_args()

    cipher_env = (os.environ.get("ACCESS_PASSWORD_CIPHER") or "").strip()
    pwd_env = os.environ.get("ACCESS_PASSWORD") or ""
    GATE = gate_mod.Gate(password=pwd_env or None, cipher=cipher_env or None)
    if cipher_env:
        gate_note = "已启用（ACCESS_PASSWORD_CIPHER · AES-256-GCM 校验）"
    elif pwd_env:
        gate_note = "已启用（ACCESS_PASSWORD）"
    else:
        gate_note = "已启用（默认密码 lumendraft，建议用 ACCESS_PASSWORD 或 ACCESS_PASSWORD_CIPHER 修改）"

    load_jobs()
    STOP = False
    WORKER = threading.Thread(target=worker_loop, name="docq-worker", daemon=True)
    WORKER.start()
    httpd = QuietThreadingHTTPServer((args.host, args.port), Handler)
    tls_on = False
    if args.ssl_cert and args.ssl_key:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(certfile=args.ssl_cert, keyfile=args.ssl_key)
        httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
        tls_on = True
    scheme = "https" if tls_on else "http"
    url = "%s://%s:%d" % (scheme, args.host, args.port)
    print("=" * 56, flush=True)
    print("LumenDraft 已启动：", url, flush=True)
    print("默认输出目录：", DEFAULT_OUT_DIR, flush=True)
    print("HTTPS：已启用" if tls_on else "HTTPS：未启用（纯 HTTP；如需 HTTPS 设置 SSL_CERTFILE / SSL_KEYFILE）", flush=True)
    print("访问保护：", gate_note, flush=True)
    print("按 Ctrl+C 停止服务", flush=True)
    print("=" * 56, flush=True)
    if args.open:
        try:
            if sys.platform == "darwin":
                subprocess.Popen(["open", url])
            else:
                import webbrowser
                webbrowser.open(url)
        except Exception:
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止…", flush=True)
    finally:
        STOP = True
        with COND:
            COND.notify_all()
        httpd.server_close()


if __name__ == "__main__":
    main()
