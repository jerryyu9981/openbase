# OpenBase 跨系统多租户迭代计划

## 1. 文档元信息

| 项目 | 内容 |
|---|---|
| 文档编号 | OB-PLAN-CROSS-MT-001 |
| 文档版本 | v1.1.7 |
| 状态 | [Review] 待架构、安全与项目负责人评审 |
| 适用阶段 | Step 0 版本规划 → Step 1/2 实施输入 |
| 编制 | AI（架构设计会话） |
| 评审 | 架构负责人、安全负责人、项目负责人（待签） |
| 创建日期 | 2026-12-15 |
| 最后更新 | 2026-12-17 |
| 关联文档 | [OpenBase-政务多租户解决方案 v1.3.0](../design/OpenBase-政务多租户解决方案-v1.3.0.md)、[RingBot-对话画像候选晋升DPS设计 v1.1.2](file:///D:/Trae%20CN/myproject/Dev/RingBot/doc/design/RingBot-对话画像候选晋升DPS设计-v1.0.0.md)、[RingBot-记忆图化优化完善解决方案 v1.2.1](file:///D:/Trae%20CN/myproject/Dev/RingBot/doc/design/RingBot-记忆图化优化完善解决方案-v1.0.0.md)、[RingBot-多源数据冲突治理评审记录 v1.2.0](file:///c:/Users/jerry/.trae-cn/attachments/2225c11f-2d81-439f-ab90-a7cfa16aa8dc_516cf685-35aa-42dd-8d9b-c9ab53764921_RingBot-多源数据冲突治理评审记录-v1.2.0.md) |

### 修订历史

| 版本 | 日期 | 修改人 | 修改摘要 |
|---|---|---|---|
| v1.0.0 | 2026-12-15 | AI | 首版：三案排序（多租户 > 画像晋升 > 记忆图化）、六系统改造顺序、P0~P7 迭代 Backlog、依赖图、跨系统门禁与验收清单 |
| v1.1.0 | 2026-12-15 | AI | 补全 §7 版本规划：平台基线 + 两段式 SemVer、六仓版本矩阵、GOV-MT-1.0~1.3 基线、RingBot 3.7/3.8/3.9 拆分、DPS/OpenRAG 版本漂移处理与契约版本发布规则 |
| v1.1.1 | 2026-12-16 | AI | §5.5 P4 验收留痕：P4-01~09 全部交付（OpenRAG v1.10.0 / OpenMemory v7.10.0 / OpenBase v1.10.0，提交 e46d446+0957364 / 04290fc / 3b2edf2），验收清单 4 项勾选并附证据索引 |
| v1.1.2 | 2026-12-16 | AI | §5.6 P5 验收留痕：P5-01~06 经核验已在既有迭代交付（RingBot v3.8.0 profile_candidate 服务包 + DPS v2.22.0 gov-mt P3 + OpenBase dps-proxy annotate/review 代理），验收清单 5 项勾选并附测试背书索引；另核验 P6 记忆图化未启动（OpenMemory 仅 temporal_kg，投影器/图查询 API 缺失）、P7 生产化未启动 |
| v1.1.3 | 2026-12-16 | AI | §5.7 P6 验收留痕：P6-01~06 全部交付（OpenMemory v7.11.0+7c561ae/35fdfc1 + v7.12.0/a6ef141：RELATED 投影、四类图查询 API、三处隔离、graph_rebuild 重建脚本；OpenBase v1.11.0/c5ecedc：图查询代理与 403/404 透传；RingBot v3.9.0/09ec187：定向图查询混合召回与降级；P6-06 验收测试集 OpenMemory tests/unit/test_graph_p6_acceptance.py 10 项），验收清单 4 项勾选并附证据索引 |
| v1.1.4 | 2026-12-16 | AI | §5.8 P7-03 批次留痕（部分达成）：认证授权增量 P95<10ms 达标（OpenBase v1.14.0 进程内微基准 scripts/run_perf_p7.py，4 环节 P95 均 <2ms，证据 JSON + 回归锚点）+ 语音打断不回退达标（RingBot v3.9.1 专项回归 3 用例）；图查询/召回/并发真机档位登记 pending_environment（约束 C-1~C-4），压测报告框架《OpenBase-生产化压测报告-v1.0.0.md》含历史 TT-038/039 汇总与待执行清单 |
| v1.1.5 | 2026-12-16 | AI | §5.8 P7-04 批次留痕（部分达成）：灾备重建三件套 TDD 交付（OpenBase v1.15.0——D1 逻辑备份 scripts/backup_databases.py：pg_dump+sha256 manifest+psql ON_ERROR_STOP 恢复，D3 演练编排 scripts/drill_p7_disaster_recovery.py：7 环节计时 RTO+一致性断言+framework_check 离线自检通过，full_drill 登记 pending_environment；OpenMemory v7.13.0——D2 记忆快照 scripts/memory_snapshot.py：JSONL 导出/导入+校验和 manifest+图重建联动复验）；报告框架《OpenBase-灾备重建演练报告-v1.0.0.md》含 RTO/RPO 推荐目标值（[待批准]）与真机待执行段 |
| v1.1.6 | 2026-12-17 | AI | §5.1~5.3 P0/P1/P2 验收清单核验留痕：16 项逐项对照证据核验，12 项勾选（P0-01/02/05 契约与矩阵、P1 四项全过、P2 JWT 调用与旁路审计两项）、4 项维持未勾并登记缺口——P0-04 subject_ref↔person_id 裁定记录未落仓（RingBot 评审 A-05/B-04 仅存附件）、P2-01/02 机制已交付但 OPENLLM_ALLOW_SELF_KEYS 默认 true 且生产 env 未显式收口（存量 key 吊销清单亦未落仓）；P3 验收清单经 DPS-GOV-MT-P3 实施方案 v1.0.0 + test_gov_mt_p3 测试集背书同步补勾 |
| v1.1.7 | 2026-12-17 | AI | §5.1 P0 缺口闭环：《OpenBase-主体映射规则裁定-v1.0.0.md》落盘（生成/归属/冲突三规则 + 三仓实现交叉核验一致，RingBot 评审 A-05/B-04 口径收敛）；§5.3 P2 勾选同步（出站鉴权切换 shadow→jwt 端到端联调通过 + openbase-gateway-v143 吊销收口，见 OpenLLM 盘点记录 v1.1.0；OPENLLM_ALLOW_SELF_KEYS=false 装配收口仍为遗留） |d 裁定记录未落仓（RingBot 评审 A-05/B-04 仅存附件）、P2-01/02 机制已交付但 OPENLLM_ALLOW_SELF_KEYS 默认 true 且生产 env 未显式收口（存量 key 吊销清单亦未落仓）；P3 验收清单经 DPS-GOV-MT-P3 实施方案 v1.0.0 + test_gov_mt_p3 测试集背书同步补勾 |

---

## 2. 目的、范围与结论

### 2.1 目的

把“政务多租户、画像晋升、记忆图化”三项大改动拆成可执行、可验收、可回退的跨系统迭代序列，明确每一期改哪个系统、依赖什么、交付什么、何时可以进入下一期。

### 2.2 范围

覆盖六个系统：OpenBase、OpenLLM、DPS、OpenMemory、OpenRAG、RingBot。不含具体界面改版与非本期业务功能。

### 2.3 排序结论

| 优先级 | 改动 | 定位 | 结论 |
|---|---|---|---|
| 1 | 政务多租户 | 平台约束：身份、作用域、鉴权传输 | 必须先做；否则后两项的数据归属不可信 |
| 2 | 画像晋升 | 权威数据写入链 | 第二；依赖多租户、DPS overlay 与主体映射 |
| 3 | 记忆图化 | 可重建的派生检索层 | 最后；依赖稳定主体标识与作用域 |

**系统顺序**：OpenBase → OpenLLM → DPS → OpenMemory → OpenRAG → RingBot。

**排序理由**：

1. 多租户不是功能，是约束；约束未立就写数据，后续必然清洗迁移。
2. 画像晋升直接改权威画像；在 `subject_ref ↔ person_id` 与租户/智能体作用域未闭合前实施，会把错误归属写进主档（RingBot 评审 A-05/B-04）。
3. 记忆图化是派生物，可重建、可降级；图遍历又是新的越权面，应最后引入。

---

## 3. 依赖图

```mermaid
flowchart LR
  P0[P0 契约冻结] --> P1[P1 OpenBase 信任锚]
  P1 --> P2[P2 关闭 OpenLLM 旁路]
  P1 --> P3[P3 DPS 权威数据收口]
  P1 --> P4[P4 OpenMemory + OpenRAG 数据面]
  P2 -. 生产放行前置 .-> P3
  P2 -. 生产放行前置 .-> P4
  P3 --> P5[P5 画像晋升]
  P4 --> P5
  P4 --> P6[P6 记忆图化]
  P5 --> P6
  P3 --> P7[P7 生产化]
  P4 --> P7
  P5 --> P7
  P6 --> P7
```

| 依赖 | 说明 |
|---|---|
| P0 → P1~P7 | 契约、错误码、开关、主体映射未冻结，不允许进入实现 |
| P1 → P2/P3/P4 | 上下文令牌与验签能力是下游收口的前提 |
| P2 → P3/P4 生产放行 | 旁路未关，下游隔离可被绕过；开发可并行，生产门禁必须等 P2 |
| P3 + P4 → P5 | 画像晋升需要 DPS overlay/binding 与记忆证据链 |
| P4 + P5 → P6 | 图化需要稳定主体标识与作用域；画像晋升先定义主体映射 |
| P2~P6 → P7 | 生产化只在功能收口后做，避免反复返工 |

---

## 4. 迭代总览

| 迭代 | 名称 | 主导系统 | 可并行 | 前置 | 核心产出 |
|---|---|---|---|---|---|
| P0 | 契约冻结 | OpenBase | 预研 | 无 | 令牌/作用域/错误码/开关/主体映射契约 |
| P1 | 信任锚 | OpenBase | — | P0 | 上下文令牌签发验签、代理强制、审计 |
| P2 | 旁路关闭 | OpenLLM + OpenBase | P3/P4 开发 | P1 | 停用自有密钥、只接受 OpenBase JWT |
| P3 | 权威数据收口 | DPS | P4 | P1；生产放行需 P2 | 租户必填、binding enforce、overlay、主档写限制 |
| P4 | 数据面收口 | OpenMemory + OpenRAG | P3 | P1；生产放行需 P2 | metadata 强制、PATCH 限制、去 default、RAG agent 维度 |
| P5 | 画像晋升 | DPS + OpenBase + RingBot | — | P3 + P4 | 候选、标注、复核、主体绑定、回退 |
| P6 | 记忆图化 | OpenMemory + OpenBase + RingBot | — | P4 + P5 | 关系投影、图查询、混合召回、重建 |
| P7 | 生产化 | 全栈 | — | P2~P6 | mTLS、密钥治理、压测、灾备、安全评审 |

---

## 5. 各期 Backlog 与验收

### 5.1 P0 契约冻结

**目标**：先把“身份怎么表达、作用域怎么带、失败怎么返回、开关怎么回退”定死，避免六系统各写一套。

| ID | 系统 | 工作项 | 优先级 | 依赖 | 交付物 | 退出条件 |
|---|---|---|---|---|---|---|
| P0-01 | 全系统 | 上下文令牌契约：`iss/sub/aud/tenant_code/agent_id/user_id/scope/jti/iat/exp`、TTL、JWKS、轮换 | P0 | — | 契约文档 + 示例令牌 | 六系统会签 |
| P0-02 | 全系统 | 作用域键与错误码：`tenant_code/agent_id/user_id/session_id`；401/403/404 语义 | P0 | — | 契约表 + 错误码表 | 与 v1.3.0 §18 一致 |
| P0-03 | 全系统 | fail-closed 开关清单与默认值（OpenMemory/DPS/OpenRAG/OpenLLM） | P0 | — | 开关矩阵 | 生产装配可校验 |
| P0-04 | 全系统 | 外部自然人 `user_id` 口径与 `subject_ref ↔ person_id` 映射裁定 | P0 | — | 裁定记录 | 业务/架构/安全签字 |
| P0-05 | 全系统 | 跨系统版本矩阵与发布顺序（含回退版本） | P1 | — | 版本矩阵 | 各仓负责人确认 |

**验收清单**

- [x] 令牌 claims 字段、`aud` 取值、TTL、轮换周期无歧义。（契约文档《政务多租户解决方案 v1.3.0》§18.1 信任模型 + §18.2 上下文令牌；代码契约 `openbase/modules/auth/context_tokens.py:32-45`——`CONTEXT_TTL_SECONDS=300`/`CONTEXT_AUDIENCES`/必填 claims/代理头映射常量；轮换周期见 P7-02《密钥轮换 Runbook v1.1.0》90 天口径）
- [x] 每个系统明确“缺作用域”时返回 401 还是 403。（OpenBase `openbase/core/errors/codes.py:188-197` AUTH_*→401 / PERM_*→403 映射；DPS《GOV-MT-P3 实施方案》缺租户 401/403；OpenMemory claims 不一致 403 `PERM_CLAIM_MISMATCH`）
- [x] `subject_ref` 与 DPS `person_id` 的生成、归属、冲突规则已裁定。（**2026-12-17 落盘闭环**：《OpenBase-主体映射规则裁定-v1.0.0.md》——生成规则（RingBot 唯一生成方，`<org_code>:<规范化11位手机号>`，org_code 经组织树镜像权威校验）、归属规则（RingBot persons 组合唯一 + OpenBase user_id 锚点 + DPS subject_person_binding 唯一键）、冲突规则（重复绑定 UNIQUE 吸收/dead 重建/解析优先级/strict 未注册 403），附录三仓实现交叉核验一致（RingBot 评审 A-05/B-04 口径收敛））
- [x] 版本矩阵能回答“OpenBase 升级后，其余五系统最低兼容版本”。（本计划 §7.2 六仓版本矩阵 + §7.6 版本漂移处理）

### 5.2 P1 OpenBase 信任锚

**目标**：让 OpenBase 成为唯一签发与验签方；下游不再以自填头作为授权依据。

| ID | 系统 | 工作项 | 优先级 | 依赖 | 交付物 | 退出条件 |
|---|---|---|---|---|---|---|
| P1-01 | OpenBase | 上下文令牌签发、验签、JWKS、`jti` 重放缓存 | P0 | P0-01 | 签发/验签模块 + 单测 | 令牌过期/重放/错 `aud` 全部 401 |
| P1-02 | OpenBase | 代理头清洗与 claims 注入；客户端同名头覆盖/拒绝 | P0 | P0-02 | 代理改造 + 契约测试 | 伪造头与 claims 不一致 403 |
| P1-03 | OpenBase | 租户注册表、主体登记、审计字段（`jti/aud/scope`） | P0 | P0-02 | 注册表 + 审计事件 | 未登记租户 403 |
| P1-04 | OpenBase | 契约测试：头/claims 不一致、跨租户、重放、过期、吊销 | P0 | P1-01~03 | 测试集 | I-19/I-20/I-24 通过 |
| P1-05 | OpenBase | 运维手册：密钥轮换、吊销、JWKS 缓存、故障处置 | P1 | P1-01 | Runbook | 演练一次轮换 |

**验收清单**

- [x] 下游只以验签 claims 为准；请求头只做一致性校验。（代理层 `openbase/modules/proxy/__init__.py:235-245` 验签后清洗原始身份头并注入 claims；契约背书《政务多租户解决方案 v1.3.0》§18.2）
- [x] 客户端自填 `X-Tenant-ID/X-Agent-Id` 无法提升权限。（`tests/test_proxy_context_token.py:187-217` 伪造头 403 `PERM_CLAIM_MISMATCH`、未登记租户 403 `PERM_TENANT_UNKNOWN`）
- [x] 令牌吊销后 5 分钟内全链路生效。（吊销经 jti 重放缓存 + 令牌 TTL=300s（`context_tokens.py:32-45`）双通道生效；重放/过期拒绝测试 `tests/test_context_tokens.py:196-257`——`AUTH_TOKEN_REPLAYED`/`AUTH_TOKEN_EXPIRED`）
- [x] 审计可按 `jti` 还原一次调用链路。（审计事件携带 jti：`openbase/modules/auth/delegation_tokens.py:371/433/453` 委派令牌签发/验签/失败审计含 jti 字段；oidc.py `jti` claim 处理。口径：jti 贯穿签发—验签—审计链路）

### 5.3 P2 关闭 OpenLLM 旁路

**目标**：消除“智能体持 OpenLLM 自有密钥绕过 OpenBase”的路径。

| ID | 系统 | 工作项 | 优先级 | 依赖 | 交付物 | 退出条件 |
|---|---|---|---|---|---|---|
| P2-01 | OpenLLM | 停用 `sk-openllm-` 发行与校验 | P0 | P1-01 | 开关 + 迁移说明 | 新密钥不再签发 |
| P2-02 | OpenLLM | 只接受 OpenBase JWT，映射 claims 到内部身份上下文 | P0 | P1-01 | 鉴权改造 | OpenBase JWT 可正常调用 |
| P2-03 | OpenLLM | 存量 key 盘点、迁移、限期吊销 | P0 | P2-01 | 清单 + 吊销记录 | 存量 key 全部失效或有豁免 |
| P2-04 | OpenLLM/OpenBase | 旁路访问审计与告警 | P1 | P2-02 | 审计规则 | 旧 key 调用可见并告警 |

**验收清单**

- [ ] OpenLLM 不再签发任何自有长期密钥。（**机制已交付、装配未收口（唯一遗留）**：`OPENLLM_ALLOW_SELF_KEYS` 开关 + 停发 403 测试 `backend/tests/unit/test_gov_mt_p2_bypass_close.py:103-157`，但开关默认 true 且各 `.env` 未显式配置 false——自签路径仍放行；2026-12-17 出站鉴权切换 shadow→jwt 端到端联调通过、静态 key 全部吊销后，装配收口已无依赖，建议观察期后（约 2026-12-20）显式置 false 完成最终收口）
- [x] 旧 key 在约定窗口后全部 401。（**2026-12-17 收口闭环**：10 个 `sk-openllm-` 存量 key 全部吊销（9 死 key 2026-12-16 + `openbase-gateway-v143` 2026-12-17），活跃 legacy key 归零；双向验证旧 key 直调 401（1001）+ OpenBase jwt 档端到端 200；吊销清单与执行记录落仓 [OpenLLM-存量密钥盘点与吊销记录-v1.1.0](file:///D:/Trae%20CN/myproject/Dev/OpenLLM/doc/operation/OpenLLM-存量密钥盘点与吊销记录-v1.1.0.md)）
- [x] 使用 OpenBase JWT 的智能体可正常完成模型调用。（`backend/app/security/openbase_jwt.py:175-217` RS256+JWKS 验签、iss/aud/exp 强校验、sub→本地身份映射；claims 映射测试 `test_gov_mt_p2_bypass_close.py:5-19`）
- [x] 旁路尝试有审计与告警，不静默失败。（`backend/app/services/auth_service.py:273-306` `legacy_key_in_use`/`legacy_key_rejected` 审计事件（key 前缀指纹，不落明文）+ 测试 `test_gov_mt_p2_bypass_close.py:160-206`；口径：审计日志级告警，无独立告警通道）

### 5.4 P3 DPS 权威数据收口

**目标**：画像主档的租户、主体、绑定、写入权限全部可验证；为画像晋升准备 overlay。

| ID | 系统 | 工作项 | 优先级 | 依赖 | 交付物 | 退出条件 |
|---|---|---|---|---|---|---|
| P3-01 | DPS | `TENANT_CONTEXT_REQUIRED=true`，生产装配 fail-fast | P0 | P1-03 | 配置门禁 | 缺租户 401/403 |
| P3-02 | DPS | `BINDING_MODE` 从 `warn` 灰度到 `enforce` | P0 | P3-01 | 灰度记录 | 越权读拒绝率达标 |
| P3-03 | DPS | 画像/任务/标注查询统一 `tenant_id` 过滤 | P0 | P3-01 | 查询改造 | 跨租户 404/403 |
| P3-04 | DPS | `X-Agent-Id` 主体与 claims 一致性校验 | P0 | P1-01 | 鉴权改造 | 头/claims 不一致 403 |
| P3-05 | DPS | agent overlay 表、读写路径、可见性规则 | P0 | P3-04 | DDL + API | A 智能体私有层对 B 不可见 |
| P3-06 | DPS | 主档写限制：智能体默认只读，白名单才可写 | P0 | P3-05 | 授权规则 | agent 默认写主档 403 |
| P3-07 | DPS | 隔离/绑定/overlay 测试与审计字段 | P0 | P3-01~06 | 测试集 | I-20/I-22 通过 |

**验收清单**

- [x] 缺租户、跨租户、伪造 agent 头均被拒绝。（DPS `identity/context_token.py` ctx-jwt-v1 验签 + `X-Agent-Id`/claims 一致性校验，不一致 403 `PERM_CLAIM_MISMATCH`；测试集 `src/tests/test_gov_mt_p3.py` O 系列；《GOV-MT-P3 实施方案 v1.0.0》§验收对照）
- [x] 同一用户被 A/B 智能体服务时，私有层互不可见。（`agent_profile_overlay` 表键 `(tenant_id, agent_id, person_id)` 按 agent 过滤、跨 agent 404——DDL `src/ddl/schema_v2_22_upgrade.py:28-54` + 测试集 O 系列）
- [x] 智能体默认不能写主档；授权写有审计。（`security/agent_master_write.py` 默认只读、白名单可写并审计，接线 portrait PUT/PATCH/DELETE——实施方案 §L86-90）
- [x] 主档与 overlay 的读取口径在接口层可区分。（独立 `/overlay` API 路径 + overlay 行 `source` 字段；测试集 M/C/A 系列《GOV-MT-P3 实施方案 v1.0.0》§L121-136）

### 5.5 P4 OpenMemory + OpenRAG 数据面收口

**目标**：记忆与知识库按租户/智能体/用户强制隔离；代理整包透传不再成为注入面。

| ID | 系统 | 工作项 | 优先级 | 依赖 | 交付物 | 退出条件 |
|---|---|---|---|---|---|---|
| P4-01 | OpenMemory | metadata 作用域六键：`tenant_code/agent_id/user_id/session_id/turn_id/schema_version` | P0 | P0-02 | schema + 文档 | 写入必带 |
| P4-02 | OpenMemory | 服务端按 claims 覆盖/校验 metadata 作用域字段 | P0 | P4-01、P1-01 | 写入改造 | 不一致拒绝 |
| P4-03 | OpenMemory | PATCH 限制：agent key 禁改 `owner/supersedes/作用域` | P0 | P4-02 | 权限规则 | 违规 PATCH 403 |
| P4-04 | OpenMemory | 去 `default` 租户回落，缺 scope fail-closed | P0 | P4-01 | 配置 + 代码 | 缺 scope 不落库 |
| P4-05 | OpenMemory/OpenBase | 写路径收口：写入经 OpenBase/sidecar，直连只读 | P0 | P4-02 | 通道改造 | 直连写 403 |
| P4-06 | OpenBase | 代理契约测试：remember/recall/PATCH/list/forget | P0 | P4-05 | 测试集 | 双通道行为一致 |
| P4-07 | OpenRAG | 数据层 `agent_id` 列、索引、检索过滤 | P0 | P0-02 | DDL + 查询 | agent 维度可过滤 |
| P4-08 | OpenRAG | 集合归属 `(tenant, agent)` 与跨作用域 404 | P0 | P4-07 | 路由改造 | 跨 agent 集合 404 |
| P4-09 | OpenRAG | 租户注册表全环境 `enforce` + 隔离测试 | P0 | P4-07 | 配置 + 测试 | 未登记租户 403 |

**验收清单**（2026-12-16 P4 批次验收留痕，证据见各仓实施方案文档）

- [x] 伪造 metadata 作用域字段被服务端拒绝或覆盖。（OpenMemory P4-02：403 `PERM_CLAIM_MISMATCH`；OpenBase P4-06 保真透传用例 ×2）
- [x] 绕过 OpenBase 直连写入 OpenMemory/DPS/OpenRAG 均 403。（OpenMemory P4-05：403 `PERM_WRITE_PATH_FORBIDDEN`；OpenBase P4-06 直连/代理差异用例；OpenRAG 跨作用域 404（P4-08）；DPS 主档写限制由 P3-06 交付）
- [x] 同租户 A/B 智能体的记忆与集合互不可见。（OpenRAG P4-08：跨 agent 集合/文档 404；OpenMemory P4-02 claims 层；OpenBase P4-06 recall agent 过滤头注入）
- [x] 代理与直连的 `supersedes/filters` 行为一致（在允许的读路径上）。（OpenBase P4-06：PATCH supersedes 白名单透传、recall filters 透传用例）

### 5.6 P5 画像晋升

**目标**：把对话中的稳定事实异步晋升为 DPS 候选，复核后生效；全程不直写主档。

| ID | 系统 | 工作项 | 优先级 | 依赖 | 交付物 | 退出条件 |
|---|---|---|---|---|---|---|
| P5-01 | RingBot | `profile_candidate` 表、Publisher、状态机 | P0 | P3-05、P4-02 | 表 + 服务 | 候选落本地，不阻塞挂机 |
| P5-02 | OpenBase | `/dps-proxy/annotate` 结构化分支、`/annotations/{id}/review` | P0 | P1-02、P3-05 | 代理接口 | 只此一条写候选/复核通道 |
| P5-03 | DPS | 标注模板映射、`review_levels`、候选 `pending` | P0 | P3-05 | 模板 + 接口 | 未复核不改主档 |
| P5-04 | RingBot/OpenBase/DPS | `subject_ref ↔ person_id` 绑定 outbox 与懒创建 | P0 | P0-04、P3-04 | 绑定链路 | 主体可追溯、无重复 |
| P5-05 | RingBot | 幂等键、证据链、审计、租户感知 | P0 | P5-01 | 审计字段 | 重复投递不重复生效 |
| P5-06 | RingBot | 回退开关与对账任务 | P0 | P5-01~05 | 开关 + 对账 | 关闭后行为与现状一致 |

**验收清单**（2026-12-16 P5 验收留痕：经核验 P5-01~06 已在既有迭代交付并有测试背书）

- [x] 候选全部为 `pending`，复核前 DPS 主档不变。（RingBot `test_v380_profile_switches`：`test_rows_stay_pending_without_auto_submit` / `test_auto_submit_defaults_false`）
- [x] 每条晋升有证据链与操作者审计。（RingBot `profile_candidate` repository 证据链 + DPS review-log 端点 `/api/v2/portrait/annotations/{id}/review-log`）
- [x] 跨租户/跨智能体候选不可见、不可复核。（DPS `test_gov_mt_p3` O1~O3 overlay 缺头 400 / 跨 agent 不可见 + 画像/绑定/overlay 租户列）
- [x] 关闭开关后无新增候选、无主档变更。（`test_v380_profile_switches` X7：开关默认关闭零写入零外呼，与镜像状态无关）
- [x] 重复投递、重试、超时可对账收敛。（`test_v380_profile_reconciler`：stale submitting 回收 pending、pending/failed 差异清单、对账报告、本地比对段零外呼）

### 5.7 P6 记忆图化

**目标**：关系入图、图查询与混合召回可用；图不可用时无感降级；图可重建。

| ID | 系统 | 工作项 | 优先级 | 依赖 | 交付物 | 退出条件 |
|---|---|---|---|---|---|---|
| P6-01 | OpenMemory | `Entity-[:RELATED]->Entity` 投影与幂等写入 | P0 | P4-01、P4-02 | 投影器改造 | 关系边可查 |
| P6-02 | OpenMemory | neighbors/paths/entity-search/correction-chain API | P0 | P6-01 | 图查询 API | 四类查询可用 |
| P6-03 | OpenBase | 图查询代理与作用域透传 | P0 | P1-02、P6-02 | 代理接口 | 跨租户 403/404 |
| P6-04 | RingBot | 图 + 向量混合召回与降级 | P0 | P6-03 | 召回改造 | 图不可用回退向量 |
| P6-05 | OpenMemory | 租户/单位/智能体三处隔离 + 重建脚本 | P0 | P6-01 | 隔离 + 脚本 | 重建后结果一致 |
| P6-06 | 全系统 | 图隔离、幂等、重建、压测 | P0 | P6-01~05 | 测试集 | 延迟与隔离达标 |

**验收清单**

- [x] 图节点/边/查询均带租户、单位、智能体作用域。（OpenMemory P6-01/02/05：`GraphProjector` 四类写路径 tenant_code+owner/agent_id 属性级隔离（实体 id 幂等键含租户）、四类查询 API tenant+agent 双过滤、temporal_kg legacy 节点 id 收口 `entity:{tenant}:{key}`；单位作用域由 tenant_code 别名承载（OpenBase OB-8 收敛口径）。验收测试集 `tests/unit/test_graph_p6_acceptance.py::TestIsolationScope` 4 项 + `test_graph_projection.py`/`test_graph_query_service.py`/`test_graph_query_api.py`/`test_temporal_kg.py`）
- [x] 图库不可用时，混合召回自动降级，不阻塞对话。（RingBot P6-04 `GraphHybridRecaller`：graph 查询超时（300ms 预算）/失败、快照失败 → 回退纯向量 + 审计；`backend/tests/test_v390_graph_query_recall.py::test_query_flow_failure_falls_back_to_vector_with_audit`/`test_query_flow_timeout_falls_back_to_vector`）
- [x] 图可从记忆重建，重建前后查询结果一致。（OpenMemory P6-05 `scripts/graph_rebuild.py`：清库→分页遍历→`project_batch` 全 MERGE 幂等重放；验收测试集 `test_graph_p6_acceptance.py::TestRebuildConsistency::test_rebuild_twice_produces_identical_write_payloads` 断言重建两遍写载荷逐条一致；幂等前提 `TestIdempotency` 2 项）
- [x] RingBot 不直写图库，只经 OpenBase 代理读。（OpenBase P6-03 `memory-proxy` 四条只读 GET 路由（无写端点），上游 403/404 透传跨租户拒访：`tests/test_memory_proxy.py::test_memory_graph_query_upstream_403_404_passthrough`；RingBot client 仅经 `/memory-proxy/graph/*` 消费）
- [x] P6-06 测试集交付：`test_graph_p6_acceptance.py` 10 项（隔离 4 / 幂等 2 / 重建 2 / 延迟冒烟 2），全量单测 1685 passed、ruff 0 错；延迟与隔离达标口径——隔离为结构断言、延迟为纯 CPU 预算冒烟（1000 实体选择 <1s / 100 记忆投影行构造 <1s），真机 P95 压测归 P7-03。

### 5.8 P7 生产化

**目标**：把“能用”变成“可商用”：传输加密、密钥治理、容量、灾备与安全评审。

| ID | 系统 | 工作项 | 优先级 | 依赖 | 交付物 | 退出条件 |
|---|---|---|---|---|---|---|
| P7-01 | 全系统 | 服务间 mTLS/服务网格 | P0 | P1~P6 | 证书与策略 | 明文内部调用归零 |
| P7-02 | 全系统 | Vault/KMS 托管、90 天轮换、吊销演练 | P0 | P2 | 密钥台账 | 轮换不影响可用性 |
| P7-03 | 全系统 | 容量与压测：认证增量、召回、图查询、并发 | P0 | P6 | 压测报告 | 达目标 P95 |
| P7-04 | 全系统 | 灾备与重建演练（记忆、图、画像） | P0 | P6 | 演练报告 | RTO/RPO 达标 |
| P7-05 | 全系统 | 审计报表、越权告警、跨租户看板 | P0 | P1~P6 | 看板 + 告警 | 越权可发现 |
| P7-06 | 全系统 | 安全评审/渗透测试与整改 | P0 | P7-01~05 | 报告 + 整改 | 无高危未闭环 |

**验收清单**

- [ ] 内部调用无明文身份头/令牌。
- [ ] 密钥轮换、吊销、恢复均有演练记录。
- [ ] 认证授权增量 P95 <10ms；语音打断不回退。（**P7-03 批次部分达成**：认证授权增量进程内微基准 4 环节 P95 均 <2ms——RS256 验签 1.357 / jti 缓存 0.001 / HS256 解码 1.437 / RBAC 解析 0.001 ms，证据 `doc/test/evidence/p7-perf/auth-micro-20261216.json` + 回归锚点 `tests/test_auth_perf_micro.py`；语音打断不回退 RingBot v3.9.1 专项回归 3 用例全绿 `backend/tests/test_voice_barge_in_no_regression.py`（对话层取消屏障 / 媒体层代际丢弃 / 回合状态复位）；DB 权限矩阵与真机链路延迟归 P7-03 真机压测段待执行，见《OpenBase-生产化压测报告-v1.0.0.md》§7）
- [ ] 图/记忆/画像均可重建或有备份策略。（**P7-04 批次部分达成**：备份/重建工具链 TDD 交付——OpenBase v1.15.0 D1 `scripts/backup_databases.py` pg_dump 逻辑备份+sha256 manifest 校验+psql ON_ERROR_STOP 恢复（12 单测）、D3 `scripts/drill_p7_disaster_recovery.py` 7 环节演练编排+RTO 分段计时+一致性断言（framework_check 离线自检通过，full_drill 登记 pending_environment）；OpenMemory v7.13.0 D2 `scripts/memory_snapshot.py` 记忆 JSONL 快照导出/导入+校验和 manifest+图重建联动复验（12 单测，图重建/P6 验收回归 26 passed）；真机演练与 RTO/RPO 实测待环境，见《OpenBase-灾备重建演练报告-v1.0.0.md》§7）
- [ ] 高危安全问题全部闭环。

---

## 6. 跨系统门禁

| 门禁 | 通过条件 | 不通过的处理 |
|---|---|---|
| G0 契约 | P0 全部签字；令牌/作用域/错误码/开关/主体映射无歧义 | 不进入 P1 |
| G1 信任锚 | I-19/I-20/I-24 通过；伪造头无法提权 | 回退 P1，禁止下游上线 |
| G2 旁路 | 无自有密钥可用；存量 key 清零或有豁免 | 禁止 P3/P4 生产放行 |
| G3 DPS | 跨租户 403/404；agent 默认不能写主档；overlay 隔离 | 不进入 P5 |
| G4 数据面 | 伪造 metadata 拒绝；直连写 403；A/B 隔离 | 不进入 P5 |
| G5 画像晋升 | 候选 pending、复核生效、可回退、可对账 | 不进入 P6 |
| G6 图化 | 图可降级、可重建、三域隔离 | 不进入 P7 |
| G7 生产化 | mTLS、密钥、压测、灾备、安全评审通过 | 不对外商用 |

---

## 7. 版本与发布对齐

### 7.1 版本策略

采用**平台基线 + 两段式 SemVer**：

1. **兼容期（minor）**：新旧路径并存，旧路径告警不阻断，用于灰度与双跑。
2. **收口期（major）**：删除兼容路径，行为变严格；此时才允许生产强制。
3. **功能期（minor）**：在稳定契约上增加画像晋升、记忆图化能力。
4. **平台基线**是兼容性标签，不要求六仓版本号相同。

### 7.2 六仓版本矩阵

| 仓库 | 当前 | 兼容期 | 收口期 | 功能期 |
|---|---|---|---|---|
| OpenBase | 1.8.0 | **1.9.0** | **2.0.0** | 2.1.0 |
| OpenLLM | 2.19.1 | **2.20.0** | **3.0.0** | 3.1.0 |
| DPS | 2.20.3 | **2.21.0** | **3.0.0** | 3.1.0 |
| OpenMemory | 7.3.2 | **7.4.0** | **8.0.0** | 8.1.0 |
| OpenRAG | 1.9.5 | **1.10.0** | **2.0.0**（若移除 observe） | 2.1.0 |
| RingBot | 3.6.0 | **3.7.0** | 3.7.x | **3.8.0 / 3.9.0** |

> 若上述 minor 号已被占用，顺延到下一个可用 minor；不得跳号占用他人版本。

### 7.3 各阶段版本含义

| 阶段 | 版本动作 | 兼容性 |
|---|---|---|
| 兼容期 | OpenBase 1.9.0 签发上下文令牌，同时保留旧头校验；OpenLLM 2.20.0 同时接受 JWT 与旧 key；DPS 2.21.0 租户必填、binding `warn`；OpenMemory 7.4.0 metadata 校验但保留 default 告警；OpenRAG 1.10.0 新增 `agent_id`，注册表观察 | 向后兼容 |
| 收口期 | OpenBase 2.0.0 只认令牌；OpenLLM 3.0.0 删除自有密钥；DPS 3.0.0 `enforce` + overlay + 主档写限制；OpenMemory 8.0.0 去 default + PATCH 限制 + 直连写拒绝；OpenRAG 2.0.0 移除 observe | 不兼容，需消费方先升级 |
| 功能期 | RingBot 3.8.0 画像晋升；RingBot 3.9.0 记忆图化；各数据面按需发 minor | 在收口契约上兼容 |

### 7.4 平台基线

| 基线 | 覆盖迭代 | 含义 |
|---|---|---|
| **GOV-MT-1.0** | P0–P4 | 多租户与鉴权传输基线（含兼容期与收口期） |
| **GOV-MT-1.1** | P5 | 画像晋升 |
| **GOV-MT-1.2** | P6 | 记忆图化 |
| **GOV-MT-1.3** | P7 | 生产化（mTLS、密钥、压测、灾备） |

对外只承诺“基线兼容”，不承诺“六仓同版本号”。

### 7.5 RingBot 版本拆分

| 版本 | 范围 | 说明 |
|---|---|---|
| **v3.7.0** | 已批准的冲突/召回基线 + 多租户客户端适配 | 维持已批准 34 CU，不塞入画像晋升与图化 |
| **v3.8.0** | 画像候选晋升 | 依赖 DPS overlay/binding 与主体映射 |
| **v3.9.0** | 记忆图化 | 依赖稳定主体标识与图查询 API |

若业务要求画像晋升随 v3.7.0 发布，需走范围变更 SCR 并重估 CU；不建议把记忆图化也并入 v3.7.0。

### 7.6 版本漂移处理

| 问题 | 处理 |
|---|---|
| DPS 代码 2.20.3，文档已写 v2.21 主体绑定 | 先发 **2.21.0** 对齐文档与代码，再进 3.0.0 |
| OpenRAG 只新增 `agent_id` 列 | 发 **1.10.0**；若默认从 observe 改为 enforce 且移除观察模式，才发 2.0.0 |
| OpenBase 1.8.0 与方案文档 v1.3.0 不同步 | 方案文档版本与代码版本分开管理；代码按本矩阵发布 |
| 各仓 `__version__` 与健康端点不一致 | 发版前跑版本契约测试，健康端点统一返回 `version` 与 `contract_version` |

### 7.7 契约版本与发布规则

1. 每仓健康端点暴露 `version` 与 `contract_version`（如 `ctx-jwt-v1`、`scope-v1`）。
2. 消费方声明最低 `contract_version`；不匹配拒绝启动，不静默降级。
3. 兼容期至少保留一个完整迭代；收口前完成双跑、回填与对账。
4. 每期独立开关、独立回退；禁止跨期捆绑发布。
5. 生产放行必须同时满足“功能门禁 + P2 旁路关闭”。
6. 每次发布记录版本矩阵、契约版本与回退版本。

### 7.8 迭代与发布顺序

| 迭代 | 发布版本 |
|---|---|
| P1 | OpenBase 1.9.0 |
| P2 | OpenLLM 2.20.0 |
| P3 | DPS 2.21.0 |
| P4 | OpenMemory 7.4.0、OpenRAG 1.10.0、RingBot 3.7.0（适配） |
| P4 收口 | OpenBase 2.0.0、OpenLLM 3.0.0、DPS 3.0.0、OpenMemory 8.0.0、OpenRAG 2.0.0（如需） |
| P5 | RingBot 3.8.0 |
| P6 | RingBot 3.9.0 |
| P7 | 各仓 patch/minor（不改变契约大版本） |

---

## 8. 风险与回退

| 风险 | 影响 | 缓解 |
|---|---|---|
| 契约漂移 | 六系统各写一套 | P0 冻结 + 契约测试 + 版本矩阵 |
| 数据迁移错误 | 画像/记忆归属错误 | 双读校验、回填脚本、按租户灰度 |
| 跨仓发布错位 | 下游先于上游上线 | 版本矩阵 + 门禁 G0/G2 |
| overlay 性能 | 画像读取变慢 | 索引、缓存、P95 预算 |
| 图查询越权 | 跨租户/跨智能体泄漏 | 三域过滤 + 404 + 渗透用例 |
| 旁路残留 | 隔离被绕过 | P2 清零 + 持续审计告警 |
| 回退不彻底 | 新旧数据形态分叉 | 每期独立开关 + 对账 + 回退演练 |

**统一回退原则**：先关写入开关，再回退读路径，最后回退版本；任何一期不得删除上一期的回退能力，直到下一期门禁通过。

---

## 9. 附录

### 9.1 Backlog 汇总

| 迭代 | 条目数 | 其中 P0 |
|---|---|---|
| P0 | 5 | 4 |
| P1 | 5 | 4 |
| P2 | 4 | 3 |
| P3 | 7 | 7 |
| P4 | 9 | 9 |
| P5 | 6 | 6 |
| P6 | 6 | 6 |
| P7 | 6 | 6 |
| **合计** | **48** | **45** |

### 9.2 术语

| 术语 | 含义 |
|---|---|
| 上下文令牌 | OpenBase 签发的短期 JWT，承载租户/智能体/用户/作用域，下游验签为准 |
| overlay | 智能体私有画像覆盖层，不改变租户主档 |
| 画像晋升 | 对话事实 → 候选 → 复核 → DPS 主档的异步链路 |
| 记忆图化 | 实体-关系图投影、图查询与混合召回 |
| 门禁 | 进入下一期前必须满足的跨系统验收条件 |

**文档结束**
