# P0 外部自然人注册与主体绑定流程

## 1. 文档元信息

| 项目 | 内容 |
|---|---|
| 文档编号 | OB-SPEC-GOV-MT-P0-REG |
| 文档版本 | v1.0.0 |
| 状态 | [Draft] 待业务/安全评审 |
| 上游 | [P0 契约冻结包](spec.md)、[开关映射表](switch-mapping.md) |
| 创建/更新 | 2026-12-15 |

### 修订历史

| 版本 | 日期 | 修改摘要 |
|---|---|---|
| v1.0.0 | 2026-12-15 | 首版：外部自然人必须注册、`subject_ref` 绑定、未注册拒绝、号码变更与跨租户规则 |

## 2. 原则

1. **先注册、后写入**：未注册主体不得写入记忆、画像、图数据。
2. **账号与归属分离**：`user_id` 是平台账号；`subject_ref` 是租户内数据归属键；二者一对一绑定。
3. **不建匿名主体**：不存在“只有 subject_ref、没有平台账号”的外部自然人。
4. **默认不跨租户**：跨租户关联必须显式授权并审计。
5. **subject_ref 不是凭据**：它不能用于登录或换令牌，只用于数据归属与检索。

## 3. 术语

| 术语 | 含义 |
|---|---|
| 平台账号 | OpenBase `users` 中的自然人 principal |
| `subject_ref` | `<org_code>:<normalized_phone>`，租户内稳定归属键 |
| `person_id` | DPS 画像主体标识 |
| 绑定 | `subject_ref ↔ user_id ↔ person_id` 的持久关系 |

## 4. 主流程

```text
首次接触/入驻
  → 1. 校验单位与手机号
  → 2. 创建或复用平台账号（user_id）
  → 3. 生成 subject_ref = <org_code>:<normalized_phone>
  → 4. 建立绑定（subject_ref, user_id, tenant_code, person_id）
  → 5. 写入记忆/画像前 resolve 校验
  → 6. 审计与回执
```

### 4.1 注册

1. 由单位管理员或首次服务流程发起注册，提交 `org_code`、手机号、姓名/标识。
2. 校验手机号归属与单位授权；通过后创建或复用平台账号。
3. 生成 `subject_ref`；同一 `(tenant_code, subject_ref)` 只允许一个有效绑定。
4. 创建 DPS `person_id` 并写入 `subject_person_binding`（可异步，但写入记忆/画像前必须完成）。

### 4.2 写入前校验

RingBot 在首次写入记忆/画像前调用 `resolve`：

- 命中且 `status=active`：继续，携带 `user_id`、`subject_ref`、`session_id`。
- 未命中：返回 `PERM_SUBJECT_NOT_REGISTERED`，引导注册；**不得**降级为 default 租户或匿名写入。
- 绑定失效/待审核：返回 403，不写入。

### 4.3 号码变更

1. 新号码生成新 `subject_ref`，旧 `subject_ref` 保留为历史。
2. 新旧 `subject_ref` 绑定到同一 `user_id` 与 `person_id`（经人工/单位确认）。
3. 历史数据不迁移、不改写；查询按绑定关系合并展示。

### 4.4 跨租户

1. 默认禁止同一自然人在不同租户间自动关联。
2. 需要汇总时，由授权方发起显式关联申请，记录授权人、范围、有效期。
3. 关联只影响读取聚合，不改变数据归属租户。

## 5. 建议接口契约（P1 实现）

> 以下为 P0 冻结的接口语义，路径可在 P1 按 OpenBase 路由规范微调。

### 5.1 注册

`POST /api/v1/identity/subjects/register`

```json
{
  "tenant_code": "gov-a",
  "org_code": "org-001",
  "phone": "13800000000",
  "display_name": "张三",
  "idempotency_key": "reg-20261215-0001"
}
```

响应：

```json
{
  "user_id": "u_123",
  "subject_ref": "org-001:13800000000",
  "status": "active",
  "person_id": "p_456"
}
```

### 5.2 解析

`GET /api/v1/identity/subjects/resolve?tenant_code=gov-a&subject_ref=org-001:13800000000`

- 200：返回 `user_id/person_id/status`。
- 403 `PERM_SUBJECT_NOT_REGISTERED`：未注册。
- 403 `PERM_TENANT_MISMATCH`：跨租户。

### 5.3 绑定/换号

`POST /api/v1/identity/subjects/{subject_ref}/bind`

```json
{
  "user_id": "u_123",
  "person_id": "p_456",
  "reason": "phone_change",
  "evidence_ref": "ticket-789"
}
```

- 幂等：同一绑定重复提交返回同一结果。
- 换号必须带 `evidence_ref`，并保留旧绑定历史。

## 6. 数据模型（建议）

| 表 | 关键列 | 说明 |
|---|---|---|
| `users` | `id`、`tenant_id`、`subject_type`、`status` | 平台账号；外部自然人也在此 |
| `subject_bindings` | `tenant_code`、`subject_ref`、`user_id`、`org_code`、`status`、`valid_from`、`valid_to` | 归属键与账号绑定 |
| `subject_person_binding` | `tenant_id`、`subject_ref`、`person_id`、`relation` | DPS 主体映射 |

约束：

- `(tenant_code, subject_ref)` 唯一有效；
- `subject_ref` 与 `user_id` 一对一（同一租户内）；
- 换号保留历史，不物理删除；
- 所有写入带 `request_id` 与操作者。

## 7. RingBot 接入

1. 首次通话/首次写入前调用 `resolve`。
2. 未注册：走注册引导，不写记忆/画像；不得使用 `tenant-1`/`default` 兜底。
3. 已注册：写入携带 `user_id`、`subject_ref`、`session_id`。
4. 号码变更：旧会话仍按旧 `subject_ref` 查询，新会话用新键；展示层按绑定合并。
5. 注册失败/超时：降级为“仅当前会话临时数据”，不落长期记忆。

## 8. 安全与审计

- 注册需单位授权或人工审核；手机号需验证。
- `subject_ref` 不得作为登录凭据；日志中脱敏手机号。
- 绑定/换号/跨租户关联全部审计：操作者、原因、证据、前后值。
- 未注册拒绝、跨租户拒绝单独告警。

## 9. 错误码

| code | HTTP | 场景 |
|---|---|---|
| `PERM_SUBJECT_NOT_REGISTERED` | 403 | 未注册主体写入 |
| `PERM_TENANT_MISMATCH` | 403 | 跨租户 |
| `PERM_BINDING_CONFLICT` | 409 | 绑定冲突/重复有效绑定 |
| `PARAM_INVALID_PHONE` | 400 | 手机号格式/归属无效 |
| `BIZ_ORG_NOT_AUTHORIZED` | 403 | 单位无授权 |

## 10. 验收用例

- [ ] 未注册手机号首次写入被拒绝，返回 `PERM_SUBJECT_NOT_REGISTERED`。
- [ ] 注册后写入成功，`user_id/subject_ref/person_id` 一致。
- [ ] 重复注册幂等，不产生重复账号/绑定。
- [ ] 换号后旧键保留、新键生效，历史可查。
- [ ] 跨租户 resolve 默认 403。
- [ ] 注册/换号/跨租户操作均有审计。
- [ ] RingBot 不再使用 `tenant-1`/`default` 兜底。

## 11. 待确认

| 事项 | 说明 |
|---|---|
| 手机号验证方式 | 短信验证码/单位名册/人工审核 |
| 单位授权模型 | 单位管理员审批或政务目录授权 |
| 注册入口 | 首次通话内引导或独立入驻页 |
| 数据保留 | 注销后记忆/画像保留期与删除策略 |
