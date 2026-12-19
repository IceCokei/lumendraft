# LumenDraft · Final Draft Workspace

> 把文本，炼成一份可以交付的成稿。  
> Turn raw text into polished Word & PPT drafts — local-first, queue-driven, LLM-optional.

LumenDraft（前身「成稿工作台」）是一个本地优先的内容成稿工具：输入一系列文本，选择生成方式（内置提示词的本地提炼 / AI · LLM）、输出格式（Word / PPT / 两者）、背景图与作用范围，任务进入单线程队列，可插队；完成后产物直接落在输出目录。

界面采用深色 / 浅色双主题玻璃拟态设计，顶栏提供 **「适配主题 / 亮色 / 暗色」三个独立按钮**：

- **适配主题**（默认）：跟随系统 `prefers-color-scheme`，系统切换时实时跟随；
- **亮色 / 暗色**：固定颜色，不受系统主题影响，选什么就是什么；
- 三个选择都会写入 `localStorage`、浏览器 Cookie `ld_theme`，并通过 `POST /api/prefs/theme` 由服务端再下发一次 `Set-Cookie`（双保险）；刷新、重新登录、服务重启后都保持所选模式，不再跳回系统主题；
- 临时 `?theme=light|dark` 以 URL 为准，点击任意主题按钮后自动清除该参数并记住新选择。

设计参考 Glisse 的 Liquid Glass、HeroUI v3 的语义 token 分层与 Astryx 的主题 token 架构，用原生 HTML/CSS/JS 实现，无前端构建链。

## 预览

| Home · light theme | Task completed · dark theme (LLM) |
|---|---|
| ![LumenDraft home](docs/previews/home.png) | ![LumenDraft task completed](docs/previews/task-complete.png) |

> 预览图为英文版界面截图（`docs/previews/`）；实际应用界面为简体中文，支持中英文文本内容成稿。

---

## 特性

- **双引擎**：`本地提炼`（离线、零成本兜底）与 `AI / LLM`（OpenAI 兼容接口，默认 DeepSeek）。未配置密钥默认本地；配置后自动 / 手动检测连通性，通讯正常才可选择 LLM。
- **两段式默认提示词已内置**：关键词提炼（title / keywords / one_line）→ 成稿结构（sections / blocks / quick_points / closing），界面不再显示提示词。
- **Word + PPT 双格式**：暗蓝/金 Word 与暗金主题 PPT；PPT 自动分页续页、表格/引用/要点自适应；均带演讲者备注（PPT）。
- **背景库**：4 个内置背景 + 上传自定义 PNG/JPG/WebP（≤ 15 MB，可拖拽）；支持「全局生效」或「仅所选工作区（Word / PPT）」；Word 自动淡化、PPT 自动暗色遮罩保证可读。
- **大图安全保护**：上传串行处理、按坐标尺寸校验（PNG / WebP ≤ 1600 万像素，JPEG ≤ 2 亿像素且解码时自动降采样，最长边 ≤ 20000px），保存为 ≤ 2560×1600 JPEG；释放内存并清理缓存，超高分辨率的小体积“压缩炸弹”会被友好拒绝，不会拖垮容器。
- **任务队列**：单 worker 串行执行，四步进度条（关键词 / 结构 / Word / PPT），筛选标签（全部 / 进行中 / 已完成 / 失败），排队任务可 **插队**。
- **产物直出**：`output/<任务id>_<标题>/` 下保存 `.docx`、`.pptx`、`关键词与结构.json`、`原文.txt`，卡片可下载 / 打开文件夹。
- **跨平台**：macOS / Linux / Docker（已验证 `linux/amd64`）。

---

## 快速开始

### macOS / Linux

```bash
cd LumenDraft
./run.sh                     # 首次自动创建 .venv 并安装依赖
# 浏览器打开 http://127.0.0.1:8799
```

macOS 也可双击 `start.command`。自定义端口：`PORT=9000 ./run.sh`。

### Docker（linux/amd64 已验证）

Docker Hub：**`cokeii/lumendraft`**（标签 `latest` / `1.0.2`，多架构 `linux/amd64` + `linux/arm64`）。

```bash
# 1) 拉取最新镜像
docker pull cokeii/lumendraft:latest

# 2) 启动（-e ACCESS_PASSWORD 为访问密码；不设置时默认密码 lumendraft）
docker run -d --name lumendraft --restart unless-stopped \
  -p 8799:8799 \
  -e ACCESS_PASSWORD='你的强密码' \
  -v "$PWD/output:/app/output" \
  -v "$PWD/uploads:/app/uploads" \
  -v "$PWD/data:/app/data" \
  cokeii/lumendraft:latest

# 3) 打开 http://127.0.0.1:8799 ，输入访问密码进入工作台
```

也可以从源码本地构建（可选）：

```bash
docker build --platform linux/amd64 -t lumendraft:amd64 .
docker run --rm --platform linux/amd64 -p 8799:8799 \
  -e ACCESS_PASSWORD='你的强密码' \
  -v "$PWD/output:/app/output" -v "$PWD/uploads:/app/uploads" -v "$PWD/data:/app/data" \
  lumendraft:amd64
```

---

## 生成方式（本地提炼 vs AI / LLM）

| 维度 | 本地提炼 | AI / LLM |
|---|---|---|
| 原理 | 词频 n-gram、停用词过滤、切分与首句组合 | 按内置提示词理解全文，生成标题 / 关键词 / 结构 |
| 结构 | 段落 + 要点为主，标题多为关键词 | 4–6 个逻辑章节，可含小标题、引用、表格、结语 |
| 成本 | 毫秒级、零成本、离线 | 每篇 2 次模型调用，按 token 计费 |
| 隐私 | 文本不出本机 | 文本发送到配置的 LLM 服务 |
| 适用 | 离线预览、快速草稿 | 正式交付、长文提炼 |

- 创作台 **生成方式** 两个按钮二选一：`本地提炼` / `AI / LLM`。
- 未配置密钥时默认 `本地提炼`，`AI / LLM` 置灰不可选；在 **设置** 里点 `测试连接` 或 `保存设置` 会真实请求一次模型，通讯正常后按钮可选并自动切到 LLM。
- 右上角状态徽章：`本地提炼模式` / `LLM · 模型名` / `LLM 连接异常`；失败自动回退本地并在任务卡片显示警告。
- 可选环境变量：`LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL`（也接受 `OPENAI_*` 前缀）。
- 设置界面内置 DeepSeek 模板（`https://api.deepseek.com/v1` + `deepseek-chat`）与 OpenAI 模板。
- API Key 只保存在浏览器 localStorage，随任务发往本机服务内存，**不写入磁盘**。

---

## 使用流程

1. **文本**：粘贴一条文本，或多篇用单独一行 `---` 分隔 → 每段一条队列任务。
2. **生成方式**：`本地提炼` / `AI / LLM`。
3. **输出格式**：`Word` / `PPT`；不选或全选 = 两者都做，只选一个 = 只做那一个。
4. **背景**：打开「背景库 / 上传」选择内置或上传图片；设置作用范围（全局 / 仅所选工作区）。
5. **开始任务**（`⌘/Ctrl + Enter`）：队列依次执行 `① 关键词 → ② 结构 → ③ Word → ④ PPT`；可插队、删除、筛选、下载、打开文件夹。
6. **主题**：右上角切换浅色 / 深色；链接 `?theme=light` 可直接打开浅色。

---

## 输出结构

```
output/
└── <任务短id>_<标题>/
    ├── <标题>_核心内容.docx   # 封面 + 核心要点速览 + 章节 + 结语
    ├── <标题>_核心内容.pptx   # 封面 / 速览 / 章节 / 结语 + 演讲者备注
    ├── 关键词与结构.json      # 关键词、结构、背景、引擎等快照
    └── 原文.txt
```

上传的背景与缩略图保存在 `uploads/backgrounds/`。

---

## 项目目录

```text
LumenDraft/
├── server.py            # HTTP 服务 / 队列 worker / 任务持久化 / 下载与背景 API
├── generator.py         # 内置默认提示词 / LLM 调用 / JSON 容错 / 本地兜底
├── bgstore.py           # 背景库（内置 + 上传 + 缩略图 + 索引）
├── render_docx.py       # python-docx 排版（含整页锚定背景）
├── render_pptx.py       # python-pptx 排版（暗金主题 / 自动续页 / 自定义背景）
├── static/              # index.html / style.css / app.js（双主题原生前端）
├── assets/              # 内置 PPT 背景与主题缩略图
├── docs/                # ARCHITECTURE / PRIVACY / CLOUDFLARE 文档
│   └── previews/        # 英文预览图 home.png / task-complete.png（README 引用）
├── Dockerfile           # linux/amd64 镜像
├── requirements.txt / run.sh / start.command
├── README.md / LICENSE / .gitignore
└── data/ output/ uploads/ .venv/   # 仅本地运行数据，已被 .gitignore 忽略，禁止上传
```

更多文档：[架构说明](docs/ARCHITECTURE.md) · [隐私与禁止上传清单](docs/PRIVACY.md) · [Cloudflare 部署说明](docs/CLOUDFLARE.md)

---

## HTTPS 与反向代理

- 默认监听纯 HTTP（`0.0.0.0:8799`）。如果浏览器用 `https://<host>:8799` 访问纯 HTTP 端口，TLS 握手会被拒绝；新版日志只打印一条干净提示，不再刷二进制乱码。
- 要让容器端口直接提供 HTTPS，挂载证书并设置环境变量：

```bash
docker run -d --name lumendraft -p 8799:8799 \
  -v "$PWD/certs:/app/certs:ro" \
  -e SSL_CERTFILE=/app/certs/fullchain.pem \
  -e SSL_KEYFILE=/app/certs/privkey.pem \
  cokeii/lumendraft:latest
```

- 也可以让 Nginx / Caddy / 平台网关做 TLS 终止，再转发到 `http://127.0.0.1:8799`。
- HTTPS 启用时启动日志会显示 `LumenDraft 已启动： https://...` 与 `HTTPS：已启用`；自签证书仅用于测试。

---

## 访问密码（访问保护）

- **进入主页面会先出现密码弹窗**；未认证时访问任何路径都只返回登录页，所有 `/api/*` 返回 401，密码错误无法进入任何页面。
- **对称加密校验**：密码经 PBKDF2-HMAC-SHA256（210,000 次）派生 256-bit 密钥，用 **AES-256-GCM** 解密存储的校验密文；明文密码不落盘。登录成功后签发 **AES-256-GCM 加密的会话 Cookie**（HttpOnly、SameSite=Lax、默认 12 小时，HTTPS/反代 HTTPS 下自动加 Secure；服务重启后会话失效）。
- **默认密码：`lumendraft`**。正式部署请务必修改：

```bash
# 方式 1：明文环境变量（简单）
docker run -d --name lumendraft -p 8799:8799 -e ACCESS_PASSWORD='你的强密码' cokeii/lumendraft:latest

# 方式 2：只保存 AES-256-GCM 校验密文，不在环境里写明文密码
python gate.py --encrypt            # 交互输入密码，输出 ACCESS_PASSWORD_CIPHER=v1$...
docker run -d --name lumendraft -p 8799:8799 -e ACCESS_PASSWORD_CIPHER='v1$...' cokeii/lumendraft:latest
```

  环境变量：`ACCESS_PASSWORD`（明文，启动时在内存生成 AES-GCM 校验密文）、`ACCESS_PASSWORD_CIPHER`（优先，直接使用加密校验串）、`ACCESS_SESSION_HOURS`（会话时长，默认 12）。
- **防跨域 / 防 CSRF**：所有 `/api/*` 校验 `Origin`（缺失时写请求校验 `Referer`）必须与当前 `Host` / `X-Forwarded-Host`（或 `ALLOWED_ORIGINS`）同源；不输出任何 CORS 允许头，`OPTIONS` 预检返回 403。Cookie 为 HttpOnly + SameSite=Lax。
- **限流**：同一 IP 连续 5 次密码错误后锁定 5 分钟（返回 429 + Retry-After），成功后清零。
- **安全响应头**：`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: no-referrer`、`Cross-Origin-Resource-Policy/Opener-Policy: same-origin`、严格 CSP（登录页只允许内联样式/脚本，主页面只允许同源脚本）。
- 反向代理场景：确保传递 `Host`（或 `X-Forwarded-Host`）与 `X-Forwarded-Proto: https`，否则写请求可能被同源校验拒绝或 Cookie 缺少 Secure。跨域嵌入无法使用；如需嵌入请通过 `ALLOWED_ORIGINS=https://your.site` 显式放行。

---

## 隐私速览（不要上传到 GitHub）

以下仅本地使用，已在 `.gitignore` 中忽略，**切勿提交**：

- `data/`：`jobs.json` 保存你的原文、提示词偏好、任务标题与状态。
- `output/`：生成的 Word / PPT / 原文 / 结构快照，包含你的文本内容。
- `uploads/`：你上传的背景图片与缩略图。
- `.venv/`、`__pycache__/`、`.DS_Store`、`*.zip`（含 `归档.zip`）、`*.log`、`*.pid`、`.env*`。
- 任何 API Key（DeepSeek 等）不要写进代码或提交；公开部署用环境变量 / Cloudflare Secret。

详见 [docs/PRIVACY.md](docs/PRIVACY.md)。

---

## Cloudflare 部署现状

- 本仓库当前版本是 **Python 本地服务 / Docker** 形态，Cloudflare Pages / Workers 的纯静态 + JS Functions 运行时**无法直接运行**这套 Python 后端（需要把 docx/pptx 生成迁到浏览器 JS + Worker 代理 DeepSeek，或改用 Cloudflare Containers）。
- 本机 Wrangler 登录已过期且当前环境不可交互；本次**未能部署到 Cloudflare，也未能写入 Cloudflare Secret**。
- 重新登录后设置 DeepSeek Key 的方式与推荐架构见 [docs/CLOUDFLARE.md](docs/CLOUDFLARE.md)。

---

## UI 参考

- **Glisse**（glisse.kelvinzhang.com / 0kzh/glisse）：Liquid Glass 表面、rim 高光、胶囊分段控件、毛玻璃弹窗。
- **HeroUI v3**（heroui-inc/heroui）：语义 token 分层、柔和状态色、统一圆角与细阴影。
- **Astryx**（meta/astryx / astryx.atmeta.com）：角色化主题 token、深浅模式与可访问性一致性。