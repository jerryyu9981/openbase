# OpenBase 基础设施服务数据过滤实施方案核定报告

| 文档元信息 | 值 |
|---|---|
| 文档编号 | OB-AUD-ASSESS-FILTER-IMPL-V380-DOC-v1.0.0 |
| 文档版本 | v1.0.0 |
| 文档状态 | [Draft]（待人工批准后按序实施） |
| 适用环境 | 联调环境（OpenBase / OpenMemory / OpenLLM / DPS / RingBot） |
| 作者 | AD-OpenBase-Dev（汇总核定） |
| 面向读者 | 各系统负责人、架构师、审计师 |
| 来源 | 《OpenBase-基础设施服务数据过滤核查评估报告》v1.1.1 的后续处置；五系统完整探查（2026-12-20） |
| 目的 | 核定各系统数据过滤的具体实施方案，支撑「依次逐个系统完善」的推进节奏 |

## 修订历史

| 版本 | 日期 | 修订说明 | 作者 |
|---|---|---|---|
| v1.0.0 | 2026-12-20 | 初稿：五系统（OpenBase/OpenMemory/OpenLLM/DPS/RingBot）完整探查核定——分系统数据面矩阵、四项新发现缺口（GAP-6~9）、逐系统实施方案（改动点/谓词/迁移/测试）与总推进路线 | AD-OpenBase-Dev |

---

## 1. 核定方法与范围

- **范围**：OpenBase（网关+代理）、OpenMemory（记忆）、OpenLLM（LLM 管理）、DPS（独立画像系统）、RingBot（智能体应用/消费方）五系统全部本地持久化数据面；
- **方法**：各系统并行只读代码探查（模型层字段 → 查询谓词 → 身份来源链），与评估报告 v1.1.1 缺口基线对照，核定逐系统实施方案；
- **隔离键基准**：三层归属模型（评估报告 v1.1.1 §5）——内容数据 (tenant, subject)、知识资产 (tenant, agent)、配置/运营数据 (tenant)。

## 2. 核定结论总览

五系统过滤现状与本次核定的新缺口：

| 系统 | 基线状态（v1.1.1） | 本次新发现 | 实施序 |
|---|---|---|---|
| OpenBase | GAP-3 DPS 候选租户单维；出站头贯通 | 委托 subject 一致性校验已存在（memory_proxy L359-423，优于基线认知）；X-Subject-ID 复合值源头确认 | ⑤ 收尾复核 |
| OpenMemory | GAP-5 主键漂移；约定书+预检已产出 | 复合值落库源头链确认（OpenBase X-Subject-ID 复合值 → 上游消费） | ③ 迁移执行 |
| OpenLLM | GAP-1 会话面缺口 | **GAP-6**：`delete_conversation` 同样按 id 直查无归属校验（L140-160，与归档同级缺口） | ① 最先实施 |
| DPS | （首轮未单列） | **GAP-7**：查询引擎租户过滤为**可选**（有上下文才追加谓词，`enforce_tenant_scope` 开关控制）；任务面靠 `x_tenant_id` 请求参数 | ④ 强制化 |
| RingBot | CLR-380-05 遗留；persons 链完备 | **GAP-8**：`personas` 列表/详情**裸查**（无 TenantVisibilityFilter）；**GAP-9**：person 按_id 直查已有越权裁决但 personas 族未接入 | ② 随后实施 |

## 3. 分系统实施方案核定

### 3.1 OpenLLM（实施序 ①：GAP-1/6，成本最低）

**数据面矩阵**：会话表 `Conversation`（tenant_id+user_id 双列 + `ix_conversations_tenant_user` 索引已建）；chat/completions 按 org/team 齐备；`resolve_tenant_request_scope`（`identity/namespace.py` L233-347）为租户隔离设计事实源；`request.state.user.tenant_id`（auth_service L398-404）为可用身份来源。

**实施方案**：

| # | 改动点 | 内容 |
|---|---|---|
| OLLM-1 | `services/conversation_service.py` `list_conversations`（L87-116） | 签名增加 `tenant_id` 参数，谓词补 `Conversation.tenant_id == tenant_id`（索引已就位，零迁移） |
| OLLM-2 | 同上 `archive_conversation`（L118-138） | 改签名带 `(conversation_id, tenant_id, user_id)`，谓词三键过滤，不匹配 → 返回 False/404 |
| OLLM-3 | 同上 `delete_conversation`（L140-160） | 同 OLLM-2（GAP-6，软删除同样补归属校验） |
| OLLM-4 | 同上 `get_conversation` | 保持 user_id 过滤 + 补 tenant_id（双谓词对齐） |
| OLLM-5 | `api/conversations.py`（L55-75 / L141-169） | 路由层从 `request.state.user.tenant_id` 取租户传入 service；不透传请求参数 |
| OLLM-6 | TDD | `tests/` 会话契约：跨租户列表不可见 / 跨用户归档删除 404 / 同租户正常；存量调用方（gateway 内部引用）同步适配 |

**验收**：GAP-1/6 断言全绿 + 全量回归 0 failed；无迁移。

### 3.2 RingBot（实施序 ②：GAP-8/9，persons 链复用）

**数据面矩阵**：persons 链完备（`TenantVisibilityFilter` 列表双滤 `tenant_id==tenant AND org_id IN visible_org_ids`；`_ensure_person_visible` 按 id 越权裁决；`TenantScopedQuery` fail-closed）；`Person` 表 tenant_id/org_id/user_id/subject_ref 字段齐备；deps.py org_ids 回退遗留（O6 待裁决，不阻塞本项）。

**实施方案**：

| # | 改动点 | 内容 |
|---|---|---|
| RB-1 | `api/personas.py` 列表（L24-36） | 接入 `TenantVisibilityFilter.apply()`（复用 persons 同款）——**前提核查**：`Persona` 表是否已有 tenant_id/org_id 列；若无，先补列+回填迁移（person 关联链可推导归属） |
| RB-2 | `api/personas.py` 详情/标签/时间线/生成等族端点 | 接入 `_ensure_persona_visible()` 越权裁决（对齐 persons 的 `_ensure_person_visible` 模式） |
| RB-3 | 其余裸查数据面盘点 | call_records/voice/dialog 等端点逐个核对归属谓词，同款接入 |
| RB-4 | TDD | personas 跨租户 404 / 列表租户隔离 / 越权裁决契约 |

**验收**：personas 族全端点租户隔离 + 全量回归 0 failed；若 Persona 表需补列则含幂等迁移。

### 3.3 OpenMemory（实施序 ③：GAP-5 迁移执行，方案已核定）

**现状**：约定书 v1.0.0 + M1 预检 v1.0.0 + 孤儿清理方案（评估报告 §6.1）已核定；委托收窄/TTL 已实施；复合值落库源头链确认（OpenBase `inject.py` L211-217 X-Subject-ID 复合值 `{tenant}_{subject}` → 上游链消费落 owner）。

**实施方案**（按约定书 §4 修订序）：

| # | 步骤 | 内容 |
|---|---|---|
| OM-1 | M3 孤儿清理 | 评估报告 §6.1 S1-S5（18 行软删，id 清单已附，待批准） |
| OM-2 | M2b 复合值归一 | 223 行 `{tenant}_{subject}` 剥前缀还原纯 subject_id；前置：主体映射人工确认 + OpenBase 出站 X-Subject-ID 归一为纯值（见 OB-1） |
| OM-3 | M2b 测试残留处置 | `user-1` 3,034 行等测试主体批量软删（联调环境口径确认后） |
| OM-4 | M4 收紧 | owner 禁空守卫（A5）+ 复合值形态断言（封堵 `LIKE '%\_%'` 形态）——前置：OM-1/2/3 完成 |
| OM-5 | M5 验证 | 三形态探针 + 委托收窄回归 + dialtest 双用例 |
| OM-6 | 辅面核对 | graph_outbox/audit_log/session_registry_meta 过滤键核对（M5 顺带）；Qdrant payload 归属字段同步方案（M2b 实施时探明） |

**验收**：约定书 §6 六条 + active 集 owner 空值=0 + 复合值形态行数=0。

### 3.4 DPS（实施序 ④：GAP-7 租户过滤强制化）

**数据面矩阵**：独立 FastAPI 画像系统（PG 主 + SQLite 备）；`tenant_middleware` 构造 TenantContext（X-Org-ID/X-Tenant-ID/X-User-ID）；`engines/tenant_context.py` 异步上下文传播 + `enforce_tenant_scope()` 开关；`query_engine.py` 单查（L66-147）/批查（L166-234）**有租户上下文才追加 `AND tenant_id=?`**（可选过滤，GAP-7）；任务面靠 `x_tenant_id` 请求参数（routes_profiles.py L590-639）；`security/data_scope.py` org_subtree 数据范围谓词。

**实施方案**：

| # | 改动点 | 内容 |
|---|---|---|
| DPS-1 | `enforce_tenant_scope` 切强制 | 缺租户上下文 fail-closed 拒绝（评估存量调用方：内部脚本/引擎任务需显式声明租户或走白名单） |
| DPS-2 | 任务面参数化收口 | `x_tenant_id` 请求参数改为从 TenantContext 取（客户端自报租户不可采信），参数仅作兼容审计 |
| DPS-3 | 主体维评估 | 画像查询按 person_id 定位即主体维天然内嵌；列表/任务面按运营口径裁定是否补 user 维（预期豁免，对齐评估报告 §5.2.4） |
| DPS-4 | TDD | 缺租户拒绝 / 跨租户不可见 / 伪造 x_tenant_id 不生效契约 |

**验收**：强制态下无租户请求全拒 + 回归 0 failed。

### 3.5 OpenBase（实施序 ⑤：收尾复核）

**实施方案**：

| # | 改动点 | 内容 |
|---|---|---|
| OB-1 | X-Subject-ID 复合值归一 | `inject.py` L211-217 `{tenant}_{subject}` 改纯 subject_id（复合值链已在 OpenMemory 落库 223 行污染——OM-2 前置）；消费方兼容性核对后变更并登记 |
| OB-2 | 全 proxy 出站复核 | rag_proxy/llm_proxy/其它 proxy 出站头装配与 memory_proxy 同构性核对（防漏网直转发） |
| OB-3 | GAP-3 豁免确认 | DPS 候选主体维豁免结论（评估报告 §5.2.4）向画像运营确认留痕；如需主体维另行立项 |
| OB-4 | 委托一致性校验留痕 | memory_proxy L359-423 委托 subject 与请求体一致性校验为既有防护，登记入约定书附录（优于 F2 契约的纵深层） |

**验收**：复合值形态不再产生（OpenMemory M5 复查佐证）+ 各 proxy 出站头装配核对清单。

## 4. 总推进路线（依次逐系统）

```
① OpenLLM（GAP-1/6，TDD，无迁移）        ← 最先：成本最低、收益立现
② RingBot（GAP-8/9，复用 TenantVisibilityFilter；Persona 表列核查前置）
③ OpenMemory（M3 孤儿清理 → M2b 复合值归一 → M4 收紧 → M5 验证；各项待批准清单）
④ DPS（enforce_tenant_scope 强制化 + x_tenant_id 收口）
⑤ OpenBase（X-Subject-ID 归一 + 全 proxy 复核 + 豁免留痕）
```

依赖关系：⑤ OB-1（X-Subject-ID 归一）是 ③ OM-2（复合值归一）的**前置**（先断污染源，再清存量）；其余步骤相互独立可并行。

## 5. 统一验收与回归口径

1. 每系统实施完成 → 该系统全量回归 0 failed + ruff 零新增；
2. 涉迁移的步骤（RB-1 若补列、OM-2/3）执行前后行数快照 + 幂等验证；
3. 全链路终验：五系统完成后一轮动态越权探针（评估报告 §6 序 6），结论补录评估报告 v1.2.0；
4. 每系统实施完成在本报告升版登记（实施记录小节，[Draft]→逐项打勾）。

## 6. 附录：探查证据索引

| 系统 | 关键证据 |
|---|---|
| OpenLLM | `conversation_service.py` L87-116（list）/ L118-138（archive）/ **L140-160（delete，GAP-6）**；`conversations.py` L55-75；`models/conversation.py` L21-63（索引已建）；`auth_service.py` L398-404；`identity/namespace.py` L233-347 |
| RingBot | `services/tenant_visibility.py` L47-154；`models/person.py` L72-149；`api/persons.py` L16-67/L210-220；**`api/personas.py` L24-36（裸查，GAP-8）** |
| DPS | `middleware/tenant_middleware.py` L117-189；`engines/tenant_context.py` L31-92；`engines/query_engine.py` L66-234（可选谓词，GAP-7）；`rest_api/routes/routes_profiles.py` L590-639；`security/data_scope.py` L122-180 |
| OpenMemory | 约定书 v1.0.0 + 预检报告 v1.0.0（OpenMemory doc/design、doc/development，commit `9e10418`/`00e7b3c`）；OpenBase `inject.py` L211-217（复合值源头） |
| OpenBase | `memory_proxy.py` L359-423（委托一致性校验，既有纵深）；GAP-3 豁免基线（评估报告 §5.2.4） |
