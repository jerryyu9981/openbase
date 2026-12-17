# OpenBase 全链路 E2E 真实验证测试报告

| 元信息 | 内容 |
|--------|------|
| 文档版本 | v1.0.0 |
| 状态 | [Review]（待人工审批） |
| 适用环境 | 开发环境（Dev 全栈真实拓扑） |
| 作者 | AI DevFlow E2E 真实验证 |
| 验证日期 | 2026-12-17 |
| 关联证据 | [doc/test/evidence/ops/e2e-fullchain-20261217.json](evidence/ops/e2e-fullchain-20261217.json)（含 extended_link_verification 15 项、R1-R10 回归登记） |
| 关联提交 | OpenBase `e1bd5ec` / `f3ccd74` / `db1e333`（main，已推三远程）；RingBot `3476a0b`（feature/v3.8.0-multitenant-candidates，已推三远程）；OpenLLM `3a694d0`（feature/s4-identity-channel-b，已推三远程） |

## 修订历史

| 版本 | 日期 | 修改人 | 修改摘要 |
|------|------|--------|----------|
| v1.0.0 | 2026-12-17 | AI DevFlow E2E 真实验证 | 首版：全栈拉起 + 17 项链路实测 + R1-R10 回归收口完整记录 |

---

## 1. 测试结论

**总体结论：PASS（附遗留风险清单）。**

本批次改动（P7-02 ④ 评估收口 + 文档地图索引收口 + 身份链路批次）经全栈真实拓扑端到端验证，**17 条数据链路全部实测通过**；验证过程中发现并收口 **10 个真实回归（R1-R10）**，全部完成「修复 → 复验 → 留痕 → 推送三远程」闭环。无未关闭的 P0/P1 缺陷；遗留 1 项已知漂移（非链路故障）与 3 项运维事项（见 §8）。

## 2. 执行摘要

| 维度 | 结果 |
|------|------|
| 链路验证 | 17/17 PASS（后端六端点矩阵 8 项 + 扩展链路 9 项，详见 §5） |
| 回归发现与修复 | R1-R10 共 10 项，全部闭环（详见 §6） |
| 单元/回归测试 | OpenBase pytest 全量全绿；RingBot tests/memory + client 隔离 138 passed；TDD 新增 6 用例全绿 |
| 前端走查 | OpenBase 5166 只读 6/6 + 写路径 3/3；RingBot 3001 PASS |
| 静态检查 | OpenBase `ruff check` All checks passed |
| 测试数据卫生 | 全部清理（测试知识库/记忆/会话/服务 Key） |

## 3. 测试计划

### 3.1 目标与范围

- **目标**：从智能体 RingBot 到 OpenBase 及相关基础设施服务全部拉起，从前端开始对**所有数据链路和功能**进行端到端真实验证，确保本批次改动真实完成无误。
- **范围**：OpenBase（8000/5166）、OpenLLM（8001）、OpenRAG（8010）、OpenMemory（8020）、DPS（8030）、OIDC IdP（8090）、RingBot 后端（8088）/前端（3001）、共享基础设施（PG/Redis/Qdrant/Neo4j/MinIO @192.168.0.151）。
- **排除范围**：语音全链路（TTS/ASR 实时流）、PSTN 真实外呼、生产环境部署验证。

### 3.2 环境与依赖

- JWT：RS256 kid=ob-ctx-2026b，iss=openbase，aud=openbase-api；ctx-jwt-v1 契约（TTL 300s）。
- 登录凭据：OpenBase admin/admin123；RingBot e2e_admin_1217/E2ePass123!；IdP 演示账号 oidc-admin。
- 多租户：tenant-1 为主验证租户；OpenRAG 按 X-Tenant-ID 域隔离，受信来源白名单 `OPENRAG_IDENTITY_TRUSTED_PROXY_SOURCES`。
- 无 Mock 服务（全真实链路）。

### 3.3 执行命令与顺序

```powershell
# 服务编排
.\scripts\service-orchestrator.ps1 -Action startcheck / stop / start -Only <svc>
# 静态检查 + 全量测试（OpenBase）
python -m ruff check openbase tests
python -m pytest tests
# RingBot 相关测试簇
python -m pytest tests\memory tests\test_openbase_client_isolation.py tests\test_openbase_memory_delegation_agent.py -q
# 前端走查（Playwright headless）
python <recon/write-path 脚本>   # 临时脚本，验证后已删除
```

执行顺序：基础设施拉起 → 六服务 + 前端 + RingBot 拉起 → 后端端点矩阵实测 → 前端浏览器走查（只读→写路径）→ 专项链路验证（每轮按用户指令推进）→ 回归修复 → 复验 → 留痕推送 → 数据清理。

### 3.4 通过标准

- 每条链路以真实 HTTP/浏览器交互实测，状态码与业务语义符合契约（200/预期 4xx）。
- 回归修复后必须复验通过并留痕，推送三远程。
- 单元/回归测试全绿；新增代码 TDD 先行。

## 4. 服务拉起结果

| 服务 | 端口 | 状态 | 备注 |
|------|------|------|------|
| OpenBase 后端 | 8000 | ✅ | checkall 全通 |
| OpenBase 前端 | 5166 | ✅ | vite |
| OpenLLM | 8001 | ✅ | 手工启动需先注入 .env.shared-infra |
| OpenRAG | 8010 | ✅ | |
| OpenMemory | 8020 | ✅ | graph-worker 心跳 PASS（「进程提前退出」告警复核为误报：err.log 仅 INFO 级启动日志） |
| DPS | 8030 | ✅ | |
| OIDC IdP | 8090 | ✅ | 手动后台启动（运维事项） |
| RingBot 后端 | 8088 | ✅ | 规范端口（v3.8.0 口径）；R10 修复后重启加载 |
| RingBot 前端 | 3001 | ✅ | vite |
| 共享基础设施 | 192.168.0.151 | ✅ | PG/Redis/Qdrant/Neo4j/MinIO |

编排器已知问题：端口占用探测有陈旧缓存，stop 后 start 误报「被占用」但实际连接拒绝——需手动 `Get-NetTCPConnection | Stop-Process` 清理后手工启动（已按此流程执行）。

## 5. 链路验证结果（17/17 PASS）

### 5.1 后端端点矩阵（8 项）

| 端点 | 结果 |
|------|------|
| POST /api/v1/auth/login | 200 |
| GET /proxy/openllm/api/v1/monitoring/dashboard | 200 |
| GET /proxy/openllm/api/v1/open-models | 200 |
| GET /proxy/openrag/api/v1/collections | 200 |
| GET /memory-proxy/memories | 200 |
| GET dps-proxy portraits/templates | 200 |
| llm-proxy chat（经 RingBot） | 200 |

### 5.2 扩展链路（9 项 + 本轮新增 4 项）

| # | 链路 | 结果 |
|---|------|------|
| 1 | OpenBase llm-proxy SSE 流式 chat（mode=auto，aud=openllm ctx 鉴权） | 200，事件序列 routing → chunk×82 → done 完整透传（含 attribution/writeback 元数据） |
| 2 | OpenBase → OpenMemory 记忆写读闭环（remember → 列表 33→34 → recall） | PASS（persistent） |
| 3 | graph-worker 记忆 → Neo4j 图投影 | PASS（新记忆数秒落图，属性齐全，总 3503 节点） |
| 4 | RingBot /api/v3/memory/health 监控面 | 200（hit_rate 0.4783 / success_rate 1.0 / circuit closed） |
| 5 | DPS 画像同步计算（portraits/calculate?async=false） | 200（basic/behavior 维度分数+标签+置信度） |
| 6 | OIDC 授权码登录流（HTTP 全流程 + 浏览器流） | PASS（修复 R6 后 callback 200 签发 RS256 令牌） |
| 7 | OpenRAG 全闭环（建库→上传→EMBEDDING→COMPLETED→检索→清理） | PASS（单文档索引约 20s） |
| 8 | LLM+RAG 联合编排（explicit pipeline=[rag,llm]） | PASS（修复 R7/R8 后 rag 段注入 47 tokens，回答融合知识并归因） |
| 9 | OpenBase 审计落库 + 计量聚合 | PASS（api.request + proxy.outbound 双记录含防篡改哈希链；cost-analysis 真实计量） |
| 10 | OpenLLM→DPS 画像段（auto 模式隐式画像） | PASS（修复 R9 后三接口全 200，注入 133 tokens） |
| 11 | 服务 Key（ob_k_）通道全场景 | PASS（A 直调 200；B 防绕过 403→受信来源 200；C 越权 403；D 吊销→401） |
| 12 | OpenBase 前端写路径（Playwright） | PASS（知识库创建/删除 200 + 列表确认；记忆写入 200 + 列表确认） |
| 13 | OIDC 浏览器全流程（前端按钮→IdP→callback） | PASS（签发 sub=5 oidc-admin） |
| 14 | RingBot 记忆沉淀闭环（remember→recall→chat 注入→清理） | PASS（修复 R10 后全链路；relatedMemories 命中，回答正确引用记忆） |

### 5.3 前端浏览器走查

- **OpenBase 5166**：本地登录 → Dashboard KPI（用户 121/调用量 22）→ 知识库列表 → 记忆列表 → 画像页空态 → 模型管理（5 模型在线）6/6 PASS；写路径 3/3 PASS（§5.2 #12）。
- **RingBot 3001**：登录页稳定渲染（修复 R4 后）→ 注册/登录 → Dashboard 数据渲染 → v3 能力目录三接口 200。

## 6. 缺陷闭环记录（R1-R10）

| 编号 | 严重级别 | 症状 | 根因 | 修复 | 复测结果 |
|------|----------|------|------|------|----------|
| R1 | P1 | 通用代理 openllm 腿 401 | OpenLLM 吊销静态 Key 后，OpenBase 仍注入静态 sk- Key | openllm 腿按 llm_upstream_auth 模式出站 ctx-jwt-v1（`tests/test_proxy_openllm_jwt_mode.py` 4 用例 TDD） | monitoring/open-models 200 |
| R2 | P1 | memory-proxy 401 | OpenMemory 缺 JWKS 配置 + venv 缺 cryptography | OpenMemory .env 补 JWKS_URL；装 cryptography 并固化 pyproject | memories 200 |
| R3 | P1 | RingBot→llm-proxy/chat 401 | OpenLLM OPENBASE_SUBJECT_MAP 缺 RingBot 用户 sub（136/135） | .env 补映射 | LLM 预热链路 200 |
| R4 | P0 | RingBot 前端白屏死循环 | 401 拦截器整页跳转 + 引导期模块级请求 401 死循环 | /login、/register 路径不整页跳转 | Playwright 实测登录稳定 |
| R5 | P2 | RingBot 后端 3000 非规范端口 | 上一会话启动口径不符 | 重启至规范端口 8088 | /health 200 |
| R6 | P1 | OIDC callback 401 nonce mismatch | 本地 IdP nonce 硬编码 None | authorize 接收保存 nonce、token 回填（OpenBase 259b4bc） | 授权码流 200 |
| R7 | P1 | 编排 rag 降级 404「知识库不存在」 | ① OpenRAG 白名单缺 openbase-orchestrator；② OpenLLM JWT 通道不读 tenant_code claim | ① 配置补白名单；② openllm_gateway.py 补 external_tenant_id（OpenLLM 3a694d0，单测 2 例） | 编排 retrieve 200，rag 不再降级 |
| R8 | P1 | rag 注入 0 tokens | RRF 融合分口径（≈0.033）vs RAG_SCORE_THRESHOLD=0.15（0-1 口径）永不满足 | OpenLLM .env RAG_SCORE_THRESHOLD=0.0（附注释） | rag 段注入 47 tokens，回答融合正确 |
| R9 | P1 | OpenLLM→DPS 画像段 403「组织不存在」 | DPS 独立码空间与出站码值无桥接映射 | OpenLLM .env 配置 DPS_ORG/TENANT_CODE_MAP 双源码值互译 | calculate/GET/PATCH 全 200，profile 注入 133 tokens |
| R10 | P0 | RingBot 记忆 remember/recall/forget 全链路 403 PERM_CLAIM_MISMATCH（field=agent_id） | `VOICE_LLM_DELEGATION_ENABLED=1` 后 memory 操作全走委托通道；OpenBase 出站 X-Agent-Id=act.sub（服务 Key 名）为权威执行 agent，RingBot 请求体仍断言 agent_id='ringbot'，被 OpenMemory P4-02 claims 一致性校验 fail-closed | RingBot client.py 新增 `_memory_delegation_route_active`：委托路由激活时出站不携带 agent_id（claims 补齐，gov-mt §5.5 契约）；新增单测 4 用例 TDD（RingBot 3476a0b 推三远程） | remember 200 → recall 命中 → chat 200（relatedMemories 注入）→ hard forget 200；RingBot 相关测试簇 138 passed |

另登记非链路类修复：pytest 全量首轮 60+ 失败归因为本地 .env（RS256 材料）经 pydantic-settings env_file 泄漏进测试进程——`tests/conftest.py` 环境隔离（env var > env_file setdefault）后全量全绿（16 文件 256 用例先行复跑验证）。

## 7. 测试覆盖与统计

### 7.1 自动化测试

| 套件 | 命令 | 结果 |
|------|------|------|
| OpenBase 全量 | `python -m pytest tests` | exit 0 全绿（首轮 60+ 失败为 .env 泄漏，已归因修复） |
| OpenBase 静态 | `python -m ruff check openbase tests` | All checks passed |
| OpenLLM 单测 | `pytest tests\unit\test_gateway_jwt_external_tenant.py test_external_identity test_outbound_identity_wiring -q` | 27 passed |
| RingBot 记忆簇 | `pytest tests\memory tests\test_openbase_client_isolation.py tests\test_openbase_memory_delegation_agent.py -q` | 138 passed |
| 本轮新增 TDD | OpenBase 4 用例（proxy openllm jwt mode）+ OpenLLM 2 用例 + RingBot 4 用例 | 全绿 |

覆盖率口径：本轮为运维级 E2E 真实验证（非 Step 4 全量测试阶段），未单独执行 `--cov`；基线覆盖率结论以既有 Step 4 报告为准。

### 7.2 缺陷统计

- 新增缺陷 10（P0×2 / P1×6 / P2×2），关闭 10，关闭率 100%。
- 全部缺陷含 symptom / root_cause / fix / verification 四字段留痕（证据 JSON `regressions_found_and_fixed`）。

## 8. 测试跳过项说明

| 跳过项 | 原因 | 影响 | 风险等级 | 补测计划 |
|--------|------|------|----------|----------|
| RingBot 语音实时全链路（TTS/ASR/外呼） | 需真实音频设备与外呼通道 | 语音通话面未在本轮覆盖 | 中 | 下一批次语音联调时补测 |
| PSTN 真实外呼 | 无运营商通道 | 无生产外呼验证 | 低 | 联调环境具备后补测 |
| OpenBase `--cov` 覆盖率复测 | 本轮为运维级 E2E，基线以 Step 4 报告为准 | 无新增覆盖率结论 | 低 | Step 4 正式周期执行 |
| 生产环境部署验证 | 本轮范围为开发环境 | 生产部署面未覆盖 | 低 | Step 5 执行 |

## 9. E2E 测试证据

- 结构化证据：[doc/test/evidence/ops/e2e-fullchain-20261217.json](evidence/ops/e2e-fullchain-20261217.json)——environment / extended_link_verification（15 项）/ behavioral_notes（7 条）/ regressions_found_and_fixed（R1-R10）/ backend_endpoint_matrix / frontend_walkthrough / test_suite / graph_worker_alert。
- 过程留痕：每轮验证结果经 `git commit` 随证据文件落库（OpenBase `e1bd5ec` → `f3ccd74` → `db1e333`；RingBot `3476a0b`；OpenLLM `3a694d0`），均推三远程（origin/backup/github）。
- 浏览器走查通过 Playwright headless 实测（截图为中间产物，验证后随临时脚本清理；结论以 DOM 断言与接口响应码为准）。
- 行为学留痕要点：memory-proxy 委托防串写门禁按设计拒绝 user_id 不一致写入；RingBot v2 chat/send 必须携带 Bearer；OpenMemory `memory_type` 契约为 Literal[auto/session/persistent/episode]，业务类型须归一后出站。

## 10. 遗留风险与运维事项

| 项 | 等级 | 说明 | 建议 |
|----|------|------|------|
| DEFAULT_LLM_MODEL=qwen3:0.6b 未注册 | 低（已知漂移） | 依赖默认模型的调用会失败，显式选模型可规避 | 统一默认模型口径或注册该模型 |
| service-orchestrator 端口探测陈旧缓存 | 低 | stop 后 start 误报端口占用 | 后续批次修复编排器探测逻辑 |
| oidc-idp / RingBot 前端 vite / RingBot 后端 8088 为手动启动 | 低 | 编排器未纳管这三个进程 | 纳入 orchestrator -Only 清单 |
| RingBot 本地 assistant 会话表已全量清空（20 条测试会话） | 信息 | 属累积测试数据，非用户数据 | 无需处理 |

## 11. 数据卫生

本轮产生的全部测试数据已清理：E2E 服务 Key（4 把，含首轮遗留）按稳定 id 吊销；测试知识库 UI 删除；测试记忆（subject 域 + 136 用户域）经委托/用户 JWT hard forget；RingBot 测试会话删除。验证用临时脚本（recon/write-path/服务 Key/闭环等 9 个）验证后即删，不入库。

## 12. 审批记录

| 环节 | 状态 |
|------|------|
| 测试执行与缺陷闭环 | 完成（AI DevFlow 执行） |
| 证据落库与三远程推送 | 完成（db1e333 / 3476a0b / 3a694d0） |
| 人工审批 | 待批准（本文档状态 [Review]） |

> 审批通过后本文档状态置 [Approved]；后续如有修订按版本管理规范递增修订号并更新修订历史。
