# 架构说明

## 总览

```text
Browser (static/index.html + app.js + style.css)
   │  /api/config, /api/jobs, /api/backgrounds, /api/llm/test, download, open
   ▼
server.py  (ThreadingHTTPServer, stdlib, 127.0.0.1:8799)
   ├─ JOBS 内存队列 + data/jobs.json 持久化（API Key 不落盘）
   ├─ single worker thread（按 order 取最小，支持 promote 插队）
   ├─ generator.py  ── OpenAI-compatible /chat/completions（DeepSeek 等）或本地启发式
   ├─ bgstore.py    ── 内置背景 + uploads/backgrounds 上传/缩略图/index.json
   ├─ render_docx.py ── python-docx（表格 / 引用 / 页脚 / 可选整页背景）
   └─ render_pptx.py ── python-pptx（暗金主题 / 自动分页 / 可选自定义背景）
```

## 任务流水线

1. **提交** `POST /api/jobs`
   - 入参：`texts[]`、`engine`(`local`|`llm`)、`formats[]`、`background`、`llm{base_url,api_key,model,temperature}`、`output_dir`；可选 `prompt` / `structure_prompt` 覆盖内置提示词。
   - 每个 text 生成一个 job，写入队列（`order` 递增）；API Key 只在 job 的内存 `llm` 字段里，`_save()` 时剔除。
2. **worker 循环**
   - 取 `status==queued` 中 `order` 最小者 → `running`，`step=0`。
   - `step 1` 关键词提炼：`generator.extract_keywords()`（tokens: title / keywords / one_line）。
   - `step 2` 成稿结构：`generator.build_structure()` → `normalize_structure()`。
   - `step 3/4` 渲染 Word / PPT（按 formats）。
   - `status=done, step=5`；异常 → `status=error` 并记录 error。
3. **产物**：`output/<jobid>_<safe_title>/`，包括 docx/pptx、`原文.txt`、`关键词与结构.json`（含 keywords、background、engine、source、warnings、structure）。
4. **插队**：`POST /api/jobs/<id>/promote` 把 queued 任务的 `order` 设为当前等待队列最小值 - 1；不打断 running。

## 引擎与提示词

- `engine="local"` → `use_llm=False`；即便有 Key 也只走本地启发式（词频 n-gram、停用词、句子切分）。
- `engine="llm"` → 使用默认提示词（`DEFAULT_KEYWORD_PROMPT` / `DEFAULT_STRUCTURE_PROMPT`）两段调用；LLM 调用失败自动回退本地并在 `warning` 记录原因。
- `POST /api/prefs/theme` 保存主题模式（`auto` / `light` / `dark`），服务端返回 `Set-Cookie: ld_theme=...`（1 年）与前端 localStorage 双写。
- `POST /api/llm/test` 用最少 tokens 发一条 `请只回复：OK`，供设置保存与页面加载时检测连通性；LLM 按钮只有在测试通过后才可选。
- JSON 容错：`extract_json_object()` 去除 Markdown fence，尝试整段 / 首个平衡花括号对象；`normalize_structure()` 对字段做缺省、截断与类型修复。

## 渲染器

- **Word (render_docx.py)**：A4、标题/副标题/关键词、深蓝 callout、要点速览、章节 H1/H2、段落、列表、引用块、三线数据表、结语与页脚字段（PAGE / NUMPAGES）。可选整页背景：Pillow 居中裁切 A4 比例并按亮度混合白色（72% / 58%），通过 `wp:anchor behindDoc="1"` 写入 `section.header` 与 `section.first_page_header`（相对整页定位）。
- **PPT (render_pptx.py)**：13.333×7.5 in；封面 / 核心要点速览 / 章节（自动测量块高度，超过 4.82 in 自动分「续」页）/ 结语。块类型：p、h、list、quote、table；表格使用形状绘制行带。可选自定义背景：Pillow 居中裁切 16:9 → JPEG → 每页铺满 + 暗色遮罩（cover 0.56 / content 0.66 / closing 0.62）；结语长引文额外加半透明深色 scrim。
- **背景 (bgstore.py)**：内置 4 项（theme / builtin-cover / builtin-content / builtin-closing）；上传支持 PNG/JPG/WebP（≤ 15 MB，base64 JSON），Pillow 校验、EXIF 校正、透明合成、最大 2560×1600、JPEG q90、360×203 缩略图，索引存 `uploads/backgrounds/index.json`。上传串行执行（线程锁），先用文件头校验尺寸：PNG/WebP ≤ 1600 万像素、所有格式最长边 ≤ 20000px、JPEG ≤ 2 亿像素；JPEG 通过 `Image.draft()` 在解码阶段缩放，像素超限的压缩炸弹直接拒绝；处理完调用 `gc.collect()` + `malloc_trim(0)` 归还内存，避免小内存容器 OOM。
- **前端 (static/)**：原生 JS；`app.js` 负责轮询 `/api/jobs`（1.5s）、渲染、队列筛选/插队/删除、设置、背景库、生成方式切换与 LLM 状态。主题通过 `html[data-theme]` + CSS 变量切换；`?theme=light` 可直接指定。

## 存储

| 路径 | 说明 | 是否提交 Git |
|---|---|---|
| `data/jobs.json` | 任务队列 / 历史（不含 API Key） | 否 |
| `output/` | 生成的产物 | 否 |
| `uploads/` | 上传背景与索引 | 否 |
| `assets/` | 内置背景与主题缩略图 | 是 |
| `static/`, `*.py`, `docs/` | 源码与文档 | 是 |

## 跨平台

- 已验证 `linux/amd64` 与 `linux/arm64` 多架构镜像（Docker Hub `cokeii/lumendraft:latest`，基于 python:3.12-slim）以及 macOS arm64。
- `open` 目录：macOS 用 `open`，Linux 用 `xdg-open`，Windows 用 `os.startfile`；失败返回 `ok:false`。