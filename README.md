# MiniCookingAgent-Dev

面向网络大模型 API 的中餐菜谱 Agent。后端基于 FastAPI，前端基于 Vue 3；生成模型通过 OpenAI-compatible Chat Completions 接入 Qwen、DeepSeek 或其他兼容服务，菜谱事实由知识图谱和 Excel 混合检索两个独立后端提供。

本分支已经移除 Qwen3-1.7B 本地生成模型、SSH 隧道、文本工具调用解析器和为小模型编写的大量 harness。`gte-large-zh` 仍作为本地 embedding 模型，用于 Excel 向量召回和部分菜谱匹配，不负责生成答案。

## 功能概览

- 网络大模型：支持 Qwen、DeepSeek 和通用 OpenAI-compatible API。
- 三路径智能路由：意图分类器本地拦截边界问题，小模型处理闲聊，主模型 Agent 循环处理菜谱查询。
- 原生工具调用：模型通过 provider 的 `tool_calls` 调用统一的 `search_recipes`。
- 双检索页面：知识图谱页面和表格 RAG 页面拥有独立会话与状态。
- KG 检索：支持指定菜品、属性、食材、技法、口味、菜系、推荐和缺失食材等结构化查询。
- Excel Hybrid：BM25 字符 n-gram、`gte-large-zh` 向量召回和 RRF 融合。
- 证据约束回答：两个后端投影为统一证据协议，模型只能依据工具结果回答菜谱事实。
- 候选菜卡片：候选项由服务端创建，具有稳定 ID、会话/后端所有权，并且只能消费一次。
- 另一种方案再问一次：自动切换到另一后端并发送相同问题，关联同一个 comparison ID。
- 对比与 CSV：展示 KG/Excel 答案、总耗时、检索耗时、Token、命中证据和数据版本。
- 结构化记忆：保留当前菜品、候选菜、最近检索和压缩摘要，支持 50%/70%/85% 多级压缩。
- Typed SSE v2：前端按明确的事件类型消费流式内容、工具、卡片、用量和错误。
- 历史数据控制：删除会话会物理删除消息、卡片和关联对比数据；对比结果跨重启保留，可通过 API 手动清理。
- 语音转文字：KG/Excel 两个页面均支持 Qwen3-ASR 实时中文输入，音频仅经后端内存转发且不落盘。

## 当前架构

```mermaid
flowchart TD
    U["用户 / 候选卡片"] --> PAGE{"独立页面"}
    PAGE -->|知识图谱| KGSESSION["KG 会话"]
    PAGE -->|表格 RAG| EXSESSION["Excel 会话"]
    KGSESSION --> API["POST /chat/stream"]
    EXSESSION --> API

    API --> INTENT["意图分类器<br/>本地规则，零 API 调用"]
    INTENT -->|厨具/元问题/非烹饪| META["预置模板回答<br/>~52 tokens"]
    INTENT -->|闲聊| SMALL["小模型 qwen3.5-flash<br/>~36 tokens"]
    INTENT -->|菜谱查询| MEM["近期消息 + 结构化状态 + 压缩摘要"]
    MEM --> AGENT["AgentRuntime<br/>最多 8 轮 / 16 次工具"]
    AGENT --> MODEL["OpenAIChatCompletionsAdapter<br/>Qwen / DeepSeek"]
    MODEL -->|native tool_calls| TOOL["search_recipes"]

    TOOL --> BIND{"请求绑定后端"}
    BIND -->|kg| KG["知识图谱检索"]
    BIND -->|excel_hybrid| EXCEL["BM25 + GTE Vector + RRF"]
    KG --> EVIDENCE["统一证据投影"]
    EXCEL --> EVIDENCE
    EVIDENCE --> MODEL

    MODEL --> SSE["Typed SSE v2"]
    META --> SSE
    SMALL --> SSE
    SSE --> UI["回答 / 卡片 / Trace / Token"]
    UI --> COMPARE["对比页面 / CSV 导出"]
    MIC["浏览器麦克风<br/>PCM16 / 16 kHz"] --> ASRWS["/asr/ws<br/>内存转发"]
    ASRWS --> QWENASR["Qwen3-ASR Realtime"]
    QWENASR --> INPUT["可编辑输入框"]
```

设计边界：

1. 前端不能替模型选择 provider，也不能让模型切换检索后端。
2. `retrieval_backend` 由每次请求绑定为 `kg` 或 `excel_hybrid`，并通过上下文变量隔离并发请求。
3. 两个后端暴露相同的 `search_recipes` schema，模型不需要理解底层存储差异。
4. 联网搜索必须同时满足服务端 `ALLOW_WEB_FALLBACK=true` 和请求参数 `allow_web_fallback=true`。
5. `reasoning_content` 只在一次工具轨迹内部回传给需要它的 provider，不展示、不持久化、不进入摘要。

## 双模型与意图分流

`backend/model_router.py` 在 Agent 循环之前做三路径分流，目标是把非菜谱查询的 token 成本压到最低：

| 路径 | 触发条件 | 处理方 | 实测 Token | 说明 |
|------|---------|--------|-----------|------|
| 意图拦截 | 厨具用法 / 元问题 / 非烹饪话题 | 本地规则 + 预置模板 | ~52-57 | 零 API 调用，相比基线节省约 95.8% |
| 闲聊分流 | 问候、闲聊 | 小模型 `LLM_SMALL_MODEL` | ~36 | 单次调用，不进 Agent 循环 |
| 菜谱查询 | 其余烹饪相关问题 | 主模型 Agent 循环 | ~3000+ | 完整检索 + 证据约束回答 |

配置方式（`.env`）：

```bash
LLM_MODEL=qwen3.7-flash          # 主模型：菜谱查询
LLM_SMALL_MODEL=qwen3.5-flash    # 小模型：闲聊分流（留空则闲聊也走主模型）
```

三条路径的 SSE `run.completed` 事件都会携带 `model_provider` / `model_name`，前端 Trace 和对比页可区分回答来源（拦截路径为 `local_rules` / `intent_classifier`）。

## 项目结构

```text
miniCookingAgent-Dev/
├── backend/
│   ├── app.py                         # FastAPI、SSE、会话、对比接口
│   ├── asr_service.py                 # Qwen3-ASR WebSocket 内存代理
│   ├── model_router.py                # 意图分类器 + 小模型分流（P2）
│   ├── agent_runtime.py               # 有界 model → tool → model 循环
│   ├── model_adapter.py               # Qwen/DeepSeek/OpenAI-compatible Adapter
│   ├── tool_registry.py               # search_recipes / web_search 工具定义
│   ├── agent_tools.py                 # 工具与检索调度器的连接层
│   ├── conversation_memory.py         # 结构化状态与三级压缩
│   ├── card_service.py                # 候选卡片创建、校验、一次性消费
│   ├── memory_store.py                # 会话运行时缓存
│   ├── chat_persistence.py            # SQLite 会话、Trace、对比数据
│   ├── retrieval_context.py           # 请求级后端和联网权限隔离
│   ├── retrieval_observability.py     # 数据版本、耗时、Token、命中指标
│   ├── retrieval_backends/
│   │   ├── __init__.py                # KG / Excel 后端调度
│   │   └── evidence_projector.py      # 统一证据协议
│   ├── recipe/                        # 知识图谱查询实现
│   │   ├── system.py                  # KG 查询系统入口
│   │   ├── adapter.py                 # 统一 plan → KG
│   │   ├── handlers.py                # 查询处理器
│   │   ├── combo.py                   # 食材/技法/口味组合查询
│   │   ├── recommendation.py          # 推荐查询
│   │   ├── missing.py                 # 缺失食材查询
│   │   └── ...
│   └── excel_rag/
│       ├── source.py                  # Excel 数据读取与字段清洗
│       ├── index_builder.py           # 离线索引构建
│       ├── index_store.py             # 索引加载和缓存
│       ├── retriever.py               # BM25 + dense + RRF
│       └── adapter.py                 # 统一 plan → Excel Hybrid
├── frontend/src/
│   ├── stores/chat.ts                 # 双通道状态、SSE 解析、自动跨后端提问
│   ├── stores/sessions.ts             # 后端隔离的会话管理
│   ├── components/Chat/               # 消息、卡片、Trace、Token
│   ├── components/ToastContainer.vue  # 全局 Toast 通知
│   ├── components/ConfirmDialog.vue   # 异步确认对话框
│   ├── composables/useSpeechInput.ts  # 麦克风采集、PCM转换、转写交互
│   ├── components/ComparisonReport.vue# 对比与 CSV 页面
│   └── types/chat.ts                  # SSE v2 和消息类型
├── config/
│   ├── 2kg_chem+recipe_fire_12K.pkl   # 默认知识图谱数据
│   ├── recipe_aliases.json            # 菜名别名
│   └── recommendation_aliases.json    # 推荐别名
├── scripts/
│   ├── build_excel_rag_index.py       # 构建 Excel 混合索引
│   ├── build_asr_corpus_artifact.py   # 从 records.jsonl 补齐 ASR 词汇制品
│   ├── deployment_preflight.py        # 环境、模型和完整索引制品检查
│   ├── build_recommendation_aliases.py
│   └── build_recommendation_vector_index.py
├── deploy/nginx/                      # Nginx/HTTPS/WSS 模板与自动安装器
├── deploy/systemd/                    # 原生生产服务模板
├── test/                              # 核心回归和专项评测
├── deploy.sh                          # Linux 公网一键生产部署入口
├── deploy_uv.sh                       # uv 一键安装
├── deploy_docker.sh                   # 并行构建 Docker 镜像
├── start_docker.sh                    # 健康检查、失败回滚与容器启动
├── Dockerfile                         # 网络模型 + 本地 embedding 运行环境
├── start.py                           # 本地启动入口
└── .env.example                       # 配置模板
```

## 环境要求

- Python 3.11
- Node.js 18 以上，推荐 20/22
- npm
- 可访问所配置的网络模型 API
- 构建 Excel 向量索引时建议至少 16 GB 内存
- GPU 不是必需；默认 embedding 可在 CPU 运行

Windows 推荐使用 Git Bash 执行 `deploy_uv.sh`。Docker 启动脚本面向 Ubuntu、WSL 或 Linux shell。

## Linux 公网一键部署（推荐）

当 `.env`、KG 向量参数和 Excel RAG 索引已经放好后，服务器可用一条命令完成 Docker、应用、Nginx、HTTPS/WSS、Basic Auth、证书续期和就绪验收：

```bash
cp .deploy.env.example .deploy.env
# 编辑 .deploy.env，至少填写服务器 PUBLIC_IP；模型和 ASR 密钥仍只写入 .env
sudo bash deploy.sh
```

默认使用 Docker，并将容器绑定在 `127.0.0.1:5174`，公网只开放 Nginx 的 80/443。首次创建网页账号时，交互终端会要求输入密码；非交互执行则生成随机密码并保存到仅 root 可读的 `/root/minicookingagent-demo-password.txt`。

完整自动化链路包括：

1. 安装最小部署工具及缺失的 Docker；
2. 从 `records.jsonl` 自动补齐 ASR 领域词汇，并统一检查 `.env`、KG 数据、两个 KG 向量索引和 Excel RAG 全部字段制品；
3. 并行构建 Docker 依赖/前端/embedding 模型，或用 `--runtime native` 安装 uv 环境并注册 systemd；
4. 启动新版本并检查网络模型配置、KG 和 Excel Hybrid 是否都 ready；Docker 更新失败会恢复旧容器；
5. 安装 Nginx、Basic Auth、Let's Encrypt 短期 IP 证书和自动续期 timer；
6. 验证公网匿名访问返回 `401`，防止绕过演示账号消耗模型或 ASR 配额。

常用变体：

```bash
sudo bash deploy.sh --skip-build                    # 复用已构建 Docker 镜像
sudo bash deploy.sh --runtime native                # uv + systemd 原生运行
bash deploy.sh --no-nginx --no-asr --skip-build     # 仅本机回环地址启动应用
```

脚本支持 Ubuntu/Debian 和 Alibaba Cloud Linux/RHEL 系列（`apt-get` 或 `dnf`）。云安全组仍需人工仅放行 `22`、`80`、`443`；不要开放 `5174`/`8000`。`.deploy.env` 只存部署参数且被 Git 忽略，API key 必须放在 `.env`。

首次加载本地 embedding 和索引较慢时，可在 `.deploy.env` 调大 `READY_WAIT_SECONDS`（默认 180 秒）；这只控制启动验收等待，不会人为增加检索耗时。

## 快速开始

### 1. 获取代码并进入分支

```bash
git clone https://github.com/QDcvd/miniCookingAgent-Demo.git
cd miniCookingAgent-Demo
git switch miniCookingAgent-Dev
```

### 2. 一键安装

```bash
bash deploy_uv.sh
```

脚本会：

- 创建或复用 `.venv`；
- 安装 Python 3.11 后端依赖；
- 执行前端 `npm ci`；
- 下载本地 `gte-large-zh` embedding 模型；
- 从 `.env.example` 创建 `.env`（如果不存在）。

常用选项：

```bash
bash deploy_uv.sh --start          # 安装完成后启动
bash deploy_uv.sh --start-dev      # 明确启动 Vite + Uvicorn reload
bash deploy_uv.sh --start-production # 构建前端并由 FastAPI 单端口提供
bash deploy_uv.sh --build-frontend # 只额外生成 production 前端制品
```

### 3. 配置模型

编辑 `.env`，至少填写：

```bash
LLM_PROVIDER=qwen
LLM_MODEL=qwen3.7-flash
LLM_SMALL_MODEL=qwen3.5-flash   # 可选：闲聊分流小模型
LLM_API_KEY=你的服务端密钥
```

### 4. 构建 Excel 混合索引（使用表格 RAG 页面时需要）

```bash
.venv/bin/python scripts/build_excel_rag_index.py
```

### 5. 启动

```bash
bash deploy_uv.sh --start-dev
```

后端默认 `http://localhost:8000`，前端开发服务器 `http://localhost:5173`。

## WSL2 部署

本项目在 WSL2 (Ubuntu) 中开发与验证：uv 管理 Python 虚拟环境（无 pip），前端 Node 22。环境搭建、依赖安装与故障排查见《WSL部署指南》（位于 Windows 侧 `技术文档/项目demo-main/`）。

## 测试与基线

```bash
.venv/bin/python -m pytest test/          # 核心回归
.venv/bin/python test/run_recall_test.py --phase 1 --backend kg   # KG 召回率评测
```

当前 KG 召回率基线（2026-11-15，P2 意图分类器 + 双模型后重测）：严格命中率 68%，总通过率 90%。10 项调优与双模型验证的完整记录见《Agent调优分析报告》（位于 Windows 侧 `技术文档/项目demo-main/`）。

---

*最后更新：2026-11-14*