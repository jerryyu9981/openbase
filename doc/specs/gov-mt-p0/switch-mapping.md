# P0 各仓开关映射表

## 1. 文档元信息

| 项目 | 内容 |
|---|---|
| 文档编号 | OB-SPEC-GOV-MT-P0-SWITCH |
| 文档版本 | v1.0.0 |
| 状态 | [Draft] 待六系统会签 |
| 上游 | [P0 契约冻结包](spec.md)、[机器可读契约](contract.json) |
| 创建/更新 | 2026-12-15 |

### 修订历史

| 版本 | 日期 | 修改摘要 |
|---|---|---|
| v1.0.0 | 2026-12-15 | 首版：六系统契约开关到实际配置/代码位置的映射 |

## 2. 说明

- “契约开关”来自 `contract.json.fail_closed`，是跨系统统一语义。
- “实际配置/代码位置”是本仓当前可落地的环境变量或代码分支；没有同名开关的标为“待新增”。
- 兼容期允许“旧路径 + 告警”；收口期必须“目标值 + fail-closed”。

## 3. OpenBase

| 契约开关 | 实际配置/代码位置 | 当前 | 目标 | 迁移动作 |
|---|---|---|---|---|
| `context_token_required` | 待新增 `OPENBASE_CONTEXT_TOKEN_REQUIRED` | 未实现 | true | P1 新增令牌校验中间件 |
| `allow_legacy_headers` | 待新增 `OPENBASE_ALLOW_LEGACY_HEADERS` | true | false | 兼容期告警，收口期删除旧头信任 |
| 租户登录绑定 | `OPENBASE_REQUIRE_TENANT_ON_LOGIN`（[settings.py](file:///d:/Trae%20CN/myproject/Dev/OpenBase/openbase/settings.py#L1529)） | 可配 | true | 生产已强制 |
| 入口租户守卫 | `OPENBASE_ENTRY_TENANT_ENFORCE`（[settings.py](file:///d:/Trae%20CN/myproject/Dev/OpenBase/openbase/settings.py#L1542)） | auto/off/shadow/enforce | enforce | 生产必须 enforce |
| 默认租户兜底 | `OPENBASE_DEFAULT_TENANT_CODE`（[settings.py](file:///d:/Trae%20CN/myproject/Dev/OpenBase/openbase/settings.py#L1534)） | 可配 | 生产禁止 | 生产启动校验 |
| Token 吊销强校验 | `OPENBASE_ENFORCE_TOKEN_VERSION`（[settings.py](file:///d:/Trae%20CN/myproject/Dev/OpenBase/openbase/settings.py#L1097)） | 可配 | true | 保留并扩展到上下文令牌 |

## 4. OpenLLM

| 契约开关 | 实际配置/代码位置 | 当前 | 目标 | 迁移动作 |
|---|---|---|---|---|
| `allow_self_keys` | 待新增 `OPENLLM_ALLOW_SELF_KEYS` | true | false | P2 停发 `sk-openllm-`，只接受 OpenBase JWT |
| `direct_writeback_allowed` | 待新增 `OPENLLM_WRITEBACK_CHANNEL=openbase` | 直连可用 | 仅代理 | 关闭直连写回退 |
| `tenant_headers_enabled` | `OPENMEMORY_TENANT_HEADERS`（[openmemory.py](file:///D:/Trae%20CN/myproject/Dev/OpenLLM/backend/app/edgerouter/adapters/openmemory.py#L181-L205)） | false | true（过渡） | 先开双发，再收口 |
| 组件开关 | `OPENMEMORY_ENABLED`、`OPENRAG_ENABLED`、`DPS_ENABLED`（[config.py](file:///D:/Trae%20CN/myproject/Dev/OpenLLM/backend/app/core/config.py#L419-L436)） | false | 按租户开启 | 开启时必须带作用域 |
| 旁路审计 | 待新增 `OPENLLM_AUDIT_LEGACY_KEYS` | 无 | true | 记录旧 key 调用 |

## 5. DPS

| 契约开关 | 实际配置/代码位置 | 当前 | 目标 | 迁移动作 |
|---|---|---|---|---|
| `tenant_context_required` | `DPS_TENANT_CONTEXT_REQUIRED`（[config.py](file:///D:/Trae%20CN/myproject/Dev/DPS/src/config.py#L507-L523)） | false | true | 生产 fail-fast |
| `binding_mode` | `DPS_BINDING_MODE`（[config.py](file:///D:/Trae%20CN/myproject/Dev/DPS/src/config.py#L157-L159)） | off | warn → enforce | 灰度观察后 enforce |
| `agent_master_write` | 待新增 `DPS_AGENT_MASTER_WRITE=false` | 未限制 | false | overlay 上线后限制主档写 |
| 数据范围 | `DPS_DATA_SCOPE_MODE`（[config.py](file:///D:/Trae%20CN/myproject/Dev/DPS/src/config.py#L186-L195)） | off | warn → enforce | 与 binding 同步灰度 |
| 多租户总开关 | `DPS_MULTI_TENANT_ENABLED`、`DPS_MULTI_TENANT_FAIL_CLOSED` | 可配 | true | 生产必须开启 |

## 6. OpenMemory

| 契约开关 | 实际配置/代码位置 | 当前 | 目标 | 迁移动作 |
|---|---|---|---|---|
| `allow_default_tenant` | `OPENMEMORY_IDENTITY_REQUIRE_TENANT_SCOPE`（[config.py](file:///D:/Trae%20CN/myproject/Dev/OpenMemory/src/openmemory/utils/config.py#L345-L350)） | false | true | 受信来源缺租户头 401，不回落 default |
| 入站身份头强校验 | `OPENMEMORY_IDENTITY_ENFORCE_INBOUND_IDENTITY_HEADERS`（[config.py](file:///D:/Trae%20CN/myproject/Dev/OpenMemory/src/openmemory/utils/config.py#L338-L340)） | false | true | 非受信带头 403 |
| `require_user_id` | 待新增 `OPENMEMORY_REQUIRE_USER_ID` | false | true（用户级） | 用户级记忆缺 `user_id` 401 |
| `patch_agent_scope` | 待新增 `OPENMEMORY_PATCH_AGENT_SCOPE=deny` | 允许 | deny | 禁止 agent 改 owner/supersedes/作用域 |
| 行控强制 | `OPENMEMORY_ROW_SCOPE_ENFORCE`（[config.py](file:///D:/Trae%20CN/myproject/Dev/OpenMemory/src/openmemory/utils/config.py#L386-L392)） | true | true | 保持生产 fail-closed |
| owner 必填 | `OPENMEMORY_ROW_SCOPE_OWNER_REQUIRED` | true | true | 保持 |
| 网关凭据 | `OPENMEMORY_GATEWAY_JWT_SECRET` / `OPENMEMORY_GATEWAY_JWKS_URL`（[config.py](file:///D:/Trae%20CN/myproject/Dev/OpenMemory/src/openmemory/utils/config.py#L633)） | 可配 | 必须 | 生产禁止无凭据启动 |

## 7. OpenRAG

| 契约开关 | 实际配置/代码位置 | 当前 | 目标 | 迁移动作 |
|---|---|---|---|---|
| `tenant_registry_enforce` | `OPENRAG_IDENTITY_TENANT_REGISTRY_ENFORCE`（[settings.py](file:///D:/Trae%20CN/myproject/Dev/OpenRAG/src/openrag/config/settings.py#L373-L379)） | false/observe | true | 生产强制，未登记 403 |
| 租户清单 | `OPENRAG_IDENTITY_TENANT_REGISTRY_CODES`（[settings.py](file:///D:/Trae%20CN/myproject/Dev/OpenRAG/src/openrag/config/settings.py#L365-L371)） | `["default"]` | 实际租户清单 | 与 OpenBase 对账 |
| `agent_scope_required` | 待新增 `OPENRAG_IDENTITY_AGENT_SCOPE_REQUIRED` | false | true | 数据层 `agent_id` 上线后开启 |
| 行控强制 | `OPENRAG_ROW_SCOPE_ENFORCE`（[settings.py](file:///D:/Trae%20CN/myproject/Dev/OpenRAG/src/openrag/config/settings.py#L551)） | 生产默认 | true | 保持 |

## 8. RingBot

| 契约开关 | 实际配置/代码位置 | 当前 | 目标 | 迁移动作 |
|---|---|---|---|---|
| 租户默认值 | `OPENBASE_TENANT_ID`（[config.py](file:///D:/Trae%20CN/myproject/Dev/RingBot/backend/app/integrations/openbase/config.py#L209)） | 默认 `tenant-1` | 仅部署默认，禁止请求级兜底 | 请求上下文缺失时拒绝 |
| 主体解析兜底 | `subject_resolver.py` 的 `default` 回落（[subject_resolver.py](file:///D:/Trae%20CN/myproject/Dev/RingBot/backend/app/services/subject_resolver.py#L18)） | 有 | 无 | 未注册返回 `PERM_SUBJECT_NOT_REGISTERED` |
| 记忆治理租户 | `memory_governance.py` 的 `tenant-1` 默认（[memory_governance.py](file:///D:/Trae%20CN/myproject/Dev/RingBot/backend/app/services/memory_governance.py#L50)） | 有 | 仅部署默认 | 移除请求级兜底 |
| 入站租户 | `FS_INBOUND_TENANT_ID`（[inbound_service.py](file:///D:/Trae%20CN/myproject/Dev/RingBot/backend/app/services/inbound_service.py#L132)） | 默认 `default` | 显式配置 | 生产禁止 default |
| 注册校验 | 待新增 `RINGBOT_REQUIRE_REGISTERED_SUBJECT` | false | true | 写入前 resolve，未注册拒绝 |

## 9. 待新增开关汇总

| 系统 | 待新增 |
|---|---|
| OpenBase | `OPENBASE_CONTEXT_TOKEN_REQUIRED`、`OPENBASE_ALLOW_LEGACY_HEADERS` |
| OpenLLM | `OPENLLM_ALLOW_SELF_KEYS`、`OPENLLM_WRITEBACK_CHANNEL`、`OPENLLM_AUDIT_LEGACY_KEYS` |
| DPS | `DPS_AGENT_MASTER_WRITE` |
| OpenMemory | `OPENMEMORY_REQUIRE_USER_ID`、`OPENMEMORY_PATCH_AGENT_SCOPE` |
| OpenRAG | `OPENRAG_IDENTITY_AGENT_SCOPE_REQUIRED` |
| RingBot | `RINGBOT_REQUIRE_REGISTERED_SUBJECT` |

## 10. 验收

- [ ] 六系统确认本表映射，无遗漏、无同名冲突。
- [ ] 兼容期旧路径有 WARN 与审计，不静默放行。
- [ ] 收口期目标值生效，缺作用域/未注册主体被拒绝。
- [ ] 生产装配校验覆盖“禁止 default/禁止旧头/禁止直连写”。
