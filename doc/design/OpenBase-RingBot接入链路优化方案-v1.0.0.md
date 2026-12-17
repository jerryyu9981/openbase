# OpenBase RingBot 接入链路优化方案

| 项目 | 内容 |
|---|---|
| 文档编号 | OB-DESIGN-RINGBOT-ACCESS-OPT-v1.0.0 |
| 版本 | v1.0.0 |
| 状态 | [Draft]（待评审） |
| 适用环境 | 本地/联调：OpenBase `:8000`、OpenMemory `:8020`、OpenLLM `:8001`、OpenRAG `:8010`、DPS `:8030`、统一前端 `:5173` |
| 编写日期 | 2026-12-14 |
| 编写人 | AA-OpenBase-Dev（AI 辅助） |
| 上游依据 | ①《OpenBase-政务多租户解决方案-v1.2.1》§17（RingBot 对接与代理通道契约）；②《OpenBase-DPS主体绑定代理-需求立项-v1.1.0》；③《OpenBase-前端全页面走查清单-v1.0.0》§5（代理路由与契约缺陷） |
| 适用范围 | 外部智能体（RingBot 等）经 OpenBase 访问四套基础设施的南北向链路；不含服务间东西向调用 |

## 修订历史

| 版本 | 日期 | 修订人 | 说明 |
|---|---|---|---|
| v1.0.0 | 2026-12-14 | AA-OpenBase-Dev | 首版：现状链路与基线、七项问题、P0~P3 改造清单、三阶段实施、验收指标与回滚 |

---

## 1. 背景与目标

RingBot 以外部智能体身份，通过 OpenBase Client 统一接入 OpenMemory / OpenLLM / OpenRAG / DPS。当前链路可用且治理能力完整，但在**连接复用、大报文转发、流式边界、可观测性**四处存在可量化损耗。

### 1.1 目标

| 编号 | 目标 | 度量 |
|---|---|---|
| G1 | 降低代理增量延迟 | 网关增量（总耗时 − 上游耗时）**P95 ≤ 5ms**（本机）/ ≤ 10ms（跨机） |
| G2 | 消除可避免的连接开销 | 上游连接复用率 **≥ 95%**；单 worker 无端口耗尽 |
| G3 | 保证流式体验 | LLM/RAG 首 token 相对直连增量 **≤ 10ms**，全链路不缓冲 |
| G4 | 降低大报文本成本 | 1MB 级只读响应 CPU 占用下降 **≥ 50%** |
| G5 | 可观测可归因 | 100% 代理请求具备 `request_id` + 三段耗时（总/上游/增量） |
| G6 | 零契约破坏 | 现有前端 77 页走查与 RingBot 主路径契约测试全通过 |

### 1.2 非目标

- 不在本方案内引入注册中心或服务网格（多实例弹性另立方案，见 §7 Phase 3）；
- 不改动上游四系统的业务语义与数据模型；
- 不为"看起来更微服务"而拆分 OpenBase。

---

## 2. 现状链路与基线

### 2.1 链路层级（2 次网络转发 + 4 层处理）

| # | 层 | 位置 | 作用 |
|:-:|---|---|---|
| 0 | RingBot Client（SDK） | RingBot 进程内 | 拼装请求、携带 `sk-agent-*` / JWT |
| 1 | **网络跳 1** | RingBot → OpenBase `:8000` | HTTP/JSON 或 SSE |
| 2 | 入口中间件 | [openbase/\_\_init\_\_.py](file:///d:/Trae%20CN/myproject/Dev/OpenBase/openbase/__init__.py#L49-L63) | `Tenant → Audit → Auth`（后注册者在外层） |
| 3 | 路由 | `openbase/modules/{proxy,llm_proxy,rag_proxy,dps_proxy}` | 专用代理优先；通用代理 `/api/v1/proxy/{system}/{path:path}` 兜底 |
| 4 | 转发 | 各代理 `_forward` | 身份头装配、凭据注入、上游 URL 构造 |
| 5 | **网络跳 2** | OpenBase → 上游 | HTTP |
| 6 | 上游中间件 | 各系统 | 租户/权限/身份门禁 |
| 7 | 上游业务 | handler + DB/向量库 | 实际处理 |

结论：**不存在第三跳**；代理层本身不产生新的进程或服务边界。

### 2.2 客户端策略现状（关键基线）

| 模块 | 客户端策略 | 位置 |
|---|---|---|
| `llm_proxy` | ✅ 进程级共享 `AsyncClient` | [llm_proxy](file:///d:/Trae%20CN/myproject/Dev/OpenBase/openbase/modules/llm_proxy/__init__.py#L66-L86) |
| 通用 `proxy` | ❌ 每请求新建 | [proxy](file:///d:/Trae%20CN/myproject/Dev/OpenBase/openbase/modules/proxy/__init__.py#L445) |
| `memory_proxy` | ❌ 每请求新建 | [memory_proxy](file:///d:/Trae%20CN/myproject/Dev/OpenBase/openbase/modules/proxy/memory_proxy.py#L264) |
| `dps_proxy` | ❌ 每请求新建 | [dps_proxy](file:///d:/Trae%20CN/myproject/Dev/OpenBase/openbase/modules/dps_proxy/__init__.py#L329) |
| `rag_proxy` | ❌ 每请求新建（流式另建） | [rag_proxy](file:///d:/Trae%20CN/myproject/Dev/OpenBase/openbase/modules/rag_proxy/__init__.py#L292) |

### 2.3 实测基线（2026-10 至 12 月联调数据）

| 观测 | 数值 | 说明 |
|---|---|---|
| DPS 血缘查询上游处理 | 约 5ms | 上游审计记录 `200 (0.005s)` |
| DPS 冷启动后首批请求 | 5~8s | 共享 PG 跨网延迟 + 初始化，非网关引入 |
| OpenLLM `local-models` | 约 8.5s | 上游需查询 Ollama `192.168.0.4:11434` |
| 代理错误语义 | `SYS_502 upstream unreachable` | 上游慢/不可达时如实上报，不伪造成功 |
| 代理路由缺失事故 | 前端 404（47/77 页） | `httpx` 缺失导致模块静默跳过；已修复并加回归 |

> 结论：**当前延迟主要来自上游与数据库，而非"多了一跳"**；代理增量集中在连接建立与大报文序列化。

---

## 3. 优化原则

1. **治理集中、数据透传**：身份/租户/审计集中；成功响应尽量少解析。
2. **只优化可测项**：先落三段耗时指标，再谈优化收益。
3. **零契约破坏**：统一响应包裹（`{code,message,data}`）保持不变；原始透传仅对白名单端点开启。
4. **先快赢后结构**：连接复用 → 透传 → 熔断/隔离 → 多实例。
5. **外部智能体不直连基础设施**：所有旁路必须复用 OpenBase 签发的短时凭证与作用域头。

---

## 4. 分层优化方案

### 4.1 L0：RingBot Client 层

| 编号 | 措施 | 说明 |
|---|---|---|
| C-1 | 连接池 + keep-alive | 复用 TCP，避免每轮对话重建连接 |
| C-2 | 超时分层 | `connect ≤ 1s`、`read` 按接口（记忆 5s / 检索 15s / LLM 300s） |
| C-3 | SSE 专用客户端 | 流式独立连接，不与普通请求共享读超时 |
| C-4 | 幂等重试 | 仅 GET 与幂等写（带幂等键）重试，指数退避 + 总预算 |
| C-5 | 批量合并 | 多源记忆写入合并为一次批量调用（若上游支持） |
| C-6 | 取消传播 | 用户打断时取消上游请求，释放连接与生成配额 |

### 4.2 L1：OpenBase 入口层

| 编号 | 措施 | 说明 |
|---|---|---|
| L1-1（P0） | **进程级共享上游客户端** | 新建 `openbase/core/http/upstream.py`：按上游键（`openmemory/openllm/openrag/dps`）持有 `AsyncClient`，启动创建、关闭销毁；统一 `limits(max_connections, max_keepalive_connections)`、`keepalive_expiry`、`pool timeout` |
| L1-2 | 替换四处每请求新建 | `proxy` / `memory_proxy` / `dps_proxy` / `rag_proxy` 改为注入共享客户端；`llm_proxy` 已是共享，纳入统一管理 |
| L1-3 | 中间件零冗余 | 保持 `Tenant → Audit → Auth`；审计继续异步落库；禁止中间件读取/缓存请求体 |
| L1-4 | 进程模型 | `uvicorn --workers N`；共享客户端按 worker 各自持有；审计队列、配置缓存确认进程安全 |
| L1-5 | 生命周期 | 在 FastAPI `lifespan` 关闭阶段 `aclose()`，避免连接泄漏 |

### 4.3 L2：转发层

| 编号 | 措施 | 说明 |
|---|---|---|
| L2-1（P0） | **SSE 边界收紧** | 仅 `llm_proxy` / `rag_proxy` 的流式分支承接 `text/event-stream`；通用代理检测到 SSE 直接拒绝（415）或显式改路由，禁止缓冲 |
| L2-2（P1） | **大报文原始透传** | 白名单端点（记忆列表/检索结果、RAG 文档列表、画像批量）使用 `Response(content=upstream.content, media_type=...)`，跳过 JSON 解析与再序列化；错误响应仍走统一归一化 |
| L2-3（P1） | 码值映射缓存 | `_build_identity_headers` 目前每请求解析 `dps_org_map/dps_tenant_map/dps_code_map` JSON；改为进程级缓存 + TTL（配置变更失效） |
| L2-4 | 错误归一化保持 | 非 2xx 仍映射为统一错误体；错误体体积小，解析成本可忽略 |
| L2-5 | 响应头透传策略 | 仅透传必要头（`Content-Type`、`Retry-After`、`X-Request-Id`），剥离上游内部头 |
| L2-6 | 压缩协商 | 大报文按客户端 `Accept-Encoding` 压缩；上游已压缩则直接透传，避免二次压缩 |

### 4.4 L3：上游韧性与隔离

| 编号 | 措施 | 说明 |
|---|---|---|
| L3-1（P1） | 按上游熔断 | 连续失败阈值（如 5 次/10s）→ 快速失败 503 + `Retry-After`；半开探测恢复 |
| L3-2（P1） | 舱壁隔离 | 每上游独立并发上限（`asyncio.Semaphore`），防止 DPS 慢查询拖垮 LLM 通道 |
| L3-3 | 超时对齐 | 网关读超时 > 上游 P99；LLM 流式单独配置，避免误杀长生成 |
| L3-4 | 健康探测复用 | 现有 `_maybe_probe_dps_health` 等探活纳入熔断状态机，避免重复探测 |
| L3-5 | 上游侧优化建议 | OpenLLM 模型列表短 TTL 缓存（8.5s → 秒级）；DPS 大结果强制分页；均属上游改造项，不在本方案实施 |

---

## 5. 目标架构

```
RingBot（外部智能体）
  │  sk-agent-* / JWT（唯一凭证）+ 连接池 + 超时预算
  ▼
┌──────────────────────── OpenBase :8000 ────────────────────────┐
│ 入口中间件：Tenant → Audit → Auth（异步审计，不读 body）        │
│ 路由：专用代理优先（memory / llm / rag / dps）                 │
│ 共享上游客户端池（每上游独立 limits / timeout / 熔断 / 舱壁）  │
│ 转发策略：SSE 仅流式通道；大报文原始透传白名单                 │
│ 三段耗时：total / upstream / overhead + request_id             │
└───────────────┬───────────┬───────────┬───────────┬───────────┘
                ▼           ▼           ▼           ▼
          OpenMemory    OpenLLM      OpenRAG        DPS
            :8020        :8001        :8010        :8030
```

---

## 6. 改造项清单

| ID | 优先级 | 问题 | 改法 | 影响文件 | 预期收益 | 验收判据 |
|---|:--:|---|---|---|---|---|
| OPT-01 | P0 | 四处每请求新建客户端 | 统一共享 `AsyncClient` + 连接池 | `openbase/core/http/upstream.py`（新建）、`proxy`/`memory_proxy`/`dps_proxy`/`rag_proxy` | 每请求省 1~30ms；消除端口耗尽 | 复用率 ≥95%；压测无 `Cannot assign requested address` |
| OPT-02 | P0 | 通用代理可能缓冲 SSE | 检测 `text/event-stream` → 415 或改路由 | 通用 `proxy` | 流式不被破坏 | SSE 首 token 增量 ≤10ms |
| OPT-03 | P1 | 大报文二次序列化 | 白名单原始透传 | 各代理 `_forward` | 1MB 响应 CPU −50% | 压测 CPU/内存对比达标 |
| OPT-04 | P1 | 码值映射每请求解析 JSON | 进程级缓存 + TTL | `dps_proxy._build_identity_headers` | 每请求省 0.1~0.5ms | 配置变更后 60s 内生效 |
| OPT-05 | P1 | 无三段耗时 | 指标 `openbase_proxy_duration_ms{system,phase}` | `upstream_observe` / 审计 | 可量化增量 | 100% 请求三段齐全 |
| OPT-06 | P1 | 上游故障放大 | 熔断 + 舱壁 + `Retry-After` | 转发层 | 故障快速失败、互不拖垮 | 注入故障时其他通道 P95 不劣化 |
| OPT-07 | P2 | 单 worker 并发上限 | `--workers N` + 压测 | 启动脚本/部署 | 吞吐随 worker 线性提升 | 压测曲线达标 |
| OPT-08 | P2 | 代理契约缺回归 | RingBot 主路径契约测试（代理与直连双通道） | `tests/` | 防 404/字段漂移 | 用例覆盖 metadata/filters/supersedes/作用域头 |
| OPT-09 | P3 | 多实例弹性 | L7（K8s Ingress/APISIX/SCG）+ OpenBase 保留业务网关 | 部署面 | 水平扩展 | 多实例灰度与回滚演练通过 |

---

## 7. 分阶段实施

### Phase 1：快赢（OPT-01/02/03/05）

- 共享客户端与生命周期；
- SSE 边界收紧；
- 大报文透传白名单（先记忆列表、RAG 文档列表、画像批量）；
- 三段耗时指标上线，形成基线。

**出口判据**：代理增量 P95 ≤5ms（本机）；SSE 首 token 无回退；前端 77 页走查零失败。

### Phase 2：稳定性（OPT-04/06/07/08）

- 码值缓存、熔断、舱壁、多 worker；
- RingBot 主路径契约测试（代理 + 直连双通道）；
- 故障注入与压测基线入库。

**出口判据**：单上游故障不影响其余通道；压测吞吐与 P99 达标；契约测试全绿。

### Phase 3：规模（OPT-09）

- 多实例 + L7 网关（优先 K8s 原生，不自建 Spring Cloud 全套）；
- 灰度与旁路开关；
- 旁路仅限已量化场景（大文件、超长流式），且复用短时委托令牌与作用域头。

---

## 8. 验收与度量

| 指标 | 目标 | 测量方式 |
|---|---|---|
| 代理增量 P95 | ≤5ms（本机）/ ≤10ms（跨机） | 三段耗时指标（total − upstream） |
| 上游连接复用率 | ≥95% | 客户端连接计数 / 请求数 |
| SSE 首 token 增量 | ≤10ms | RingBot 埋点对比直连 |
| 大报文 CPU | −50% | 1MB 响应压测前后对比 |
| 错误归因覆盖率 | 100% | `request_id` + 上游状态 + 耗时字段 |
| 功能回归 | 全通过 | 77 页走查 + RingBot 主路径契约测试 |

**必须保留的回归基线**：`doc/test/evidence/s6/ui-walkthrough-20261026-r4.json`（77 PASS / 0 FAIL）。

---

## 9. 风险与回滚

| 风险 | 影响 | 缓解 | 回滚 |
|---|---|---|---|
| 共享客户端 DNS/连接陈旧 | 上游切 IP 后请求失败 | `keepalive_expiry` + 健康探测 + 定期重建 | 开关切回按请求新建 |
| 连接池耗尽 | 高并发排队 | `max_connections` 分上游配额 + `pool_timeout` 快速失败 | 调大池或降级新建 |
| 原始透传破坏统一包裹 | 前端解析失败 | 仅白名单 + 契约测试；默认关闭 | `OPENBASE_PROXY_RAW_PASSTHROUGH=false` |
| 熔断误判 | 正常请求被拒 | 阈值可配 + 半开探测 + 仅对连续失败生效 | 关闭对应上游熔断 |
| 多 worker 审计/配置不一致 | 审计丢失、配置漂移 | 审计外部化、配置只读缓存 | 回退单 worker |
| SSE 被中间层缓冲 | 首 token 变慢 | 网关与反向代理均禁用缓冲；契约断言 | 回流式专用通道 |

---

## 10. 附录

### 10.1 建议新增配置

| 配置 | 默认 | 说明 |
|---|---|---|
| `OPENBASE_PROXY_POOL_MAX` | 100 | 单上游最大连接 |
| `OPENBASE_PROXY_KEEPALIVE` | 30 | 空闲连接保留秒数 |
| `OPENBASE_PROXY_RAW_PASSTHROUGH` | false | 大报文原始透传总开关 |
| `OPENBASE_PROXY_CIRCUIT_THRESHOLD` | 5 | 熔断失败阈值 |
| `OPENBASE_PROXY_BULKHEAD_PER_UPSTREAM` | 50 | 单上游并发上限 |

### 10.2 指标字段

`openbase_proxy_duration_ms{system, method, route, phase}`，其中 `phase ∈ {total, upstream, overhead}`；
日志字段沿用审计现有结构，新增 `upstream_ms` 与 `overhead_ms`，不记录请求体与敏感头。

### 10.3 关联文档

- 《OpenBase-政务多租户解决方案-v1.2.1》§17（RingBot 六机制与代理通道契约）
- 《OpenBase-DPS主体绑定代理-需求立项-v1.1.0》
- 《OpenBase-前端全页面走查清单-v1.0.0》
- 《OpenBase-本地备用基础设施安装与主备切换记录-v1.15.1》§16.13
