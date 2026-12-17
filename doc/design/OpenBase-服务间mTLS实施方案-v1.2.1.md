# OpenBase 服务间 mTLS 实施方案

## 1. 文档元信息

| 项目 | 内容 |
|---|---|
| 文档编号 | OB-DES-INTER-MTLS-001 |
| 文档版本 | v1.2.1 |
| 状态 | [Review] 待架构、安全负责人评审 |
| 适用阶段 | Step 3 开发（P7-01 交付物：证书与策略） |
| 编制 | AI（开发会话） |
| 评审 | 架构负责人、安全负责人（待签） |
| 创建日期 | 2026-12-16 |
| 最后更新 | 2026-12-17 |
| 关联文档 | [OpenBase-跨系统多租户迭代计划 v1.1.7](./OpenBase-跨系统多租户迭代计划-v1.1.7.md)（§5.8 P7-01）、[OpenBase-密钥轮换Runbook v1.2.0](../operation/OpenBase-密钥轮换Runbook-v1.2.0.md)、[OpenBase-P0缺口与P7生产化待办清单 v1.3.0](../planning/OpenBase-P0缺口与P7生产化待办清单-v1.3.0.md) |

### 修订历史

| 版本 | 日期 | 修改人 | 修改摘要 |
|---|---|---|---|
| v1.2.1 | 2026-12-17 | AI | 附录 B 扩展轮次：OpenMemory (8446) / OpenRAG (8447) mTLS 服务端加入实测（6/6 PASS，含 S1/S3 调用方真代码路径），证据 local-mtls-20261217-openmemory-openrag.json——至此**六系统中五服务端（OpenBase/OpenLLM/DPS/OpenMemory/OpenRAG）本机 TLS/mTLS 全部实测通过**（RingBot 服务端为浏览器路径 S11，部署复核项） |
| v1.2.0 | 2026-12-17 | AI | 本机联调实测通过（9/9 PASS，证据 doc/test/evidence/p7-mtls/local-mtls-20261217.json）：TLS/mTLS 服务端 ×3 + 调用方 verify 真实握手 + enforce fail-fast 门禁验证；待办清单 ④⑤ 本机段闭环，生产灰度另行登记 |
| v1.1.0 | 2026-12-17 | AI | 调用方全量接入批次：RingBot v3.10.0 / DPS v2.23.0 / OpenLLM v2.20.0（JWKS 拉取）客户端 verify 接入（TDD 9+9+7 用例）；附录 A 六系统调用面矩阵完整版（S1~S12，含 OpenRAG 适配器未接线登记与排除项口径） |
| v1.0.0 | 2026-12-16 | AI | 首版：P7-01 方案 A（应用层 mTLS + fail-closed 开关 + DB TLS 仅预留）设计、证书签发交付、明文面清单与收敛状态、验收证据 |

---

## 2. 背景与目标

迭代计划 §5.8 P7-01 要求「服务间 mTLS/服务网格，交付证书与策略，退出条件：明文内部调用归零」；P7 验收清单第一条为「内部调用无明文身份头/令牌」。

**风险现状**（摸底结论，2026-12-16）：OpenBase 作为四上游代理枢纽，对 OpenMemory/OpenLLM/OpenRAG/DPS 的全部代理调用（身份头 + Bearer 令牌 + API Key）均经 http:// 明文通道；RingBot→OpenBase、OpenLLM frontend→backend 同为明文。任一内网位置抓包即可获得完整身份凭据。

## 3. 方案选型（已批准：方案 A）

| 方案 | 说明 | 结论 |
|---|---|---|
| A. 应用层 mTLS | 内部 CA + 各服务证书；客户端 httpx 注入 SSLContext；服务端 uvicorn ssl 参数；fail-closed 开关 | **采纳**。无 k8s（无网格落点），OpenBase 已有 RFC 8705 证书解析设施可复用 |
| B. 服务网格 | Istio/Linkerd sidecar 自动 mTLS | 不采纳：全系统为本地进程/compose 部署，无 k8s 控制面 |
| C. 仅外围 TLS | 反代终止 TLS，内部保持明文 | 不采纳：内部调用明文面不归零，不满足退出条件 |

## 4. 设计

### 4.1 配置面（settings.py，OpenBase v1.12.0）

| 配置项 | 默认 | 说明 |
|---|---|---|
| `OPENBASE_INTER_MTLS_ENFORCED` | `false` | fail-closed 总开关（灰度）。enforce 时：四上游地址必须全 https://，TLS 材料三件齐备可加载，否则**拒绝启动** |
| `OPENBASE_UPSTREAM_TLS_CA_FILE` | 空 | 校验上游服务端证书的内部 CA |
| `OPENBASE_UPSTREAM_TLS_CERT_FILE` | 空 | OpenBase 作为 TLS 客户端的证书 |
| `OPENBASE_UPSTREAM_TLS_KEY_FILE` | 空 | 对应私钥 |

**校验语义（fail-fast，`_validate_upstream_tls`）**：

- 配置即校验：任一材料字段非空 → cert/key 必须成对且文件可加载（证书/私钥不匹配启动即拒），不依赖 enforce 开关；
- enforce=true → 明文上游逐项点名（`memory_upstream_base` 等）拒绝启动 + 材料三件齐备校验。

### 4.2 调用面收敛（单点策略）

新增 [openbase/modules/proxy/upstream_tls.py](../../openbase/modules/proxy/upstream_tls.py)：

- `upstream_ssl_context()`：构建「CA 校验服务端 + 客户端证书双向认证」的 SSLContext，按材料路径缓存；
- `upstream_client_kwargs(timeout)`：代理调用点统一写法 `httpx.AsyncClient(**upstream_client_kwargs(timeout))`，未配置时行为零变化；
- `upstream_base_for(system)`：gateway 探活协议跟随上游配置（https 上游 → https 探测）。

**接入点清单（12 处上游调用 + 1 处探活）**：

| 模块 | 接入点 | 明文面 |
|---|---|---|
| memory_proxy | 转发 ×2 | OpenBase→OpenMemory（身份头/Bearer/API Key） |
| memory_retention | 留存任务 ×1 | OpenBase→OpenMemory |
| dps_proxy | 转发 ×3 + 健康探活 ×1 | OpenBase→DPS |
| rag_proxy | 转发 ×2 + SSE 流 ×1 | OpenBase→OpenRAG |
| llm_proxy | 共享客户端 ×1 | OpenBase→OpenLLM（SSE/对话） |
| proxy（generic） | 转发 ×1 | OpenBase→任一上游 |
| gateway/router | 服务探活 ×1 | 协议跟随上游配置 |

排除项：`auth/oidc.py` 两处为**外部 IdP** 调用（非内部服务，走公网 CA 体系），不接入。

### 4.3 证书签发（交付物：证书）

新增 [scripts/gen_internal_certs.py](../../scripts/gen_internal_certs.py)：

```bash
python scripts/gen_internal_certs.py --out ./certs/internal [--force] [--server-dns openmemory,openrag]
```

产出六件：内部自签 CA（`ca.pem/ca.key`，CA=TRUE path_length=0）、服务端证书（`server.pem/server.key`，SAN 覆盖 localhost + 127.0.0.1 + 可扩展内部域名）、客户端证书（`client.pem/client.key`，EKU clientAuth，RFC 8705）。幂等：材料齐备且未 `--force` 跳过重签。

**生产约束**：CA 私钥离线保管；本脚本用于内部联调与首次签发；90 天轮换按《OpenBase-密钥轮换Runbook》扩展（归 P7-02 密钥台账统一收口）。

### 4.4 下游服务端 TLS（部署配置，无代码改动）

五个下游服务均为 FastAPI/uvicorn，服务端 TLS/mTLS 经启动参数开启，无需代码改动：

```bash
uvicorn xxx:app --host 0.0.0.0 --port 8020 \
  --ssl-certfile certs/internal/server.pem --ssl-keyfile certs/internal/server.key \
  --ssl-ca-certs certs/internal/ca.pem --ssl-cert-reqs 2   # 2=REQUIRED（mTLS 双向）
```

各仓 docker-compose 中对应服务同步加挂载与参数（联调环境灰度执行；enforce 开关置 true 前必须完成）。

### 4.5 范围裁剪（批准口径）

| 项 | 本批次 | 后续 |
|---|---|---|
| OpenBase→四上游（对象 1） | ✅ 代码收敛 + enforce 开关 | — |
| RingBot→OpenBase / OpenLLM（对象 2） | ✅ v1.1.0 批次：RingBot v3.10.0 客户端 verify 接入（`app/core/upstream_tls.py`，三环境变量灰度开关） | 服务端 TLS 经部署参数承载 |
| DPS→OpenLLM / OpenBase 事件端点（对象 4，v1.1.0 补录） | ✅ v1.1.0 批次：DPS v2.23.0 客户端 verify 接入（`src/upstream_tls.py`，`DPS_UPSTREAM_TLS_*` 三环境变量） | 服务端 TLS 经部署参数承载 |
| OpenLLM frontend→backend（对象 3） | 浏览器路径，生产经 nginx 443 终止 | 生产部署复核 |
| 数据库连接明文（对象 5） | 仅预留：方案记录（bolt+s / sslmode=require） | 各仓配置化收口 |

**调用方接入统一模式**（RingBot/DPS 与 OpenBase `upstream_tls.py` 同构）：三环境变量（CA/cert/key）→ 材料路径缓存 SSLContext → 客户端构造注入 `verify`；未配置返回 None（零变化），材料损坏首次构建抛 `ssl.SSLError`（fail-fast，不静默降级明文）。

### 4.6 排除项（v1.1.0 摸底补录）

| 调用面 | 排除理由 |
|---|---|
| OpenBase `auth/oidc.py` 两处 | 外部 IdP，走公网 CA 体系 |
| RingBot 语音 GPU Worker（`voice_service/providers`、`voice_clone_service`） | 基础设施算力通道，非六系统内部调用面 |
| DPS `engines/datasource_engine.py` | 外部数据源，公网 CA 体系 |
| OpenLLM 模型上游出站（openai_adapter / ollama_adapter / structured_output 等） | 外部模型服务（Ollama / OpenAI 兼容 API），公网 CA 体系（`app/core/http_ssl.py`） |
| OpenMemory `security/oidc.py`、`api/sdk.py` | 前者外部 IdP；后者为对外 SDK（被调用面，非出站） |
| OpenRAG `generation/llm.py`、`connectors/web_connector.py`、`agents/mcp/*` | LLM 上游与外部抓取为外部服务；MCP 为本仓内环回 |

### 4.7 后续收口登记（OpenRAG）

`src/openrag/identity/event_consumer.py::HttpEventsPollProvider`（OpenRAG→OpenBase 事件端点，同 DPS `events_pull` 形态）当前**已定义未接线**（仓内无实例化点）。接线启用时必须同步接入 verify（同 §4.6 统一模式），登记为 OpenRAG 仓 P7-01 收口条件；本仓全量回归不受影响。

## 5. 验收证据

测试集 [tests/test_inter_mtls.py](../../tests/test_inter_mtls.py)（14 项，TDD 先 RED 后 GREEN）：

| 类别 | 用例 | 退出条件映射 |
|---|---|---|
| settings 门禁 ×6 | 默认关闭零变化 / enforce 拒明文上游（点名）/ 材料缺一拒启 / 文件不可加载拒启 / 合法材料通过 / 配置即校验 | 明文内部调用归零（启动面 fail-closed） |
| upstream_tls ×4 | 未配置零注入 / 配置后 CA+客户端证书加载 / 材料缓存 / llm 共享客户端 verify 注入 | 调用面单点收敛 |
| gateway 探活 ×2 | https 上游 https 探测 / 默认 http 兼容 | 探活面协议跟随 |
| 证书脚本 ×2 | 六件材料+签发链+SAN+EKU 断言 / 幂等 | 交付物：证书 |

回归：全量 `python -m pytest tests` 通过（见开发记录）、`python -m ruff check openbase tests` 0 错误。

## 6. 灰度与回退

1. 联调环境：签发证书 → 下游 uvicorn 开启 TLS/mTLS → OpenBase 配置 `OPENBASE_UPSTREAM_TLS_*` + 四上游 https → 验证全链路。
2. 生产放行前置门禁：`OPENBASE_INTER_MTLS_ENFORCED=true`（装配校验 fail-fast，未配置材料拒绝启动）。
3. 回退杠杆：开关置 false（灰度期默认值），明文上游恢复可用——回退不涉及代码变更。

## 7. 风险与约束

| 风险 | 缓解 |
|---|---|
| 证书 SAN 与实际主机名不符 → 校验失败 | server SAN 默认含 localhost/127.0.0.1，容器部署经 `--server-dns` 扩展 |
| llm_proxy 共享客户端缓存 TLS 上下文滞后于材料更换 | 材料路径变化即重建；轮换场景重启进程（Runbook 口径） |
| RingBot/DPS/OpenRAG 未全部接入客户端 verify | RingBot/DPS 已接入（v1.1.0 批次）；OpenRAG 适配器未接线，接线时收口（§4.7） |
| 数据库明文连接 | 本批次仅预留，P7-02/P7-06 评审时按台账收口 |

## 附录 A：六系统服务间调用面矩阵（v1.1.0 全量盘点）

盘点口径：生产代码中的内部服务间 HTTP 出站调用（排除外部 IdP/外部数据源/基础设施算力/本仓环回；测试桩与运维脚本不计）。

| 编号 | 调用方 → 被调方 | 载体（模块） | 携带凭据 | 客户端 verify 接入 |
|---|---|---|---|---|
| S1 | OpenBase → OpenMemory | memory_proxy ×2 / memory_retention ×1 | 身份头 + Bearer + API Key | ✅ v1.12.0 `upstream_tls.py` |
| S2 | OpenBase → OpenLLM | llm_proxy 共享客户端 ×1（SSE/对话） | ctx-jwt-v1 + Bearer | ✅ v1.12.0 |
| S3 | OpenBase → OpenRAG | rag_proxy ×2 + SSE ×1 | 身份头 + Bearer | ✅ v1.12.0 |
| S4 | OpenBase → DPS | dps_proxy ×3 + 探活 ×1 | 身份头 + Bearer | ✅ v1.12.0 |
| S5 | OpenBase → 任一上游（generic） | proxy ×1 + gateway 探活 ×1 | 同上 | ✅ v1.12.0 |
| S6 | RingBot → OpenBase | `integrations/openbase/client.py`（共享+私有客户端） | 用户 JWT / Agent Key | ✅ v3.10.0 `app/core/upstream_tls.py` |
| S7 | RingBot → OpenLLM | `capabilities/ai/llm_gateway.py`（rag_gateway 复用） | Bearer | ✅ v3.10.0 |
| S8 | DPS → OpenLLM | `engines/ai_engine.py` | API Key | ✅ v2.23.0 `src/upstream_tls.py` |
| S9 | DPS → OpenBase 事件端点 | `identity/events_pull.py` | Bearer（sk-agent 族） | ✅ v2.23.0 |
| S10 | OpenRAG → OpenBase 事件端点 | `identity/event_consumer.py::HttpEventsPollProvider` | Bearer（identity:view） | ⏸ 适配器已定义未接线；接线时收口（§4.7） |
| S11 | OpenLLM frontend → backend | 浏览器路径 | — | 生产经 nginx 443 终止（部署复核项） |
| S12 | OpenLLM → OpenBase JWKS | `app/security/openbase_jwt.py::_fetch_jwks`（httpx.get） | 无凭据（仅 RSA 公钥） | ✅ v2.20.0（`OPENBASE_JWKS_TLS_*` 三配置项，随验签模块装配） |

**被调方服务端 TLS**：OpenBase/OpenLLM/DPS/OpenMemory/OpenRAG/RingBot 六服务均为 FastAPI/uvicorn，经 §4.4 启动参数开启（部署配置，无代码改动）；enforce 开关置 true 前必须完成。

**矩阵退出条件映射**：S1~S9 全部具备 verify 注入能力且材料配置后即生效；S10 接线时同步收口；S11 部署复核。明文内部调用归零 = 全矩阵行关闭 + `OPENBASE_INTER_MTLS_ENFORCED=true` 灰度放行。

## 附录 B：本机联调实测记录（v1.2.0，2026-12-17）

**结论：9/9 PASS**。证据：[local-mtls-20261217.json](../test/evidence/p7-mtls/local-mtls-20261217.json)。

**环境**（同机隔离端口，材料由 `gen_internal_certs.py` 签发，私钥不入仓已核）：

| 服务 | 端口 | 服务端证书 | 客户端证书要求 |
|---|---|---|---|
| OpenBase | 8443 | server.pem（SAN: localhost/127.0.0.1/openbase/openllm/dps） | 不强制（对 RingBot/OpenLLM JWKS 调用方） |
| DPS | 8444 | server.pem | `--ssl-cert-reqs 2` 强制 |
| OpenLLM | 8445 | server.pem | `--ssl-cert-reqs 2` 强制 |

**检查项**：

| 编号 | 验证内容 | 结果 |
|---|---|---|
| P1 | OpenBase 服务端 TLS（`/openapi.json` over https，CA 校验） | PASS 200 |
| P2 | DPS mTLS 握手（客户端证书 → `/health/liveness` 200） | PASS |
| P3 | DPS 无客户端证书 → TLS 层拒绝（fail-closed） | PASS |
| P4 | OpenLLM mTLS 握手（客户端证书 → `/health` 200） | PASS |
| P5 | OpenLLM 无客户端证书 → TLS 层拒绝（fail-closed） | PASS |
| P6 | **S12 真链路**：OpenLLM `_fetch_jwks` over https + 客户端证书 → OpenBase 8443 JWKS（服务端审计日志记录 200） | PASS JWKS_KEYS=1 |
| P7 | **S8 调用方真代码路径**：OpenBase `upstream_client_kwargs` 注入 verify → DPS https 200 | PASS verify_injected |
| P8 | enforce fail-fast：`OPENBASE_INTER_MTLS_ENFORCED=true` + 明文上游 → Settings 启动拒绝（明文项逐一点名） | PASS |
| P9 | enforce + 全 https 上游 → Settings 构建通过 | PASS |

**残余口径**：本实测覆盖本机段（服务端 TLS 启动参数 + 调用方 verify + enforce 门禁语义）；生产灰度（容器部署 uvicorn/docker-compose 参数落地 + `OPENBASE_INTER_MTLS_ENFORCED=true` 正式放行 + 矩阵逐行关闭核验）仍为部署阶段事项，P7-01 完全退出以生产灰度记录为准。

### B.1 扩展轮次（v1.2.1，OpenMemory / OpenRAG，6/6 PASS）

**环境**（同前一轮次同 CA/客户端证书材料；OpenMemory 8446、OpenRAG 8447，均 `--ssl-cert-reqs 2` 强制客户端证书）：
- OpenMemory：`OPENMEMORY_SERVER_API_KEY` 已配置（P0-1 门禁）；DB 降级模式（/health readiness 503 为依赖降级，/health/liveness 200 正常）
- OpenRAG：`OPENRAG_API_SERVICE_API_KEY` 已配置（P0-1 门禁）；DB=共享 PG 192.168.0.151:5432/nuct；Qdrant 降级（本地无实例，不影响 TLS 验证）
- 证据：[local-mtls-20261217-openmemory-openrag.json](../test/evidence/p7-mtls/local-mtls-20261217-openmemory-openrag.json)

| 编号 | 验证内容 | 结果 |
|---|---|---|
| P10 | OpenMemory mTLS 握手（客户端证书 → /health/liveness 200） | PASS |
| P11 | OpenMemory 无客户端证书 → TLS 层拒绝 | PASS |
| P12 | OpenRAG mTLS 握手（客户端证书 → /health 200） | PASS |
| P13 | OpenRAG 无客户端证书 → TLS 层拒绝 | PASS |
| P14 | **S1 调用方真代码路径**：OpenBase `upstream_client_kwargs` → OpenMemory https 200 | PASS verify_injected |
| P15 | **S3 调用方真代码路径**：OpenBase `upstream_client_kwargs` → OpenRAG https 200 | PASS verify_injected |
