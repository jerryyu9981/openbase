# OpenBase-DPS主体绑定代理-需求立项-v1.1.0

| 项 | 内容 |
|---|---|
| 文档编号 | OpenBase-REQ-BIND-PROXY-v1.1.0 |
| 版本 | **v1.1.0** |
| 状态 | **[Approved]**（§10 三项已裁定，可进入设计/开发） |
| 适用环境 | Dev / Test / Pro |
| 编写人 | AA-OpenBase-Dev |
| 创建日期 | 2026-11-30 |
| 关联文档 | DPS《主体与person绑定及画像访问控制设计文档 v1.2.0》（DPS-DES-BIND-v1.2.0） |

## 修订历史

| 版本 | 日期 | 修改人 | 修改内容 |
|---|---|---|---|
| v1.0.0 | 2026-11-30 | AA-OpenBase-Dev | 首版立项：在 OpenBase 增加 DPS 主体绑定管理代理，使外接 agent（RingBot）通过统一入口维护绑定 |
| v1.1.0 | 2026-11-30 | AA-OpenBase-Dev | 评审裁定 §10 三项：权限点命名采纳、允许 `sk-agent-*` 调用写接口、批量上限维持 500；状态转 `[Approved]` |

---

## 1. 背景

DPS 已完成"主体↔person 绑定 + 画像访问控制"（方案 A），绑定管理接口仅在 DPS 管理面暴露：

```
POST   /api/v2/subject-bindings
GET    /api/v2/subject-bindings?subject_id=&person_id=
PATCH  /api/v2/subject-bindings/{binding_id}
DELETE /api/v2/subject-bindings/{binding_id}
PUT    /api/v2/subject-bindings/batch
```

外接 agent（RingBot）以 `sk-agent-*` 直连 OpenBase，不具备 DPS 管理面访问能力。当前若需维护绑定，必须由平台管理员直连 DPS，与"统一入口、统一鉴权、统一审计"的接入原则不符。

## 2. 目标

| 编号 | 目标 | 度量 |
|---|---|---|
| G1 | 外接 agent 与用户可通过 OpenBase 统一入口维护绑定 | 5 个代理端点可用 |
| G2 | 复用 OpenBase 现有身份重建与权限体系 | 出站头由 `build_outbound_headers` 生成，不信任客户端 |
| G3 | 操作可审计 | 每次写操作落审计日志（含 tenant/subject/person/action） |
| G4 | 零回归 | 全量测试 0 failed |

## 3. 范围

### 3.1 范围内

- OpenBase 新增 `dps_proxy` 绑定子路由（5 个端点，1:1 代理 DPS）
- 权限点 `dps:binding:manage`（读写）与 `dps:binding:read`（只读）
- 写操作审计落痕
- 契约测试与回归

### 3.2 范围外

- DPS 侧绑定表与鉴权逻辑（已完成，不改）
- 终端用户级隔离（方案 A 明确不做）
- 委托能力（`sk-agent` 不支持，不在本次）

## 4. 功能需求

### US-1 查询绑定（只读）

> 作为平台管理员/agent 管理员，我希望通过 OpenBase 查询指定主体或 person 的绑定关系，以便核对授权范围。

**验收标准**
- AC-1.1 `GET /api/v1/dps-proxy/subject-bindings?subject_id=&person_id=` 返回 DPS 结果；
- AC-1.2 租户强制取自已认证上下文，忽略客户端自报；
- AC-1.3 无 `dps:binding:read` 权限 → 403。

### US-2 创建绑定

> 作为 agent 管理员，我希望为 agent 绑定可访问的 person，以便其画像接口通过鉴权。

**验收标准**
- AC-2.1 `POST /api/v1/dps-proxy/subject-bindings` 成功返回 201；
- AC-2.2 重复绑定 → 409（透传 DPS `PARAM_SUBJECT_BINDING_CONFLICT`）；
- AC-2.3 `subject_type` 仅允许 `user` / `agent`，非法 → 422；
- AC-2.4 写操作落审计日志。

### US-3 修改/解绑

**验收标准**
- AC-3.1 `PATCH .../{binding_id}` 可改 `relation`/`status`；
- AC-3.2 `DELETE .../{binding_id}` 为软删（`status=inactive`）；
- AC-3.3 解绑后 `binding_mode=enforce` 下该主体访问目标 person → 403；
- AC-3.4 写操作落审计日志。

### US-4 批量覆盖

> 作为管理员，我希望按主体一次性覆盖绑定集合，以便批量导入/同步。

**验收标准**
- AC-4.1 `PUT .../subject-bindings/batch` 单次 ≤500，超限 → 422；
- AC-4.2 `manual` 不被 `auto` 覆盖（透传 DPS 合并规则）；
- AC-4.3 整个批量在事务内，任一失败全回滚。

### US-5 越权防护

**验收标准**
- AC-5.1 非超管只能操作本租户绑定；跨租户 → 404（不泄露存在性）；
- AC-5.2 客户端伪造 `X-Tenant-ID`/`X-User-ID` 不生效（由网关重建）；
- AC-5.3 超管跨租户操作需显式传 `tenant_code` 且落审计。

## 5. 接口设计

### 5.1 路由

| 方法 | OpenBase 路径 | 转发 DPS | 权限点 |
|---|---|---|---|
| GET | `/api/v1/dps-proxy/subject-bindings` | `GET /api/v2/subject-bindings` | `dps:binding:read` |
| POST | `/api/v1/dps-proxy/subject-bindings` | `POST /api/v2/subject-bindings` | `dps:binding:manage` |
| PATCH | `/api/v1/dps-proxy/subject-bindings/{binding_id}` | `PATCH /api/v2/subject-bindings/{binding_id}` | `dps:binding:manage` |
| DELETE | `/api/v1/dps-proxy/subject-bindings/{binding_id}` | `DELETE /api/v2/subject-bindings/{binding_id}` | `dps:binding:manage` |
| PUT | `/api/v1/dps-proxy/subject-bindings/batch` | `PUT /api/v2/subject-bindings/batch` | `dps:binding:manage` |

### 5.2 身份头（出站，由 `build_outbound_headers` 生成）

| 头 | 来源 |
|---|---|
| `X-Tenant-ID` | 认证上下文（可经 value_map 映射） |
| `X-User-ID` | 认证主体 |
| `X-Agent-Id` | `subject_type=agent` 时注入 |
| `X-Subject-ID` | `{tenant_code}_{subject_id}` |
| `X-Proxy-Source` | `dps-proxy` |

### 5.3 请求/响应

- 请求体沿用 DPS 契约（`subject_id`、`subject_type`、`person_id`、`relation`、`status`、`source`）；
- 响应透传 DPS 状态码与 `{code, message, detail, request_id}` 结构；
- OpenBase 侧新增错误码：
  - `PERM_DPS_BINDING_FORBIDDEN`（403，无权限）
  - `BIZ_DPS_BINDING_UPSTREAM_ERROR`（502，上游异常）

## 6. 非功能需求

| 类别 | 要求 |
|---|---|
| 性能 | 代理额外开销 ≤50ms（p95，不含上游） |
| 安全 | 身份只取自认证上下文；写操作 100% 审计；不在日志记录 PII |
| 可靠性 | 上游超时 10s；失败不产生部分写入（批量依赖上游事务） |
| 兼容性 | 未启用时不改变现有任何路由行为 |
| 可维护性 | 复用 `dps_proxy` 现有 `_forward` / 头装配，不新增 HTTP 客户端 |

## 7. 风险与依赖

| 风险 | 影响 | 缓解 |
|---|---|---|
| 绑定误操作导致大批 403 | 业务中断 | 提供批量查询与解绑；变更前先 `binding_mode=warn` |
| 权限点粒度过粗 | 越权风险 | 读/写分离两个权限点 |
| 上游 DPS 版本差异 | 契约漂移 | 契约测试锁定 5 个端点字段 |

**依赖**：DPS v1.2.0（绑定 API 已上线）。

## 8. 实施批次（建议）

| 批次 | 内容 | 验收 |
|---|---|---|
| B1 | 只读端点 + 权限点 + 审计 | AC-1.x、AC-5.1/5.2 |
| B2 | 创建/修改/删除 | AC-2.x、AC-3.x |
| B3 | 批量覆盖 + 回归 | AC-4.x、全量 0 failed |

## 9. 验收总则

- 契约测试 ≥12 条（每端点正例/反例 + 越权/跨租户）；
- `python -m pytest tests` 全绿；
- `python -m ruff check openbase tests` 0 错误；
- 覆盖率 ≥90%（新增模块）。

## 10. 评审裁定（2026-11-30）

| 编号 | 待确认项 | 裁定 | 设计要求 |
|---|---|---|---|
| R1 | 权限点命名 | 采纳 `dps:binding:read` / `dps:binding:manage` | 读/写分离，两权限点均需注册进权限预设 |
| R2 | `sk-agent-*` 是否可调用写接口 | **允许** | agent 主体持 `dps:binding:manage` 即可写；写操作强制租户过滤 + 100% 审计；跨租户 404 |
| R3 | 批量上限 | 500 合适，维持 | 超限 422，整批事务回滚 |
