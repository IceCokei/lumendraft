# -*- coding: utf-8 -*-
"""Background library: built-in backgrounds + uploaded custom images."""
import base64
import gc
import io
import json
import os
import re
import threading
import time
import uuid
import warnings

from PIL import Image, ImageOps

warnings.filterwarnings("ignore", category=Image.DecompressionBombWarning)

# Hard limits so a small, highly compressed image cannot exhaust server memory.
Image.MAX_IMAGE_PIXELS = 200_000_000
MAX_BYTES = 15 * 1024 * 1024
MAX_PIXELS = 16_000_000          # PNG / WebP header limit (16 MP)
MAX_JPEG_PIXELS = 200_000_000    # JPEG is safely downscaled during decode via draft()
MAX_SIDE = 20_000
ALLOWED_FORMATS = ("JPEG", "PNG", "WEBP")
_LIB_LOCK = threading.Lock()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(BASE_DIR, "assets")
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads", "backgrounds")
INDEX_FILE = os.path.join(UPLOAD_DIR, "index.json")

BUILTIN_DEFS = [
    {"id": "theme", "name": "默认暗金主题", "desc": "封面光晕 · 内容底纹 · 结语日出", "file": None,
     "thumb_file": os.path.join(ASSETS, "theme_thumb.jpg")},
    {"id": "builtin-cover", "name": "暗金光晕", "desc": "右侧暖金日晕，适合封面与结语", "file": os.path.join(ASSETS, "bg_cover.png"),
     "thumb_file": os.path.join(ASSETS, "bg_cover.png")},
    {"id": "builtin-content", "name": "暗金底纹", "desc": "低对比暗色渐层，适合内容页", "file": os.path.join(ASSETS, "bg_content.png"),
     "thumb_file": os.path.join(ASSETS, "bg_content.png")},
    {"id": "builtin-closing", "name": "日出地平线", "desc": "底部金色日出光晕", "file": os.path.join(ASSETS, "bg_closing.png"),
     "thumb_file": os.path.join(ASSETS, "bg_closing.png")},
]
BUILTIN_IDS = {b["id"] for b in BUILTIN_DEFS}

def _ensure_dir():
    os.makedirs(UPLOAD_DIR, exist_ok=True)


def _load_custom():
    _ensure_dir()
    if not os.path.isfile(INDEX_FILE):
        return []
    try:
        with open(INDEX_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        items = data.get("items") if isinstance(data, dict) else data
        out = []
        for it in items or []:
            if isinstance(it, dict) and it.get("id") and os.path.isfile(os.path.join(UPLOAD_DIR, it.get("file", ""))):
                out.append(it)
        return out
    except Exception:
        return []


def _save_custom(items):
    _ensure_dir()
    tmp = INDEX_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"items": items}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, INDEX_FILE)


def _public(it):
    return {
        "id": it["id"],
        "name": it["name"],
        "kind": it.get("kind", "custom"),
        "desc": it.get("desc", ""),
        "url": "/api/backgrounds/%s/image" % it["id"],
        "thumb": "/api/backgrounds/%s/thumb" % it["id"],
        "created_at": it.get("created_at"),
        "width": it.get("width"),
        "height": it.get("height"),
    }


def list_backgrounds():
    out = []
    for b in BUILTIN_DEFS:
        out.append(_public({"id": b["id"], "name": b["name"], "kind": "builtin", "desc": b["desc"]}))
    for it in _load_custom():
        out.append(_public(it))
    return out


def _center_crop_resize(img, tw, th):
    w, h = img.size
    if w <= 0 or h <= 0:
        return Image.new("RGB", (tw, th), (12, 18, 30))
    target = tw / float(th)
    cur = w / float(h)
    if cur > target:
        nw = int(round(h * target))
        x0 = (w - nw) // 2
        img = img.crop((x0, 0, x0 + nw, h))
    elif cur < target:
        nh = int(round(w / target))
        y0 = (h - nh) // 2
        img = img.crop((0, y0, w, y0 + nh))
    return img.resize((tw, th), Image.LANCZOS)


def _parse_data_url(data):
    s = str(data or "").strip()
    if s.startswith("data:"):
        if "," not in s:
            raise ValueError("图片数据格式错误")
        header, b64 = s.split(",", 1)
        if "base64" not in header:
            raise ValueError("只支持 base64 编码的图片数据")
    else:
        b64 = s
    try:
        raw = base64.b64decode(b64, validate=False)
    except Exception:
        raise ValueError("图片 base64 解码失败")
    if not raw:
        raise ValueError("图片内容为空")
    if len(raw) > MAX_BYTES:
        raise ValueError("图片过大（上限 15 MB）")
    return raw


def _release_memory():
    """Return freed upload buffers to the OS (important inside small containers)."""
    try:
        gc.collect()
    except Exception:
        pass
    try:
        import ctypes
        import ctypes.util
        name = ctypes.util.find_library("c")
        if name:
            trim = getattr(ctypes.CDLL(name), "malloc_trim", None)
            if trim:
                trim(0)
    except Exception:
        pass


def add_background(filename, data):
    # Uploads are serialized: concurrent large decodes cannot stack memory usage.
    with _LIB_LOCK:
        try:
            return _add_background_locked(filename, data)
        finally:
            _release_memory()


def _add_background_locked(filename, data):
    raw = _parse_data_url(data)
    bio = None
    img = None
    fmt = ""
    try:
        probe = Image.open(io.BytesIO(raw))
        fmt = (probe.format or "").upper()
        ow, oh = probe.size
        probe.close()
        if fmt not in ALLOWED_FORMATS:
            raise ValueError("只支持 PNG / JPG / WebP 图片")
        if ow <= 0 or oh <= 0:
            raise ValueError("图片尺寸无效")
        if ow > MAX_SIDE or oh > MAX_SIDE or ow * oh > MAX_JPEG_PIXELS:
            raise ValueError("图片分辨率过大（最大边长 %d 像素）" % MAX_SIDE)
        if fmt != "JPEG" and ow * oh > MAX_PIXELS:
            raise ValueError("图片分辨率过大（PNG / WebP 不超过 %d 万像素，当前 %d×%d）" % (MAX_PIXELS // 10000, ow, oh))
        bio = io.BytesIO(raw)
        img = Image.open(bio)
        if fmt == "JPEG":
            # Let libjpeg decode at 1/2, 1/4, 1/8... scale: huge but valid JPEGs stay cheap.
            try:
                img.draft("RGB", (2560, 1600))
            except Exception:
                pass
        try:
            img = ImageOps.exif_transpose(img)
        except Exception:
            pass
        if img.mode == "P":
            img = img.convert("RGBA" if "transparency" in img.info else "RGB")
        elif img.mode in ("LA", "PA", "RGBa", "La"):
            img = img.convert("RGBA")
        elif img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGB")
        if img.width > 2560 or img.height > 1600:
            img.thumbnail((2560, 1600), Image.LANCZOS)
        if img.mode == "RGBA":
            flat = Image.new("RGB", img.size, (11, 17, 29))
            flat.paste(img, mask=img.getchannel("A"))
            img = flat
        elif img.mode != "RGB":
            img = img.convert("RGB")
        img.load()
    except ValueError:
        raise
    except Image.DecompressionBombError:
        raise ValueError("图片分辨率过大")
    except MemoryError:
        raise ValueError("图片过大，处理时内存不足，请压缩或降低分辨率后重试")
    except Exception:
        raise ValueError("无法识别的图片文件（支持 PNG / JPG / WebP）")
    finally:
        if bio is not None:
            try:
                bio.close()
            except Exception:
                pass
        try:
            del raw
        except Exception:
            pass

    _ensure_dir()
    uid = "bg_" + uuid.uuid4().hex[:10]
    while os.path.exists(os.path.join(UPLOAD_DIR, uid + ".jpg")):
        uid = "bg_" + uuid.uuid4().hex[:10]
    fname = uid + ".jpg"
    tname = uid + "_thumb.jpg"
    fpath = os.path.join(UPLOAD_DIR, fname)
    tpath = os.path.join(UPLOAD_DIR, tname)
    try:
        try:
            img.save(fpath, "JPEG", quality=90, optimize=True, progressive=True)
            thumb = _center_crop_resize(img, 360, 203)
            thumb.save(tpath, "JPEG", quality=85, optimize=True)
        except MemoryError:
            for p in (fpath, tpath):
                try:
                    if os.path.exists(p):
                        os.remove(p)
                except OSError:
                    pass
            raise ValueError("图片过大，保存时内存不足，请压缩后重试")
        width, height = img.size
    finally:
        try:
            img.close()
        except Exception:
            pass

    raw_name = os.path.splitext(os.path.basename(str(filename or "自定义背景")))[0]
    raw_name = re.sub(r"\s+", " ", raw_name).strip()[:28] or "自定义背景"
    item = {
        "id": uid,
        "name": raw_name,
        "kind": "custom",
        "desc": "上传于 %s" % time.strftime("%Y-%m-%d %H:%M"),
        "file": fname,
        "thumb_file": tname,
        "created_at": time.time(),
        "width": width,
        "height": height,
    }
    items = _load_custom()
    items.insert(0, item)
    _save_custom(items)
    return _public(item)


def delete_background(bg_id):
    with _LIB_LOCK:
        return _delete_background_locked(bg_id)


def _delete_background_locked(bg_id):
    if bg_id in BUILTIN_IDS or not str(bg_id).startswith("bg_"):
        raise ValueError("内置背景不可删除")
    items = _load_custom()
    kept, victim = [], None
    for it in items:
        if it.get("id") == bg_id:
            victim = it
        else:
            kept.append(it)
    if victim is None:
        raise KeyError("背景不存在")
    for key in ("file", "thumb_file"):
        p = os.path.join(UPLOAD_DIR, victim.get(key, ""))
        try:
            if victim.get(key) and os.path.isfile(p):
                os.remove(p)
        except OSError:
            pass
    _save_custom(kept)
    return True


def get_path(bg_id):
    """Full-size source image for a background id, or None."""
    bg_id = str(bg_id or "theme")
    if bg_id == "theme":
        return None
    for b in BUILTIN_DEFS:
        if b["id"] == bg_id:
            return b["file"]
    for it in _load_custom():
        if it.get("id") == bg_id:
            return os.path.join(UPLOAD_DIR, it.get("file", ""))
    return None


def get_thumb_path(bg_id):
    bg_id = str(bg_id or "theme")
    for b in BUILTIN_DEFS:
        if b["id"] == bg_id:
            return b["thumb_file"]
    for it in _load_custom():
        if it.get("id") == bg_id:
            return os.path.join(UPLOAD_DIR, it.get("thumb_file", ""))
    return None


def get_name(bg_id):
    bg_id = str(bg_id or "theme")
    for b in BUILTIN_DEFS:
        if b["id"] == bg_id:
            return b["name"]
    for it in _load_custom():
        if it.get("id") == bg_id:
            return it.get("name") or "自定义背景"
    return "默认暗金主题"
