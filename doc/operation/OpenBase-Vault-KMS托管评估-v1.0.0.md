# OpenBase Vault/KMS 托管评估

## 1. 文档元信息

| 项目 | 内容 |
|---|---|
| 文档编号 | OB-OPS-SECRETS-EVAL-001 |
| 文档版本 | v1.0.0 |
| 状态 | [Review] 待安全负责人、运维负责人评审裁定 |
| 适用阶段 | Step 5 部署与运维（P7-02 ④ 可选增强项：Vault/KMS 托管评估与迁移） |
| 编制 | AI（开发会话） |
| 评审 | 安全负责人、运维负责人（待签） |
| 创建日期 | 2026-12-17 |
| 最后更新 | 2026-12-17 |
| 关联文档 | [OpenBase-全系统密钥台账 v1.0.2](./OpenBase-全系统密钥台账-v1.0.2.md)（§4 托管抽象层与接线前置四项）、[OpenBase-密钥轮换 Runbook v1.2.0](./OpenBase-密钥轮换Runbook-v1.2.0.md)、[OpenBase-密钥轮换与吊销演练记录 v1.0.0](./OpenBase-密钥轮换与吊销演练记录-v1.0.0.md)、[OpenBase-P0 缺口与 P7 生产化待办清单 v1.4.0](../planning/OpenBase-P0缺口与P7生产化待办清单-v1.4.0.md) §3.2、实现参照 [openbase/core/secret_provider.py](../../openbase/core/secret_provider.py) |

### 修订历史

| 版本 | 日期 | 修改人 | 修改摘要 |
|---|---|---|---|
| v1.0.0 | 2026-12-17 | AI | 首版：vault 接线现状盘点、部署面对照、选型对比（Vault OSS/OpenBao/云 KMS/轻量替代）、分级迁移计划（L1→L2→L3）、接线改造清单、成本收益与裁定建议（**暂缓实施**） |

---

## 2. 评估背景与问题定义

P7-02 ④ 为可选增强项：评估是否将六仓密钥从 env/file 注入迁移至 Vault/KMS 集中托管。评估需回答三个问题：

1. **要不要**——当前部署面下托管收益是否覆盖其运维成本？
2. **选什么**——若接，选型是什么（含可用性/备份口径）？
3. **怎么迁**——迁移计划（分级、步骤、风险）是否满足台账 §4 接线前置四项？

**已实证的可用性基线**（评估输入）：P7-02 ②③ 真机演练（[演练记录 v1.0.0](./OpenBase-密钥轮换与吊销演练记录-v1.0.0.md)，35 检查项 0 FAIL）证明——RS256 双 kid 重叠轮换零失败、旧 kid 下线 fail-closed、回退可行；主体吊销下游传播实测 10.6s（≤60s 契约）、服务 Key 吊销即时 401。即：**在 env/file 注入模式下，轮换与吊销均已实证不影响可用性**——这正是 ④ 的退出条件，且不依赖 vault 接线即已达成。

## 3. 现状盘点（差距清单）

### 3.1 已就绪

| 项 | 现状 |
|---|---|
| 托管抽象层 | `SecretsProvider` 协议 + `resolve_secret` 统一入口（OpenBase v1.13.0）；`OPENBASE_SECRETS_PROVIDER` = `env`（默认）/`file`（JSON 文件源）均已接线并有测试覆盖 |
| fail-fast 门禁 | vault 配置即拒启（禁静默降级）；file 缺路径/非法 JSON/值类型不符拒启 |
| 密钥台账 | 六仓密钥矩阵建账（v1.0.1），L1/L2/L3 分级 + 轮换周期/宽限定义完整 |
| 90 天到期检查 | `scripts/verify_secrets_age.py` + manifest（不含明文），巡检接入口径已定义 |
| 轮换/吊销机制 | 双 kid 重叠轮换、token_version 吊销、服务 Key TTL+宽限、吊销增量 API——均已真机实证 |

### 3.2 接线差距（若启用 vault 需补齐）

| # | 差距 | 说明 |
|---|---|---|
| G1 | Vault 实例部署 | 本机/局域网 docker-compose 部署面无任何 Vault/KMS 实例；需新增服务 + 高可用拓扑（3 节点 Raft 或外部存储）+ 备份/恢复策略 |
| G2 | 认证接入 | `VaultSecretsProvider` 为占位类（实例化即抛 `NotImplementedError`），需实现 AppRole（role_id/secret_id）或令牌认证 + secret 引擎路径映射 + 缓存/租约续期 |
| G3 | 消费接线 | settings 字段（`OPENBASE_JWT_RSA_PRIVATE_KEY_PATH`、`OPENBASE_JWT_SECRET`、DB_URL 等）仍走 env 直读；按台账分级逐步切至 `resolve_secret` |
| G4 | 六仓扩散 | OpenLLM/OpenMemory/OpenRAG/DPS/RingBot 各自的 env 注入面同样需要改造或经 OpenBase 中转（涉及跨仓部署契约变更） |
| G5 | 运维面 | unseal 流程（Shamir 分片保管）、审计设备、升级策略、灾备演练扩展（P7-04 工具链不含 Vault 数据） |

### 3.3 部署面对照

| 维度 | 现状 | vault 接线后 |
|---|---|---|
| 部署形态 | 单机/局域网 docker-compose，六仓 | 同上 + Vault 3 节点集群（或接受单点风险） |
| 密钥数量 | 台账 §3 约 20 类条目 | 不变，仅存放位置变更 |
| 密钥消费方 | 六仓进程 env/file 注入 | 六仓改 AppRole 认证拉取（或 OpenBase 代理中转） |
| 轮换通道 | Runbook §4 双 kid 窗口 + 各仓 TTL | 叠加 Vault 动态密钥/租约（新增运维概念） |
| 故障面 | 密钥服务不可用 = 配置错误（启动即暴露） | 新增：Vault 集群不可用 = 全链密钥解析失败（需降级策略，但与"禁静默降级"门禁冲突） |
| 备份面 | manifest + env 文件随部署面备份 | 新增 Vault 存储后端备份 + 定期恢复演练 |

## 4. 选型对比

| 方案 | 高可用 | 备份 | 认证 | 适配度评估 |
|---|---|---|---|---|
| **HashiCorp Vault OSS** | Raft 集成存储需 3 节点；单节点模式有单点风险 | Raft 快照 + 恢复演练 | AppRole/K8s auth | 功能全（动态密钥、租约、审计），但运维成本最高；生产使用需 BSL 许可注意项（OSS 版本部分特性受限） |
| **OpenBao**（Vault 开源分支） | 同 Vault 架构 | 同上 | 同上 | 许可更宽松（MPL2.0），其余同 Vault；社区成熟度低于 Vault |
| **云厂商 KMS**（阿里云 KMS / AWS KMS 等） | 云侧托管，天然 HA | 云侧托管 | RAM/STS | 部署面为本机/局域网，无云依赖；引入云依赖与"局域网自持"部署约束冲突；网络出站面新增 |
| **轻量替代**（Docker secrets / SOPS 加密 env / file provider 增强） | 随部署面 | 随部署面文件备份 | 部署面权限 | 已有 `file` provider 覆盖该形态；Docker secrets 仅 Swarm 原生，compose 下可用挂载文件模拟 |

**结论**：在"单机/局域网 compose、约 20 类静态密钥、六仓自持部署"的部署面下，Vault/KMS 引入的是**为不存在的规模问题支付的常驻运维成本**；file provider + 部署面权限控制已覆盖同等安全目标（密钥不进进程参数、不进 git、不进日志）。

## 5. 分级迁移计划（若未来启用，L1→L2→L3）

> 以下计划为**前置预案**：仅在触发条件成立（§7）后按此执行，并须先经安全评审批准（台账 §4 前置③）。

| 阶段 | 范围 | 步骤 | 验证 | 回退 |
|---|---|---|---|---|
| M1（L1） | JWT secret、RS256 私钥/kid、服务 Key 种子 | ① Vault 启用 KV-v2 引擎写入；② `VaultSecretsProvider` 实现 AppRole 认证；③ settings 仅 L1 字段切 `resolve_secret`；④ 双源对拍（vault 值 ≡ env 值）后摘除 env | 全量测试 + RS256 轮换演练复跑（Runbook §4，轮换零失败） | `OPENBASE_SECRETS_PROVIDER=env` 回切（fail-fast 门禁保证无静默降级） |
| M2（L2） | 下游 API Key（memory/rag/llm、X-API-Key） | 逐 key 迁移，每迁移一枚：吊销增量 API 复验 401 即时性 | 六仓调用链回归（复用 P7-01 本机联调 6/6 脚本） | 单 key 级回退（旧值保留宽限期） |
| M3（L3） | 基础设施凭据（PG/Redis/Qdrant/Neo4j）、mTLS 证书材料 | DB_URL 内嵌口令改 Vault 动态生成（可选）或静态 KV；证书材料经 Vault pki 引擎（与 P7-01 `gen_internal_certs.py` 并轨评估） | 灾备演练复跑（P7-04 工具链扩展 Vault 备份环节） | 全量回切 env（部署面 env 文件保留至 M3 验收后 30 天） |

**迁移期间台账同步**（前置④）：每完成一枚 key 迁移，台账 §3 对应条目"存放/来源"列更新为 vault 引擎路径 + 修订历史留痕；manifest 的 `ref` 字段同步。

## 6. 接线改造清单（若未来启用）

| 项 | 位置 | 内容 |
|---|---|---|
| C1 | `openbase/core/secret_provider.py` | 实现 `VaultSecretsProvider`：AppRole 登录（role_id/secret_id → client_token）、KV-v2 读取、token 续期（renew_self）、fail-closed（登录失败/路径缺失拒启） |
| C2 | `openbase/settings.py` | 新增 `OPENBASE_VAULT_ADDR`、`OPENBASE_VAULT_ROLE_ID`、`OPENBASE_VAULT_SECRET_ID_REF`（secret_id 本身经 file/env 注入，避免鸡生蛋）、`OPENBASE_VAULT_MOUNT`；`_validate_secrets_provider` 增加 vault 分支校验 |
| C3 | compose 部署面 | Vault 服务定义 + Raft 卷 + 备份 cron（raft snapshot） |
| C4 | 测试 | provider 单测（mock hvac/HTTP）、门禁测试（vault 未就绪拒启）、M1 对拍集成测试 |
| C5 | 文档 | Runbook 增加 Vault unseal/备份章节；运维手册增加 Vault 运维章节 |

## 7. 裁定建议与触发条件

### 7.1 裁定建议：**暂缓实施**（评估完成，暂不接线）

理由：

1. **退出条件已达成且不依赖 vault**：④ 退出条件为"轮换不影响可用性"——P7-02 ②③ 真机演练已实证（轮换零失败、吊销传播 10.6s ≤60s），env/file 模式下该目标已闭环。
2. **收益/成本不匹配**：约 20 类静态密钥、单机部署面，Vault 的动态密钥/租约/集中审计能力对当前规模无增益，反而新增 3 项常驻运维负担（HA 集群、unseal、独立备份演练）。
3. **抽象层已锁定未来路径**：`SecretsProvider` 统一入口 + vault fail-fast 门禁确保未来接线是**纯增量改造**（实现一个 provider 类 + 配置），无需再动任何调用方代码；现在接线的"窗口收益"为零。
4. **禁静默降级原则冲突风险**：vault 引入后"Vault 不可用即全链拒启"是唯一合规选项（禁 fallback），等于把六仓可用性锚定在新增的单点组件上，与当前灾备目标（P7-04）方向相反。

### 7.2 触发条件（任一成立即重新评估并按 §5/§6 执行）

| # | 触发条件 |
|---|---|
| T1 | 部署形态升级为多机/多实例生产集群（密钥分发面超出单机文件权限可控范围） |
| T2 | 密钥条目显著增长（>50 类）或引入动态凭据需求（DB 动态账号、云 API 短期令牌） |
| T3 | 合规审计明确要求集中式密钥审计日志与访问留痕（Vault audit device 口径） |
| T4 | 出现密钥泄漏事件，复盘认定部署面文件权限模型不足以控制扩散面 |
| T5 | 云化部署决策落地（届时直接选云 KMS 路线，跳过自建 Vault） |

### 7.3 待办清单收口口径

④ 状态登记为"✅ 评估完成（暂缓实施）"：评估结论即本档，触发条件（§7.2）与预案（§5/§6）落盘可追溯；SecretsProvider 抽象层维持现状（env 默认 + file 可选 + vault 预留拒启）。

## 8. 验收对照（P7-02 ④ 退出条件）

| 退出条件 | 达成情况 |
|---|---|
| 轮换不影响可用性 | **已达成（2026-12-17 真机）**：双 kid 重叠轮换全程零失败、旧 kid 下线 fail-closed、回退演练通过（演练记录 v1.0.0 §3/§4.3）——该条件在 env/file 模式下即已闭环，不依赖 vault 接线 |
| 托管评估结论 | 本档：选型对比（§4）、分级迁移预案（§5）、改造清单（§6）、裁定（暂缓实施）与触发条件（§7.2）完整落盘 |
| 接线前置四项 | ①②③④ 均按"暂缓"口径处理——预案已满足"经安全评审的迁移计划"形态要求，实施时按 §5 执行；台账 §4 引用本档 |
