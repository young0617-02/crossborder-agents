# Crossborder Agents · 跨境电商多 Agent 最小骨架

用最小可运行代码验证多 Agent 系统的三大机制：**编排（LangGraph）**、**工具协议（MCP）**、**审批护栏（human-in-the-loop）**。

## 三个机制落在哪里

| 机制 | 落地位置 | 说明 |
|---|---|---|
| 多 Agent 编排 | `src/crossborder/orchestrator/` | Manager 拆解 → 选品/分析并行扇出 → 上架/报活动逐个审批 |
| MCP 工具协议 | `src/crossborder/mcp/` | 2 个真实 MCP Server + 客户端工具箱，Agent 不直接 import 工具 |
| 审批护栏 | `src/crossborder/guardrails.py` | 每个写操作单独登记参数快照 → 暂停 → 批准才落地 |

## 编排流程

```
plan ─┬─> 选品 Agent（读）    ─┐
      └─> 数据分析 Agent（读）─┴─> 汇总
                                     ├─> 上架草稿 → 审批① → 创建 Listing
                                     │                      └─> 报名建议 → 审批② → 报名活动
                                     └─> 无写操作 → 直接完成
```

- 目标含「分析/复盘/数据」→ 启用数据分析 Agent，与选品**并行扇出**
- 目标含「上架/发布」→ 启用上架 Agent（需审批）
- 目标含「报活动/报名/活动」→ 启用报活动 Agent（需审批），并自动包含上架（报名需要 SKU）

## 目录

```
src/crossborder/
├── config.py              配置（CB_ 前缀环境变量）
├── llm.py                 LLM 客户端（OpenAI 兼容，失败返回 None）
├── db.py                  审批记录存储：memory / PostgreSQL
├── guardrails.py          审批快照与状态机
├── platform/              平台真实接口适配层（Bearer / 重试 / 错误映射）
├── mcp/
│   ├── toolbox.py         MCP 客户端（stdio 长连接）
│   └── servers/           market_data（榜单/评论/销售概览）、platform（活动规则/上架/报名）
├── agents/                sourcing（选品）、analytics（数据分析）、listing（上架草稿）、campaign（报活动）
├── orchestrator/          planner、state、LangGraph 编排
└── api/                   FastAPI 接口
```

## 运行

```powershell
uv sync
Copy-Item .env.example .env          # 可选，默认 memory 后端 + 9763 端口
uv run pytest                        # 全量测试
uv run python -m crossborder.api.main
```

演示步骤与截图见 [docs/演示步骤.md](docs/演示步骤.md)（演示页：`docs/demo.html`）。

设计与交付文档：

- [需求文档](docs/01-需求文档.md)
- [技术文档](docs/02-技术文档.md)
- [架构图文档](docs/03-架构图文档.md)
- [简历文档](docs/04-简历文档.md)
- [脱敏检查清单](docs/05-脱敏检查清单.md)

> Windows 下必须用上面的模块入口启动。`uvicorn crossborder.api.main:app` 会强制使用
> ProactorEventLoop，而 psycopg 异步（PG 检查点）只支持 SelectorEventLoop；入口里已设置策略并用
> `loop="none"` 阻止 uvicorn 覆盖。

## 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 健康检查 |
| GET | `/api/tools` | 列出真实 MCP Server 暴露的工具 |
| POST | `/api/run` | 发起任务，body: `{"goal": "帮我选品并上架", "market": "US"}` |
| GET | `/api/approvals` | 查看待审快照 |
| POST | `/api/approvals/{id}/decision` | 审批，body: `{"approved": true, "reason": "..."}` |

## 切换到 PostgreSQL

本项目使用**独立容器**，不与其他项目的实例共用：

```powershell
docker run -d --name crossborder-postgres18 `
  -e POSTGRES_USER=root -e POSTGRES_PASSWORD=<your-password> -e POSTGRES_DB=crossborder_agents `
  -p 5927:5432 -v crossborder_pgdata:/var/lib/postgresql postgres:18
```

> PostgreSQL 18 的数据目录布局已变更，挂载点必须是 `/var/lib/postgresql`（实际数据在 `18/docker` 下）。

`.env` 中设置：

```dotenv
CB_STORE_BACKEND=postgres
CB_CHECKPOINTER_BACKEND=postgres
CB_DATABASE_URL=postgresql://root:<your-password>@127.0.0.1:5927/crossborder_agents
```

- `CB_STORE_BACKEND=postgres`：审批记录落库（审计）
- `CB_CHECKPOINTER_BACKEND=postgres`：图检查点落库，**服务重启后可继续审批进行中的任务**

表结构（`approvals` 与 LangGraph 的 `checkpoints` 系列）在启动时自动创建。数据库相关测试默认跳过，需要时：

```powershell
$env:CB_TEST_POSTGRES="1"; uv run pytest -q
```

## 当前边界（刻意为之的骨架简化）

- **LLM 参与全部决策，失败自动降级**：任务拆解、选品、标题/定价、活动选择、分析结论优先调用 LLM；
  输出会做白名单校验（步骤枚举、类目必须来自榜单、活动 ID 必须来自候选、价格 5–500），
  任何调用失败或校验不通过都回退到确定性策略，流程不会因模型不可用而中断。
- **平台接口可配置切换**：设置 `CB_PLATFORM_BASE_URL` 后，MCP Server 转发到真实平台 HTTP 接口
  （Bearer 鉴权、429/5xx/超时重试、错误映射）；未配置时继续使用示例数据。
- **审批逐条串行**：上架与报活动各自独立审批，第一条被拒即终止后续写操作。
- `result` 结构为 `{"listing": {...}, "campaign": {...}}`，仅包含已落地的动作。
- **审批记录与图检查点均可持久化**：两个后端都设为 `postgres` 时，服务重启后待审任务可继续审批并完成；默认 `memory` 后端下重启会返回 `409`，审批记录保持 `pending` 且不会产生副作用。

## 接入 LLM 与真实平台

```dotenv
# LLM（OpenAI 兼容接口，密钥只写在本机 .env）
CB_LLM_API_KEY=sk-...
CB_LLM_BASE_URL=https://api-inference.modelscope.cn/v1
CB_LLM_MODEL=Qwen/Qwen3.8-27B

# 平台真实接口（留空则使用示例数据）
CB_PLATFORM_BASE_URL=https://your-platform.example.com
CB_PLATFORM_TOKEN=your-token
```

平台接口路径集中在 `src/crossborder/platform/client.py`（`GET /market/categories`、
`GET /market/reviews`、`GET /market/sales-summary`、`GET /campaigns`、
`POST /listings`、`POST /campaigns/enroll`），接入真实平台时按对方文档调整即可。
