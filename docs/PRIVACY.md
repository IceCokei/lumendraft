# 隐私与禁止上传清单

LumenDraft 默认是「本地优先」工具，很多文件属于你的私人数据。公开到 GitHub 或部署公益站点之前，请确认下面内容不会被提交。

## 绝对不要上传（已在 .gitignore 中忽略）

| 路径 / 文件 | 内容 | 原因 |
|---|---|---|
| `data/`（含 `data/jobs.json`） | 原文全文、任务标题、提示词、队列状态、背景与引擎记录 | 包含你输入的全部文本和偏好，属于私人数据 |
| `output/` | 生成的 `.docx` / `.pptx` / `关键词与结构.json` / `原文.txt` | 成稿内容即原文；可能包含商业或个人信息 |
| `uploads/` | 上传的背景图片与 `index.json` | 你的图片可能包含个人照片、客户商标等 |
| `.venv/`、`venv/`、`__pycache__/`、`*.pyc` | 本机 Python 环境与缓存 | 体积大且含本机绝对路径，不应入库 |
| `归档.zip` / 任意 `*.zip` | 你放入的历史归档 | 可能打包了私密文件；已列入忽略 |
| `.DS_Store` | macOS Finder 元数据 | 含本机目录信息 |
| `*.log`、`*.pid`、`.server*` | 服务日志与进程文件 | 可能记录路径或请求 |
| `.env`、`.env.*` | 环境变量 | 可能包含 API Key；仅 `.env.example` 可上传 |
| `.wrangler/`、`.dev.vars`、`node_modules/` | 后续 Cloudflare/Wrangler 本地状态 | 登录凭据与依赖 |

## API Key 安全

- DeepSeek / OpenAI 等 Key 只应保存在浏览器 `localStorage` 或服务器环境变量 / Cloudflare Secret 中。
- 本项目的 `server.py` 在持久化任务时会把 `api_key` 从 `llm` 配置中剔除，不写入 `data/jobs.json`、输出 `关键词与结构.json` 或日志；Key 只在任务运行期间存在于服务进程内存。
- 不要把 Key 写进 `README.md`、`wrangler.toml`、`vars`、截图或示例请求。
- 如果 Key 曾经出现在聊天记录、日志或公开仓库里，请到控制台重置。

## 公开部署（公益站点）注意事项

- 公益站点建议采用「静态前端 + 无状态 Worker LLM 代理」：浏览器生成文档、不把用户文本存到服务器磁盘；只有 LLM 请求经过 Worker。
- 服务器端只保存 `DEEPSEEK_API_KEY` 这类 Secret（Cloudflare Secret / 环境变量），不要下发到前端。
- 建议在 Worker 增加：请求频率限制、最大输入长度 / 最大 token 限制、CORS 白名单；公开站点避免提供 `open-output` 之类的本地文件系统接口。

## 本机提交前自检

```bash
# 1) 检查将会提交的文件（确认没有 data/ output/ uploads/ .venv/ 等）
git status --short
git ls-files | grep -E '^(data|output|uploads|\.venv)|归档|\.env$|jobs\.json' && echo '发现私密文件，停止提交'

# 2) 搜索敏感串（不要把真实 Key 写进文件）
grep -RIn --exclude-dir=.git --exclude-dir=.venv -E 'sk-[A-Za-z0-9]{10,}|/Users/' . | head
```

> 当前仓库已执行过上述自检：`git ls-files` 不包含 `data/`、`output/`、`uploads/`、`.venv/`、`归档.zip`、`.DS_Store`。
