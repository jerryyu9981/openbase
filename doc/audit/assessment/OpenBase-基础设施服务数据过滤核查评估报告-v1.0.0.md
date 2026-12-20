# OpenBase 基础设施服务数据过滤核查评估报告

| 文档元信息 | 值 |
|---|---|
| 文档编号 | OB-AUD-ASSESS-FILTER-V380-DOC-v1.0.0 |
| 文档版本 | v1.0.0 |
| 文档状态 | [Draft]（待人工批准） |
| 适用环境 | 联调环境（OpenBase / OpenMemory / OpenRAG / OpenLLM） |
| 作者 | SE-RingBot-Security（安全专项）/ AD-OpenBase-Dev（汇总） |
| 面向读者 | 各上游服务负责人、架构师、审计师 |
| 核查主题 | 基础设施服务数据面是否按「智能体(agent) + 租户(tenant)」双维度过滤 |
| 关联背景 | RingBot v3.8.0 跨仓遗留问题处置（方案 v1.1.0，ENV-380-05 委托列表跨主体泄露闭环后开展的全景核查） |

## 修订历史

| 版本 | 日期 | 修订说明 | 作者 |
|---|---|---|---|
| v1.0.0 | 2026-12-20 | 初稿：四服务数据面过滤矩阵全景核查（OpenBase/OpenMemory/OpenRAG/OpenLLM），缺口清单与处置建议 | AD-OpenBase-Dev |

---

## 1. 背景与范围

ENV-380-05（委托令牌调记忆列表跨主体泄露，探针 total=306）闭环后，为确认「智能体 + 租户」双维过滤在全链路基础设施的一致性，对 OpenBase 网关及三大基础设施服务的数据面开展专项核查。

**核查口径**：
- 「租户维」= `tenant_code`（X-Tenant-ID / X-Org-ID / JWT tenant_code）；
- 「智能体/主体维」= agent 或主体归属键（X-Agent-Id / X-User-ID / owner / subject_id / user_id）；
- 「双过滤」= 查询谓词同时覆盖两维；「单维」= 仅覆盖其一；「无过滤」= 归属字段落列但不参与查询谓词。

**核查方法**：静态代码核查（模型层字段 → 查询谓词 → 身份来源三段链路），关键缺口结论经实读确认；未含动态越权渗透测试（列入后续建议）。

## 2. 总体结论

**租户维已在全部服务贯通；智能体/主体维过滤成熟度不均**——OpenMemory、OpenRAG 双维齐备（OpenRAG 存在观察/强制分段开关），OpenLLM 会话面存在单维过滤与 id 直查缺口，OpenBase 网关自身唯一主数据面（DPS 画像候选）仅租户维。身份协议（协议头六键 + JWT claims）在四服务已统一，缺的是部分数据面把「主体维」用进查询谓词。

## 3. 分服务过滤矩阵

### 3.1 OpenMemory（记忆服务，release/v7.3.0）

| 数据面 | 租户过滤 | 智能体/主体过滤 | 证据 | 状态 |
|---|---|---|---|---|
| 记忆元数据（PG/SQLite） | ✅ 强制：`enforce_scope` 缺域 fail-closed（SCOPE_REQUIRED） | ✅ `owner`=principal.subject_id（user→X-User-ID；agent→X-Agent-Id） | `storage/relational_store.py` L487-532 `_prepare_scope`；`identity/inbound_gate.py` L174-220 | 双维齐备 |
| 委托通道列表 | ✅ | ✅ 委托时强制 `user_id==delegated_subject`（ENV-380-05 收窄）+ TTL `expires_at` 谓词 | `gateway/gateway.py` L210-223；`api/controllers.py` L644-661；`storage/relational_store.py` L1919+ | 双维齐备 |
| recall 检索 | ✅ scope 下推 filters | ✅ owner 锚定 | `api/controllers.py` L437-472；`memory/service.py` L276-303 | 双维齐备 |
| 缓存/向量检索 | ⚠️ 依赖调用方传 scope | ⚠️ 命中后置过滤为主 | `memory/retrieval.py` | 依赖 scope 传递 |
| `list_inactive_memories`（清理） | ✅ | ⚠️ `org_wide=True` 可放宽 owner（维护语义，`allow_global` 显式门控） | `storage/relational_store.py` L1990+ | 有意例外（已门控） |
| 写路径（remember） | ✅ principal 落域 | ✅ owner=subject_id 盖戳 | `api/controllers.py` L340-396 | 双维齐备 |

### 3.2 OpenRAG（知识库服务）

| 数据面 | 租户过滤 | 智能体过滤 | 证据 | 状态 |
|---|---|---|---|---|
| collections 表 | ✅ `tenant_code` | ✅ `agent_id` + `idx_collections_tenant_agent` 复合索引 | `storage/postgres.py` L62-93；`models/collection.py` L53-76 | 双维齐备 |
| documents 表 | ✅ | ✅ 同构双列 + 索引 | `storage/postgres.py` L96-131；`models/document.py` L42-63 | 双维齐备 |
| 集合/文档读端点 | ✅ | ✅ `(tenant_code, agent_id)` 过滤，跨域转 404 | `api/routes/collections.py` L205-264；`api/routes/documents.py` L396-460 | 双维齐备 |
| agent 作用域策略 | ✅ | ⚠️ 分段开关：**观察段 agent_id 仅落列不过滤**；强制段才双维过滤（写路径缺 X-Agent-Id 401） | `api/agent_scope.py` L3-54 | 取决于运行段位 |

### 3.3 OpenBase（网关 + DPS）

| 数据面 | 租户过滤 | 智能体/主体过滤 | 证据 | 状态 |
|---|---|---|---|---|
| DPS 画像候选（`dps_annotation_candidate`） | ✅ 全查询带 `tenant_id`（保存幂等/批次查询） | ❌ 无 agent/主体维（`person_id/profile_id` 仅落列，按 batch 管理口径） | `modules/dps_proxy/candidate_store.py` L39-172 | 租户单维 |
| 代理出站（memory/rag/llm proxy） | ✅ 统一注入 X-Tenant-ID/X-Org-ID | ✅ 统一注入 X-User-ID/X-Agent-Id/X-Subject-ID | `modules/protocol_headers/inject.py` L172-218；`modules/proxy/memory_proxy.py` L76-190 | 身份协议贯通 |
| audit / blocked 事件表 | ✅ `tenant_code` | ✅ `subject_id/subject_type` | `core/models/base.py` L273-308 | 双维齐备 |
| 网关身份解析 | ✅ 仅受信来源采纳 X-Tenant-ID | ✅ 仅受信来源采纳 X-User-Id/X-Agent-Id | `core/deps/auth.py` L502-581 | 采信链受控 |

### 3.4 OpenLLM（LLM 管理服务）

| 数据面 | 租户过滤 | 智能体/主体过滤 | 证据 | 状态 |
|---|---|---|---|---|
| 会话列表 | ❌ **仅按 `user_id` 过滤，无 tenant 谓词** | ✅ user 维 | `services/conversation_service.py` L87-116（实读确认） | **单维缺口** |
| 会话归档/读写 | ❌ `archive_conversation` 按 `conversation_id` **直查无归属校验** | ❌ | `services/conversation_service.py` L118+（实读确认） | **越权风险** |
| 会话创建 | ✅ 持久化 `tenant_id + user_id` 双列 | ✅ | `services/conversation_service.py` L25-61 | 模型齐备、读路径未用满 |
| chat/completions | ✅ API Key → organization_id/team_id 白名单与配额 | ✅ | `api/chat.py` L104-162 | 齐备 |
| 内置 RAG 检索 | ✅ 按 `tenant_id` 过滤 | — | `api/openllm_gateway.py` L224-259 | 租户单维（合理） |
| 身份头协议 | ✅ X-Tenant-ID/X-Org-ID 归一 | ✅ X-User-ID/X-Agent-Id/X-Subject-ID 采信 | `identity/protocol_headers.py` L18-43；`identity/identity_context.py` L190-215 | 协议齐备、数据面未用满 |

## 4. 缺口清单

| 编号 | 级别 | 位置 | 缺口 | 风险 | 建议 |
|---|---|---|---|---|---|
| GAP-1 | P2 | OpenLLM `conversation_service.py` L87-116 / L118+ | `list_conversations` 缺 `tenant_id` 谓词；`archive_conversation` 按 id 直查无归属校验 | 同 org 内跨 user 会话可见；拿到他人会话 id 即可归档/读改（当前实际暴露面受限于 user_id 由网关解析，属纵深防御缺口） | 读路径补 `(tenant_id, user_id)` 双谓词；按 id 操作统一带归属校验（不匹配 → 404）；TDD 补契约用例 |
| GAP-2 | P3 | OpenRAG `api/agent_scope.py` | agent 维过滤取决于观察/强制分段开关；观察段跨智能体集合互见 | 运行段位为观察段时 agent 维虚设 | 核实当前配置段位；切强制段前评估存量集合 agent_id 归属回填（空值行策略） |
| GAP-3 | P3 | OpenBase `dps_proxy/candidate_store.py` | DPS 候选仅租户隔离，无业务主体维 | 管理面数据按批次复核，主体维缺失是否成缺口取决于运营口径 | 与画像运营确认候选可见口径；如需主体维则查询补 `person_id` 谓词 |
| GAP-4 | 观察项 | OpenMemory 历史无主行（owner=""） | 列表泄露已由 ENV-380-05 收窄封堵；其它按 owner 匹配的查询对无主行的可见性语义需持续关注 | 已受控 | 后续新增 owner 匹配查询时按业务主体（user_id）二次收窄的范式扩展 |

**语义说明**：三仓「智能体维」落点存在差异——OpenMemory/OpenRAG 的过滤键是 X-Agent-Id（agent principal owner=agent_id），OpenLLM 会话归属键是 user_id（OpenBase 委托通道的 external_user_id，agent 维度体现为「哪个应用调用」）。若要求全链路统一为「agent 应用 + 租户」双键，OpenLLM 会话表需补 `agent_id` 列——该决策应在上游联调会上裁定后实施。

## 5. 建议与后续处置

1. **GAP-1（P2）优先修复**：OpenLLM 会话面双谓词 + 归属校验，随下一版本排期（一个服务内改动，无跨仓耦合）。
2. **GAP-2 段位确认**：向 OpenRAG 负责人确认 agent 作用域当前段位；如处观察段，制定强制段切换 + 存量回填方案。
3. **GAP-3 口径裁定**：DPS 候选主体维是否纳入，提交联调会裁决。
4. **动态验证补课**：本次为静态核查；建议对四服务补一轮跨租户/跨主体动态越权探针（复用 ENV-380-05 探针手法），结论补录本报告 v1.1.0。
5. **语义统一**：「智能体维」过滤键的统一（agent 应用 vs 终端主体）在跨仓架构层面明确约定，沉淀入各服务架构设计文档。

## 6. 附录：证据索引

| 证据 | 位置 |
|---|---|
| OpenMemory scope 强制与 fail-closed | `OpenMemory/src/openmemory/storage/relational_store.py` L487-532；`identity/inbound_gate.py` L174-220 |
| OpenMemory 委托收窄（ENV-380-05 实施态） | `gateway/gateway.py` L210-223；`api/controllers.py` L644-661 |
| OpenRAG 双列双索引 | `OpenRAG/src/openrag/storage/postgres.py` L62-131；`api/agent_scope.py` L3-54 |
| OpenBase DPS 候选租户谓词 | `OpenBase/openbase/modules/dps_proxy/candidate_store.py` L108-172 |
| OpenBase 出站协议头装配 | `OpenBase/openbase/modules/protocol_headers/inject.py` L172-218 |
| OpenLLM 会话缺口（实读确认） | `OpenLLM/backend/app/services/conversation_service.py` L87-116、L118+ |
| OpenLLM 身份上下文 | `OpenLLM/backend/app/identity/identity_context.py` L190-215；`api/chat.py` L104-162 |
| 前置处置基线 | 《RingBot-跨仓遗留问题解决方案-v3.8.0》v1.1.0（RingBot doc/development/）；OpenMemory commit `127db7d`；OpenBase commit `8b5494a` |
