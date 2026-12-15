# 政务多租户鉴权传输契约（P0 冻结包）

## 1. 文档元信息

| 项目 | 内容 |
|---|---|
| 文档编号 | OB-SPEC-GOV-MT-P0-001 |
| 文档版本 | v1.0.4 |
| 状态 | [Approved]（2026-12-15 项目负责人批准，P0-07 关闭） |
| 适用阶段 | P0 契约冻结 → P1~P4 实施输入 |
| 上游计划 | [OpenBase-跨系统多租户迭代计划 v1.1.0](../../planning/OpenBase-跨系统多租户迭代计划-v1.1.0.md) |
| 关联方案 | [OpenBase-政务多租户解决方案 v1.3.0](../../design/OpenBase-政务多租户解决方案-v1.3.0.md) |
| 编制 | AI（架构设计会话） |
| 创建/更新 | 2026-12-15 |

### 修订历史

| 版本 | 日期 | 修改摘要 |
|---|---|---|
| v1.0.0 | 2026-12-15 | 首版：上下文令牌、作用域键、错误码、fail-closed 开关、主体映射建议、版本与契约版本 |
| v1.0.1 | 2026-12-15 | 按用户裁定更新 §7：外部自然人必须注册平台账号；`subject_ref` 采用 `<org_code>:<手机号>`；号码变更保留历史、新号码新键；跨租户默认不关联；新增未注册主体错误码 |
| v1.0.2 | 2026-12-15 | P0 收口：新增各仓开关映射表与注册/绑定流程引用，补齐验收项 |
| v1.0.3 | 2026-12-15 | 生成 P0 评审与签字记录，明确“通过（有条件）”与待人工签字项 |
| v1.0.4 | 2026-12-15 | 项目负责人批准执行，P0-07 关闭，状态 [Draft]→[Approved] |

## 2. 目的与冻结范围

本契约冻结六系统共同依赖的最小集合：

1. 上下文令牌的 claims、签名、有效期、受众与重放防护；
2. 租户/智能体/用户/会话作用域键及其在各系统的落列；
3. 统一错误码与 401/403/404 语义；
4. fail-closed 开关契约名与目标默认值；
5. 外部自然人 `user_id` 与 `subject_ref ↔ person_id` 建议口径；
6. 契约版本与六仓版本矩阵的对应关系。

不在本契约内：各系统内部实现、数据库细节、界面与业务规则。

## 3. 上下文令牌

### 3.1 令牌形态

- 类型：JWT（JWS，`alg=RS256` 或 `ES256`，由 OpenBase 统一签发）。
- Header：`alg`、`typ=JWT`、`kid`。
- 签发方：OpenBase 唯一签发；其他系统只验签。
- 传输：`Authorization: Bearer <token>`；不得放 URL、Cookie 或日志。
- 有效期：`exp - iat = 300s`；允许时钟偏移 30s。
- 受众：`aud` 必填，按目标系统取值，不得使用通配。

### 3.2 Claims

| Claim | 类型 | 必填 | 说明 |
|---|---|---|---|
| `iss` | string | 是 | 固定 `openbase` |
| `sub` | string | 是 | 执行主体（用户或智能体 principal） |
| `aud` | string/array | 是 | `dps` / `openmemory` / `openrag` / `openllm` |
| `tenant_code` | string | 是 | 租户隔离键 |
| `agent_id` | string | 智能体调用必填 | 执行智能体 |
| `user_id` | string | 用户级数据必填 | 平台可校验的自然人 principal |
| `subject_ref` | string | 用户级数据必填 | 租户内稳定数据归属键（见 §7） |
| `session_id` | string | 用户级记忆必填 | 会话键 |
| `scope` | array[string] | 是 | `resource:action` 最小权限集 |
| `delegated` | boolean | 否 | 是否委托调用 |
| `jti` | string | 是 | 令牌唯一标识，防重放 |
| `iat` | number | 是 | 签发时间（epoch 秒） |
| `exp` | number | 是 | 过期时间（epoch 秒） |
| `contract_version` | string | 是 | 固定 `ctx-jwt-v1` |

### 3.3 验签与重放

1. 下游用 JWKS 验签，校验 `iss/aud/exp/iat/kid`；失败统一 401。
2. `jti` 进入短 TTL 重放缓存（≥ 令牌 TTL）；重复 `jti` 返回 401。
3. JWKS 缓存 5 分钟；密钥轮换保留双 `kid` 重叠窗口。
4. 吊销列表 TTL ≤ 60s；吊销后最迟 60s 生效。
5. claims 与请求头不一致 → 403，不以头覆盖 claims。

### 3.4 受众与最小权限

| 目标 | `aud` | 典型 scope |
|---|---|---|
| DPS | `dps` | `portrait:read`、`portrait:write`、`annotation:review` |
| OpenMemory | `openmemory` | `memory:read`、`memory:write`、`memory:forget` |
| OpenRAG | `openrag` | `collection:read`、`collection:write`、`retrieve:query` |
| OpenLLM | `openllm` | `model:invoke`、`context:assemble` |

## 4. 作用域键

| 键 | 语义 | 必填场景 |
|---|---|---|
| `tenant_code` | 租户/数据主权边界 | 所有数据访问 |
| `agent_id` | 执行智能体 | 智能体调用、agent 私有层 |
| `user_id` | 平台自然人 principal | 用户级数据；智能体独立调用可为空 |
| `subject_ref` | 租户内稳定数据归属键 | 用户级记忆、画像候选、图实体 |
| `session_id` | 会话 | 用户级记忆、对话证据 |
| `turn_id` | 单轮对话 | 冲突裁决、审计 |

**落列映射**：

| 系统 | 租户列 | 智能体列 | 用户/主体列 |
|---|---|---|---|
| OpenRAG | `tenant_code` | 目标新增 `agent_id` | `subject_ref` 入 metadata |
| OpenMemory | `tenant_code` | `agent_id` | `owner` + `user_id` + `subject_ref`（metadata） |
| DPS | `tenant_id`（语义等同 `tenant_code`） | 目标 overlay `agent_id` | `person_id` + binding |
| OpenBase | `tenants.code` | `users.subject_type=agent` | `users.id` + `subject_ref` 映射 |

## 5. 错误码

统一响应：`{code, message, detail, request_id}`。

| HTTP | code | 场景 |
|---|---|---|
| 401 | `AUTH_MISSING_TOKEN` | 未携带令牌 |
| 401 | `AUTH_INVALID_TOKEN` | 签名/格式无效 |
| 401 | `AUTH_TOKEN_EXPIRED` | 已过期 |
| 401 | `AUTH_TOKEN_REPLAYED` | `jti` 重放 |
| 401 | `AUTH_AUDIENCE_MISMATCH` | `aud` 不匹配 |
| 401 | `AUTH_MISSING_SCOPE` | 缺租户/主体/智能体/会话作用域 |
| 403 | `PERM_CLAIM_MISMATCH` | claims 与请求头不一致 |
| 403 | `PERM_TENANT_MISMATCH` | 跨租户访问 |
| 403 | `PERM_TENANT_UNKNOWN` | 租户未登记 |
| 403 | `PERM_AGENT_MISMATCH` | 跨智能体访问 |
| 403 | `PERM_SUBJECT_NOT_REGISTERED` | 外部自然人未注册平台账号 |
| 403 | `PERM_SCOPE_DENIED` | scope 不足 |
| 403 | `PERM_MASTER_WRITE_DENIED` | 智能体默认写主档 |
| 403 | `PERM_IMMUTABLE_FIELD` | PATCH 改 owner/supersedes/作用域 |
| 403 | `PERM_WRITE_PATH_FORBIDDEN` | 绕过 OpenBase 直连写 |
| 404 | `BIZ_RESOURCE_NOT_FOUND` | 跨作用域资源，不泄露存在性 |

**语义规则**：认证失败用 401；已认证但越权用 403；跨作用域资源用 404。

## 6. fail-closed 开关契约

> 契约名到各仓实际配置/代码位置的映射见 [switch-mapping.md](switch-mapping.md)。

> 以下为**契约名**；落地时映射到各仓现有配置项，不要求变量名逐字一致。

| 系统 | 契约开关 | 当前 | 目标 | 缺失作用域行为 |
|---|---|---|---|---|
| OpenBase | `context_token_required` | false | true | 401 |
| OpenBase | `allow_legacy_headers` | true | false | 403 |
| OpenLLM | `allow_self_keys` | true | false | 401 |
| OpenLLM | `direct_writeback_allowed` | true | false | 403 |
| OpenLLM | `tenant_headers_enabled` | false | true（过渡） | 拒绝组件调用 |
| DPS | `tenant_context_required` | false | true | 401/403 |
| DPS | `binding_mode` | off | warn → enforce | 403 |
| DPS | `agent_master_write` | 未限制 | false | 403 |
| OpenMemory | `allow_default_tenant` | true | false | 401 |
| OpenMemory | `require_user_id` | false | true（用户级） | 401 |
| OpenMemory | `patch_agent_scope` | 允许 | 禁止 | 403 |
| OpenRAG | `tenant_registry_enforce` | observe | true | 403 |
| OpenRAG | `agent_scope_required` | false | true | 401/403 |

## 7. 主体映射（已裁定）

### 7.1 问题

RingBot 以“规范化来电号码”作为数据归属键，但平台 `X-User-ID` 要求是可校验自然人主体；若允许无账号市民直接写入记忆/画像，数据归属与责任主体都会悬空。

### 7.2 裁定结果

| 概念 | 裁定 | 说明 |
|---|---|---|
| `X-User-ID` | 用户级数据必填 | 必须是已注册的平台自然人 principal |
| `subject_ref` | `<org_code>:<normalized_phone>` | 租户内稳定数据归属键；不授予登录能力，但必须绑定已注册账号 |
| DPS `person_id` | 由 `subject_ref` 创建并绑定 | 通过 `subject_person_binding` 维护 |
| 平台 `users` | 外部自然人必须注册 | 未注册主体不得写入记忆/画像/图数据 |

### 7.3 决策记录

| 编号 | 事项 | 结论 | 影响 |
|---|---|---|---|
| Q1 | 外部自然人是否允许无平台账号 | **必须注册平台账号** | 注册/开通流程纳入 P0-05b 与 P5 |
| Q2 | `subject_ref` 命名空间 | **`<org_code>:<normalized_phone>`** | 各仓统一解析，不使用租户码前缀 |
| Q3 | 号码变更/复用 | **保留历史，新号码新键** | 合并/拆分走 person binding，不改写历史 |
| Q4 | 跨租户自然人关联 | **默认不允许** | 需显式授权并审计 |

### 7.4 落地要求

1. 入驻或首次联系前完成平台账号注册与 `subject_ref` 绑定；未注册返回 `PERM_SUBJECT_NOT_REGISTERED`。
2. `subject_ref` 与 `user_id` 一对一绑定；号码变更生成新 `subject_ref`，旧键保留。
3. 跨租户关联必须显式授权并留审计；默认不合并。
4. 注册与账号开通流程纳入 P0-05b；RingBot 在首次写入记忆/画像前完成。详见 [registration-flow.md](registration-flow.md)。

## 8. 版本与契约版本

| 仓库 | 当前 | 兼容期 | 收口期 | 功能期 |
|---|---|---|---|---|
| OpenBase | 1.8.0 | 1.9.0 | 2.0.0 | 2.1.0 |
| OpenLLM | 2.19.1 | 2.20.0 | 3.0.0 | 3.1.0 |
| DPS | 2.20.3 | 2.21.0 | 3.0.0 | 3.1.0 |
| OpenMemory | 7.3.2 | 7.4.0 | 8.0.0 | 8.1.0 |
| OpenRAG | 1.9.5 | 1.10.0 | 2.0.0（如需） | 2.1.0 |
| RingBot | 3.6.0 | 3.7.0 | 3.7.x | 3.8.0/3.9.0 |

- `contract_version = ctx-jwt-v1`
- `scope_version = scope-v1`
- 各仓健康端点必须返回 `version` 与 `contract_version`。
- 消费方声明最低 `contract_version`；不匹配拒绝启动。

## 9. 六系统会签

> 评审结论与签字栏见 [signoff.md](signoff.md)；本节为会签摘要。

| 系统 | 会签人 | 结论 | 日期 |
|---|---|---|---|
| OpenBase | 待签 | 待定 | - |
| OpenLLM | 待签 | 待定 | - |
| DPS | 待签 | 待定 | - |
| OpenMemory | 待签 | 待定 | - |
| OpenRAG | 待签 | 待定 | - |
| RingBot | 待签 | 待定 | - |

## 10. 验收标准

- [ ] 六系统对 claims、`aud`、TTL、作用域键、错误码无歧义。
- [ ] `contract.json` 可被各仓测试读取并校验。
- [ ] Token Schema 能拒绝缺字段、错 `aud`、过期与重放令牌。
- [ ] fail-closed 开关契约名与各仓映射表确认。
- [ ] 外部自然人注册与 `subject_ref` 绑定流程已裁定并纳入实施。
- [ ] 各仓开关映射表评审通过，无同名冲突与遗漏。
- [ ] 注册/绑定/换号/跨租户用例可执行。
- [ ] 版本矩阵与契约版本写入各仓发布检查。
