# TokenPlatform

本地运行的 API Key 号池与用量看板。用于统一管理多个大模型服务商或兼容端点的 API Key，给本地 Agent Harness 提供统一的接入地址。

## 背景

跑 Agent Harness（如 Codex、OMP、Claude Code 等）时，多子代理并发很容易把单个 Key 打出 `429`，或者提前耗尽单号的周期配额。这个项目在本地起一个轻量网关，负责多 Key 轮换、429 自动切号和 Token 记账，同时配一个桌面看板查看各账号的剩余额度与实时消耗。

## 功能

- **接口转发与负载均衡**
  - 使用 `httpx` 原生流式透传 `/v1/responses`（及常规对话接口），不在中间层用 SDK 反序列化重建 SSE 报文。
  - 按各 Key 的剩余配额与当前并发数分配请求。
  - 首包返回前若上游返回 `429`，立即将该 Key 置入冷却（读取 `Retry-After` 或按退避时间恢复），自动切到池内其他可用 Key 重试。
  - 携带 `previous_response_id` 的多轮请求，通过内存 TTL 缓存（`cachetools`）固定路由回原 Key，避免跨号访问报 `404`。
  - 支持 WebSocket 连接接入与看板实时状态推送。

- **Token 统计与成本折算**
  - 转发流的同时旁路解析末尾 `response.completed` 事件，提取 `input_tokens`、`cached_tokens`、`output_tokens`、`reasoning_tokens` 写入 SQLite。
  - 支持自定义各模型的单价或配额扣减倍率，也可配合 `genai-prices` 估算等价的公有云 API 开销。

- **配额同步与校准**
  - 转发热路径只读内存中的剩余额度，流结束后实时扣减落库，不在每次请求前同步查远端配额。
  - 后台按渠道适配器低频请求上游配额或余额接口（如不同平台的 `/quota`、`/usage`、`/user/balance` 等），校准真实剩余额度与下次重置时间；不支持远端查询的渠道直接按本地账本和周期规则计算。

- **桌面看板**
  - 展示各 Key 状态（可用、429 冷却倒计时、配额耗尽）、周期剩余额度、缓存命中率与历史请求明细。
  - 通过本地 WebSocket 实时刷新活跃并发、RPM/TPM 及冷却状态变更。
  - 打包为桌面应用运行，关闭窗口后可最小化到系统托盘继续提供本地网关服务。

## 技术栈

- **后端**：Python 3.15、FastAPI、Uvicorn、httpx (HTTP/2)、websockets
- **存储与迁移**：SQLite（WAL 模式）、同步 SQLAlchemy、Alembic
- **前端**：React、HeroUI
- **桌面打包**：Python WebView 容器 + 系统托盘常驻

## 许可证

本项目采用 [MIT + No Capture License (MITNC-1.1)](./LICENSE)。

- 对所有非排除方（包括个人开发者与合规商业项目），授权范围与标准 MIT 基本一致，可自由使用、修改、分发与商用。
- 本项目选用 MITNC-1.1，意在反对以 **Anthropic** 为代表的**不对称研究限制**与**不对称特权/邀请制门控**做法：对触发协议 Section 2(a) 行为条件的 AI 实验室及其关联主体保留包括抓取、训练、蒸馏与评测在内的一切权利。
- 具体适用范围、安全港与退出机制均以 [`LICENSE`](./LICENSE) 全文为准。
