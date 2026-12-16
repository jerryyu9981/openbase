# OpenBase P4 多租户：代理契约测试实施方案

## 1. 文档元信息

| 项目 | 内容 |
|---|---|
| 文档编号 | OB-DESIGN-P4-PROXY-CONTRACT |
| 文档版本 | v1.0.0 |
| 状态 | [Draft] 待评审 |
| 上游 | [跨系统多租户迭代计划 v1.1.0 §5.5](planning/OpenBase-跨系统多租户迭代计划-v1.1.0.md)、[gov-mt-p0 契约 spec](specs/gov-mt-p0/spec.md)、[switch-mapping §3](specs/gov-mt-p0/switch-mapping.md) |
| 涉及任务 | P4-06（OpenBase 侧；依赖 OpenMemory P4-01~05 已落地，04290fc） |
| 版本落点 | 四源 **1.10.0**（pyproject / `openbase/__init__.py` / `openbase-ui/package.json` / `package-lock.json`；顺带修复既有版本漂移 1.4.12/1.8.0/1.9.4） |
| 创建/更新 | 2026-12-16 |

### 修订历史

| 版本 | 日期 | 修改摘要 |
|---|---|---|
| v1.0.0 | 2026-12-16 | 首版：P4-06 代理契约测试集 + PATCH 委托鉴权缺口修复 |

## 2. 目标与范围

交付 P4-06 代理契约测试集（TDD）：验证 OpenBase memory-proxy 五端点
（remember/recall/PATCH/list/forget）**代理通道与直连通道行为一致**，并验收
gov-mt-p0 §5.5 验收清单中 OpenBase 侧三项：

1. 伪造 metadata 作用域字段被服务端（OpenMemory）拒绝 → 代理保真透传；
2. 绕过 OpenBase 直连写 403（代理通道放行、直连通道拒绝的双通道差异契约）；
3. 代理注入作用域身份头（X-Tenant-ID/X-Agent-Id/X-User-ID），同租户 A/B
   智能体隔离语义在上游生效。

不含：OpenLLM/DPS/RingBot 侧改造；OpenMemory 本体（已由 04290fc 批次交付）。

## 3. 设计与落地

### 3.1 契约测试集（新增 [tests/test_p4_proxy_contract.py](../../tests/test_p4_proxy_contract.py)，11 例）

上游以**契约模拟器** `ContractUpstreamClient` 按 OpenMemory P4 已落地语义模拟
（无跨仓联调依赖），断言分四组：

| 组 | 用例 | 契约点 |
|---|---|---|
| 作用域头注入 | remember 转发 | X-Tenant-ID/X-Agent-Id/X-User-ID/X-API-Key/X-Proxy-Source 五头装配；body（含 metadata 作用域键）原样透传 |
| 伪造拒绝透传 | remember ×2 | metadata.agent_id / metadata.tenant_code 与 claims 不一致 → 上游 403 `PERM_CLAIM_MISMATCH`，代理保真透传（状态码+业务码不丢失不重写） |
| 双通道一致 | recall/PATCH/list/forget | recall filters 透传 + agent 过滤；PATCH 白名单（非白名单字段丢弃，直连上游本就忽略，行为收敛一致）；metadata `supersedes` 透传；list 分页 offset/limit 原生转发；forget 统一信封 |
| 隔离与收口 | 直连写 / fail-closed | 直连通道写 → 403 `PERM_WRITE_PATH_FORBIDDEN`、代理通道放行；上游不可达 → 502 `SYS_502` 无本地写回退 |

### 3.2 缺口修复：PATCH 委托鉴权对齐（[memory_proxy.py](../../openbase/modules/proxy/memory_proxy.py)）

TDD RED 暴露的真实契约缺口：`PATCH /memories/{id}` 原用 `get_current_user`
（拒绝委托令牌 → `PERM_FORBIDDEN`），与 remember/recall/forget/list 的
`require_delegated_scope` 不一致——**agent 委托通道无法 PATCH**，OpenMemory
P4-03 agent 闸（`PERM_IMMUTABLE_FIELD`）在代理链路上不可达。

修复：PATCH 鉴权对齐为
`require_delegated_scope(scope="memory:write", audience=PROXY_SOURCE_MEMORY)`；
user JWT 回退不变；R4 白名单与审计逻辑不动。

### 3.3 错误码透传矩阵（验收对照）

| 上游响应 | 代理响应 | 验收项 |
|---|---|---|
| 403 `PERM_CLAIM_MISMATCH` | 403 同码保真 | 伪造作用域字段被拒绝 |
| 403 `PERM_IMMUTABLE_FIELD` | 403 同码保真 | agent 改 owner/supersedes 被拒 |
| 401 `AUTH_TENANT_ID_MISSING` | 401 同码保真 | 缺租户 fail-closed |
| 403 `PERM_WRITE_PATH_FORBIDDEN`（直连通道） | 直连 403 / 代理放行 | 绕过 OpenBase 直连写 403 |
| 502 `SYS_502`（上游不可达） | 502 无本地回退 | fail-closed 不静默 |

适配器契约：`_adapt_response` 错误码提取顺序 `body.error > body.code > detail.*`
保真透传；错误 detail 细节不透传（既有行为，测试按此断言）。

## 4. 验证

- P4-06 新用例 11 例 + 既有 `test_memory_proxy.py` 28 例全 GREEN；
- `ruff check` + `ruff format`（改动文件）0 错误；
- 全量回归见 §6 结果记录。

## 5. 风险与后续

- PATCH 鉴权放开委托通道后，越权防护由上游 OpenMemory P4-03 agent 闸 +
  代理 R4 白名单双层兜底；建议收口期在 OpenLLM 侧同步核验 memory:write 委托
  签发面；
- 契约模拟器与 OpenMemory 实现存在漂移风险：OpenMemory 语义演进时需同步
  更新模拟器（文件头已注明对齐来源）；
- 版本漂移修复（1.4.12/1.8.0/1.9.4 → 1.10.0）影响 `/health`、OpenAPI 与
  前端版本展示，全量回归已覆盖。

## 6. 回归结果记录

- **P4-06 专项**：`tests/test_p4_proxy_contract.py` 11 例全 GREEN；既有
  `test_memory_proxy.py` 28 例全 GREEN（PATCH 鉴权对齐无回归）；
- **编码契约**：`test_source_encoding_contract.py`（跨仓 BOM 扫描）7 例全
  GREEN——期间暴露并修复 OpenRAG 侧 P4-08 测试文件 UTF-8 BOM 违规
  （`tests/unit/api/test_api_routes_agent_scope.py` 去 BOM + 补 9 处
  docstring，OpenRAG 仓内 lint 0 错误、9 例 GREEN，另单提交）；
- **全量回归**：`python -m pytest tests` 完整运行，0 FAILED（缓存
  lastfailed 5 条经定向复跑核实均为已删除/改名用例的陈旧记录）；
- **lint**：改动文件 `ruff check` + `ruff format` 0 错误。
