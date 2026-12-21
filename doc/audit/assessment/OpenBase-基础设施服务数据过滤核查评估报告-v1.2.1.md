# OpenBase 基础设施服务数据过滤核查评估报告

| 文档元信息 | 值 |
|---|---|
| 文档编号 | OB-AUD-ASSESS-FILTER-V380-DOC-v1.0.0 |
| 文档版本 | v1.2.1 |
| 文档状态 | [Draft]（待人工批准） |
| 适用环境 | 联调环境（OpenBase / OpenMemory / OpenRAG / OpenLLM / DPS / RingBot） |
| 作者 | SE-RingBot-Security（安全专项）/ AD-OpenBase-Dev（汇总） |
| 面向读者 | 各上游服务负责人、架构师、审计师 |
| 核查主题 | 基础设施服务数据面「智能体 + 租户」双维过滤全景核查与三层归属模型必要性评估 |
| 关联背景 | RingBot v3.8.0 跨仓遗留问题处置（方案 v1.1.0，ENV-380-05 委托列表跨主体泄露闭环后开展的全景核查） |

## 修订历史

| 版本 | 日期 | 修订说明 | 作者 |
|---|---|---|---|
| v1.0.0 | 2026-12-20 | 初稿：四服务数据面过滤矩阵全景核查（OpenBase/OpenMemory/OpenRAG/OpenLLM），缺口清单与处置建议 | AD-OpenBase-Dev |
| v1.1.0 | 2026-12-20 | 增补三层归属模型分析（§5）：业务模型澄清「智能体内分租户、租户内分用户」→ 按数据性质推导隔离键 → 修正后必要性矩阵；原改造目标「完全双过滤」修正为分级目标；处置路线按修正结论更新（§6） | AD-OpenBase-Dev |
| v1.1.1 | 2026-12-20 | 增补 §6.1 OpenMemory 历史无主行（真孤儿）清理方案：M1 预检结论（可回填 0 / 真孤儿 18 行测试残留）→ 软删优先处置方案（清单/步骤/验证/批准门禁）与 M4 收紧口径修正；M2b 复合值归一另行批准 | AD-OpenBase-Dev |
| v1.2.0 | 2026-12-21 | 增补 §7 六系统动态越权探针结论（核定报告 §5 统一验收第 3 项 / §6 序 6 补课闭环）：真实 HTTP 动态探针 32 项全过零越权发现（OpenMemory 委托收窄正向闭环 / OpenBase 伪造头 403 fail-closed + audience 错位 403 / OpenLLM 会话跨用户列表·详情·归档·软删全 404 / OpenRAG 强制段跨 agent 404·缺 agent 401 / DPS 缺租户 401·跨租户 retry 404 / RingBot 跨 org 列表 0 条·读·写 404）；§6 序 6 标记完成；探针残留登记与实例重启前置记录 | AD-OpenBase-Dev |
| v1.2.1 | 2026-12-21 | §7.4 探针残留清理执行完成（快照→清理→复查三步，evidence 留档）：OpenMemory 4 条 probe-w 记忆软删（active=0，M3 范式保留软删行，仅触碰 user_id LIKE probe-w-% 精确范围）/ OpenLLM 4 条探针会话 + 8 个探针用户硬删（tool_calls/tool_call_chains/conversation_messages 三张下游消息表同步清空）/ OpenRAG 4 个 probe-t-* 探针集合硬删；复查残留=0 + owner 空值 active=0 保持（M3/M2b/M4 收口状态不回退）+ OpenMemory active 总量 625（含联调链路自然写入，范围外未触碰） | AD-OpenBase-Dev |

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

**v1.1.0 增补结论（三层归属模型，§5）**：按「智能体内分租户、租户内分用户」业务模型，双维隔离必要性应按数据性质分级——内容数据 (tenant, subject) 硬必要、知识资产 (tenant, agent) 硬必要、配置/运营数据 tenant 单维即正确；「完全双过滤」修正为分级目标。最深层的必要性不在谓词数量，而在归属主键的唯一性（OpenMemory owner 三态漂移是历次泄露的根因土壤）。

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
| GAP-4 | 观察项 | OpenMemory 历史无主行（owner=""） | 列表泄露已由 ENV-380-05 收窄封堵；其它按 owner 匹配的查询对无主行的可见性语义需持续关注 | 已受控 | 后续新增 owner 匹配查询时按业务主体（user_id）二次收窄的范式扩展；存量清理方案见 §6.1 |
| GAP-5 | 架构级（v1.1.0 新增） | OpenMemory owner 归属主键 | owner 语义随请求形态漂移（agent principal → owner=agent_id；user/委托 → owner/user_id=subject；历史链 → owner="" 三态并存） | 归属主键不唯一导致每次新增调用形态都可能重开同类缺口（ENV-380-05 根因土壤） | 归属主键统一为 `(tenant_code, subject_id)`，agent 身份仅入 audit/六键不作过滤键；历史无主行一次性归属迁移（约定书 §4，M1 预检已完成） |

## 5. 三层归属模型与双维隔离必要性评估（v1.1.0 增补）

### 5.1 业务模型澄清：智能体系统的三级归属

基础设施服务作为智能体系统支撑存在，**每个智能体内分租户、租户内分用户**——数据归属是三级链：

```
智能体 Agent（应用边界）→ 租户 Tenant（数据主权边界）→ 主体 Subject（个人隐私边界）
```

| 层级 | 边界语义 | 隔离回答的问题 |
|---|---|---|
| **L1 Agent** | 应用边界 | A 智能体的数据资产能否流向 B 智能体？（服务/产品边界 + 横向爆破半径） |
| **L2 Tenant** | 数据主权边界 | 租户甲的数据能否流向租户乙？（合规硬边界——政务场景下司法局数据不得跨租户） |
| **L3 Subject** | 个人隐私边界 | 同一租户内，主体 A 的个人数据能否被主体 B 看到？（个保法硬边界） |

**推论**：「双维隔离」不是一个统一公式——每一类数据的隔离键落在哪两层，由该数据的**归属性质**决定，而非全量套用同一对键。

### 5.2 按数据类型推导归属主键

#### 5.2.1 用户内容数据（记忆、会话、画像）→ 隔离键 = (Tenant, Subject)，Agent 维是执行通道而非归属者

- RingBot 实证：语音链路写入的记忆归属**主体**（person/电话号码/outbound_id），ringbot agent 是写入通道。ENV-380-05 泄露的正是「主体维」缺失——委托通道一拿到就能读全租户任意主体的记忆。
- **Subject 维必要性（硬）**：记忆/会话/画像是个人信息（对话内容、偏好、行为轨迹）。同租户内主体 B 不应看到主体 A 的记忆——个人信息保护法最小必要原则，不是可选优化。委托令牌语义「以该主体身份行动，可见集合不得超出该主体自身」（ENV-380-05 收窄原则）即此层的落地。
- **Tenant 维必要性（硬）**：数据主权。记忆含政务业务对话——跨租户流动即数据出境。
- **Agent 维的争议点（需产品决策）**：多智能体共享同一 OpenMemory 时存在两个选择——**记忆跨智能体隔离**（agent 维入键：安全半径小，但同用户跨智能体记忆互不可见）与**跨智能体共享**（agent 维仅审计标注：统一用户画像语义）。现状 OpenMemory owner 语义（= 当次 principal，user 或 agent 二选一）是**混合模式**：agent 直写 → owner=agent_id；委托代写 → owner/user_id=subject；历史链 → owner=""。**归属主键已事实上按请求形态漂移**——这正是 owner="" 无主行与 user_id 归属行并存、委托列表泄露的深层根因。建议：记忆归属主键统一为 `(tenant_code, subject_id)`，agent 身份写入 audit/六键（metadata 已含 agent_id），**不作为过滤键**；三种调用形态（agent 直写/用户直写/委托代写）落库归属一致，读路径过滤键唯一。

#### 5.2.2 知识库资产 → 隔离键 = (Tenant, Agent)，Subject 维不适用

- 知识库是**智能体的配置资产**：智能体的知识库服务其租户下全部用户——租户内跨用户共享是业务需要（政务智能体的知识政策对所有来访者一致），subject 维切分反而破坏语义。
- Tenant 维：硬边界（OpenRAG 已达成）。Agent 维：产品边界——不同智能体的知识资产独立运营。OpenRAG 模型/索引/读路径已就位，仅差强制段切换（先回填归属）。

#### 5.2.3 会话/对话（LLM）→ 隔离键 = (Tenant, Subject)，应用维度待裁定

- 会话内容敏感级同记忆（完整对话原文），subject 维必要性硬；tenant 维谓词缺失（GAP-1）在此模型下**必要性升级为高**——会话是最易被「拿到 id 直查」利用的数据。
- 应用（agent）维：与 5.2.1 同类争议——若统一为「智能体内分租户分用户」，会话应归属 (agent 应用, tenant, user)，OpenLLM 需补 agent_id 列（跨仓架构裁定后实施；OpenBase 出站 X-Agent-Id 已具备，透传零成本）。

#### 5.2.4 运营/管理数据（DPS 候选、标注）→ 隔离键 = Tenant，主体维豁免

复核工作台的运营视角按批次审，主体维无流程语义；租户维已隔离。

#### 5.2.5 平台配置资源（LLM 密钥/模型/白名单）→ 隔离键 = Tenant

租户内共享资源，agent 维切分无安全增益、管理成本倍增——豁免。

### 5.3 修正后必要性矩阵

| 数据面 | 正确隔离键 | 现状 | 缺口与必要性 |
|---|---|---|---|
| OpenMemory 记忆 | (tenant, **subject**)，agent 仅审计 | (tenant, owner) 已双维 fail-closed；owner 主键随请求形态漂移（agent_id / subject / 空串三态并存） | **架构级必要性：高**——归属主键统一为 subject_id（GAP-5，ENV-380-05 根治），历史无主行一次性归属迁移 |
| OpenRAG 集合/文档 | (tenant, **agent**) | 模型就位，观察段虚设 | **必要性：高**——切强制段（先回填归属）；subject 维豁免（语义正确） |
| OpenLLM 会话 | (tenant, **subject** [+应用]) | GAP-1：列表缺 tenant 谓词 + id 直查无校验 | **必要性：高**——最易被利用的内容面，低成本修复；应用维待裁定 |
| OpenLLM 配置/密钥 | (tenant) | ✅ | **豁免**（正确设计，加 agent 维是负改造） |
| OpenBase DPS 候选 | (tenant) | ✅ | **豁免**（运营语义，除非运营确认需按主体查看候选） |
| OpenBase audit/blocked | (tenant, subject) | ✅ | 已达标 |

### 5.4 结论

1. 「智能体内分租户、租户内分用户」的模型下，双维隔离**按数据性质分三类**：内容数据 = (tenant, subject) 硬必要（合规边界）；知识资产 = (tenant, agent) 硬必要（产品边界）；配置/运营数据 = tenant 单维正确（加 agent 维是负改造）。
2. **最深层的必要性不在谓词数量，而在归属主键的唯一性**：OpenMemory 三态 owner 漂移是历次泄露的根因土壤；「统一归属主键 + 过滤键唯一 + agent 只入审计」应作为跨仓架构约定沉淀，否则每次新增调用形态都会重新打开同类缺口。
3. 改造优先序：GAP-1（OpenLLM 会话，立即）→ OpenRAG 强制段（先回填后切段）→ OpenMemory 归属主键统一（架构级，需一次性数据迁移方案）→ 两处豁免登记。

## 6. 建议与后续处置（按 v1.1.0 修正结论更新）

| 序 | 项 | 必要性 | 成本 | 时序建议 |
|---|---|---|---|---|
| 1 | OpenLLM 会话双谓词 + 归属校验（GAP-1） | 高 | 低（无迁移） | **立即排期**：单仓 TDD，无跨仓耦合 |
| 2 | OpenRAG 强制段切换（GAP-2） | 高 | 低-中（含回填） | 先存量 `agent_id` 归属盘点回填 → 再切段 → 切段后跨 agent 404 回归（顺序错会造成「知识库突然查不到」） |
| 3 | OpenMemory 归属主键统一（GAP-5） | 高（架构级） | 中（含历史无主行一次性迁移） | 跨仓架构约定先行（已产出约定书 v1.0.0 + M1 预检报告 v1.0.0，见 §6.1）；孤儿清理按 §6.1 方案执行 |
| 4 | OpenLLM agent_id 列（5.2.3 应用维） | 中 | 中（迁移+回填） | 待跨仓语义裁定（联调会）后实施 |
| 5 | DPS 候选 / LLM 配置面豁免 | — | — | 登记豁免理由（§5.2.4/§5.2.5），不做改造 |
| 6 | 动态越权探针补课 | 配套 | 低 | ✅ **已完成（v1.2.0 §7）**：改造完成后一轮真实 HTTP 动态验证（复用 ENV-380-05 探针手法，扩展六系统），结论已补录本报告 |

### 6.1 OpenMemory 历史无主行（真孤儿）清理方案（v1.1.1 增补）

> 来源：《OpenMemory-记忆归属主键迁移预检报告》v1.0.0（约定书 §4-M1 只读探查产物，2026-12-20）。

**M1 预检结论**：`memory_metadata` 全表 3,861 行；owner 空值 18 行（active 9）/ owner NULL 0；**可回填清单为空**（owner 空 18 行 user_id 亦全空——现行 `effective_owner()` 盖戳链已不再产生该形态，M2 回填在联调环境空转）；真孤儿 18 行全部为 `default` 租户 2026-08-30 ~ 2026-09-13 联调窗口测试残留（咖啡偏好测试 / v7.1 部署验证 / e2e-dual-mem 探针等，9 active / 9 已软删）。

**处置方案（软删优先）**：

| 步骤 | 动作 | 要点 |
|---|---|---|
| S1 备份 | 执行前对 18 行做快照导出（全列 JSON 落盘 `doc/audit/verification/evidence/`） | 保留完整可回溯副本 |
| S2 软删 | `UPDATE memory_metadata SET is_active=false, updated_at=now() WHERE id IN (<18 id 清单>) AND (owner='' OR owner IS NULL)` | **幂等**（重跑零变化）；id 清单 + owner 空值条件双保险防误伤；**推荐软删而非物理删除**（保留审计可追溯，与既有软删口径一致） |
| S3 复查 | `SELECT count(*) FROM memory_metadata WHERE (owner='' OR owner IS NULL) AND is_active` → **必须 = 0** | owner 空值在 active 集清零；已软删历史行保留原样（审计口径） |
| S4 验证 | 列表/召回探针复核 + 委托收窄回归（ENV-380-05 断言不回退） | 与 M5 验证合跑 |
| S5 登记 | 处置结果写入迁移变更记录（预检报告升版或 DevLogReport） | 含执行时间/影响行数/复查证据 |

**批准门禁**：S2 执行前须人工批准 18 行 id 清单（预检报告附录 B）。**物理清理为备选**，仅在联调环境数据保留策略明确要求时采用，且须在 S1 快照留存后执行。

**M4 收紧口径修正**：owner 禁空守卫（约定书 A5）针对 **active 写路径**；已软删历史行保留原 owner="" 值不作回写——即「active 集 owner 空值 = 0」为收紧前置条件，而非全表清零。

**范围边界**：本方案仅覆盖真孤儿 18 行（M3）；M2b owner 值形态归一（复合值污染 223 行 `{tenant}_{subject}` 形态 + 测试残留主体 `user-1` 3,034 行）**另行批准**——复合值校正需先确认 `179fc89c-c76b-47e7-a0b1-9659d03de663` 等主体映射关系，测试残留处置需联调环境数据保留口径确认。**生产库执行前须重跑 M1 探查**（生产形态可能与联调环境不同）。

## 7. 六系统动态越权探针结论（v1.2.0 增补）

> 核定报告 §5 统一验收第 3 项（评估报告 §6 序 6 补课）。执行日期 2026-12-21；探针手法复用 ENV-380-05（单主体委托令牌读他主体须收窄）并扩展至六系统；探针前置：OpenBase(8000)/DPS(8030)/OpenRAG(8010)/RingBot(8088) 四实例重启加载 12-20/12-21 全部改造代码（OpenMemory 8020 为 M5 重启在线实例，OpenLLM 8001 进程晚于 GAP-1 提交）。

### 7.1 总体结论

**六系统 32 项真实 HTTP 动态探针全部通过（32 PASS / 0 FAIL / 0 SKIP），零越权发现**——六系统路线（①OpenLLM / ②OpenRAG / ③RingBot / ④OpenMemory / ⑤DPS / ⑥OpenBase）全部改造项在联调实例动态验证下均达到设计隔离语义，静态核查（§3/§4）与动态行为一致。

### 7.2 探针矩阵与结果

| 编号 | 系统 | 探针 | 预期 | 结果 |
|---|---|---|---|---|
| P1-a~d | OpenMemory（经 OpenBase 网关端到端） | 委托令牌列表收窄（主体 S1/S2）+ 正向闭环（委托写入 → 本人可见 / 他主体委托读不可见） | 列表 user_id 恒等于委托主体；跨主体零泄露 | ✅（P1-b 历史无主行经严格域谓词 fail-closed 排除，安全方向） |
| P2 | OpenMemory | 委托列表 user_id 纯净性（OB-1 断复合值） | 无 `tenant_*_*` 复合值 | ✅ |
| P3 | OpenBase 网关 | 不受信来源伪造五身份头（X-Tenant-ID/X-User-ID/X-Org-ID/X-Agent-Id/X-Subject-ID） | 头不被采信 | ✅ 403 `PERM_UNTRUSTED_IDENTITY_HEADER`（显式拒绝，强于静默不采信——OB-4 联合实证） |
| P4 | OpenBase 网关 | llm-audience 委托令牌调 memory-proxy 面（audience 错位） | 401/403 | ✅ 403 `PERM_FORBIDDEN delegation audience mismatch` |
| P5-a~f | OpenLLM | 同租户双用户：A 建会话 → B 列表/详情/归档/软删 → A 自读 | B 全面不可见（GAP-1/6） | ✅（B 列表不含 A 会话；get/archive/delete 全 404 不泄露；owner 200 正常） |
| P6-a~e | OpenRAG | 强制段：agent-1 建集合 → agent-2 读/列表 → agent-1 自读；缺 X-Agent-Id 写 | 跨 agent 404（GAP-10）；缺 agent 401（GAP-11） | ✅（404 不泄露 + `AUTH_AGENT_ID_MISSING` 401 门禁） |
| P7-a~c | DPS | 缺租户上下文任务列表；租户 A 上下文列表归属；tenant-B 上下文 retry tenant-A 任务 | 缺域 fail-closed；列表按上下文租户收窄；跨租户 404（GAP-7） | ✅（缺租户 401 / 列表 7 行全为 tenant-001 / 跨租户 retry 404 不泄露） |
| P8-a~d | RingBot | 非 global 主体列表（org_default）；跨 org 主体（重签 org_ids 受控令牌）列表/读/写 org_default 画像 | 跨 org 三探针全 404/0 条（GAP-8/9） | ✅（列表 0 条 / 读 404 / 写 404，不泄露存在性） |

### 7.3 归因与探针方法学说明

1. **P1-b 委托列表 total=0**：基线 5 行为 owner=136 且 tenant=null 的历史行；委托通道严格域谓词将其排除——收窄方向安全（fail-closed），非泄露。正向闭环（P1-d）证明新写入数据委托收窄语义正确。
2. **P3-0 之外两轮失败归因均为探针方法学而非系统缺陷**：① DPS 首轮 403「组织不存在/无权限」系探针未按 platform.organization 注册口径传组织码 + `/api/v1` 路径不在资源解析器覆盖内（生产口径为 `/api/v2`）；② RingBot 首轮 200 系探针主体误选 admin（global 直通是设计语义），改用非 global 主体（step4_user 模板重签受控令牌）后三探针全过。
3. **受控令牌口径**：RingBot 跨 org 主体经本仓 `.env` JWT 密钥重签 org_ids 构造（模拟他 org 合法登录者），非外部攻击者伪造——与 GAP-8/9 TDD 用例同口径。
4. **数据副作用与恢复**：首轮 P8-d 写探针曾覆写一条画像 basic_info，已按探针响应留痕原值恢复（RESTORE 200）；终轮写探针 404 无副作用。

### 7.4 探针残留登记（v1.2.1 已全部清理）

| 系统 | 残留 | 处置结果 |
|---|---|---|
| OpenMemory | 4 条 `probe-w-*` 委托写入记忆 | ✅ 已软删（active=0，M3 范式保留软删行；仅触碰 `user_id LIKE 'probe-w-%'` 精确范围） |
| OpenLLM | `probea_p6_*`/`probeb_p6_*` 探针用户 8 个 + 4 条 probe 会话 | ✅ 已硬删（会话及 tool_calls/tool_call_chains/conversation_messages 三张下游消息表同步清空） |
| OpenRAG | 4 个 `probe-t-*` 随机租户探针集合 | ✅ 已硬删 |
| RingBot / DPS | 无残留 | —（首轮覆写画像已在探针轮次内原值恢复） |

**清理复查（v1.2.1）**：三系统残留=0；OpenMemory owner 空值 active=0 保持（M3/M2b/M4 收口状态不回退）；active 总量 625（含联调链路自然写入，范围外数据未触碰）。清理过程证据：`doc/audit/verification/evidence/OpenBase-V380-post6-probe-residue-cleanup-20261221.json`（快照/删除计数/复查全留档）。

## 8. 附录：证据索引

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
| 架构约定与预检 | 《OpenMemory-记忆归属主键统一跨仓架构约定书》v1.0.0（OpenMemory doc/design/，commit `9e10418`）；《OpenMemory-记忆归属主键迁移预检报告》v1.0.0（OpenMemory doc/development/，commit `00e7b3c`） |
| 六系统动态越权探针（v1.2.0） | `doc/audit/verification/evidence/OpenBase-V380-post6-dynamic-probe-20261221.json`（32 项逐条请求/响应摘要 + 归因 + 残留登记） |
| 探针残留清理（v1.2.1） | `doc/audit/verification/evidence/OpenBase-V380-post6-probe-residue-cleanup-20261221.json`（快照/清理/复查三步全留档） |
