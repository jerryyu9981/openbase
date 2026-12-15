# P0 契约冻结任务清单

## 1. 文档元信息

| 项目 | 内容 |
|---|---|
| 文档编号 | OB-SPEC-GOV-MT-P0-TASKS |
| 文档版本 | v1.0.4 |
| 状态 | [Draft] 待六系统会签 |
| 上游 | [P0 契约冻结包](spec.md)、[机器可读契约](contract.json) |
| 创建/更新 | 2026-12-15 |

### 修订历史

| 版本 | 日期 | 修改摘要 |
|---|---|---|
| v1.0.0 | 2026-12-15 | 首版：P0-01~07 任务与会签检查 |
| v1.0.1 | 2026-12-15 | 按用户裁定关闭 Q1~Q4；新增 P0-05b 注册开通与 P0-05c 未注册拒绝 |
| v1.0.2 | 2026-12-15 | P0 收口：补开关映射表、注册/绑定流程，更新任务状态与产出物 |
| v1.0.3 | 2026-12-15 | 新增评审与签字记录；P0-07 标为“记录已生成，待人工签字” |
| v1.0.4 | 2026-12-15 | 项目负责人批准执行：P0-07 关闭，契约包状态 [Draft]→[Approved]，授权提交并进入 P1 |

## 2. 任务清单

| ID | 任务 | 负责 | 依赖 | 交付物 | 状态 |
|---|---|---|---|---|---|
| P0-01 | 上下文令牌契约定稿 | OpenBase | — | spec §3 + schema | [x] 初稿 |
| P0-01a | claims/`aud`/TTL/JWKS 评审 | 六系统 | P0-01 | 会签记录 | [ ] |
| P0-01b | Token Schema 校验用例 | OpenBase | P0-01 | 拒绝缺字段/错 aud/过期/重放 | [ ] |
| P0-02 | 作用域键与落列映射定稿 | OpenBase | — | spec §4 | [x] 初稿 |
| P0-02a | 各系统落列确认（tenant/agent/user/session） | 六系统 | P0-02 | 映射表签字 | [ ] |
| P0-03 | 错误码与 401/403/404 语义定稿 | OpenBase | P0-02 | spec §5 | [x] 初稿 |
| P0-03a | 各系统错误码适配清单 | 六系统 | P0-03 | 适配表 | [ ] |
| P0-04 | fail-closed 开关契约名与目标值 | OpenBase | P0-02 | spec §6 + contract.json | [x] 初稿 |
| P0-04a | 各系统配置映射表 | 六系统 | P0-04 | [switch-mapping.md](switch-mapping.md) | [x] 初稿 |
| P0-04b | 开关映射表评审与同名冲突检查 | 六系统 | P0-04a | 评审记录 | [ ] |
| P0-05 | 外部 `subject_ref ↔ person_id` 裁定 | 业务/架构/安全 | — | 裁定记录 | [x] 已裁定 |
| P0-05a | 号码变更/复用、跨租户关联规则 | 业务/安全 | P0-05 | 规则说明 | [x] 已裁定 |
| P0-05b | 外部自然人注册与账号开通流程 | OpenBase/业务 | P0-05 | [registration-flow.md](registration-flow.md) | [x] 流程初稿 |
| P0-05c | 未注册主体拒绝策略（`PERM_SUBJECT_NOT_REGISTERED`） | 六系统 | P0-05 | 错误码 + 用例 | [ ] |
| P0-06 | 版本矩阵与 `contract_version` 对齐 | OpenBase | — | 计划 §7 + 各仓检查 | [x] 初稿 |
| P0-07 | 六系统会签 | 六系统 | P0-01~06 | [signoff.md](signoff.md) | [x] 已批准（项目负责人 2026-12-15；负责人补签留待例行） |

## 3. 会签检查

- [ ] OpenBase：令牌签发/验签、代理强制、租户注册表
- [ ] OpenLLM：关闭自有密钥、只接受 JWT、写回收口
- [ ] DPS：租户必填、binding、overlay、主档写限制
- [ ] OpenMemory：metadata 六键、PATCH 限制、去 default
- [ ] OpenRAG：`agent_id`、集合归属、注册表 enforce
- [ ] RingBot：`subject_ref`、无本地兜底租户

### 产出物

| 文件 | 说明 |
|---|---|
| [spec.md](spec.md) | 契约主文档 |
| [contract.json](contract.json) | 机器可读契约 |
| [context-token.schema.json](context-token.schema.json) | Token Schema |
| [switch-mapping.md](switch-mapping.md) | 各仓开关映射表 |
| [registration-flow.md](registration-flow.md) | 注册/绑定/换号/跨租户流程 |

## 4. 裁定结果

| 编号 | 事项 | 结论 | 状态 |
|---|---|---|---|
| Q1 | 外部自然人是否允许无平台账号 | **必须注册平台账号** | 已裁定 |
| Q2 | `subject_ref` 命名空间 | **`<org_code>:<normalized_phone>`** | 已裁定 |
| Q3 | 号码变更/复用合并规则 | **保留历史，新号码新键** | 已裁定 |
| Q4 | 跨租户同一自然人关联 | **默认不允许** | 已裁定 |

## 5. 退出条件

- [ ] P0-01~07 全部完成并签字。
- [ ] `contract.json` 可被六仓测试读取。
- [ ] Token Schema 校验用例通过。
- [ ] Q1~Q4 已裁定并记录。
- [ ] 开关映射表评审通过，无同名冲突与遗漏。
- [ ] 注册/绑定/换号流程评审通过；未注册拒绝策略实现并测试。
