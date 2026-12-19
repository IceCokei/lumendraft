# -*- coding: utf-8 -*-
"""Text -> keywords -> structured document JSON, via an OpenAI-compatible LLM or local heuristics."""
import json
import math
import os
import re
import urllib.request
import urllib.error
from collections import Counter

# ----------------------------------------------------------------------------
# Prompts (also exposed to the web UI via /api/config)
# ----------------------------------------------------------------------------
DEFAULT_KEYWORD_PROMPT = """你是一位资深的内容提炼编辑。请阅读用户提供的文本，提炼出：
1. 一个不超过 20 字的标题；
2. 5–8 个关键词（按重要性排序，每个 2–6 个字，优先使用原文中的核心概念与专名）；
3. 一句话核心概括（40–80 字）。

只输出一个 JSON 对象，格式如下：
{"title": "标题", "keywords": ["关键词1", "关键词2"], "one_line": "一句话核心概括"}"""

DEFAULT_STRUCTURE_PROMPT = """你是一位资深内容编辑与信息设计师，需要把原文整理成一份结构清晰的「核心内容」成稿（将用于生成 Word 与 PPT）。

请基于原文，以及已经提炼好的标题、关键词和一句话核心，输出结构化内容。

写作要求：
1. 章节 4–6 个，按逻辑递进编号（一、二、三……）；每个章节 heading 不超过 18 字。
2. 每个章节的 blocks 控制在 1–4 个，表达精炼，不要大段照抄原文。
3. 每个段落 text 不超过 90 字；列表 2–4 项、每项不超过 32 字；引用 block 用 1 句关键句（不超过 70 字）并注明出处（没有出处时留空）；表格 2–4 列、2–5 行，单元格不超过 24 字。
4. 可用的 block 类型：
   - {"type": "p", "text": "段落"}
   - {"type": "h", "text": "小标题"}
   - {"type": "list", "items": ["要点1", "要点2"]}
   - {"type": "quote", "text": "引文", "cite": "出处"}
   - {"type": "table", "headers": ["列1", "列2"], "rows": [["a", "b"], ["c", "d"]]}
5. quick_points 4–5 条，每条 {"label": "2–6 字", "text": "30–40 字"}。
6. closing 为结语：heading 如「结语：三点提炼」；points 为 3 条 {"label": "2–4 字", "text": "不超过 40 字"}；quote 为一句收束引文（可留空），cite 为出处（可留空）。
7. 语言风格：准确、克制、有信息量；保留原文的关键概念、数字与专名。
8. 不要编造原文没有的事实、数据或引文。原文中没有的内容，宁可不写。

只输出一个 JSON 对象，字段如下：
{
  "title": "标题",
  "subtitle": "一行副标题",
  "one_line": "一句话核心",
  "keywords": ["关键词1", "关键词2"],
  "quick_points": [{"label": "要点一", "text": "说明"}, ...],
  "sections": [
    {"heading": "一、章节标题", "blocks": [ ... ]}
  ],
  "closing": {
    "heading": "结语：三点提炼",
    "points": [{"label": "关系", "text": "..."}, ...],
    "quote": "收束引文",
    "cite": "出处"
  }
}"""

SCHEMA_REMINDER = """请只返回一个 JSON 对象，不要输出 Markdown 代码块或解释。结构为：
{"title":"", "subtitle":"", "one_line":"", "keywords":[""],
 "quick_points":[{"label":"", "text":""}],
 "sections":[{"heading":"", "blocks":[
    {"type":"p", "text":""}, {"type":"h", "text":""}, {"type":"list", "items":[""]},
    {"type":"quote", "text":"", "cite":""}, {"type":"table", "headers":[""], "rows":[[""]]}
 ]}],
 "closing":{"heading":"", "points":[{"label":"", "text":""}], "quote":"", "cite":""}}"""


# ----------------------------------------------------------------------------
# LLM plumbing (OpenAI-compatible /chat/completions)
# ----------------------------------------------------------------------------
def resolve_llm_config(cfg=None):
    cfg = cfg or {}
    base = str(cfg.get("base_url") or os.environ.get("LLM_BASE_URL") or
               os.environ.get("OPENAI_BASE_URL") or "").strip().rstrip("/")
    key = str(cfg.get("api_key") or os.environ.get("LLM_API_KEY") or
              os.environ.get("OPENAI_API_KEY") or "").strip()
    model = str(cfg.get("model") or os.environ.get("LLM_MODEL") or "").strip()
    try:
        temperature = float(cfg.get("temperature", 0.4))
    except Exception:
        temperature = 0.4
    temperature = max(0.0, min(1.2, temperature))
    return {"base_url": base, "api_key": key, "model": model,
            "temperature": temperature}


def llm_available(cfg):
    cfg = resolve_llm_config(cfg)
    return bool(cfg["base_url"] and cfg["model"])


def _chat_url(base_url):
    base = base_url.rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    if base.endswith("/v1"):
        return base + "/chat/completions"
    return base + "/v1/chat/completions"


def call_llm(cfg, messages, timeout=180, max_tokens=None):
    cfg = resolve_llm_config(cfg)
    if not (cfg["base_url"] and cfg["model"]):
        raise RuntimeError("未配置 LLM：缺少接口地址或模型名称")
    url = _chat_url(cfg["base_url"])
    payload = {
        "model": cfg["model"],
        "messages": messages,
        "temperature": cfg["temperature"],
        "stream": False,
    }
    if max_tokens is not None:
        try:
            payload["max_tokens"] = int(max_tokens)
        except Exception:
            pass
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if cfg["api_key"]:
        headers["Authorization"] = "Bearer " + cfg["api_key"]
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        raise RuntimeError("LLM 接口返回 %s：%s" % (e.code, body or e.reason))
    except urllib.error.URLError as e:
        raise RuntimeError("无法连接 LLM 接口：%s" % (e.reason,))
    try:
        obj = json.loads(raw)
        content = obj["choices"][0]["message"]["content"]
    except Exception:
        raise RuntimeError("LLM 返回格式异常：%s" % raw[:200])
    if isinstance(content, list):
        parts = []
        for c in content:
            if isinstance(c, dict) and c.get("type") == "text":
                parts.append(c.get("text", ""))
            elif isinstance(c, str):
                parts.append(c)
        content = "".join(parts)
    return str(content)


def extract_json_object(text):
    """Best-effort parser: returns the first JSON object found in text."""
    if not text:
        raise ValueError("LLM 返回为空")
    s = text.strip()
    BT3 = chr(96) * 3
    if s.startswith(BT3):
        s = re.sub(r"^" + BT3 + r"[a-zA-Z0-9_-]*\s*", "", s)
        s = re.sub(r"\s*" + BT3 + r"\s*$", "", s)
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    starts = [m.start() for m in re.finditer(r"\{", s)]
    ends = [m.start() for m in re.finditer(r"\}", s)]
    for st in starts[:6]:
        for en in reversed(ends[-6:]):
            if en <= st:
                continue
            frag = s[st:en + 1]
            try:
                obj = json.loads(frag)
                if isinstance(obj, dict):
                    return obj
            except Exception:
                continue
    raise ValueError("无法从 LLM 输出中解析 JSON：" + s[:160].replace("\n", " "))


# ----------------------------------------------------------------------------
# Local heuristic fallback
# ----------------------------------------------------------------------------
STOPWORDS = set("""的 了 和 是 在 我 你 他 她 它 我们 你们 他们 她们 它们 这 那 这个 那个 这些 那些 这里 那里 这样 那样 一个 一种 一些 以及 及其 进行 可以 如果 因为 所以 但是 而且 并且 并 与 及 等 等等 对于 关于 通过 作为 具有 没有 不是 就是 还是 可能 需要 已经 将 把 被 让 给 从 到 向 于 以 之 其 而 则 也 都 还 又 再 更 最 很 非常 中 上 下 里 外 前 后 之间 之后 之前 其中 其他 其它 主要 重要 相关 方面 问题 方法 过程 特点 内容 文章 本文 作者 指出 认为 提出 分析 研究 发现 表明 说明 介绍 讨论 总结 例如 比如 如 即 或 或者 但 然而 同时 因此 从而 由于 使得 使 会 能 要 可 应 该 所 有 无 不 未 非 为 因 由 此 彼 每 各 某 任何 许多 很多 更多 一切 所有 以上 以下 如下 上述 于是 然后 接着 最后 首先 其次 再次 此外 另外 总之 综上 虽然 不过 只是 只有 才能 能够 应该 应当 必须 一定 有关 基于 针对 根据 按照 随着 不断 逐步 进一步 目前 现在 今天 自己 大家 时期 时候 部分 阶段 领域 系统 方式 情况 结果 原因 条件 基础 背景 意义 价值 作用 影响 发展 建设 工作 生活 技术 项目 区域 地方 过程 方面 内容 特点 问题 方法 主要 重要 相关""".split())
_SINGLE_STOP = set("的了着吗呢吧啊呀哦嗯哈是在有与及等就都而或被把将让给向于之以其这那哪些个中上下里外")


def _clean_text(text):
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\u3000]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def split_sentences(text):
    text = _clean_text(text)
    parts = re.split(r"(?<=[。！？!?；;])|\n+", text)
    out = []
    for p in parts:
        p = p.strip(" \u3000\t")
        if p and len(re.sub(r"\s", "", p)) >= 2:
            out.append(p)
    return out


def split_paragraphs(text):
    text = _clean_text(text)
    paras = [p.strip() for p in re.split(r"\n+", text) if p.strip()]
    if len(paras) == 1 and len(paras[0]) > 260:
        sents = split_sentences(paras[0])
        groups, cur, cur_len = [], [], 0
        for s in sents:
            if cur and cur_len + len(s) > 150:
                groups.append("".join(cur))
                cur, cur_len = [], 0
            cur.append(s)
            cur_len += len(s)
        if cur:
            groups.append("".join(cur))
        paras = groups or paras
    return paras


def _candidate_ngrams(segment):
    seg = re.sub(r"[^\u4e00-\u9fff]", "", segment)
    n = len(seg)
    counts = Counter()
    for size in (2, 3, 4):
        for i in range(0, n - size + 1):
            g = seg[i:i + size]
            if any(c in _SINGLE_STOP for c in g):
                continue
            if g in STOPWORDS:
                continue
            counts[g] += 1
    return counts


def local_keywords(text, limit=8):
    text = _clean_text(text)
    scores = Counter()
    for chunk in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        for g, c in _candidate_ngrams(chunk).items():
            scores[g] += c * (1.0 + 0.22 * (len(g) - 2))
    for tok in re.findall(r"[A-Za-z][A-Za-z0-9_\-\.]{2,}|\d+(?:\.\d+)?%", text):
        if tok.lower() in ("the", "and", "for", "with", "that", "this", "from", "are", "was", "were"):
            continue
        scores[tok] += 1.6
    for q in re.findall(r"[「『“\"]([^」』”\"]{2,12})[」』”\"]", text):
        q = q.strip()
        if q and not any(ch in _SINGLE_STOP for ch in q[:1]):
            scores[q] += 2.2
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], -len(kv[0])))
    picked = []
    for cand, sc in ranked:
        if sc < 1.0 or len(cand) > 8:
            continue
        overlap = False
        for p in picked:
            if cand in p or p in cand:
                overlap = True
                break
        if overlap:
            continue
        picked.append(cand)
        if len(picked) >= limit:
            break
    if len(picked) < 4:
        for sent in split_sentences(text)[:6]:
            for frag in re.split(r"[，,、；;：:。！？!?\s]+", sent):
                frag = frag.strip()
                if 2 <= len(frag) <= 6 and frag not in picked and frag not in STOPWORDS \
                        and not any(c in _SINGLE_STOP for c in frag[0] + frag[-1]):
                    picked.append(frag)
                if len(picked) >= max(4, min(limit, 6)):
                    break
            if len(picked) >= max(4, min(limit, 6)):
                break
    if not picked:
        base = re.sub(r"\s+", "", text)[:4]
        picked = [base or "核心内容"]
    return picked[:limit]


def _shorten(s, n):
    s = re.sub(r"\s+", " ", (s or "").strip())
    if len(s) <= n:
        return s
    return s[:n - 1].rstrip("，。；：、,. ") + "…"


def _first_sentence(text, maxn=80):
    sents = split_sentences(text)
    if not sents:
        return _shorten(re.sub(r"\s+", " ", text), maxn)
    out = sents[0]
    i = 1
    while len(out) < 28 and i < len(sents) and len(out) + len(sents[i]) <= maxn:
        out += sents[i]
        i += 1
    return _shorten(out, maxn)


def local_extract_keywords(text):
    text = _clean_text(text)
    sents = split_sentences(text)
    first = sents[0] if sents else text[:24]
    first = re.sub(r"^[\s「」『』“”\"'《》【】#*\-\d\.、]+", "", first).strip()
    clause = re.split(r"[，。；：、,.!?！？]", first)[0].strip()
    base = clause if len(clause) >= 4 else first
    title = _shorten(base or "核心内容提要", 20)
    kws = local_keywords(text, limit=8)
    one_line = _first_sentence(text, 90)
    if len(re.sub(r"\s", "", one_line)) < 18:
        one_line = _shorten(_clean_text(text).replace("\n", " "), 90)
    return {"title": title, "keywords": kws, "one_line": one_line}


_CN_NUM = "一二三四五六七八九十"


def _cn_num(i):
    return _CN_NUM[i] if 0 <= i < len(_CN_NUM) else str(i + 1)


def local_structure(text, kw_info):
    text = _clean_text(text)
    kws = list(kw_info.get("keywords") or local_keywords(text))
    one_line = kw_info.get("one_line") or _first_sentence(text, 90)
    title = kw_info.get("title") or _shorten(_first_sentence(text, 24), 20)
    sents = split_sentences(text)
    paras = split_paragraphs(text)

    if len(paras) >= 4:
        k = min(5, max(3, int(round(len(paras) / 2.0))))
    else:
        k = max(1, min(3, len(paras)))
    groups, idx = [], 0
    for i in range(k):
        remaining_groups = k - i
        remaining_paras = len(paras) - idx
        take = max(1, int(math.ceil(remaining_paras / float(remaining_groups))))
        groups.append(paras[idx:idx + take])
        idx += take
    if idx < len(paras) and groups:
        groups[-1].extend(paras[idx:])

    sections = []
    for gi, grp in enumerate(groups):
        gtext = "\n".join(grp)
        gsents = split_sentences(gtext)
        gkws = local_keywords(gtext, limit=6)
        if gi == 0:
            topic = kws[0] if kws else (gkws[0] if gkws else title)
        else:
            prev = sections[-1]["heading"].split("、", 1)[-1] if sections else None
            topic = None
            for cand in gkws + kws:
                if cand != prev:
                    topic = cand
                    break
            if not topic:
                topic = _shorten(gsents[0] if gsents else ("第%d部分" % (gi + 1)), 10)
        heading = "%s、%s" % (_cn_num(gi), _shorten(topic, 14))
        blocks = [{"type": "p", "text": _shorten(gtext.replace("\n", " "), 330)}]
        items = []
        for s in gsents:
            if len(items) >= 3:
                break
            item = _shorten(s, 36)
            if item and item not in items:
                items.append(item)
        if items:
            blocks.append({"type": "list", "items": items})
        sections.append({"heading": heading, "blocks": blocks})

    quick = []
    used = set()
    for kw in kws[:6]:
        hit = None
        for s in sents:
            if kw in s and s not in used:
                hit = s
                break
        if hit is None:
            hit = one_line
        used.add(hit)
        quick.append({"label": _shorten(kw, 6), "text": _shorten(hit, 42)})
        if len(quick) >= 5:
            break
    for s in sents:
        if len(quick) >= 4:
            break
        if s not in used:
            used.add(s)
            quick.append({"label": "要点", "text": _shorten(s, 40)})
    if len(quick) < 3:
        quick = [
            {"label": "核心", "text": _shorten(one_line, 40)},
            {"label": "关键词", "text": " · ".join(kws[:5]) or "—"},
            {"label": "说明", "text": _shorten(text.replace("\n", " "), 40)},
        ]

    closing = {
        "heading": "结语：三点提炼",
        "points": [
            {"label": "核心", "text": _shorten(one_line, 44)},
            {"label": "要点", "text": _shorten(quick[0]["text"], 44) if quick else _shorten(text, 44)},
            {"label": "延展", "text": (" · ".join(kws[:4]) + " —— 这些关键词构成全文的骨架。") if kws else "回到原文，继续深读。"},
        ],
        "quote": _shorten(sents[0], 60) if sents else _shorten(title, 60),
        "cite": "",
    }

    return {
        "title": title,
        "subtitle": "核心内容提要",
        "one_line": one_line,
        "keywords": kws,
        "quick_points": quick[:6],
        "sections": sections,
        "closing": closing,
    }


# ----------------------------------------------------------------------------
# Normalisation of LLM output into the document schema
# ----------------------------------------------------------------------------
def _s(v, limit=None):
    if v is None:
        return ""
    if isinstance(v, (list, tuple)):
        v = "；".join(_s(x) for x in v if _s(x))
    s = re.sub(r"\s+", " ", str(v)).strip()
    if limit and len(s) > limit:
        s = s[:limit - 1] + "…"
    return s


def _str_list(v, limit=None, each_limit=None):
    if v is None:
        return []
    if isinstance(v, str):
        parts = re.split(r"[\n,，、;；]+", v)
    elif isinstance(v, (list, tuple)):
        parts = []
        for x in v:
            if isinstance(x, dict):
                parts.append(_s(x.get("text") or x.get("label") or x.get("name")))
            else:
                parts.append(_s(x))
    else:
        parts = [_s(v)]
    out = []
    for p in parts:
        p = _s(p, each_limit)
        if p and p not in out:
            out.append(p)
        if limit and len(out) >= limit:
            break
    return out


def _points_list(v, limit=6, label_limit=8, text_limit=90):
    out = []
    if isinstance(v, dict):
        v = [{"label": k, "text": val} for k, val in v.items()]
    if not isinstance(v, (list, tuple)):
        v = _str_list(v, limit=limit)
        return [{"label": "", "text": t} for t in v][:limit]
    for it in v:
        if isinstance(it, dict):
            label = _s(it.get("label") or it.get("title") or it.get("name"), label_limit)
            text = _s(it.get("text") or it.get("desc") or it.get("description") or it.get("body"), text_limit)
            if label or text:
                out.append({"label": label, "text": text})
        else:
            t = _s(it, text_limit)
            if t:
                m = re.match(r"^(.{2,8}?)[：:]\s*(.+)$", t)
                if m:
                    out.append({"label": m.group(1), "text": m.group(2)})
                else:
                    out.append({"label": "", "text": t})
        if len(out) >= limit:
            break
    return out[:limit]


def _clean_block(b):
    if not isinstance(b, dict):
        if isinstance(b, str) and b.strip():
            return {"type": "p", "text": _s(b)}
        return None
    t = str(b.get("type") or b.get("kind") or "").strip().lower()
    if not t:
        if b.get("headers") is not None or b.get("rows") is not None:
            t = "table"
        elif b.get("items") is not None:
            t = "list"
        elif b.get("cite") is not None:
            t = "quote"
        else:
            t = "p"
    if t in ("paragraph", "text", "para", "body"):
        t = "p"
    elif t in ("subhead", "subheading", "heading", "title", "h2", "h3"):
        t = "h"
    elif t in ("bullets", "bullet", "ul", "ol", "items"):
        t = "list"
    elif t in ("citation", "blockquote", "q"):
        t = "quote"
    if t == "p":
        txt = _s(b.get("text") or b.get("content"))
        return {"type": "p", "text": txt} if txt else None
    if t == "h":
        txt = _s(b.get("text") or b.get("content") or b.get("heading"))
        return {"type": "h", "text": txt} if txt else None
    if t == "list":
        items = _str_list(b.get("items") if b.get("items") is not None else (b.get("text") or b.get("content")), limit=8, each_limit=80)
        return {"type": "list", "items": items} if items else None
    if t == "quote":
        txt = _s(b.get("text") or b.get("content") or b.get("quote"))
        if not txt:
            return None
        return {"type": "quote", "text": txt, "cite": _s(b.get("cite") or b.get("source"))}
    if t == "table":
        headers = _str_list(b.get("headers") or b.get("columns") or b.get("header"), limit=6, each_limit=30)
        rows_raw = b.get("rows") or b.get("data") or []
        rows = []
        if isinstance(rows_raw, (list, tuple)):
            for r in rows_raw[:8]:
                if isinstance(r, dict):
                    row = [_s(r.get(h) or r.get(str(i)) or "") for i, h in enumerate(headers)]
                elif isinstance(r, (list, tuple)):
                    row = [_s(c, 60) for c in r]
                else:
                    row = [x for x in re.split(r"[|｜\t]+", _s(r)) if x.strip()]
                if not any(row):
                    continue
                rows.append(row)
        if not headers and rows:
            headers = ["" for _ in rows[0]]
        ncol = max([len(headers)] + [len(r) for r in rows] + [0])
        if ncol == 0:
            return None
        headers = (headers + [""] * ncol)[:ncol]
        rows = [(r + [""] * ncol)[:ncol] for r in rows]
        if ncol > 6:
            headers = headers[:6]
            rows = [r[:6] for r in rows]
        return {"type": "table", "headers": headers, "rows": rows}
    txt = _s(b.get("text") or b.get("content"))
    return {"type": "p", "text": txt} if txt else None


def normalize_structure(obj, text, kw_info=None):
    """Merge LLM object with fallbacks to make a robust, renderable structure."""
    text = _clean_text(text)
    kw_info = kw_info or {}
    local_kw = local_extract_keywords(text) if text else {"title": "核心内容提要", "keywords": [], "one_line": ""}
    if not isinstance(obj, dict):
        obj = {}

    keywords = _str_list(obj.get("keywords") or kw_info.get("keywords") or local_kw["keywords"], limit=10, each_limit=16)
    title = _s(obj.get("title") or kw_info.get("title") or local_kw["title"], 40) or "核心内容提要"
    subtitle = _s(obj.get("subtitle"), 48) or "核心内容提要"
    one_line = _s(obj.get("one_line") or kw_info.get("one_line") or local_kw["one_line"], 240)

    sections = []
    raw_sections = obj.get("sections")
    if isinstance(raw_sections, (list, tuple)):
        for si, sec in enumerate(raw_sections[:8]):
            if not isinstance(sec, dict):
                continue
            heading = _s(sec.get("heading") or sec.get("title"), 40)
            blocks = []
            raw_blocks = sec.get("blocks")
            if not isinstance(raw_blocks, (list, tuple)):
                raw_blocks = []
                if sec.get("paragraphs") or sec.get("text"):
                    val = sec.get("paragraphs") if sec.get("paragraphs") is not None else sec.get("text")
                    if not isinstance(val, list):
                        val = [val]
                    for p in val:
                        raw_blocks.append({"type": "p", "text": p})
                for b in ("bullets", "items", "list"):
                    if sec.get(b):
                        raw_blocks.append({"type": "list", "items": sec.get(b)})
                if sec.get("table"):
                    tb = dict(sec.get("table")) if isinstance(sec.get("table"), dict) else {}
                    tb.setdefault("type", "table")
                    raw_blocks.append(tb)
                if sec.get("quote"):
                    q = sec.get("quote")
                    if isinstance(q, dict):
                        raw_blocks.append(dict(q, type="quote"))
                    else:
                        raw_blocks.append({"type": "quote", "text": q, "cite": sec.get("cite", "")})
            for rb in raw_blocks[:8]:
                cb = _clean_block(rb)
                if cb:
                    blocks.append(cb)
            if not heading:
                first_txt = blocks[0]["text"] if blocks and "text" in blocks[0] else "章节"
                heading = "%s、%s" % (_cn_num(si), _shorten(first_txt, 12))
            if heading:
                sections.append({"heading": heading, "blocks": blocks})

    if not sections:
        fallback = local_structure(text, {"title": title, "keywords": keywords, "one_line": one_line})
        sections = fallback["sections"]

    quick = _points_list(obj.get("quick_points") or kw_info.get("quick_points"), limit=6, label_limit=10, text_limit=70)
    if len(quick) < 3:
        fallback = local_structure(text, {"title": title, "keywords": keywords, "one_line": one_line})
        quick = quick + [q for q in fallback["quick_points"] if q not in quick]
    quick = [q for q in quick if q["text"] or q["label"]][:6]
    for q in quick:
        if not q["label"]:
            q["label"] = "要点"

    closing_in = obj.get("closing") if isinstance(obj.get("closing"), dict) else {}
    closing = {
        "heading": _s(closing_in.get("heading"), 30) or "结语：三点提炼",
        "points": _points_list(closing_in.get("points") or closing_in.get("takeaways") or obj.get("closing_points"), limit=4, label_limit=8, text_limit=70),
        "quote": _s(closing_in.get("quote") or closing_in.get("text") or obj.get("final_quote"), 140),
        "cite": _s(closing_in.get("cite") or closing_in.get("source"), 60),
    }
    if len(closing["points"]) < 2:
        fallback = local_structure(text, {"title": title, "keywords": keywords, "one_line": one_line})
        existing = list(closing["points"])
        for p in fallback["closing"]["points"]:
            if p not in existing and len(existing) < 3:
                existing.append(p)
        closing["points"] = existing[:4]
        if not closing["quote"]:
            closing["quote"] = fallback["closing"]["quote"]
    if not closing["quote"]:
        closing["quote"] = one_line or title

    return {
        "title": title,
        "subtitle": subtitle,
        "one_line": one_line,
        "keywords": keywords,
        "quick_points": quick,
        "sections": sections,
        "closing": closing,
    }


# ----------------------------------------------------------------------------
# Public pipeline used by server.py
# ----------------------------------------------------------------------------
def extract_keywords(text, prompt=None, llm_cfg=None, use_llm=True):
    """Returns (keyword_info, warning_or_None, source)."""
    prompt = (prompt or DEFAULT_KEYWORD_PROMPT).strip()
    cfg = resolve_llm_config(llm_cfg)
    if use_llm and llm_available(cfg):
        user = prompt + "\n\n【待处理文本】\n" + text + \
               "\n\n请只返回一个 JSON 对象，至少包含 title、keywords、one_line 三个字段。"
        try:
            content = call_llm(cfg, [
                {"role": "system", "content": "你是一位严谨的内容提炼编辑。只输出合法 JSON，不要输出 Markdown 代码块或多余解释。"},
                {"role": "user", "content": user},
            ])
            obj = extract_json_object(content)
            info = {
                "title": _s(obj.get("title"), 40),
                "keywords": _str_list(obj.get("keywords"), limit=8, each_limit=16),
                "one_line": _s(obj.get("one_line") or obj.get("summary") or obj.get("core"), 200),
            }
            local = local_extract_keywords(text)
            if not info["title"]:
                info["title"] = local["title"]
            if not info["keywords"]:
                info["keywords"] = local["keywords"]
            if not info["one_line"]:
                info["one_line"] = local["one_line"]
            return info, None, "llm"
        except Exception as e:
            warning = "关键词提炼调用失败，已使用本地提炼：" + _shorten(str(e), 160)
            return local_extract_keywords(text), warning, "local"
    return local_extract_keywords(text), None, "local"


def build_structure(text, kw_info, prompt=None, llm_cfg=None, use_llm=True):
    """Returns (structure, warning_or_None, source)."""
    prompt = (prompt or DEFAULT_STRUCTURE_PROMPT).strip()
    cfg = resolve_llm_config(llm_cfg)
    if use_llm and llm_available(cfg):
        stage = json.dumps({
            "title": kw_info.get("title", ""),
            "keywords": kw_info.get("keywords", []),
            "one_line": kw_info.get("one_line", ""),
        }, ensure_ascii=False)
        if any(tok in prompt for tok in ("{{text}}", "{{title}}", "{{keywords}}", "{{one_line}}")):
            user = prompt
            user = user.replace("{{text}}", text)
            user = user.replace("{{title}}", kw_info.get("title", ""))
            user = user.replace("{{keywords}}", "、".join(kw_info.get("keywords", [])))
            user = user.replace("{{one_line}}", kw_info.get("one_line", ""))
        else:
            user = prompt + "\n\n【原文】\n" + text + "\n\n【已提炼】\n" + stage
        user += "\n\n【JSON 结构要求】\n" + SCHEMA_REMINDER
        try:
            content = call_llm(cfg, [
                {"role": "system", "content": "你是一位资深内容编辑与信息设计师。只输出合法 JSON，不要输出 Markdown 代码块或多余解释。"},
                {"role": "user", "content": user},
            ])
            obj = extract_json_object(content)
            structure = normalize_structure(obj, text, kw_info)
            return structure, None, "llm"
        except Exception as e:
            warning = "成稿结构调用失败，已使用本地结构：" + _shorten(str(e), 160)
            return normalize_structure(local_structure(text, kw_info), text, kw_info), warning, "local"
    local = local_structure(text, kw_info)
    return normalize_structure(local, text, kw_info), None, "local"
