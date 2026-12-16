# OpenBase 主体映射规则裁定（subject_ref ↔ person_id）

| 项目 | 内容 |
|---|---|
| 文档编号 | OB-GOVMT-SUBJREF-001 |
| 文档版本 | v1.0.0 |
| 状态 | [Approved]（依据本仓迭代计划 v1.1.6 §5.1 P0 缺口项裁定要求产出；三仓实现交叉核验一致） |
| 编写 | AI 编码助手（GOV-MT 批次） |
| 创建日期 | 2026-12-17 |
| 关联文档 | 《OpenBase-跨系统多租户迭代计划-v1.1.6.md》§2.3/§5.1；《DPS-主体与person绑定及画像访问控制设计文档-v1.2.0.md》§4.1/§8.4.3；《RingBot-统一主体解析层设计方案-v1.0.0》§5；RingBot 评审 A-05/B-04（主体归属与冲突风险条目） |

## 修订历史

| 版本 | 日期 | 修订人 | 修订说明 |
|---|---|---|---|
| v1.0.0 | 2026-12-17 | AI | 首版：生成/归属/冲突三项规则正式裁定落盘；三仓实现交叉核验附录；同步链路引用 |

## 1. 裁定范围与依据

本文档把此前散落于设计文档与代码注释的主体映射口径收拢为**单一事实源**，回应迭代计划 §5.1 未勾项：「`subject_ref` 与 DPS `person_id` 的生成、归属、冲突规则已裁定（仅引用 RingBot 评审 A-05/B-04 用户附件，需落盘正式裁定文档）」。

裁定依据（评审条目 + 既有设计文档）：
- **A-05**（主体归属风险）：错误归属会把事实写进错误主档——归属必须租户/单位双重锚定；
- **B-04**（主体冲突风险）：同一自然人多入口、多智能体访问会产生重复/漂移主体——必须唯一键 + 显式冲突消解；
- 实现契约：DPS 设计文档 v1.2.0 §4.1（绑定表）、§8.4.3（outbox 字段口径）；RingBot 统一主体解析层 v1.0.0 §5（解析优先级）。

## 2. 规则一：生成规则（subject_ref 的生成方、时机与格式）

| 项 | 裁定 | 实现锚点 |
|---|---|---|
| 唯一生成方 | **RingBot**（对话事实的产生方）；OpenBase/DPS 均不生成，只消费与登记 | RingBot `app/services/subject_resolver.py` `ensure_subject_ref()` |
| 生成格式 | `<org_code>:<规范化11位手机号>`（命名空间化，FR-380-002） | 同上 L83-98 |
| org_code 来源 | 组织树镜像（O5），**本地禁止手填**；权威校验经 `OrgTreeMirrorService.validate_org_code()` | 同上 L40-42 |
| 手机号规范化 | 提取数字并校验 11 位手机号段（`1[3-9]\d{9}`）；不合法不生成 | 同上 L70-80 |
| 失败处置 | 无效 org_code / 无效手机号 → **不生成**（返回 None + WARN，SC-380-07），调用方走拒绝路径 | 同上 L91-97 |
| 生成时机 | 同事务写入 `persons(subject_ref, user_id)`（person 建档即生成，OpenBase 主体锚点同步落库） | RingBot `app/models/person.py` L126-135 注释 |

## 3. 规则二：归属规则（租户、单位、主体锚点的权威口径）

| 层 | 裁定 | 实现锚点 |
|---|---|---|
| RingBot 数据面 | `persons` 行归属 `(tenant_id, org_id)`，组合唯一键 `(tenant_id, org_id, phone)`（`uq_persons_tenant_org_phone`）；`subject_ref` 非空全库唯一（`uq_persons_subject_ref` 部分唯一索引） | RingBot `app/models/person.py` L140-149 |
| OpenBase 主体锚点 | 每个主体经 `subject_binding_outbox` 同事务登记 OpenBase `user_id`（can_login=false 服务账号），`subject_id` 存 OpenBase user_id | RingBot `app/models/subject_binding_outbox.py` L3-5 |
| DPS 主档锚点 | `platform.subject_person_binding`：`UNIQUE(tenant_id, subject_id, person_id)`；`person_id` 列存 **subject_ref**；relation 区分 self/manager/viewer | DPS `src/ddl/schema_v2_21_upgrade.py` L29-46 |
| 出站传递 | OpenBase 上下文令牌携带 `subject_ref` claim + `X-Subject-Ref` 头（下游只以验签 claims 为准，头仅做一致性校验） | OpenBase `openbase/modules/auth/context_tokens.py` L44/L246-247；DPS `src/identity/context_token.py` L38 |
| 作用域语义 | 跨租户同手机号经 org_code 命名空间天然隔离；租户隔离由各数据面 tenant 过滤承载（fail-closed） | RingBot `TenantScopedQuery`（缺 tenant_id 抛 `TenantContextMissing`，SEC-380-01） |

## 4. 规则三：冲突规则（重复、漂移、重复投递的消解）

| 场景 | 裁定 | 实现锚点 |
|---|---|---|
| 同一主体重复绑定 | DPS `UNIQUE(tenant_id, subject_id, person_id)` 吸收重复写入；RingBot outbox 部分唯一索引 `uq_subject_binding_active`（status<>'dead'）——同一人同一主体只保留一条活跃绑定 | DPS DDL L45；RingBot outbox L41-48 |
| 绑定投递失败/死信 | outbox 状态机 pending/failed/submitting → dead 保留审计；**dead 允许重建**（不阻断主链路） | RingBot `subject_binding_worker.py`（重试/死信复用 `OutboxDeliveryWorker` 基类，DR-380-06） |
| 同一自然人多格式并存（裸手机号存量 vs 命名空间新格式） | 解析优先级：`subject_ref` > 裸手机号 > `OPENBASE_SUBJECT_MAP`（deprecated）> person.id > 透传；命名空间未命中**只读回退**裸手机号，不回写 | RingBot `subject_resolver.py` L9-21/L216-246 |
| 写回/候选/标注入口主体未注册 | strict 解析未命中抛 `SubjectNotRegisteredError` → 403 `PERM_SUBJECT_NOT_REGISTERED`，无落库（S6/X14 单点收敛） | RingBot `subject_resolver.py` L46-52/L168-171 |
| 同 subject 关联多 person | DPS `relation` 字段区分（self/manager/viewer），不做隐式合并 | DPS DDL L42 |
| 跨租户同手机号同主体漂移 | org_code 命名空间隔离 + 全链路 tenant 过滤；禁止任何跨租户主体合并 | 本文档 §2/§3 + 各数据面 fail-closed |

## 5. 同步链路（生成方 → 登记方）

```
RingBot（生成方）
  persons(subject_ref, user_id) 同事务落库
  → subject_binding_outbox（tenant_id + user_id + subject_ref）
  → subject_binding_worker（重试/死信，DR-380-06）
  → OpenBase /dps-proxy/subject-bindings 代理（审计资源 dps:subject_bindings）
  → DPS platform.subject_person_binding（binding_sync；person_id=subject_ref）
出站读：OpenBase ctx 令牌 subject_ref claim → X-Subject-Ref 头 → DPS/画像查询按 ref 命中
```

- OpenBase 侧不缓存绑定结果、不做懒创建裁决——绑定登记只有此一条写通道（P5-02 口径）；查询经 `/dps-proxy` 读通道按租户过滤。
- OpenMemory/OpenRAG 不直接消费 subject_ref（记忆作用域走 tenant_code/agent_id/user_id 六键，P4-01 口径）。

## 6. 三仓实现核验记录（2026-12-17）

| 仓 | 核验点 | 结果 | 锚点 |
|---|---|---|---|
| RingBot | 生成格式/失败处置 | ✅ 与 §2 一致 | `services/subject_resolver.py` L83-98 |
| RingBot | 归属列/唯一键/锚点同事务 | ✅ 与 §3 一致 | `models/person.py` L112-149 |
| RingBot | outbox 字段口径（subject_id=user_id, person_id=subject_ref） | ✅ 与 DPS 设计 §8.4.3 一致 | `models/subject_binding_outbox.py` |
| DPS | 绑定表结构与唯一键 | ✅ 与 §3 一致 | `ddl/schema_v2_21_upgrade.py` L27-56 |
| DPS | X-Subject-Ref 头映射 | ✅ 与 §3 一致 | `identity/context_token.py` L38 |
| DPS | 绑定同步引擎 | ✅ | `engines/binding_sync.py` |
| OpenBase | ctx 令牌 subject_ref claim/头映射 | ✅ 与 §3 一致 | `modules/auth/context_tokens.py` L44/L195-247 |
| OpenBase | 绑定代理 CRUD + 审计 | ✅ 与 §5 一致 | `modules/dps_proxy/__init__.py` L2734/L2908-3050 |

**核验结论**：三仓实现与本文档三项规则一致，无差异整改项。遗留观察项（非阻塞）：RingBot `OPENBASE_SUBJECT_MAP` 兜底通道已标 deprecated，建议随 `OPENLLM_ALLOW_SELF_KEYS=false` 收口批次一并评估下线。
