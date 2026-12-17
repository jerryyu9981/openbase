# OpenBase 密钥轮换与吊销演练记录（P7-02）

## 1. 文档元信息

| 项目 | 内容 |
|---|---|
| 文档编号 | OB-OPS-CTX-KEY-DRILL-001 |
| 文档版本 | v1.0.0 |
| 状态 | [Approved]（AI 编码助手执行，用户批准的本机真机演练） |
| 适用阶段 | P7-02 密钥治理（待办 ②轮换演练 / ③吊销演练） |
| 执行依据 | [OpenBase-密钥轮换Runbook v1.2.0](./OpenBase-密钥轮换Runbook-v1.2.0.md) §4.2 / §4.3 / §9 |
| 关联文档 | [OpenBase-全系统密钥台账 v1.0.2](./OpenBase-全系统密钥台账-v1.0.2.md)、[OpenBase-服务间mTLS实施方案 v1.2.1](../design/OpenBase-服务间mTLS实施方案-v1.2.1.md)、[OpenBase-P0缺口与P7生产化待办清单 v1.4.0](../planning/OpenBase-P0缺口与P7生产化待办清单-v1.4.0.md)、[OpenBase-Vault/KMS托管评估 v1.0.0](./OpenBase-Vault-KMS托管评估-v1.0.0.md) |
| 证据文件 | [key-rotation-revocation-drill-2026-12-17.json](../test/evidence/p7-keys/key-rotation-revocation-drill-2026-12-17.json)（35 检查项，35 PASS / 0 FAIL） |
| 编制 | AI（开发会话） |
| 演练日期 | 2026-12-17 |

### 修订历史

| 版本 | 日期 | 修改人 | 修改摘要 |
|---|---|---|---|
| v1.0.0 | 2026-12-17 | AI | 首版：②轮换演练（双 kid 重叠窗口→旧 kid 下线，轮换期间调用零失败）+ §4.3 回退演练 + ③吊销演练（服务 Key 即时 401 / 主体吊销即时 401 / 下游传播 10.6s 实测）；缺口整改登记（OpenLLM v2.20.1 吊销同步 mTLS 注入） |

---

## 2. 演练环境

| 项 | 值 |
|---|---|
| 模式 | 本机真机演练（同机隔离端口；演练在临时目录材料上进行，仓内 `data/keys/jwt-rsa-private.pem` 与现役 kid `ob-ctx-2026b` 未变动） |
| OpenBase | `https://127.0.0.1:8443`（服务端 TLS；DB=共享 PG 192.168.0.151，真实 DB 模式；上游 TLS 三件套注入） |
| OpenLLM | `https://127.0.0.1:8445`（`--ssl-cert-reqs 2` 强制客户端证书；JWKS 经 mTLS 拉取；DB=演练隔离 SQLite） |
| 旧 kid / 新 kid | `ob-ctx-2026b`（复用仓内现役 RS256 材料）→ `ob-ctx-2027a`（演练新生成 RSA2048） |
| 双 kid 重叠 | `OPENBASE_JWT_JWKS_PUBLIC_KEYS={"ob-ctx-2026b":"@<旧公钥路径>"}` |
| OpenLLM 演练参数 | JWKS 缓存 TTL=10s（契约 300s，演练收敛加速）；吊销同步间隔 10s（契约上限 60s）+ 后台同步线程 |
| 观测链路 | OpenBase `llm-proxy`（jwt 模式，出站签发 ctx-jwt-v1）→ OpenLLM `/openllm/v1/models`（`get_gateway_identity` → RS256/JWKS 验签 → 主体映射 → 主体状态判定）；OpenLLM 直连观测经 mTLS 客户端证书 |

## 3. 场景 ②：RS256 双 kid 重叠窗口轮换（Runbook §4.2 / §4.3）

**kid 序列**：A（旧 kid 签发）→ B（新 kid 签发 + 旧 kid 公钥重叠发布）→ C（旧 kid 摘除）→ D（回退演练）→ E（正式启用新 kid + 旧私钥退役）。

| 编号 | 验证内容 | 结果 |
|---|---|---|
| A1 | 基线 JWKS 仅含旧 kid `ob-ctx-2026b` | PASS |
| A2 | ctx 真链路（llm-proxy jwt 模式，旧 kid 签发）×3 | PASS 200×3 |
| A3 | OpenLLM 直连旧 kid ctx 令牌（mTLS） | PASS 200 |
| B1 | 切换后 JWKS 双 kid（`ob-ctx-2027a` + `ob-ctx-2026b` 重叠窗口） | PASS |
| B2 | **新 kid 签发 + OpenLLM 未知 kid 强制刷新 JWKS** ×3 —— 轮换期间调用零失败 | PASS 200×3 |
| B3 | 重叠窗口内旧 kid 在途 ctx 令牌仍验签通过（零失败语义） | PASS 200 |
| C1 | 旧 kid 摘除后 JWKS 仅含新 kid | PASS |
| C2b | 重登后新 kid 令牌调用正常 | PASS 200 |
| C3 | **旧 kid 下线后旧 kid ctx 令牌 fail-closed 401**（收敛 0.1s，含 JWKS 缓存 10s 演练参数） | PASS 401 |
| D1-D3 | **回退演练（§4.3）**：回退后 JWKS 双 kid、调用恢复 200、回退期新 kid 在途令牌不受影响 | PASS ×3 |
| E1-E4 | 正式启用新 kid：JWKS 单 kid、调用 200、旧私钥移出挂载目录（退役登记）、退役后调用仍 200 | PASS ×4 |

**退出条件达成**：轮换期间（A→B→C 全程）所有新签发令牌调用零失败；重叠窗口保证在途旧 kid 令牌零中断；旧 kid 下线后 fail-closed。

**实测安全语义（实测背书，写入 Runbook §4.1 口径）**：旧 kid 从 JWKS 摘除后，旧 kid **用户 JWT** 同样 fail-closed（E2a：`/me` 401）——客户端按 401 重新登录取新 kid 令牌即恢复；重叠窗口（附加公钥发布）期间旧 kid 用户令牌不受影响。

## 4. 场景 ③：吊销演练（Runbook §9 D1/D2/D4）

| 编号 | 场景 | 步骤 | 结果 | 生效时延实测 |
|---|---|---|---|---|
| F1a-c | D2 服务 Key 吊销 | 签发 ob_k_ → 调用 `/revocations` 200 → DELETE 吊销 → 原 Key 再调 | PASS 401（即时） | 84ms |
| F2b | D1 主体吊销（OpenBase 侧） | 演练主体停用（status=0 → suspended）→ 原令牌 `/me` | PASS 401（即时） | 150ms |
| F2c | 吊销主体出站链路 | 吊销后 llm-proxy 调用 | PASS 401 | 即时 |
| F3 | **D4 下游吊销增量同步传播** | 主体停用后轮询 OpenLLM（ctx 通道，`subject_revoked` 判定） | PASS 401 | **10.6s**（同步间隔 10s；契约 ≤60s，验收 ≤5min） |
| F4 | 增量快照可见性 | 翻页遍历 `/api/v1/auth/revocations` | PASS | 快照 `sub=140 status=suspended` |

**退出条件达成**：主体吊销后 OpenBase 即时 401，下游（OpenLLM）10.6s 内 401（远低于 60s 契约与 5 分钟验收线），吊销增量快照可查询、可定位主体。

**未演练场景登记**：Runbook §9 D3（ctx 令牌单枚 jti 吊销）——`revoke_context_token` 为进程内管理操作，管理端点属 P2 演进项未接线，本演练未覆盖（进程重启即等价全量吊销的应急口径已在 Runbook §5 登记可用）。

## 5. 演练发现的缺口与整改

| 缺口 | 影响 | 整改 | 状态 |
|---|---|---|---|
| OpenLLM `_sync_revocations`（吊销增量拉取）未注入 P7-01 的 mTLS SSLContext（`_fetch_jwks` 已注入，吊销同步遗漏） | 对 https OpenBase 持续 `CERTIFICATE_VERIFY_FAILED` → 吊销快照永不更新 → **主体吊销无法传播下游** | OpenLLM v2.20.1：与 `_fetch_jwks` 同一 verify 装配口径（`upstream_ssl_context()`），TDD 2 用例（配置注入 / 未配置零变化），security 相关 46 用例全绿 | ✅ 已修复 |
| 演练环境 `.env` 覆写 `OPENBASE_JWT_AUDIENCE=openllm`（P2-02 ctx 联调遗产）导致 OpenBase 用户令牌（aud=openbase-api）直连 OpenLLM 验签 aud 不匹配 | 仅演练环境观测口径问题；两仓默认值一致（openbase-api），生产不受影响 | 演练观测统一走 ctx-jwt-v1 通道（服务间契约凭据，`subject_revoked` 对全部 RS256 令牌生效）；已在本记录 §2 口径登记 | ✅ 口径澄清 |

## 6. 结论与登记

- **P7-02 ②（真实轮换演练）退出条件达成**：双 kid 重叠窗口轮换全程调用零失败；旧 kid 下线 fail-closed；§4.3 回退演练通过；旧私钥退役登记。
- **P7-02 ③（吊销演练）退出条件达成**：主体吊销 ≤5 分钟全链路生效（实测 10.6s，OpenBase 即时 + 下游增量同步 10.6s）；服务 Key 吊销即时 401；吊销增量快照可查。
- 演练在隔离材料上进行：仓内现役 kid `ob-ctx-2026b` 与 `data/keys/jwt-rsa-private.pem` 未变动；正式 90 天轮换按 Runbook §4.2 在生产窗口执行。演练用新 kid 材料（ob-ctx-2027a）演练结束后销毁。
- Runbook §7 轮换登记表与 §9 演练记录表已补记首行（见 Runbook v1.2.0）。
