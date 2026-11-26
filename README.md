# MiniCookingAgent

**基于知识图谱与 Excel 混合检索的中餐菜谱 Agent**

后端使用 FastAPI，前端使用 Vue 3。生成模型通过 OpenAI-compatible Chat Completions 接入，检索结果先投影为统一证据，再交给模型生成回答。知识图谱和 Excel Hybrid 共用同一套工具协议，但拥有独立的会话、检索状态和对比入口。

技术栈：Python 3.11 · FastAPI · Vue 3 · SQLite · NetworkX · BM25 · GTE Embedding · RRF · SSE

> **开发与运行位置**：本项目的代码、Git 仓库、Python 虚拟环境、检索索引与运行数据都位于 **WSL2 Ubuntu** 的 `~/project/miniCookingAgent-Demo-miniCookingAgent-Dev` 目录内，一切改动以该 Linux 目录为准。Windows 侧若存在同名目录，只是便于查看的镜像副本，可能落后于仓库；需要在 Windows 直接读取权威文件时，走 `\\wsl.localhost\Ubuntu\home\<用户>\project\miniCookingAgent-Demo-miniCookingAgent-Dev`。

## 功能

- **三路径意图分流**：本地规则拦截厨具、元问题和非烹饪 query；小模型处理闲聊；主模型进入 Agent 循环。
- **原生工具调用**：主模型通过 provider 的 `tool_calls` 调用统一的 `search_recipes`，循环轮次和工具次数有上限。
- **双检索后端**：知识图谱支持菜品、食材、技法、口味、菜系、推荐和缺失食材查询；Excel Hybrid 使用 BM25、向量召回和 RRF 融合。
- **证据约束回答**：两个后端统一投影证据，模型只能基于工具结果描述菜谱事实。
- **候选菜与跨后端对比**：候选项由服务端生成并校验所有权，可以把同一问题切换到另一后端回答，并导出 CSV。
- **结构化对话记忆**：保存当前菜品、候选菜、最近检索和压缩摘要，支持多级上下文压缩。
- **流式可观测性**：Typed SSE v2 向前端发送回答、工具轨迹、候选卡片、Token 用量和错误事件。
- **语音输入**：支持 Qwen3-ASR 实时转写，音频经后端内存转发，不落盘。

## 架构

```mermaid
flowchart LR
    UI["Vue 3 前端"] --> API["FastAPI /chat/stream"]
    API --> ROUTER["意图分流"]
    ROUTER -->|规则命中| LOCAL["本地模板回答"]
    ROUTER -->|闲聊| SMALL["小模型"]
    ROUTER -->|菜谱查询| AGENT["AgentRuntime"]

    AGENT --> TOOL["search_recipes"]
    TOOL --> BIND{"请求绑定后端"}
    BIND -->|kg| KG["知识图谱检索"]
    BIND -->|excel_hybrid| EXCEL["BM25 + GTE + RRF"]

    KG --> EVIDENCE["统一证据投影"]
    EXCEL --> EVIDENCE
    EVIDENCE --> AGENT

    AGENT --> SSE["Typed SSE v2"]
    LOCAL --> SSE
    SMALL --> SSE
    SSE --> UI
```

关键约束：

1. `retrieval_backend` 在请求级绑定为 `kg` 或 `excel_hybrid`，前端和模型不能自行切换。
2. 两个后端暴露相同的 `search_recipes` schema，底层存储差异对模型隐藏。
3. 联网搜索同时要求服务端 `ALLOW_WEB_FALLBACK=true` 和请求参数 `allow_web_fallback=true`。
4. `reasoning_content` 只在单次工具轨迹内回传，不展示、不持久化，也不进入摘要。

## 快速开始

### 环境要求

- Python 3.11
- Node.js 20 或 22，npm
- 可访问的 OpenAI-compatible 模型 API
- 构建向量索引时建议至少 16 GB 内存；GPU 不是必需条件

> 开始使用检索页面前，请准备 KG 图数据、Excel 源表、embedding 模型和对应索引，并按 `.env.example` 配置本地路径。

### 1. 获取代码

```bash
git clone https://github.com/LYFXXYY/miniCookingAgent.git
cd miniCookingAgent
```

### 2. 安装依赖

```bash
bash deploy_uv.sh
```

脚本会创建或复用 `.venv`、安装后端依赖、执行前端 `npm ci`，并在缺少配置时从 [.env.example](.env.example) 创建 `.env`。embedding 模型按配置下载；离线环境需要提前准备模型文件。

### 3. 配置模型

编辑 `.env`，至少填写：

```bash
LLM_PROVIDER=qwen
LLM_MODEL=qwen3.7-flash
LLM_SMALL_MODEL=qwen3.5-flash
LLM_API_KEY=your-api-key
```

`LLM_BASE_URL` 按服务商的 OpenAI-compatible 端点填写。`LLM_SMALL_MODEL` 可留空，此时闲聊也使用主模型。

### 4. 准备检索数据

- **Excel Hybrid**：默认使用仓库内的 50 条样本 `reference/targetTemplate/final_menu.xlsx`，可直接构建索引；完整数据可替换为同字段工作簿：

  ```bash
  .venv/bin/python scripts/build_excel_rag_index.py
  ```

- **知识图谱**：按项目字段要求准备图数据及所需向量制品，并通过 `.env.example` 中的 KG 路径项指定位置。
- **可选 ASR**：启用语音输入时，需要配置 ASR 服务并准备相应领域词汇制品。

### 5. 启动

```bash
bash deploy_uv.sh --start-dev
```

默认地址：

- 后端：<http://localhost:8000>
- 前端：<http://localhost:5173>

后端和前端端口分别由 `PORT`、`FRONTEND_PORT` 控制。Vite 的 API 代理默认跟随 `PORT`，也可通过 `VITE_API_TARGET` 显式指定。

首次打开前端会进入登录页，先注册一个账号（用户名 2–32 个字符、密码至少 8 位）即可开始对话。业务接口需要携带登录令牌，`/health/model` 和 `/retrieval/status` 作为部署就绪探针保持开放。注册总量、令牌有效期、管理员邀请码和允许的前端来源分别由 `AUTH_MAX_USERS`、`AUTH_TOKEN_TTL_SECONDS`、`AUTH_ADMIN_CODE`、`ALLOWED_ORIGINS` 控制；未配置 `AUTH_SECRET` 时首次启动会自动生成签名密钥并写入 `data/auth.secret`，该文件已被 Git 忽略。

## 配置说明

完整配置见 [.env.example](.env.example)。常用项如下：

| 配置 | 作用 |
|------|------|
| `LLM_PROVIDER` / `LLM_BASE_URL` / `LLM_MODEL` | 主模型 provider、兼容端点和模型名 |
| `LLM_SMALL_MODEL` | 闲聊分流小模型，可留空 |
| `LLM_API_KEY` | 模型服务密钥，只保存在本地 `.env` |
| `PORT` / `FRONTEND_PORT` | 后端与前端开发端口 |
| `VITE_API_TARGET` | 可选，显式覆盖前端 API 代理目标 |
| `ALLOW_WEB_FALLBACK` | 服务端联网搜索开关，请求侧还需显式允许 |
| KG / Excel RAG / Embedding 配置 | 检索数据、模型和索引位置 |

`.env` 和运行时制品已被 Git 忽略，不应提交。

## 测试

```bash
uv pip install pytest --python .venv/bin/python
.venv/bin/python -m pytest test/
.venv/bin/python test/run_recall_test.py --phase 1 --backend kg
```

当前验证结果：

| 项目 | 结果 | 日期 |
|------|------|------|
| 核心回归测试 | 37 passed | 2026-11-24 |
| KG 召回率基线 | 严格命中 68%，总通过率 90% | 2026-11-15 |

KG 基线使用 P2 意图分类器和双模型配置。召回率评测需要先准备对应 KG 数据与索引。

## 项目结构

```text
miniCookingAgent/
├── backend/
│   ├── app.py                         # FastAPI、SSE、会话与对比接口
│   ├── model_router.py                # 意图分类与小模型分流
│   ├── agent_runtime.py               # 有界 Agent 循环
│   ├── model_adapter.py               # OpenAI-compatible 模型适配
│   ├── tool_registry.py               # 工具定义
│   ├── conversation_memory.py         # 结构化状态与上下文压缩
│   ├── retrieval_backends/            # 双后端调度与证据投影
│   ├── recipe/                        # 知识图谱查询
│   └── excel_rag/                     # Excel Hybrid 检索
├── frontend/
│   ├── src/stores/                    # 会话、SSE 与跨后端状态
│   ├── src/components/                # 聊天、卡片、Trace 与对比组件
│   └── src/composables/               # 语音输入
├── config/                            # 查询配置、别名与实体规则
├── reference/targetTemplate/          # 可用于构建索引的菜谱样本
├── scripts/                           # 索引构建与部署检查
├── deploy/                            # Nginx 与 systemd 模板
├── test/                              # 回归测试与召回率评测
├── deploy.sh                          # Linux 生产部署入口
├── deploy_uv.sh                       # uv 环境安装入口
├── Dockerfile
├── start.py                           # 本地启动入口
└── .env.example                       # 配置模板
```

## 数据与模型说明

- 第三方菜谱数据、模型权重和检索索引请按各自许可单独准备。
- 安装或部署前请确认所使用数据、embedding 模型和生成模型的使用许可。
- embedding 用于检索召回，不负责生成最终回答。
- 本地运行产生的 `.env`、`.venv`、数据库和索引不要提交到 Git。
