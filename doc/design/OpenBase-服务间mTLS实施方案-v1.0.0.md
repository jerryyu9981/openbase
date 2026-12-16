# OpenBase 服务间 mTLS 实施方案

## 1. 文档元信息

| 项目 | 内容 |
|---|---|
| 文档编号 | OB-DES-INTER-MTLS-001 |
| 文档版本 | v1.0.0 |
| 状态 | [Review] 待架构、安全负责人评审 |
| 适用阶段 | Step 3 开发（P7-01 交付物：证书与策略） |
| 编制 | AI（开发会话） |
| 评审 | 架构负责人、安全负责人（待签） |
| 创建日期 | 2026-12-16 |
| 最后更新 | 2026-12-16 |
| 关联文档 | [OpenBase-跨系统多租户迭代计划 v1.1.3](./OpenBase-跨系统多租户迭代计划-v1.1.3.md)（§5.8 P7-01）、[OpenBase-密钥轮换Runbook v1.0.0](../operation/OpenBase-密钥轮换Runbook-v1.0.0.md) |

### 修订历史

| 版本 | 日期 | 修改人 | 修改摘要 |
|---|---|---|---|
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
| RingBot→OpenBase / OpenLLM（对象 2） | 服务端侧由部署参数承载；RingBot 客户端 verify 配置列入交付说明 | RingBot 仓按同模式接入（httpx verify） |
| OpenLLM frontend→backend（对象 3） | 浏览器路径，生产经 nginx 443 终止 | 生产部署复核 |
| 数据库连接明文（对象 5） | 仅预留：方案记录（bolt+s / sslmode=require） | 各仓配置化收口 |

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
| 下游五仓未接入客户端 verify（RingBot 等） | 已列入 P7-01 交付说明与后续任务；enforce 开关仅覆盖 OpenBase 出站面 |
| 数据库明文连接 | 本批次仅预留，P7-02/P7-06 评审时按台账收口 |
