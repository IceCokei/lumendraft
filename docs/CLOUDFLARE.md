# Cloudflare 部署说明

## 当前状态（需要你重新登录后才能继续）

本次在项目目录执行过：

- `wrangler` 版本 4.176.0（需 Node.js ≥ 22.19，本机已用 `~/.nvm/versions/node/v22.21.1/bin` 运行）。
- `wrangler whoami` 结果：`Not logged in. Your auth token has expired and could not be refreshed, and the environment is non-interactive.`
- 环境里没有 `CLOUDFLARE_API_TOKEN`。

因此 **Cloudflare 侧没有做任何变更**：没有创建项目、没有部署、没有写入 `DEEPSEEK_API_KEY`。

恢复登录（任选其一）：

```bash
export PATH="$HOME/.nvm/versions/node/v22.21.1/bin:$PATH"
cd LumenDraft
npx wrangler login
# 或：export CLOUDFLARE_API_TOKEN=...   （需要 Workers/Pages 编辑权限）
npx wrangler whoami
```

## 重要：当前 Python 后端不能直接跑在 Cloudflare Pages / Workers

LumenDraft 现在依赖 Python 的 `python-docx`、`python-pptx`、`Pillow` 在服务端排版生成文件，Cloudflare Pages / Workers 的纯静态 + JS 运行时无法直接执行它。要变成公开的「公益站点」，需要选一条路线：

### 路线 A（推荐，免费额度，真正 CF 原生）：静态前端 + Worker DeepSeek 代理 + 浏览器生成文档

把现有前端保留为静态站点，新增一个浏览器端 JS 后端适配层，把 Python 的活搬到浏览器里：

1. `/api/llm` Worker 代理（Pages Function / Worker）：从 `env.DEEPSEEK_API_KEY` 注入密钥调用 `https://api.deepseek.com/chat/completions`；密钥永不下发浏览器。可加 IP 限速（如 `caches.default` 固定窗口）、请求大小与 `max_tokens` 上限、可选 Turnstile 人机验证。
2. 浏览器端实现现有 `/api/*` 的适配（`cloud-backend.js`）：关键词 / 结构两段提示词与 JSON 修复（从 `generator.py` 移植）、背景存储（IndexedDB / 内存）、队列与插队（前端内存队列）。
3. 浏览器端文档生成：用 JS 库（如 `docx`、`pptxgenjs` + `JSZip`）复刻 `render_docx.py` / `render_pptx.py` 的封面、章节、表格、引用、暗金主题与自定义背景。
4. 部署：`wrangler deploy`（Workers + 静态资源）或 Pages 连接 GitHub 自动部署。

> 这一路线尚未在本仓库实现（工作量相当于把两个渲染器移植到 JS）。实现后：浏览器直接下载 `.docx` / `.pptx`，服务器无状态、不保存用户文本，适合公益站点。

### 路线 B（改动最小，但需要 Cloudflare 付费计划）：Cloudflare Containers

直接用现有 `Dockerfile`（或 Docker Hub 镜像 `cokeii/lumendraft:latest`，linux/amd64 / arm64）跑完整 Python 应用：

- 需要 Workers Paid 计划与 Containers 支持；用 Wrangler 配置 Worker + Containers（`@cloudflare/containers` 的 Durable Object 代理到容器 8799 端口），把 `DEEPSEEK_API_KEY` 作为 Worker Secret 注入容器环境。
- 注意：容器实例默认不保证持久磁盘（`output/uploads/data` 需挂 R2 或接受重启丢失）；单实例队列适合小流量公益站，不适合高并发；冷启动与费用需自行评估。

## 在 Cloudflare 设置 DeepSeek 密钥（恢复登录后）

**Worker（路线 A 或 B 的 Worker 侧）：**

```bash
cd LumenDraft
npx wrangler secret put DEEPSEEK_API_KEY     # 粘贴 Key，回车；不要写进 wrangler.toml
# 非敏感变量可写 wrangler.toml / vars：
# DEEPSEEK_BASE_URL = "https://api.deepseek.com/v1"
# DEEPSEEK_MODEL    = "deepseek-chat"
```

**Cloudflare Pages（Dashboard）：**

1. Workers & Pages → 你的 Pages 项目 → Settings → Variables and Secrets
2. Production 与 Preview 各添加 **Secret**：`DEEPSEEK_API_KEY`（以及普通变量 `DEEPSEEK_MODEL=deepseek-chat`）
3. 重新部署（Redeploy）。

**校验：**

```bash
curl -s https://<你的域名>/api/llm/test -X POST -H 'Content-Type: application/json' -d '{}' 
# 预期返回 { "ok": true, "available": true, ... }（不应返回 Key 本身）
```

## 公益站点上线清单

- [ ] 重新登录 Cloudflare（`wrangler login` 或 API Token）
- [ ] 明确选择路线 A（JS 移植，免费）或路线 B（Containers，付费）
- [ ] Worker Secret 写入 `DEEPSEEK_API_KEY`（代码/仓库中无 Key）
- [ ] 添加限速与 `max_tokens` 上限、CORS 白名单、可选 Turnstile
- [ ] 关闭本地文件系统接口（`open-output`、`/api/jobs/<id>/open` 等）在公网版本的暴露
- [ ] 不保存用户原文到服务器磁盘；如需持久化只存浏览器本地
- [ ] 自定义域名 / HTTPS / 访问日志（注意不要记录请求正文）
