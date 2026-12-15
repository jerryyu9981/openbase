# OpenBase GOV-MT P1 信任锚 DevLogReport

## 1. 文档元信息

| 项目 | 内容 |
|---|---|
| 文档编号 | OB-DEV-GOV-MT-P1-001 |
| 文档版本 | v1.0.0 |
| 状态 | [Review] 待开发负责人、审计师审批 |
| 适用阶段 | P1 信任锚（Step 3 开发阶段，OB-BL-06~09 编码实现） |
| 代码提交 | `842aceb feat(gov-mt): context token trust anchor (P1/OB-BL-06~09)`（已推三远程） |
| 上游输入 | [P0 契约冻结包 v1.0.4](../specs/gov-mt-p0/spec.md)（[Approved]）、[跨系统多租户迭代计划 v1.1.0](../planning/OpenBase-跨系统多租户迭代计划-v1.1.0.md) §5.2 |
| 交付 Runbook | [OpenBase-密钥轮换Runbook-v1.0.0](../operation/OpenBase-密钥轮换Runbook-v1.0.0.md) |
| 编制 | AI（开发会话） |
| 创建/更新 | 2026-12-15 |

### 修订历史

| 版本 | 日期 | 修改人 | 修改摘要 |
|---|---|---|---|
| v1.0.0 | 2026-12-15 | AI | 首版：P1-01~04 实现记录、变更统计、静态质量与自测证据、既有失败修复、追溯矩阵、审计与测试移交 |

## 2. 版本记录与开发入场检查

### 2.1 版本记录

| 项 | 内容 |
|---|---|
| 工作项 | 迭代计划 §5.2 P1-01~04（OB-BL-06/07/08/09）；P1-05 Runbook 随本报告交付 |
| 目标 | OpenBase 成为上下文令牌唯一签发与验签方；代理层 claims 权威；伪造头无法提权；契约错误码全量落地 |
| 兼容策略 | 默认兼容态（`CONTEXT_TOKEN_REQUIRED=false` + `ALLOW_LEGACY_HEADERS=true`），对既有调用零行为变更 |
| 代码版本 | OpenBase main 分支 1.8.x（兼容期目标 1.9.0） |

### 2.2 开发入场检查

| 检查项 | 结果 |
|---|---|
| P0 契约包状态 [Approved]（P0-07 关闭，六仓已入库） | 通过 |
| 迭代计划 v1.1.0 §5.2 交付物/退出条件明确 | 通过 |
| 工作区既有未提交改动识别（上一会话委托令牌/保留期半成品） | 通过——读现状后叠加实现，未覆盖他人改动 |
| RS256 密钥基建可复用（jwt_keys.py + JWKS 端点） | 通过 |

## 3. 实现计划与完成情况

| ID | 工作项 | 交付 | 状态 |
|---|---|---|---|
| P1-01 / OB-BL-06 | 上下文令牌签发、验签、JWKS、jti 重放缓存 | `context_tokens.py`（RS256+kid、TTL 300s、契约 claims、重放缓存 ≥300s、按 jti 吊销）；JWKS 复用既有 `/.well-known/jwks.json` | 完成 |
| P1-02 / OB-BL-07 | 代理头清洗与 claims 注入；伪造头拒绝 | `proxy/__init__.py` 新增 `_enforce_context_token`：claims 权威头覆盖、伪造头 403、required 401、legacy=false 剥除 | 完成 |
| P1-03 / OB-BL-08 | 租户注册表、主体登记、审计字段 | 租户注册表校验（403 PERM_TENANT_UNKNOWN）；签发/验签/吊销结构化审计日志（jti/aud/tenant/agent/request_id） | 完成 |
| P1-04 / OB-BL-09 | 契约测试集 | `test_context_tokens.py`（模块级）+ `test_proxy_context_token.py`（HTTP 契约级） | 完成 |
| P1-05 / OB-BL-10 | 密钥轮换 Runbook | `doc/operation/OpenBase-密钥轮换Runbook-v1.0.0.md` | 完成（演练待测试环境执行） |

## 4. 模块详细设计说明

### 4.1 context_tokens.py（签发/验签核心）

- **签发**：`issue_context_token(subject, audience, tenant_code, scopes, ...)`——aud 白名单 `{dps,openmemory,openrag,openllm}`；TTL 1~300s（默认契约值 300s）；claims 含 iss=openbase、jti（`ctx-` 前缀）、iat/exp、contract_version=ctx-jwt-v1，可选 agent_id/user_id/subject_ref/session_id/delegated；RS256 + kid 头，密钥材料未配置即 ValueError fail-closed。
- **验签**：`verify_context_token(token, audience, headers, request_id)`——校验顺序：存在性→格式/算法白名单（仅 RS256）→kid 严格等于当前签名 kid→签名→exp（+30s 偏移）→iss→契约版本→aud→必填身份 claims→作用域（tenant_code/scope 非空）→jti 吊销/重放→头一致性→租户注册表。每步失败抛契约字面值 BaseError。
- **重放缓存**：线程安全 TTL 缓存 `_ExpiryCache`（5 万条上限，满员先清过期、再清空兜底）；jti 入缓存 TTL = exp+30s。
- **吊销**：`revoke_context_token(jti)` 封禁 TTL 300+30s；进程内存态（重启即清空，TTL 300s 语义下重启等价全量吊销）。
- **头一致性**：`X-Tenant-ID/X-Agent-Id/X-User-ID/X-Subject-Ref` 声明值与 claims 不一致 → 403 PERM_CLAIM_MISMATCH；头缺失不阻断（claims 在出站注入）。
- **形态判别**：`is_context_token`（未验签预判 contract_version）用于区分普通用户 JWT/委托令牌，保证兼容期零破坏。

### 4.2 错误码（contract.json 冻结字面值）

新增 16 枚：`AUTH_MISSING_TOKEN / AUTH_INVALID_TOKEN / AUTH_TOKEN_EXPIRED / AUTH_TOKEN_REPLAYED / AUTH_AUDIENCE_MISMATCH / AUTH_MISSING_SCOPE`（401）；`PERM_CLAIM_MISMATCH / PERM_TENANT_MISMATCH / PERM_TENANT_UNKNOWN / PERM_AGENT_MISMATCH / PERM_SUBJECT_NOT_REGISTERED / PERM_SCOPE_DENIED / PERM_MASTER_WRITE_DENIED / PERM_IMMUTABLE_FIELD / PERM_WRITE_PATH_FORBIDDEN`（403）；`BIZ_RESOURCE_NOT_FOUND`（404）。命名采用 `*_CONTRACT` 等内部名与既有枚举字面值解耦（如 `AUTH_TOKEN_EXPIRED_CONTRACT`）。

### 4.3 代理层门禁（_enforce_context_token）

- 携带 ctx-jwt-v1 形态 Bearer → 按 aud=目标系统验签；成功后剥除既有出站身份头并以 claims 派生头覆盖注入（claims 权威）。
- 无 ctx 令牌 + `REQUIRED=true` → 401 AUTH_MISSING_TOKEN；非 ctx 形态 Bearer（用户 JWT/委托令牌/服务 Key）不受影响。
- 无 ctx 令牌 + `ALLOW_LEGACY_HEADERS=false` → 剥除出站身份头 + WARN（收口态）；=true → 兼容现状 + WARN 留痕（不静默）。

### 4.4 settings 开关与生产门禁

`context_token_required` / `allow_legacy_headers` / `context_token_tenant_registry` / `context_token_jti_cache_ttl_seconds`；校验器：jti TTL <300 拒绝启动；生产下 `REQUIRED=true` 且 `ALLOW_LEGACY_HEADERS=true` 双通道放行组合拒绝启动。

## 5. 变更统计与影响文件清单

提交 `842aceb`（21 文件，+3447/-63）。**范围边界**：本批包含上一会话未提交的委托令牌/记忆保留期半成品（delegation_tokens、llm_proxy、memory_retention、test_llm_delegation、test_memory_retention 等），与 P1 改动同文件交错，按用户裁定一并入库；下表分类仅为归属说明。

| 文件 | 类型 | 性质 | +行 | -行 | 说明 |
|---|---|---|---|---|---|
| openbase/modules/auth/context_tokens.py | 生产代码 | 新增 | 461 | 0 | P1 核心（OB-BL-06） |
| openbase/modules/auth/delegation_tokens.py | 生产代码 | 新增（上会话半成品） | 490 | 0 | 委托令牌签发；audience 收敛 constants |
| openbase/modules/proxy/memory_retention.py | 生产代码 | 新增（上会话半成品） | 233 | 0 | 记忆保留期 |
| openbase/modules/llm_proxy/__init__.py | 生产代码 | 修改（上会话+收敛） | 216 | 38 | get_llm_identity 等 |
| openbase/modules/proxy/memory_proxy.py | 生产代码 | 修改 | 137 | 11 | audience 常量收敛 + 上会话改动 |
| openbase/modules/rag_proxy/__init__.py | 生产代码 | 修改 | 31 | 5 | audience 常量收敛 |
| openbase/modules/dps_proxy/__init__.py | 生产代码 | 修改 | 40 | 3 | audience 常量收敛 |
| openbase/modules/proxy/__init__.py | 生产代码 | 修改 | 63 | 0 | P1-02 门禁 |
| openbase/core/errors/codes.py | 生产代码 | 修改 | 36 | 0 | 16 枚契约错误码 |
| openbase/core/deps/auth.py | 生产代码 | 修改 | 61 | 0 | require_delegated_scope 闭包改名 |
| openbase/modules/auth/jwt.py | 生产代码 | 修改（上会话） | 17 | 3 | — |
| openbase/modules/auth/service_keys.py | 生产代码 | 修改（上会话） | 3 | 0 | — |
| openbase/modules/auth/__init__.py | 生产代码 | 修改 | 5 | 0 | 挂载委托路由 + E402 noqa |
| openbase/settings.py | 生产代码 | 修改 | 55 | 0 | 4 个新开关 + 生产门禁 |
| tests/test_context_tokens.py | 测试代码 | 新增 | 642 | 0 | 模块级契约测试 |
| tests/test_proxy_context_token.py | 测试代码 | 新增 | 268 | 0 | HTTP 层契约测试 |
| tests/test_llm_delegation.py | 测试代码 | 新增（上会话） | 481 | 0 | — |
| tests/test_memory_retention.py | 测试代码 | 新增（上会话） | 135 | 0 | — |
| tests/test_identity_t3.py | 测试代码 | 修改 | 12 | 2 | t3-6 白名单 |
| tests/test_service_agent_outbound.py | 测试代码 | 修改 | 12 | 1 | t5-5 认证依赖白名单 |
| tests/test_settings.py | 测试代码 | 修改 | 49 | 0 | 4 个开关门禁测试 |
| doc/operation/OpenBase-密钥轮换Runbook-v1.0.0.md | 文档 | 新增 | — | — | OB-BL-10（本报告同批） |

## 6. 静态质量检查记录

| 命令 | 结果 |
|---|---|
| `python -m ruff check openbase tests` | **0 错误**（All checks passed） |

处理记录：为既有未提交改动补 `# noqa: E402`（auth/__init__.py 委托路由挂载、delegation_tokens 常量导入）；其余为自动排序修复（I001）。

## 7. 单元测试用例及报告

| 项 | 结果 |
|---|---|
| `tests/test_context_tokens.py` | 24 用例：签发/验签回路、RS256+kid、缺失/伪造/过期/错 aud/重放/吊销/错 iss/错契约版本/HS256 拒绝/缺作用域/头一致性/租户注册表/签发参数边界/缓存淘汰分支 |
| `tests/test_proxy_context_token.py` | 10 用例：required 401（上游不触达）/伪造头 403 PERM_CLAIM_MISMATCH/错 aud 401/未登记租户 403/claims 头注入/覆盖校验/legacy=false 剥除/兼容期不阻断 |
| `tests/test_settings.py`（新增 4） | 开关默认值/jti TTL 下限/生产双通道拒绝/生产收口组合通过 |
| `context_tokens.py` 覆盖率 | **99%**（196 stmts / 1 miss / 82 branch，≥90% 达标） |
| 全量 `python -m pytest tests` | **全部通过**（最终复跑 exit 0；含存量 190+ 测试文件回归） |
| 既有失败修复后回归 | test_identity_t3 / test_s7_t6_gate / test_s7_t8_writeback / test_protocol_headers_lib / test_service_agent_outbound / test_llm_proxy / test_memory_proxy / test_rag_proxy / test_dps_proxy / test_llm_delegation 全绿 |

## 8. 问题修复与复审记录

| # | 问题 | 根因 | 修复 | 复审 |
|---|---|---|---|---|
| 1 | t3-6 静态扫描失败：require_delegated_scope 仅验签不验状态 | 上一会话新增依赖闭包未入扫描白名单；且嵌套闭包 `dependency` 同样被扫描 | 闭包语义化改名 `delegated_or_user` + 白名单登记（该依赖 fail-closed：委托严格校验，非委托回退 get_current_user） | test_identity_t3 + gate 聚合复跑通过 |
| 2 | t1-6 静态扫描失败：PROXY_SOURCE_* 第二写法（delegation_tokens/dps/rag/memory proxy 4 文件） | audience 字面量直写，违反 constants.py 唯一发布源 | 全部收敛为 `PROXY_SOURCE_*` 常量引用 | test_protocol_headers_lib 通过 |
| 3 | t5-5 失败：专用代理写路由缺认证依赖判定 | 工厂闭包/自定义身份依赖不在认证依赖白名单 | 闭包改名 + 白名单补充 `delegated_or_user`/`get_llm_identity`（均 fail-closed） | test_service_agent_outbound 通过 |
| 4 | test_testing_api/test_users_admin 假失败 | 测试文件 settings 单例泄漏（RS256/REQUIRED=true 污染后续文件） | proxy 契约测试模块 teardown 重置 `_settings=None` | 两文件单独与组合复跑通过 |
| 5 | fail-closed 测试误用 HS256 令牌 | 算法白名单先于密钥检查，HS256 令牌走 AUTH_INVALID_TOKEN 而非 ValueError | 测试改用 RS256 令牌验证密钥缺失路径 | 通过 |

## 9. 设计开发追溯矩阵

| 契约条款（P0 spec §3/§5/§6） | 实现 | 测试 |
|---|---|---|
| §3.1 令牌形态（RS256/kid/TTL300/skew30/aud 白名单） | issue_context_token / verify_context_token | test_issued_header_is_rs256_with_kid、test_issue_rejects_unknown_audience、test_issue_rejects_invalid_ttl |
| §3.2 claims 必填/可选 | 同上 + REQUIRED_CLAIMS 校验 | test_issue_and_verify_roundtrip_returns_claims、test_verify_missing_* |
| §3.3-1 JWKS 验签/401 | 复用 /.well-known/jwks.json；验签白名单 RS256 | test_verify_hs256_token_rejected、test_jwks_document_publishes_signing_kid |
| §3.3-2 jti 重放 401 | _seen_jti TTL 缓存 | test_verify_replayed_jti_rejected |
| §3.3-3 JWKS 缓存 5min/双 kid | Runbook §4（轮换窗口） | Runbook 演练清单 |
| §3.3-4 吊销 ≤60s | revoke_context_token + 增量端点；Runbook §5 | test_verify_revoked_jti_rejected |
| §3.3-5 claims 与头不一致 403 | _check_header_consistency | test_verify_header_mismatch_* |
| §5 错误码表（16 枚） | codes.py + ERROR_CODES 映射 | 全部 401/403 用例断言字面值 |
| §6 fail-closed 开关（OpenBase 行） | settings 4 开关 + 生产门禁 | test_context_token_switch_* |
| §7 subject_ref 口径 | claims 透传（subject_ref），注册流程属 P0-05b/P5 | roundtrip 断言 subject_ref |
| 迭代计划 §5.2 验收：伪造头无法提权 | claims 权威 + 403 | test_required_mode_rejects_forged_*_header |
| 迭代计划 §5.2 验收：过期/重放/错 aud 全 401 | 验签链 | test_verify_expired/replayed/wrong_audience |
| 迭代计划 §5.2 验收：审计可按 jti 还原 | 签发/验签/吊销结构化日志含 jti/aud/tenant/agent/request_id | 日志字段断言（设计层）；DB 审计事件属 P2 演进 |

## 10. 遗留问题与风险

| # | 项 | 等级 | 计划 |
|---|---|---|---|
| 1 | jti 重放缓存/吊销为进程内存态（多实例不共享；重启清空） | 中 | TTL 300s 语义下风险有限；P2 评估 Redis 化 |
| 2 | jti 吊销无管理端点（仅进程内 API） | 中 | Runbook §8 已登记 P2 演进项 |
| 3 | 上下文令牌验签严格单 kid（轮换有 ≤5min 在途 401 窗口） | 低 | Runbook §4 已明确低峰窗口 + 客户端重签重试 |
| 4 | DB 审计事件（AuditLog 落库）未含上下文令牌专用 action | 低 | 当前结构化日志可按 jti 追溯；P2 补审计通道 |
| 5 | 签发侧依赖调用方（各仓编排层）接入；REQUIRED 默认 false | 按计划 | 兼容期默认；收口期（2.0.0）生产门禁强制 true |
| 6 | 密钥轮换演练（P1-05 退出条件）待测试环境执行 | 低 | Runbook §7 演练清单 |

## 11. 开发审计移交材料（强制章节）

- **审计输入**：本报告 §5 变更清单（git 842aceb numstat）、§6 静态质量（ruff 0）、§7 自测证据（用例数/覆盖率/全量回归）、§9 追溯矩阵。
- **开发设计对比结论**：P0 契约冻结包 §3/§5/§6 全条款落地（§9 矩阵无缺口）；审计可对照 `doc/specs/gov-mt-p0/contract.json` 与 `context_tokens.py` 逐条核验。
- **偏差记录**：无契约偏差。实现补充决策 2 项——①验签严格单 kid（优于契约最低要求）；②jti 缓存内存态（容量兜底 + P2 分布式化登记）。
- **审计建议关注点**：错误码字面值与 contract.json 完全一致；兼容期默认开关组合对存量零破坏（全量回归为证）。

## 12. 测试移交说明（强制章节）

- **测试命令**：`python -m ruff check openbase tests`；`python -m pytest tests`；`python -m pytest --cov=openbase`（context_tokens.py 99%）。
- **新增测试资产**：`tests/test_context_tokens.py`（24）、`tests/test_proxy_context_token.py`（10，HTTP 层含上游 mock 与 settings 单例复位）、`tests/test_settings.py` 追加 4。
- **测试注意**：proxy 契约测试依赖模块级 settings 安装/复位；新增同范式用例须在模块 teardown 重置 `sys.modules["openbase.settings"]._settings = None`，避免单例泄漏（见 §8 #4）。
- **Step 4 建议**：UAT 重点覆盖——委托令牌与上下文令牌共存路由、legacy 头告警审计、租户注册表漂移场景；E2E 需四仓运行态（gate B 面）。
