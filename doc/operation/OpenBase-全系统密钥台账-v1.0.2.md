# OpenBase 全系统密钥台账

## 1. 文档元信息

| 项目 | 内容 |
|---|---|
| 文档编号 | OB-OPS-SECRET-INVENTORY-001 |
| 文档版本 | v1.0.2 |
| 状态 | [Review] 待安全、运维负责人评审 |
| 适用阶段 | Step 5 部署与运维（P7-02 交付物：密钥台账） |
| 编制 | AI（开发会话） |
| 评审 | 安全负责人、运维负责人（待签） |
| 创建日期 | 2026-12-16 |
| 最后更新 | 2026-12-17 |
| 关联文档 | [OpenBase-Vault/KMS托管评估 v1.0.0](./OpenBase-Vault-KMS托管评估-v1.0.0.md)（P7-02 ④ 评估结论：暂缓实施 + 触发条件）、[OpenBase-密钥轮换Runbook v1.2.0](./OpenBase-密钥轮换Runbook-v1.2.0.md)、[OpenBase-密钥轮换与吊销演练记录 v1.0.0](./OpenBase-密钥轮换与吊销演练记录-v1.0.0.md)（P7-02 ②③ 真机演练）、[OpenBase-服务间mTLS实施方案 v1.2.1](../design/OpenBase-服务间mTLS实施方案-v1.2.1.md)（附录 B 本机联调：服务/客户端证书材料实证）、[OpenBase-跨系统多租户迭代计划 v1.1.7](../planning/OpenBase-跨系统多租户迭代计划-v1.1.7.md)（§5.8 P7-02） |

### 修订历史

| 版本 | 日期 | 修改人 | 修改摘要 |
|---|---|---|---|
| v1.0.0 | 2026-12-16 | AI | 首版：六仓密钥类型/存储/注入/轮换/吊销矩阵、90 天轮换策略与到期检查机制（verify_secrets_age）、SecretsProvider 托管抽象层设计、manifest 模板 |
| v1.0.1 | 2026-12-17 | AI | P7-02 演练收口同步：关联文档更新（Runbook 升 v1.2.0、新增演练记录 v1.0.0）；RS256 轮换/吊销流程经真机演练实证（OpenLLM 侧吊销同步 mTLS 缺口已整改，见 OpenLLM v2.20.1） |
| v1.0.2 | 2026-12-17 | AI | P7-02 ④ 评估收口：新增《Vault/KMS托管评估 v1.0.0》关联（§4 接线前置四项经评估裁定**暂缓实施**，触发条件与 L1→L2→L3 迁移预案落盘）；抽象层现状（env 默认 + file 可选 + vault 预留拒启）维持不变 |

---

## 2. 目的与口径

本台账是 P7-02「Vault/KMS 托管、90 天轮换、吊销演练」交付物的单一事实源：登记六系统**全部密钥/凭据类型**的存放位置、注入方式、轮换周期、吊销方式与负责人。台账只登记**引用与元数据**，禁止记录任何密钥明文。

**90 天轮换策略**：

| 级别 | 密钥类型 | 周期 | 宽限 | 例外 |
|---|---|---|---|---|
| L1 | 令牌签名（JWT secret / RS256 kid） | 90 天 | 7 天 | 泄漏即轮（不等周期） |
| L1 | 服务 Key（ob_k_）、Agent Key | 90 天（`service_key_ttl_days`） | 24h（`service_key_rotate_grace_hours`） | 泄漏即吊 |
| L2 | 下游 API Key（X-API-Key / OpenLLM sk-） | 90 天 | 7 天 | 泄漏即吊 |
| L3 | 基础设施凭据（PG/Redis/Qdrant/Neo4j 口令） | 180 天 | 7 天 | 依赖 DB 侧能力，列入待办 |
| L3 | mTLS 证书（P7-01 内部 CA/leaf） | 365 天 | 0 | CA 泄漏全量重签 |

## 3. 密钥矩阵

### 3.1 OpenBase（信任锚）

| 密钥 | 存放/来源 | 注入 | 轮换 | 吊销 |
|---|---|---|---|---|
| `jwt_secret`（HS256） | env `OPENBASE_JWT_SECRET`（生产强制 RS256 后仅过渡用） | env | 90 天（`jwt_secret_previous` 双密钥宽限） | token_version |
| RS256 私钥（`jwt_rsa_private_key_path` + `kid`） | 文件路径（env 注入路径） | env | 90 天（Runbook §2） | JWKS 换 kid + 旧公钥摘除 |
| JWKS 附加公钥（`jwt_jwks_public_keys`） | env JSON | env | 随 RS256 轮换 | kid 移除 |
| 服务 Key（ob_k_） | DB（哈希） | — | 90 天 TTL + 24h 宽限，零中断轮换 | 即时（吊销增量 API） |
| Agent Key / MCP Key | DB/env（生产只存摘要或文件） | env/file | 90 天 | 即时（吊销增量 API） |
| OIDC client secret / mTLS 客户端证书 | env | env | 按提供方 | 提供方侧 |
| mTLS 材料（P7-01 CA/cert/key） | `certs/internal/`（文件） | 文件路径 env | 365 天（本台账 L3） | CA 重签 |
| 上游代理 Key（memory/rag/llm API Key） | env `OPENBASE_MEMORY_API_KEY` 等 | env | 90 天 | 下游即时 401 |
| DB/Redis 口令 | env（DB_URL 内嵌） | env | 180 天（L3 待办） | DB 侧 |

### 3.2 OpenLLM

| 密钥 | 存放/来源 | 轮换 | 吊销 |
|---|---|---|---|
| 自有 API Key（sk-openllm-，P2 已停发） | DB | 存量已吊销（P2-03） | 即时 401 |
| OpenBase JWT 验签 | JWKS URL + 缓存（未知 kid 强制刷新） | 随 OpenBase RS256 | 吊销增量同步（`openbase_revocation_*`） |
| 服务 Key / 同步凭据 | env | 90 天 | 吊销同步 |

### 3.3 OpenMemory

| 密钥 | 存放/来源 | 轮换 | 吊销 |
|---|---|---|---|
| 网关 X-API-Key（静态/managed rotated） | env + managed key | 90 天 | managed key 轮换通道 |
| OpenBase JWKS 验签 | JWKS URL + 实例缓存（kid 刷新） | 随 OpenBase | 服务端 401 |
| Qdrant/PG/Neo4j/Redis 凭据 | compose env | 180 天（L3 待办） | 基础设施侧 |

### 3.4 OpenRAG

| 密钥 | 存放/来源 | 轮换 | 吊销 |
|---|---|---|---|
| 服务级 X-API-Key（与 OpenBase `rag_api_key` 同密钥） | env | 90 天 | 即时 401 |
| OpenBase JWT 验签（RS256/JWKS） | `OPENRAG_API_OPENBASE_JWKS_URL` + 缓存 | 随 OpenBase | — |
| PG/Qdrant/ES/Redis 凭据 | compose env | 180 天（L3 待办） | 基础设施侧 |

### 3.5 DPS

| 密钥 | 存放/来源 | 轮换 | 吊销 |
|---|---|---|---|
| OpenBase JWT 验签 | JWKS 配置 + 缓存 | 随 OpenBase | **后台吊销同步**（`revocation_background.py` + 严格模式） |
| 服务账号密钥 / 静态 key / 应急 bypass / 事件 token | env（`src/config.py` §371-394） | 90 天 | 严格模式下同步收敛 |
| DB 凭据 | env | 180 天（L3 待办） | DB 侧 |

### 3.6 RingBot

| 密钥 | 存放/来源 | 轮换 | 吊销 |
|---|---|---|---|
| `JWT_SECRET_KEY` / `SECRET_KEY` | env（部署文档禁默认值） | 90 天（轮换使旧 token 失效） | 过期自然失效 |
| `OPENBASE_AGENT_KEY` / memory JWT / delegate API key | env（`backend/.env`） | 随 OpenBase 服务 Key 90 天 | OpenBase 侧即时吊销 |
| `AI_SECRET_ENCRYPTION_KEY` | env（独立） | 180 天 | — |
| Redis/OpenBase 连接凭据 | env | 180 天（L3 待办） | 基础设施侧 |

## 4. 托管抽象层（SecretsProvider，OpenBase v1.13.0）

- 配置：`OPENBASE_SECRETS_PROVIDER` = `env`（默认，零行为变化）| `file`（JSON 文件源）| `vault`（**预留未接线**，配置即拒绝启动）。
- 统一入口：`openbase.core.secret_provider.resolve_secret(key, default="")`。
- fail-fast 门禁：file 缺路径/文件非法/值类型不符拒绝启动；vault 未接线拒绝启动（禁静默降级）。
- **接线前置**（vault 启用条件）：① 部署 Vault/KMS 实例（含高可用与备份策略）；② AppRole/令牌认证接入；③ 密钥分级迁移计划（L1 → L2 → L3）经安全评审；④ 迁移期间台账同步更新。
- **评估结论（P7-02 ④，2026-12-17）**：[Vault/KMS托管评估 v1.0.0](./OpenBase-Vault-KMS托管评估-v1.0.0.md) 裁定**暂缓实施**——90 天轮换/吊销可用性已在 env/file 模式下真机实证（演练记录 v1.0.0），当前部署面（单机 compose、约 20 类静态密钥）成本收益不匹配；触发条件与 L1→L2→L3 迁移预案、接线改造清单见评估文档 §5/§6/§7，任一触发条件成立即重启评估。
- 消费接线：既有 settings 字段读取路径本批次不变；按台账分级（L1 优先）逐步切换至 `resolve_secret`。

## 5. 轮换到期检查（90 天机制）

脚本 [scripts/verify_secrets_age.py](../../scripts/verify_secrets_age.py)：按 manifest（台账机器可读清单，**不含密钥明文**）校验年龄——≤90 天 OK / 超期未超宽限 WARN / 超宽限或年龄未知 ERROR（退出码 1）。

manifest 模板（部署面维护，如 `secrets-manifest.json`）：

```json
[
  {"name": "openbase-jwt-rs256", "ref": "OPENBASE_JWT_RSA_PRIVATE_KEY_PATH",
   "rotated_at": "2026-12-16T00:00:00+0000", "max_age_days": 90, "grace_days": 7},
  {"name": "openmemory-api-key", "ref": "OPENBASE_MEMORY_API_KEY",
   "rotated_at": "2026-12-16T00:00:00+0000", "max_age_days": 90, "grace_days": 7}
]
```

接入：巡检任务/启动前检查 `python scripts/verify_secrets_age.py --manifest secrets-manifest.json --strict`。

## 6. 责任与流程

| 角色 | 职责 |
|---|---|
| 运维负责人 | 台账维护、manifest 更新、到期检查执行、轮换操作（Runbook） |
| 安全负责人 | 密钥分级审定、Vault 接线前置评审、演练审批 |
| 各仓负责人 | 本仓密钥条目准确性、消费接线改造 |

变更流程：新增/轮换/吊销 → 台账更新（修订历史留痕）→ manifest 同步 → 到期检查通过。
