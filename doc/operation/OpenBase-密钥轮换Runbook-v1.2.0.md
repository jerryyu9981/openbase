# OpenBase 密钥轮换 Runbook（GOV-MT 上下文令牌）

## 1. 文档元信息

| 项目 | 内容 |
|---|---|
| 文档编号 | OB-OPS-CTX-KEY-ROTATION-001 |
| 文档版本 | v1.2.0 |
| 状态 | [Review] 待运维负责人、安全负责人批准 |
| 适用阶段 | P1 信任锚（交付物 OB-BL-10 / P1-05）→ P7-02 生产化扩展 |
| 上游契约 | [P0 契约冻结包](../specs/gov-mt-p0/spec.md) §3.3 验签与重放 |
| 实现参照 | `openbase/modules/auth/context_tokens.py`、`openbase/core/security/jwt_keys.py`、`openbase/modules/auth/token_api.py`、`scripts/verify_secrets_age.py` |
| 编制 | AI（开发会话） |
| 创建/更新 | 2026-12-15（v1.1.0：2026-12-16；v1.2.0：2026-12-17） |

### 修订历史

| 版本 | 日期 | 修改人 | 修改摘要 |
|---|---|---|---|
| v1.0.0 | 2026-12-15 | AI | 首版：RS256 密钥轮换、jti 吊销、JWKS 缓存、故障处置、回退与移交清单 |
| v1.1.0 | 2026-12-16 | AI | P7-02 扩展：新增 §9 吊销演练步骤（用户 JWT / 服务 Key / 上下文令牌 jti + 下游增量同步生效时延验证）与演练记录表；关联《OpenBase-全系统密钥台账 v1.0.0》与 90 天到期检查（verify_secrets_age） |
| v1.2.0 | 2026-12-17 | AI | P7-02 真机演练收口：§4.1 补记「旧 kid 摘除后旧 kid 用户 JWT 同样 fail-closed（重新登录恢复）」实测口径；§7 轮换登记表/演练清单、§9 演练记录表按 [演练记录 v1.0.0](./OpenBase-密钥轮换与吊销演练记录-v1.0.0.md) 首行回填（35 检查项全 PASS：轮换零失败 + 回退 + 主体吊销下游传播 10.6s）；§8 移交清单「测试环境轮换演练」更新 |

## 2. 适用范围与前提

本手册覆盖政务多租户**上下文令牌（ctx-jwt-v1）**体系的密钥轮换、令牌吊销、JWKS 缓存治理与故障处置。普通登录 JWT（HS256/RS256）的轮换见《OpenBase-运维手册》。

前提条件：

1. OpenBase ≥ 本 P1 版本（commit `842aceb`），已启用 RS256 签发材料。
2. 密钥文件为 PEM（PKCS8 私钥 / SubjectPublicKeyInfo 公钥），仅文件挂载，禁止内联私钥。
3. 下游系统（DPS/OpenMemory/OpenRAG/OpenLLM）已按契约实现 JWKS 验签，缓存 5 分钟。
4. 运维可修改 OpenBase 环境变量并重启进程（`OPENBASE_JWT_*` 变更经重启生效）。

## 3. 关键配置与运行时事实

| 配置项 | 默认 | 说明 |
|---|---|---|
| `OPENBASE_JWT_RSA_PRIVATE_KEY_PATH` | 空 | RS256 私钥 PEM 路径；配置即启用非对称签发（fail-closed，生产必配） |
| `OPENBASE_JWT_SIGNING_KID` | 空 | 新签发令牌的 kid；JWKS 以该 kid 发布派生公钥 |
| `OPENBASE_JWT_JWKS_PUBLIC_KEYS` | 空 | 额外公钥登记 JSON `{kid: "<PEM 文本>" 或 "@<文件路径>"}`（双验签过渡期） |
| `OPENBASE_CONTEXT_TOKEN_REQUIRED` | false | true 时 /proxy 强制上下文令牌（缺失/无效 401 契约错误码） |
| `OPENBASE_ALLOW_LEGACY_HEADERS` | true | false 时无令牌请求剥除出站身份头（收口态） |
| `OPENBASE_CONTEXT_TOKEN_TENANT_REGISTRY` | 空 | 逗号分隔租户清单；配置后未登记租户 403 PERM_TENANT_UNKNOWN |
| `OPENBASE_CONTEXT_TOKEN_JTI_CACHE_TTL_SECONDS` | 300 | jti 重放缓存 TTL，契约下限 300s，低于即拒绝启动 |

运行时事实（处置判断依据）：

- 上下文令牌 TTL = 300s，时钟偏移容忍 30s；**验签只接受当前签名 kid**（严格单 kid，历史 kid 不参与上下文令牌验签）。
- jti 重放缓存与吊销封禁为**进程内存态**：缓存容量 5 万条（满员先清过期、再整体清空兜底）；**进程重启后清空**——因令牌 TTL 仅 300s，重启即等价全量吊销完成。
- 本地吊销封禁时长 = TTL 300s + 偏移 30s，覆盖令牌最长剩余寿命。
- JWKS 端点：`GET /.well-known/jwks.json`（公开无鉴权）；私钥材料按 (路径, mtime, 大小) 缓存，**同路径换文件自动失效缓存**，改 kid 需重启。
- 下游 JWKS 缓存 5 分钟（契约值）；吊销传播契约要求最迟 60s（下游经增量拉取）。

## 4. 密钥轮换流程（RS256 双窗口）

### 4.1 轮换窗口选择

- 上下文令牌只接受当前签名 kid：签名 kid 切换后，旧 kid 令牌即验签失败，**最长约 300s（TTL）的在途令牌在下游 401**。选择低峰窗口执行；客户端 SDK 应实现 401 `AUTH_INVALID_TOKEN` 后重新取令牌重试一次。
- JWKS 侧对旧公钥保留发布（`jwt_jwks_public_keys`）仅服务普通 JWT 双验签宽限；上下文令牌不受此影响。
- **旧 kid 摘除后的用户 JWT 语义（2026-12-17 真机演练实测）**：旧 kid 用户令牌与 ctx 令牌同样 fail-closed（401），客户端重新登录即恢复（新 kid 签发）；重叠窗口（附加公钥发布）期间旧 kid 用户令牌不受影响。见[演练记录 v1.0.0](./OpenBase-密钥轮换与吊销演练记录-v1.0.0.md) §3 E2a。

### 4.2 轮换步骤

1. **生成新密钥对**（运维机，不出网、不落日志）：
   ```bash
   openssl genrsa -out ctx-signing-<new-kid>.pem 2048
   openssl rsa -in ctx-signing-<new-kid>.pem -pubout -out ctx-signing-<new-kid>.pub.pem
   ```
   `<new-kid>` 命名建议 `ctx-<年份><序号>`（如 `ctx-2027a`）。
2. **挂载新私钥**：将新私钥 PEM 放入密钥挂载目录（权限 0600），记录路径。
3. **预登记旧公钥**（可选，普通 JWT 宽限用）：`OPENBASE_JWT_JWKS_PUBLIC_KEYS={"<old-kid>":"@/keys/ctx-signing-<old-kid>.pub.pem"}`。
4. **切换签名 kid 并重启**：更新 `OPENBASE_JWT_RSA_PRIVATE_KEY_PATH=<新私钥路径>`、`OPENBASE_JWT_SIGNING_KID=<new-kid>`，重启 OpenBase。
5. **验证发布**：
   ```bash
   curl -s http://<openbase>/.well-known/jwks.json | jq '.keys[].kid'
   # 期望：包含 <new-kid>（及预登记旧 kid，如配置）
   ```
6. **端到端冒烟**：用测试主体签发上下文令牌，向任一下游发起一次调用，期望 200；使用旧 kid 令牌期望 401 `AUTH_INVALID_TOKEN`。
7. **观察期**（≥10 分钟 ≈ 2×JWKS 缓存）：监控 401 `AUTH_INVALID_TOKEN` 计数回落至基线；无异常后进入下一步。
8. **退役旧密钥**：观察期结束且确认无旧 kid 流量后，吊销/下线旧私钥文件（移出挂载目录并按密钥管理制度销毁登记），更新本手册 §7 轮换登记表。

### 4.3 轮换回退

- 切换后 10 分钟内出现大面积 401 且定位为新密钥问题：回改环境变量为旧 kid + 旧私钥路径并重启；旧私钥在观察期结束前**不得销毁**。
- 回退后令牌重新以旧 kid 签发，下游在 JWKS 缓存（≤5 分钟）内恢复。

## 5. 令牌吊销

| 场景 | 手段 | 生效时间 |
|---|---|---|
| 普通用户 JWT 吊销 | `users.token_version` 递增（既有 tvn 机制；生产 `OPENBASE_ENFORCE_TOKEN_VERSION=true`） | 立即（每请求校验） |
| 上下文令牌单枚吊销 | 进程内 `revoke_context_token(jti)`（管理操作；管理端点属 P2 演进项） | 本实例立即；重启前持续 |
| 上下文令牌批量/应急吊销 | 重启进程（jti/吊销缓存为内存态，重启即全量失效）或走 §4 密钥轮换 | 重启完成即生效 |
| 下游传播 | 下游按契约 ≤60s 拉取吊销增量（`GET /api/v1/auth/revocations`，单页上限 `OPENBASE_JWT_REVOCATIONS_PAGE_LIMIT=500`） | ≤60s（契约） |

注意：上下文令牌 TTL 仅 300s，多数"泄露"场景选择**不吊销、等待自然过期**，仅在确认令牌被主动滥用时执行吊销/重启。

## 6. 故障处置

| 症状 | 判定 | 处置 |
|---|---|---|
| 下游 401 `AUTH_INVALID_TOKEN` 激增 | 下游 JWKS 缓存了旧 kid / 时钟漂移 >30s / kid 配错 | 核对下游 JWKS 缓存刷新（≤5min）；校时（NTP）；核对 `OPENBASE_JWT_SIGNING_KID` 与 JWKS 发布一致 |
| 401 `AUTH_TOKEN_REPLAYED` 误伤 | 前置层重试导致同 jti 二次投递 | 排查重试层：401 后须**重新签发**令牌再重试，禁止原令牌重放 |
| 401 `AUTH_MISSING_TOKEN` 激增 | 调用方未接入令牌签发，或 `CONTEXT_TOKEN_REQUIRED` 先于调用方改造开启 | 回退 `OPENBASE_CONTEXT_TOKEN_REQUIRED=false`（兼容态），推进调用方接入后再开启 |
| 403 `PERM_TENANT_UNKNOWN` 激增 | 注册表清单与实际租户漂移 | 更新 `OPENBASE_CONTEXT_TOKEN_TENANT_REGISTRY` 并重启 |
| 403 `PERM_CLAIM_MISMATCH` 激增 | 调用方仍以旧头拼接身份（与 claims 不一致） | 调用方改为仅携带令牌；过渡期可临时 `ALLOW_LEGACY_HEADERS=true`（生产禁止组合，见 §7） |
| 启动即失败：双通道组合拒绝 | 生产下 `REQUIRED=true` 且 `ALLOW_LEGACY_HEADERS=true` | 按门禁提示改为 `ALLOW_LEGACY_HEADERS=false`（这是预期 fail-fast，不是故障） |
| jti 缓存高水位 | QPS×TTL 接近 5 万条 | 容量评估（默认满员自动清理解兜底）；必要时重启窗口错峰，长期方案为分布式缓存（P2 演进项） |
| JWKS 端点不可达 | 下游验签整体失败 | 检查 OpenBase 存活与 `/.well-known/jwks.json`；下游按契约 fail-closed 拒绝，恢复后缓存自动收敛 |

## 7. 生产开关矩阵与轮换登记表

生产组合约束（启动门禁）：`CONTEXT_TOKEN_REQUIRED=true` 时**必须** `ALLOW_LEGACY_HEADERS=false`；`ALLOW_LEGACY_HEADERS=true` 仅允许兼容期且非生产。

| 阶段 | REQUIRED | ALLOW_LEGACY_HEADERS | 说明 |
|---|---|---|---|
| 兼容期（当前默认） | false | true | 旧路径告警并存，不阻断 |
| 灰度期 | true（按租户灰度） | false | 强制令牌；legacy 通道关闭 |
| 收口期（目标） | true | false | 全量 fail-closed |

**密钥轮换登记表**（每次轮换追加一行）：

| 日期 | 旧 kid | 新 kid | 观察期起止 | 旧私钥处置 | 操作人 |
|---|---|---|---|---|---|
| 2026-12-17（演练） | ob-ctx-2026b | ob-ctx-2027a | 06:00~06:06（重叠窗口全程零失败） | 演练后即退役（隔离材料，销毁） | AI（开发会话，用户批准） |

### 演练记录（P1-05 退出条件：演练一次轮换）

- [x] 在测试环境完成一次完整轮换（§4.2 步骤 1~8）——2026-12-17 本机真机（[演练记录 v1.0.0](./OpenBase-密钥轮换与吊销演练记录-v1.0.0.md) §3）
- [x] JWKS 发布含新 kid、旧 kid 令牌 401、下游 5 分钟内恢复——实测 B1/B2/B3/C1/C3（旧 kid 下线后 401 fail-closed；轮换期间调用零失败）
- [x] 回退演练一次（§4.3）——实测 D1~D3（回退后 JWKS 双 kid、调用恢复、在途新 kid 令牌不受影响）
- [x] 登记表补记首行——见上表

## 8. 运维移交清单

| 项 | 状态 | 说明 |
|---|---|---|
| 本 Runbook 评审批准 | 待批 | 运维负责人、安全负责人 |
| 生产密钥挂载目录与权限（0600）核查 | 待执行 | 私钥禁止入 git/日志/备份明文 |
| 环境变量清单入库（密码库/配置中心） | 待执行 | `OPENBASE_JWT_*`、`OPENBASE_CONTEXT_TOKEN_*` |
| 监控告警接入 | 待执行 | 401/403 契约错误码计数、JWKS 可用性、jti 缓存水位 |
| 测试环境轮换演练 | 已完成 | 2026-12-17 本机真机演练（§7 演练清单全勾；记录见 [演练记录 v1.0.0](./OpenBase-密钥轮换与吊销演练记录-v1.0.0.md)） |
| 下游四仓 JWKS 对接确认 | 待执行 | 缓存 5min、fail-closed 验签、401 重签重试语义 |
| 管理端点演进登记 | 已登记 | jti 吊销/吊销查询管理 API → P2 演进项 |

## 9. 吊销演练（P7-02 扩展）

> 90 天轮换周期与到期检查见《OpenBase-全系统密钥台账 v1.0.2》§5（`scripts/verify_secrets_age.py`）；本节定义吊销专项演练步骤，支撑 P7 验收「密钥轮换、吊销、恢复均有演练记录」。

### 9.1 演练场景与通过标准

| # | 场景 | 步骤 | 通过标准 |
|---|---|---|---|
| D1 | 用户 JWT 吊销 | 测试用户取令牌 → 调用 200 → `token_version` 递增 → 原令牌再调 | 401 `AUTH_INVALID_TOKEN`（立即生效） |
| D2 | 服务 Key 吊销 | 签发 ob_k_ → 调用 200 → 管理端吊销 → 原 Key 再调 | 401（即时；吊销增量 API 可查到该 Key） |
| D3 | 上下文令牌 jti 吊销 | 签发上下文令牌 → 调用 200 → `revoke_context_token(jti)` → 同 jti 重放 | 401 `AUTH_TOKEN_REPLAYED`（本实例立即） |
| D4 | 下游增量同步时延 | D2 吊销后轮询下游（OpenLLM/DPS）验证 | 下游在 ≤60s 内 401（契约） |
| D5 | 轮换恢复（回退） | §4.3 回退流程执行一次 | 下游 JWKS 缓存窗口内恢复 200 |

### 9.2 演练记录表（每次演练追加一行）

| 日期 | 环境 | 场景（D1~D5） | 结果 | 生效时延实测 | 操作人 |
|---|---|---|---|---|---|
| 2026-12-17 | 本机真机（OpenBase 8443 + OpenLLM 8445，TLS/mTLS） | D1 主体吊销 / D2 服务 Key 吊销 / D4 下游增量同步 / §4.3 回退（D5） | 全部 PASS（35 检查项 0 FAIL） | D1=150ms（OpenBase 即时）；D2=84ms（即时）；D4=10.6s（≤60s 契约）；回退=JWKS 缓存窗口内恢复 | AI（开发会话，用户批准） |

> D3（ctx 令牌单枚 jti 吊销）未演练：`revoke_context_token` 为进程内管理操作，管理端点属 P2 演进项未接线；应急口径（进程重启即等价全量吊销）见 §5。下游传播观测统一走 ctx-jwt-v1 通道（`subject_revoked` 对全部 RS256 令牌生效），详见[演练记录 v1.0.0](./OpenBase-密钥轮换与吊销演练记录-v1.0.0.md) §4。

### 9.3 演练前置与回退

- 前置：测试环境（生产禁止演练）；演练主体/Key 均为受控临时凭据，演练后清理并登记。
- 回退：D1~D4 均为吊销操作（不可"撤销"），失败即修复重跑；D5 回退失败按 §6 故障处置表排查。
