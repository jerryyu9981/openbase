# OpenBase 全链路 E2E 真实验证测试报告

| 元信息 | 内容 |
|--------|------|
| 文档版本 | v1.4.2 |
| 状态 | [Review]（待人工审批） |
| 适用环境 | 开发环境（Dev 全栈真实拓扑） |
| 作者 | AI DevFlow E2E 真实验证 |
| 验证日期 | 2026-12-17 / 2026-12-18 |
| 关联证据 | [doc/test/evidence/ops/e2e-fullchain-20261217.json](evidence/ops/e2e-fullchain-20261217.json)（含 extended_link_verification 15 项、R1-R10 回归登记）；[doc/test/evidence/ops/ringbot-voice-hybrid-inbound-20261218.json](evidence/ops/ringbot-voice-hybrid-inbound-20261218.json)（RingBot 混合模式语音呼入实测 10 项断言）；[doc/test/evidence/ops/ringbot-voice-latency-20261218.json](evidence/ops/ringbot-voice-latency-20261218.json)（语音对话分段延时实测三轮 + LLM 基准，v1.2.0 新增）；[doc/test/evidence/ops/ringbot-voice-streaming-20261218.json](evidence/ops/ringbot-voice-streaming-20261218.json)（IVR ai_dialog 流式改造实施与 S1-S3 真实呼入验证，v1.3.0 新增）；[doc/test/evidence/ops/ringbot-voice-frontend-e2e-20261218.json](evidence/ops/ringbot-voice-frontend-e2e-20261218.json)（前端驱动配置走查 + 双路径流式实测 + LLM 委托空流缺陷修复 + F6/F8/F9 后续追踪调查 `followup_investigation_v1_4_1`，v1.4.0 新增 / v1.4.1 增补） |
| 关联提交 | OpenBase `e1bd5ec` / `f3ccd74` / `db1e333` / `3c84266`（main，已推三远程；v1.2.0/v1.3.0/v1.4.0/v1.4.1 提交见修订历史）；RingBot `3476a0b` / `99198b7` / `a7c993f`（LLM 委托空流修复，feature/v3.8.0-multitenant-candidates，已推三远程）；OpenLLM `3a694d0`（feature/s4-identity-channel-b，已推三远程；本轮 F8 为 `.env` 运行配置补齐，不入库，留痕见修订历史） |

## 修订历史

| 版本 | 日期 | 修改人 | 修改摘要 |
|------|------|--------|----------|
| v1.0.0 | 2026-12-17 | AI DevFlow E2E 真实验证 | 首版：全栈拉起 + 17 项链路实测 + R1-R10 回归收口完整记录 |
| v1.1.0 | 2026-12-18 | AI DevFlow E2E 真实验证 | 补测 RingBot 混合模式语音实时全链路呼入（真实 FS/PSTN 拓扑：IVR hybrid 策略 → SAPI TTS → 真实语音上行 → SenseVoice ASR → LLM 槽位抽取 → hybrid 续跑闭环），10/10 断言 ALL_PASS；§8 跳过项相应更新，环境适配留痕（§5.4） |
| v1.2.0 | 2026-12-18 | AI DevFlow E2E 真实验证 | 新增 §5.5 语音对话分段延时实测：三轮真实呼入（基线 4.7s → 优化后 2.2s）+ 同型 prompt LLM 链路基准（冷 4562ms / 热 707-1283ms）+ 延时构成分解（VAD 端点 650ms / LLM 链 1.4-1.6s / TTS 首句 45ms）；发现并登记 F1 回复播报被收口挂机截断、F2 TTS 带内伪 DTMF 空轮（已优化消除）；环境配置变更留痕（VOICE_DTMF_AS_TURN 1→0） |
| v1.3.0 | 2026-12-18 | AI DevFlow E2E 真实验证 | 落地 §5.5 结构性建议：IVR hybrid `ai_dialog` 节点流式改造（RingBot `99198b7`，TDD 15 用例 + 相关簇 121 用例全绿）；新增 §5.6 真实呼入流式验证 S1-S3 轮——感知延时热态 **1.674-1.769s**（阻塞口径 2.206s → 改善约 24%，较原始基线 4.7s 改善 65%），reply 于流式首包后约 100ms 出声，slots 流尾统一解析口径不变；登记 F4 抢话后尾段补播边界、F5 filler 事件不转发口径 |
| v1.4.0 | 2026-12-18 | AI DevFlow E2E 真实验证 | 新增 §5.7 **RingBot 前端驱动双路径流式端到端实测**：Playwright 走查（登录 → 号码池登记 aie2e → IVR 流程 IVR-6afe1a7fac5b 发布激活 artifact ir-a739a47d76fc → 路由 route-d59929cd0800）→ 真实 PSTN 呼入 Round-IVR（hybrid 流式冷 3.581s / 热 2.196s，partial×2 + barge-in）→ UI 切 `ai_free` Round-AIFREE（first_token 1081-1650ms / 感知 1.776-2.345s / 流式出声 / 记忆写回 scope=presales）；**发现并 TDD 修复 P1 缺陷**「LLM 委托通道空流」（voice_dialog.respond_stream 不再向 LLM 透传委托主体；RED→GREEN 1 新用例 + 相关簇 67 全绿 + lint 零新增）；登记 F6-F10 观察（§10） |
| v1.4.1 | 2026-12-18 | AI DevFlow E2E 真实验证 | §5.7 遗留项处置收口：**F9 误判修正**（OpenLLM ollama 指向 192.168.0.4 与本机 11434 无关；用户通道下 qwen2.5:0.5b fallback 流式复验 34 deltas——fallback 链已可用，本机 ollama 停服）；**F8 根因定位 + 两层配置修复**（OpenLLM 补 `OPENBASE_JWKS_URL`/`OPENBASE_JWT_AUDIENCE=openllm`/`OPENBASE_TRUST_LOCAL_SUBJECT`，JWKS 拉取 200 + ctx 验签通过；剩余 IdentityGate/EdgeRouter 主体采信层 401 登记 OpenLLM 批次专项）；**F6 评估完成**（speaking 状态帧丢弃 + AEC 不足为根因，三种处置口径，§5.7.4）；证据 JSON 增补 `followup_investigation_v1_4_1` |
| v1.4.2 | 2026-12-18 | AI DevFlow E2E 真实验证 | **F8 第三层收口 + 委托链路恢复**：定位 OpenLLM get_gateway_identity JWT 通道强制 \UUID(sub)\ 为最后拒绝点 → TDD 修复（\uth_source=openbase\ 外部主体身份，不加载本地 User 行；M2 隔离 tenant_code 优先 external_tenant_id；billing fail-open 兼容）→ ctx-jwt 直调 **200**（40 deltas）→ **RingBot 恢复委托透传**（撤销 a7c993f 规避，测试反转变更）→ 真实 PSTN 呼入复测（call-b6c581781891）：LLM 委托令牌出站 → chat.stream 1059ms → **first_token 261ms / 感知延时 ≈0.956s**（较用户通道 1650ms/2.345s 显著优化，首次进入 ≲1s 线）→ 流式出声 + 记忆写回 scope=presales 全链闭环。三仓提交：OpenLLM \8ce8a3a\ / RingBot \c91400a\ / OpenBase 本轮，均已推三远程 |

---

## 1. 测试结论

**总体结论：PASS（附遗留风险清单）。**

本批次改动（P7-02 ④ 评估收口 + 文档地图索引收口 + 身份链路批次）经全栈真实拓扑端到端验证，**17 条数据链路全部实测通过**；验证过程中发现并收口 **10 个真实回归（R1-R10）**，全部完成「修复 → 复验 → 留痕 → 推送三远程」闭环。v1.1.0 补测完成 **RingBot 混合模式语音实时全链路呼入实测**（v1.0.0 跳过项），真实 FS/PSTN 拓扑下 10/10 断言 ALL_PASS（§5.4）。v1.2.0 补测完成 **语音对话延时实测与优化**：感知延时由基线 4.7s 优化至 2.2s（阻塞口径架构地板）。v1.3.0 **落地 §5.5 结构性建议**：IVR hybrid `ai_dialog` 节点流式改造（RingBot `99198b7`，TDD 先行），真实呼入 S1-S3 轮验证感知延时热态 **1.674-1.769s**，达成「接近真人对话」目标（≲2s 线），较阻塞口径再改善约 24%（§5.6）。v1.4.0 完成 **RingBot 前端驱动的双路径流式端到端实测**（§5.7）：IVR hybrid 流式冷态 3.581s / 热态 2.196s 复现达标；AI 自由对话（ai_free）流式实测中发现并 **TDD 修复 P1 缺陷「LLM 委托通道空流」**（RB-E2E-20261218），修复后 ai_free 流式 first_token 1081-1650ms / 感知延时 1.776-2.345s / 记忆写回 scope=presales 闭环。遗留 1 项已知漂移（非链路故障）、运维事项与 F1 播报截断、F4-F5、F6-F10 登记项（§10）。

## 2. 执行摘要

| 维度 | 结果 |
|------|------|
| 链路验证 | 17/17 PASS（后端六端点矩阵 8 项 + 扩展链路 9 项，详见 §5） |
| 语音全链路补测 | RingBot 混合模式呼入实测 10/10 PASS（真实 TTS/ASR/LLM/hybrid 续跑，详见 §5.4） |
| 语音延时实测（v1.2.0） | 三轮真实呼入 + LLM 基准；感知延时 4.7s → 2.2s（详见 §5.5） |
| 流式改造实施与验证（v1.3.0） | IVR ai_dialog 全链路流式（TDD 15 用例 + 相关簇 121 全绿）；S1-S3 真实呼入验证感知延时热态 1.674-1.769s（详见 §5.6） |
| 前端驱动双路径流式实测（v1.4.0） | Playwright 走查 4 步全 PASS（号码池/流程发布/路由/模式切换）；Round-IVR hybrid 流式冷 3.581s / 热 2.196s；Round-AIFREE 流式 first_token 1081-1650ms / 感知 1.776-2.345s / 记忆写回闭环；P1 缺陷「LLM 委托通道空流」发现并 TDD 修复（1 新用例 + 相关簇 67 全绿 + lint 零新增）（详见 §5.7） |
| 回归发现与修复 | R1-R10 共 10 项，全部闭环（详见 §6） |
| 单元/回归测试 | OpenBase pytest 全量全绿；RingBot tests/memory + client 隔离 138 passed；TDD 新增 6 用例全绿 |
| 前端走查 | OpenBase 5166 只读 6/6 + 写路径 3/3；RingBot 3001 PASS |
| 静态检查 | OpenBase `ruff check` All checks passed |
| 测试数据卫生 | 全部清理（测试知识库/记忆/会话/服务 Key/IVR 实测数据/延时实测数据） |

## 3. 测试计划

### 3.1 目标与范围

- **目标**：从智能体 RingBot 到 OpenBase 及相关基础设施服务全部拉起，从前端开始对**所有数据链路和功能**进行端到端真实验证，确保本批次改动真实完成无误。
- **范围**：OpenBase（8000/5166）、OpenLLM（8001）、OpenRAG（8010）、OpenMemory（8020）、DPS（8030）、OIDC IdP（8090）、RingBot 后端（8088）/前端（3001）、共享基础设施（PG/Redis/Qdrant/Neo4j/MinIO @192.168.0.151）；v1.1.0 增补 RingBot 语音实时链路（FreeSWITCH @192.168.0.4 + SIP 媒体网关 + SenseVoice/SAPI 真实引擎）；v1.2.0 增补语音对话分段延时测量（VAD 端点 → ASR → LLM → TTS 首声全链路打点）。
- **排除范围**：PSTN 真实外呼（无运营商通道）、生产环境部署验证。

### 3.2 环境与依赖

- JWT：RS256 kid=ob-ctx-2026b，iss=openbase，aud=openbase-api；ctx-jwt-v1 契约（TTL 300s）。
- 登录凭据：OpenBase admin/admin123；RingBot e2e_admin_1217/E2ePass123!、step4_e2e（v3 治理写权限）；IdP 演示账号 oidc-admin。
- 多租户：tenant-1 为主验证租户；OpenRAG 按 X-Tenant-ID 域隔离，受信来源白名单 `OPENRAG_IDENTITY_TRUSTED_PROXY_SOURCES`。
- 语音链路：FreeSWITCH 192.168.0.4（ESL 8021 / public 拨号计划 `public_did → ringbot_ai`）、三汇 PSTN 网关（DID 075522671504）、RingBot SIP 媒体网关（UDP 5070）、ASR=`sensevoice_local`（backend/models/sensevoice，zh+ITN）、TTS=`sapi_local`（Windows SAPI local-zh-female）、VAD=webrtcvad（RMS 500）。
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
# v1.1.0 语音呼入实测驱动（ESL originate loopback 呼入 + 时间线语音上行）
python tmp_e2e_voice_inbound.py   # 临时脚本，验证后已删除
# v1.2.0 延时实测驱动（同链路 + 分段延时打点，--round A/B/C --brevity）
python tmp_e2e_voice_latency.py   # 临时脚本，验证后已删除
python tmp_llm_bench.py           # 同型 prompt LLM 链路基准，验证后已删除
# v1.3.0 流式改造验证驱动（--round S1/S2/S3；新增流式首包/partial 事件打点）
python tmp_e2e_voice_latency.py   # 临时脚本，验证后已删除
```

执行顺序：基础设施拉起 → 六服务 + 前端 + RingBot 拉起 → 后端端点矩阵实测 → 前端浏览器走查（只读→写路径）→ 专项链路验证（每轮按用户指令推进）→ 回归修复 → 复验 → 留痕推送 → 数据清理；v1.1.0 增补：语音引擎配置确认 → 呼入通道侦察 → IVR hybrid 流程/路由准备 → 真实呼入驱动 → 全链路断言 → 证据登记；v1.2.0 增补：延时打点侦察（日志事件与配置项）→ 驱动脚本重建（分段延时）→ A 轮基线 → LLM 基准 → B/C 轮优化复测 → 证据登记。

### 3.4 通过标准

- 每条链路以真实 HTTP/浏览器/语音交互实测，状态码与业务语义符合契约（200/预期 4xx）。
- 回归修复后必须复验通过并留痕，推送三远程。
- 单元/回归测试全绿；新增代码 TDD 先行。
- 语音链路：真实引擎（非 mock）端到端事件与产物（ASR 转写文本、LLM 审计、槽位抽取、流程终态）均可追溯。
- 语音延时（v1.2.0）：分段延时（用户说完 → AI 首声）可测量、可分解、可复现，并评估是否接近真人对话水平（≲2s）。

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
| RingBot 后端 | 8088 | ✅ | 规范端口（v3.8.0 口径）；R10 修复后重启加载；v1.1.0 重启启用文件日志（OBS_LOG_DIR=logs）；v1.2.0 重启加载 VOICE_DTMF_AS_TURN=0 |
| RingBot 前端 | 3001 | ✅ | vite |
| FreeSWITCH | 192.168.0.4:8021 | ✅ | ESL 连通；public/default 拨号计划已核（本轮补 `absolute_codec_string=PCMU` 桥接修复，见 §5.4） |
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

### 5.4 RingBot 混合模式语音实时全链路呼入实测（v1.1.0 补测，10/10 PASS）

**验证目标**：v1.0.0 跳过项「RingBot 语音实时全链路（TTS/ASR）」——在真实 FS/PSTN 拓扑上完成混合模式（IVR hybrid 策略 + AI 节点）**呼入**通话全链路实测。

**真实链路**（无 Mock）：

```
FS ESL originate loopback(DID 075522671504) → FS public 拨号计划 public_did
→ transfer ringbot_ai(default) → answer+record → bridge ai@192.168.0.113:5070
（INVITE 带 X-RingBot-FS-UUID，PCMU，修复 488 后可协商）
→ RingBot CHANNEL_CREATE(inbound, 主叫 18002550245=老王)
→ inbound-routes 匹配（aie2e→IVR-b4cd13414b79，priority=5）
→ IVR hybrid 会话（n-welcome 播报 TTS → n-ai ai_dialog）
→ 语音监听（ASR bargein=True）+ 时间线语音上行（SAPI 合成中文语音经 FS playback）
→ VAD 断句（CALL_BARGE_IN×2 真实打断）→ SenseVoice ASR 转写
→ 呼入语音转写到达 n-ai → LLM（deepseek-v4-flash，经 OpenBase llm-proxy 200）
→ 槽位抽取 ai_slot_topic=宽带 / ai_slot_phone_number=13812345678
→ hybrid 语音续跑（IVR 语音续跑完成）→ n-end → 流程 completed → 会话收口
```

**断言结果（10/10 ALL_PASS）**：

| # | 断言 | 结果 |
|---|------|------|
| 1 | 呼入会话建立（direction=inbound，主叫 18002550245 命中既有档案） | ✅ |
| 2 | 呼入路由匹配 hybrid 流程（route-545e1998fc55 → IVR-b4cd13414b79） | ✅ |
| 3 | 真实 ASR 转写产生（CALL_ASR_RECEIVED，SenseVoice 输出「好，我想咨询一下宽题，我的联系电话是13812345678。」） | ✅ |
| 4 | 转写投递至 AI 节点（payload node_id=n-ai） | ✅ |
| 5 | LLM 槽位抽取（ai_slot_topic=宽带、ai_slot_phone_number=13812345678） | ✅ |
| 6 | LLM 经 OpenBase llm-proxy 调用成功（AI 调用审计 SUCCESS model=deepseek-v4-flash，latency 1761/1909ms） | ✅ |
| 7 | hybrid 语音续跑闭环（「IVR 语音续跑完成」+「呼入语音转写到达」） | ✅ |
| 8 | 真实 VAD 打断（CALL_BARGE_IN×2，播报被语音打断 generation=2/3） | ✅ |
| 9 | IVR 流程终态 completed（n-end，status=completed） | ✅ |
| 10 | PCMU 媒体通道建立（SIP 媒体已建立 codec=PCMU rtp=53295） | ✅ |

**过程中的真实问题定位与适配（留痕）**：

| 问题 | 根因 | 处置 |
|------|------|------|
| 呼入桥接 SIP 488 Not Acceptable | loopback 主叫腿无已协商编解码，桥接 INVITE 仅提供 L16/8000；媒体网关仅收 PCMU/PCMA | FS 拨号计划 `89_ringbot_ai.xml` bridge 注入 `absolute_codec_string=PCMU`（与设计「网关仅 G.711」一致，保留为永久修复） |
| AI 节点输入 15s 超时先于语音完成触发 fallback | `IVR_AI_TURN_TIMEOUT_SEC` 默认 15s；AI 节点 config.timeout_sec 不生效（timeout_sec 属 common 节点键） | RingBot `.env` 配 `IVR_AI_TURN_TIMEOUT_SEC=40` 并重启生效 |
| 多轮语音注入期间主叫腿挂断 | `uuid_broadcast/displace` 消耗/污染 A-leg 应用栈（park 被冲掉） | 改为**确定性时间线单文件**（静音+语音1+静音+语音2+静音 拼接 wav），originate 单 app `playback` 原生播放，通话全程稳定 40s+ |
| originate 多应用链 `playback(a):playback(b)` 解析失败 | FS originate 应用链分隔符解析受路径中 `D:/` 冒号干扰 | 时间线拼接为单一 wav + 绝对路径单 app 播放规避 |
| 后端无文件日志 | OBS_LOG_DIR 未配置 | RingBot `.env` 配 `OBS_LOG_DIR=logs`，链路日志（媒体建立/ASR 监听/转写/LLM 审计/续跑）全部落 `logs/ringbot.jsonl` 留痕 |

**已知边界（记录为现状，非本轮缺陷）**：① FS `record_session` 呼叫录音未落盘（12-13 拨测亦无，既有现状）；② IVR hybrid AI 节点会话不触发语音记忆写回（产品现状；记忆写回通道已在本轮 ai_free 语音会话验证——日志「语音记忆写入完成 scope=presales」×5，R10 委托通道工作正常）；③ ASR 对合成语音的识别存在真实引擎固有变差（「宽带报修」→「宽题」），槽位仍正确抽取。

**测试数据清理**：实测 IVR 流程已停用、aie2e 路由与号码池行删除、FS 侧时间线音频删除、拨号计划 aie2e 临时映射还原（reloadxml）、历史遗留孤儿流程（IVR-63948a4140aa/IVR-ab07857e55ee/IVR-2cc2ad1d1ce3）与遗留路由（13 条 priority=5/90）清理。

### 5.5 语音对话分段延时实测与优化（v1.2.0 补测）

**验证目标**：在 §5.4 呼入实测（功能 ALL_PASS）基础上，测量「用户说完 → AI 开始应答」的感知延时并分解归因，评估是否接近真人对话水平（目标 ≲2s），必要时优化复测。

**测量方法**（真实链路，无 Mock）：复用 §5.4 驱动方案（ESL originate loopback + SAPI 时间线语音上行），以 RingBot 结构化日志（`logs/ringbot.jsonl`，UTC ISO 时间戳）为打点源，按时间窗提取关键事件：`SIP 媒体已建立` / `IVR ASR 监听已启动` / `IVR 播报被语音打断`（= 用户开口）/ `呼入语音转写到达`（= VAD 端点确认）/ `AI 调用审计 latency_ms`（= LLM 完成）/ `IVR 播报完成`。语音结束时刻由「转写到达 − VAD 端点静音（650ms）」精确反推；AI 首声时刻 = LLM 完成 + TTS 首句合成耗时（SAPI 同引擎 API 实测）。TTS 首声同时受「LLM 完成 → 播报完成 − 回复音频时长」交叉验证。

**LLM 链路基准（同型 prompt，deepseek-v4-flash，本机 → OpenBase llm-proxy → OpenLLM）**：

| 调用 | 延时 |
|------|------|
| 冷调（首次） | 4562ms |
| 热调 ×4 | 1283 / 1092 / 1134 / 707ms |

**三轮实测结果**：

| 轮次 | 配置 | LLM 链实测 | 感知延时（用户说完 → AI 首声） |
|------|------|-----------|------------------------------|
| A（基线） | VOICE_DTMF_AS_TURN=1（TTS 带内伪 DTMF '*' 触发空轮）+ 默认提示词 | 3615ms（另有伪 DTMF 空轮 2587ms 浪费） | ≈4.7s |
| B（优化） | VOICE_DTMF_AS_TURN=0 + 提示词简短化（回复 ≤25 字） | 1553ms | 2.305s |
| C（稳定性复测） | 同 B | 1413ms | 2.206s |

**优化后延时构成分解（C 轮，全链路对账闭合）**：

| 分段 | 耗时 | 说明 |
|------|------|------|
| VAD 端点静音 | 650ms | `VOICE_VAD_END_SILENCE_MS=650`；报号数字间停顿实测 >600ms（增量 7 三档复测），此为防误断句安全下限，不可再降 |
| ASR 终态识别 | ≈0ms（重叠） | 投机 ASR 已启用（快照静音 120ms 即启动识别，与端点等待重叠） |
| LLM 链（转写 → 审计完成） | 1413ms | 含记忆/RAG 并行富化（≤150ms 上限）、委托令牌（120s 缓存）、JSON 解析；基准热调 707-1283ms，通话内上浮约 0.2-0.3s 属主机音频管线竞争 + 上游方差 |
| TTS 首句合成 | 45ms | SAPI 同引擎 API 实测；`VOICE_TTS_SOFT_MIN_CHARS=3` 逐句软切分已启用 |
| **合计（感知延时）** | **≈2.2s** | 4 段相加与实测 2.206s 闭合 |

**结论**：感知延时由 4.7s 优化至 **2.2s（改善 53%）**，已接近真人对话水平（人类话轮转换间隔典型 0.2-0.5s，语音机器人 <2s 为可用线）。当前架构（IVR `ai_dialog` 端口为**阻塞式** LLM JSON 整包返回，reply+slots 一次解析）下 2.2s 为实测地板；进一步逼近 ≲1.5s 需结构性流式改造（见结构性建议）。

**结构性建议（下版本实施，需产品设计决策）**：为 `OpenBaseAiDialogPort` 实现 `respond_stream`（ai_node_runner 流式契约已预留：str 增量 + dict 终包元数据、首包超时填充语机制齐备）——LLM 流式 JSON 中增量提取 reply 字段 → 逐句 `ai_prompt` 事件 → on_prompt → TTS 边收边播（终包 `ai_reply` 需与已播分句去重）。预计感知延时 ≈ VAD 650ms + LLM 首包（约 300-500ms）+ 首句合成，可降至 **约 1.4s**。

**本轮发现（登记非缺陷类）**：

| 编号 | 发现 | 证据 | 处置 |
|------|------|------|------|
| F1 | **AI 回复播报被收口挂机截断**：槽位齐备后流程立即 n-end 收口挂机，回复首句音频（约 4.5s）仅播出约 0.5s（B 轮：LLM 完成 17:09:09.052 → ASR 停止 09.142 → 媒体关闭 09.717） | B/C 轮日志时间线 | 登记 §10 建议修复（收口前等待播报完成或延长挂机宽限） |
| F2 | TTS 带内伪 DTMF '*' 被当作一轮用户输入（`VOICE_DTMF_AS_TURN=1`），触发空轮 LLM 调用（2587ms）与随即被真实语音打断的无效播报 | A 轮日志 | **已优化**：`.env` 改 `VOICE_DTMF_AS_TURN=0` 并重启生效；B/C 轮无伪轮、ASR 转写全句精准（「宽带报修的问题，我的联系电话是13812345678」） |
| F3 | 启动 LLM 预热机制已覆盖主模型（`gateway.llm_chat` 默认路由 deepseek-v4-flash，max_tokens=1）+ fallback（qwen2.5:0.5b）；CosyVoice 预热因宿主内存不足跳过 | 启动日志 | 无需处置（记录现状） |

**测试数据清理**：三轮实测 IVR 流程均 disable+delete（IVR-f25d1726cba8 / IVR-0a5c40a4a032 / IVR-b45b2a48b711）、路由删除、aie2e 号码池行删除、FS 时间线音频删除、拨号计划 aie2e 临时映射还原（reloadxml）；清理彻底性经 FS 侧回调探针复验（audio-gone / did-aie2e-False / ringbot-aie2e-False）。

### 5.6 IVR ai_dialog 节点流式改造实施与验证（v1.3.0）

**背景与目标**：§5.5 确认感知延时 2.2s 的主导项是阻塞式 LLM JSON 整包返回（`OpenBaseAiDialogPort` 未实现 `respond_stream`，流式能力仅覆盖 ai_free 引擎路径）。本轮落地结构性建议：**IVR hybrid `ai_dialog` 节点全链路流式**——LLM 流式 JSON 增量提取 reply 字段 → 逐句转发播报链 → TTS 边收边播，目标感知延时 ≈ VAD 端点 650ms + LLM 首包 + 首句合成（≈1.4s）。

**实施内容（RingBot `99198b7`，TDD 先行，6 文件 +781/-21）**：

| 文件 | 变更 |
|------|------|
| `app/services/ivr/llm_dialog_port.py` | 新增 `_ReplyStreamExtractor`（增量提取流式 JSON 中 reply 字段文本的状态机：键值定位含 markdown 围栏跳过、`\n`/`\"`/`\\`/`\uXXXX` 转义跨分片解码、超长无 JSON 特征降级纯文本透出、截断不吞尾）+ `respond_stream` 同步生成器（独立事件循环桥接 async 流式服务；str 增量 + dict 终包元数据；**三级降级口径**：服务无 `generate_stream`/流前失败 → 阻塞整包兜底，流中失败 → 不重复出声仅尽力解析槽位）；slots/done 仍在流尾经既有 `_parse` 统一解析，**槽位抽取口径与阻塞路径完全一致** |
| `app/services/ivr/ai_node_runner.py` | `_take_sentences` 增量分句（句末标点 + 60 字软上限）；`_respond_stream` 完整句随流 emit `ai_reply(partial=True)` 转发播报链并跟踪 spoken 前缀；`execute` 仅补播尾段 remainder（`streamed` 标记溯源）；阻塞端口行为不变；`filler`/首包超时降级机制沿用既有口径 |
| `app/services/inbound_service.py` | prompt 增量调度：每条 prompt 即刻投递播报链（`_voice_notify_prompts`），替代「收口后批量投递」 |
| `app/services/voice_runtime.py` | `_run_asr_listen` 经 `asyncio.to_thread` 投递转写（与 `_fire_playback_done` 线程池口径一致）——run_session 期间事件循环保持响应，增量播报调度（`call_soon_threadsafe`）与播报期抢话打断可即时执行，否则流式增量只能收口后批量出声 |
| `app/services/llm_service.py` | `OpenBaseLLMService.generate_stream` 由整段伪造升级为经 `AIGateway.llm_chat_stream` 真流式透传（与 voice 引擎路径同源；telephony/inspection 流式消费方同步受益） |
| `tests/test_ivr_ai_stream.py` | 新增 15 用例 TDD（提取器 6 + 端口 6 + runner 2 + 门面 1） |

**测试结果**：新增 15/15 全绿；相关簇回归 `test_ai_node_runner` / `test_ivr_llm_dialog_port` / `test_ivr_session_runtime` / `test_ivr_ai_voice_loop` / `test_ivr_prompt_playback` / `test_v3_voice_runtime` / `test_voice_barge_in_no_regression` / `test_ivr_emit_commit_batching`（86 passed）+ `test_v3_inbound` / `test_ivr_engine_path` / `test_ivr_input_loop`（35 passed）；ruff F 级改动前后均为 10 项既有问题、零新增。

**真实呼入流式验证（S1-S3 轮，同 §5.5 拓扑）**：

| 轮次 | LLM 流式首包 TTFT | 流整包 | 感知延时（用户说完 → AI 首声） | 说明 |
|------|-------------------|--------|-------------------------------|------|
| S1（冷启动） | 2546ms | 4881ms | 3.241s | 重启后流式路径首调冷调（启动预热走非流式 chat，不覆盖 chat/stream 路径） |
| S2（热态） | 1071ms | 1386ms | **1.769s** | slots 齐备（topic=宽带报修 + phone）、n-end completed、turn_count=1 |
| S3（热态） | ≈1000ms | — | **1.674s** | 稳定性确认 |

**关键事件证据（S2 会话 `ivr_node_event`）**：`degradation(first_token_timeout 800ms, action=filler)` → `ai_reply(partial=True)「好的，已记录，稍后为您安排处理。」@ 流式首包后 95ms`（**不等 slots 整包**）→ `ai_exit(slots_filled, turn_count=1)` → n-end completed。reply 全文于 40.335s 出声时流式 slots 尚在生成（40.556s 完成），边收边播价值实证。

**延时达成**：热态感知 **1.674-1.769s**，达成「接近真人对话」目标（≲2s 线）：较 v1.2.0 阻塞口径 2.206s 改善约 24%，较原始基线 4.7s 改善 65%。构成：VAD 端点 650ms + LLM 流式首包 ≈1000ms + 首句合成 ≈45ms；与预测值（≈1.4s）差异来自热态 TTFT（≈1000ms，高于理想的 300-500ms，属上游模型链路方差）。

**本轮登记（非缺陷类）**：

| 编号 | 发现 | 处置 |
|------|------|------|
| F4 | 流式播报期间用户抢话打断后，run_session 尾段补播 prompt 若在下一转写冲刷前到达会短暂起播（播报队列随新转写冲刷丢弃，窗口为用户说话时长） | 已知边界，可接受；如需收敛可在 `_enqueue_prompts` 增加媒体代际校验 |
| F5 | `filler` 填充语事件（first_token_timeout 800ms 触发，S1/S2 均命中）仅作降级标记，IVR 播报链不转发 filler 文本（沿用既有 `_emit_ai` 转发集合口径） | 记录现状；如需播报填充语可在 `_emit_ai` 转发集合中加入 filler |
| F1 沿用 | 回复播报被收口挂机截断在流式下依然存在（槽位齐备 → n-end 收口挂机） | §10 建议随收口宽限一并修复 |

**测试数据清理**：S1-S3 轮 IVR 流程均 disable+delete（IVR-be30cfa8981c / IVR-42d03a5ea724 / S3 轮流程）、路由删除、aie2e 号码池行删除、FS 时间线音频删除、拨号计划临时映射还原 + reloadxml。

### 5.7 RingBot 前端驱动双路径流式端到端实测（v1.4.0）

**目标**：验证 AI 自由对话（ai_free）流式与 IVR 混合模式（hybrid）流式两条语音路径，**从 RingBot 前端（3001）开始驱动全部配置**，按现有 PSTN 网关号码真实呼入，确保可行无误。

#### 5.7.1 前端配置走查（Playwright headless，4 步全 PASS）

| 步骤 | 操作 | 断言 |
|------|------|------|
| W1 登录 + 号码池 | `/` → 登录页 → UI 登录 step4_e2e → `/cockpit` → `/platform/user-phones` → 「新增号码」表单（归属用户/号码 aie2e/备注）→ 确定 | toast 成功 + 列表行出现；API 补 `direction=inbound`（UI 表单无该字段，已注明） |
| W2 IVR 流程 | `/platform/ivr` → 「新建流程」表单（app_id=app_call_report / 流程名）→ 节点 JSON 经 API 写入（n-welcome play / n-ai ai_dialog stage=intake slots=[topic,phone_number] / n-end end）→ validate?include_ai=true（0 failed）→ hybrid-policy mode=hybrid → **UI 发布抽屉**（变更说明 + 审批单号 E2E-AI-STREAM-20261218）→ 提交发布 | status=published v0.3；artifact `ir-a739a47d76fc` 编译+激活；UI 发布链路（含审批单号必填）实测可用 |
| W3 呼入路由（hybrid） | 「路由裁决」tab（RoutePolicyForm drawer）→ 新增路由策略：呼入号码 aie2e 从号码池下拉选择 / 落地应用 / IVR 流程绑定 / 对话模式 radio=混合 / 优先级 5 | active 路由 `route-d59929cd0800`：dialog_mode=hybrid priority=5 flow_id=IVR-6afe1a7fac5b |
| W4 模式切换（ai_free） | 同 drawer 编辑 → 对话模式 radio=自由对话 → 保存 | dialog_mode=ai_free（route_resolver: mode=ai_free → decision=ai → 自由对话引擎，flow_id 保留不影响） |

过程留痕：流程创建 `allow-create` 下拉需「点击内部 input → 输入 → 点下拉项」三段交互；路由裁决 tab 与旧版「呼入路由」tab 并存（dialog_mode 仅 v3 RoutePolicyForm 支持）。

#### 5.7.2 Round-IVR：hybrid 流式真实呼入（2 轮）

驱动模式与 §5.6 一致（FS dialplan 临时 patch `aie2e` → TTS 时间线 wav 42.68s → `originate loopback/075522671504/public/XML` → sqlite/日志断言 → 幂等还原 + reloadxml，每轮 finally 自动还原）：

| 轮次 | 会话 | first_token | 感知延时* | 流式证据 |
|------|------|-------------|-----------|----------|
| S1（冷态） | ivrs-41693a96fe91，completed → n-end，END | 2886ms | **3.581s** | partial ai_reply×2（分句流式）+ barge-in（播报被打断 generation=2）+ ASR 转写 35 字 + chat.stream SUCCESS 4984ms |
| S2（热态） | ivrs-25d6f47b966a，completed → n-end，turn_count=1 | 1501ms | **2.196s** | partial ai_reply×2 + barge-in + 转写到达 + chat.stream SUCCESS |

\* 感知延时 = VAD 端点静音 0.650s + LLM 首包 + 首句合成 ≈45ms（§5.5 口径）。结论：hybrid 流式复现达标（热态与 v1.3.0 基线 1.674-1.769s 同量级）。

#### 5.7.3 Round-AIFREE：ai_free 流式真实呼入 + P1 缺陷修复

UI 切路由 `dialog_mode=ai_free` 后真实呼入：call_session.dialog_mode=ai_free、decision=ai（无新 ivr_session）——自由对话引擎路径触发方式经 UI 配置闭环验证。

**缺陷发现（P1，RB-E2E-20261218-LLM-DELEGATION-EMPTY-STREAM）**：ai_free 每轮 LLM 流式返回空（`语音对话 LLM 流式返回为空`，deepseek-v4-flash 与 qwen2.5:0.5b 双重试均空，119-338ms 快速空流），「流式回复开始出声」实为空回复兜底；IVR 路径同模型正常。

**根因定位链**（逐层排除）：直调 llm-proxy——`model=None` → error 4003「必填参数缺失 query」、`model="default"`（字符串）→ error 2001「模型不存在」、显式模型 → 正常流式（排除模型面）；带身份头/会话头/长 system 上下文复现均成功（排除形状面）；真实委托令牌通道复现失败（401，委托令牌形状差异）→ 锁定委托通道。OpenBase .env 实配 `OPENBASE_LLM_DELEGATION_MODE=on` + `OPENBASE_LLM_UPSTREAM_AUTH=jwt`：委托路径出站 = ctx-jwt + 来电用户身份头，与 agent key 通道是两条完全不同的上游管道，OpenLLM 侧对委托通道稳定空流。辅助因素：本地 ollama(11434) 未运行 → qwen2.5:0.5b fallback 恒空（F9）。

**TDD 修复**：`voice_dialog.respond_stream` 不再向 LLM 流式调用透传委托主体（LLM 走用户通道，`session_id` 头保留用于链路追踪；memory/dps/rag 委托不受影响）。RED（`test_respond_stream_does_not_delegate_llm` 断言 kwargs 无 subject，失败确认）→ GREEN（18 passed）→ 相关簇 67 passed（test_v3_llm_streaming + test_v3_voice_runtime + test_ivr_ai_stream + test_v3_inbound）→ ruff 两文件 lint 与 HEAD 基线一致（70/14，零新增）。

**修复后验证（最终轮 call-6c41dcf3b54d）**：

| 指标 | 结果 |
|------|------|
| first_token | **1650ms**（deepseek-v4-flash，chat.stream SUCCESS 2485ms 无重试） |
| 感知延时 | **2.345s** |
| 流式出声 | 「流式回复开始出声」turn=1 guard_ms=1500 |
| 记忆写回 | **「语音记忆写入完成」scope=presales retention_days=180**（修复前 403 PERM_CLAIM_MISMATCH） |
| 委托链路 | llm/memory/dps/rag 四路委托令牌正常签发（rag 1 次失败回退用户 JWT，降级机制正常）；记忆预取 hits=8 / 画像预取正常 |
| 终态 | 挂机 completed，evidence_id=e70191eb |

#### 5.7.4 本轮登记（F6-F10）

| 编号 | 发现 | 处置（v1.4.1 更新） |
|------|------|------|
| F6 | ai_free 单通会话仅处理 1 轮语音（timeline 第二段 speech2 转写未触发 turn2） | **评估完成**：根因 = `VOICE_BARGEIN_ENABLED=False`（默认，AEC 首句回声抑制不足）时 speaking 状态音频帧不进入分句器，回复播放期间用户语音被丢弃。三种处置口径：①speaking 期间缓冲续跑（需 VAD 门限防回声污染）②AEC 修复后开启 barge 天然消除 ③测试音错峰。留待后续批次择一口径实施 |
| F7 | ai_free 路径抢话检测关闭（设计行为，无 barge-in） | 记录现状（与 F6 同源：AEC 半双工假设） |
| F8 | OpenLLM ctx-jwt 委托通道空流 | **根因三层定位**：①OpenLLM 未配 JWKS/aud（**已修**：补 `OPENBASE_JWKS_URL`/`OPENBASE_JWT_AUDIENCE=openllm`，重启后 JWKS 拉取 200 + ctx 验签通过）②动态来电主体映射（**已修**：补 `OPENBASE_TRUST_LOCAL_SUBJECT=true` 同身份库口径）③IdentityGate/EdgeRouter 鉴权集成层 401（**登记 OpenLLM 批次专项收口**，涉及共享服务鉴权架构按其 TDD/文档规范处理）。RingBot 侧保持用户通道运行口径（`a7c993f`，已达标）；ctx-jwt 通道恢复后可择机回归委托透传 |
| F9 | 本地 ollama 未运行 → fallback 恒空 | **误判修正**：OpenLLM 的 ollama 指向 `192.168.0.4:11434`（局域网 FS 主机），与本机 11434 无关；本机 ollama 仅装 llama3.2:1b/qwen3:0.6b 且不参与链路。复验：用户通道下 `qwen2.5:0.5b` fallback 流式正常（34 deltas）——`a7c993f` 修复后 fallback 链已可用，**本项关闭**。附带发现：`model=None` → llm-proxy 默认管道 4003「必填参数缺失 query」，RingBot payload.model 恒非空不触发（防 `OPENBASE_MODEL` 清空的配置回归）。本机 ollama 已停服 |
| F10 | OpenBase/OpenLLM 服务日志停写 | **部分自愈**：OpenLLM 本轮重启后 stdout 日志恢复写入（本轮 401 复现即经新日志定位）；OpenBase 8000 日志仍待巡检 |

#### 5.7.5 F8 全链收口与委托链路恢复（v1.4.2）

**第三层拒绝点定位**：OpenLLM `get_gateway_identity` JWT 通道强制 `UUID(sub)` 并查本地 User 行——ctx-jwt 外部主体（动态来电主体，电话号码形态）在验签与主体采信全部通过后仍被 `UUID()` ValueError 拒绝 → None → 401 1001。

**修复（OpenLLM `8ce8a3a`）**：`auth_source="openbase"` payload → 不加载本地 User 行，构造外部主体身份（user=None / auth_method=openbase_jwt / external_user_id / external_tenant_id）。消费面兼容性核验：RequestContext 隔离键 tenant_code 优先取 external_tenant_id（M2 出站 X-Tenant-ID 正确）；billing organization_id=None → Quota 无记录 fail-open（D17 默认）；role=None 下外部主体不可查他人 trace（语义正确）；本地 HS256 令牌行为零变化。TDD 2 例（RED→GREEN）+ 相关簇 15 passed。

**委托透传恢复（RingBot `c91400a`）**：撤销 a7c993f 规避，`respond_stream` 恢复向 LLM 流式调用透传委托主体；测试反转为断言 subject 透传；相关簇 67 passed、lint 基线一致。

**双重复验**：
- 直调：ctx-jwt-v1（aud=openllm, kid=ob-ctx-2026b）→ `/openllm/v1/chat/stream` **200**（40 deltas，routing=openai/sel=deepseek-v4-flash）
- 真实 PSTN 呼入（call-b6c581781891，ai_free）：LLM 委托令牌 `aud=openbase-llm-proxy`（jti=d-ea7e3eccf18a442b）出站 → chat.stream SUCCESS 1059ms → **first_token 261ms / 感知延时 ≈0.956s**（较用户通道 1650ms/2.345s 显著优化，首次进入 ≲1s 线）→ 流式出声 → 记忆写回 scope=presales → 四路委托（llm/memory×2/rag/dps）全通

**测试数据清理**：见 §11（v1.4.0 批次）。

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
| R10 | P0 | RingBot 记忆 remember/recall/forget 全链路 403 PERM_CLAIM_MISMATCH（field=agent_id） | `VOICE_LLM_DELEGATION_ENABLED=1` 后 memory 操作全走委托通道；OpenBase 出站 X-Agent-Id=act.sub（服务 Key 名）为权威执行 agent，RingBot 请求体仍断言 agent_id='ringbot'，被 OpenMemory P4-02 claims 一致性校验 fail-closed | RingBot client.py 新增 `_memory_delegation_route_active`：委托路由激活时出站不携带 agent_id（claims 补齐，gov-mt §5.5 契约）；新增单测 4 用例 TDD（RingBot 3476a0b 推三远程） | remember 200 → recall 命中 → chat 200（relatedMemories 注入）→ hard forget 200；RingBot 相关测试簇 138 passed；v1.1.0 语音会话记忆写回通道复验通过（「语音记忆写入完成」×5） |

另登记非链路类修复：pytest 全量首轮 60+ 失败归因为本地 .env（RS256 材料）经 pydantic-settings env_file 泄漏进测试进程——`tests/conftest.py` 环境隔离（env var > env_file setdefault）后全量全绿（16 文件 256 用例先行复跑验证）。

## 7. 测试覆盖与统计

### 7.1 自动化测试

| 套件 | 命令 | 结果 |
|------|------|------|
| OpenBase 全量 | `python -m pytest tests` | exit 0 全绿（首轮 60+ 失败为 .env 泄漏，已归因修复） |
| OpenBase 静态 | `python -m ruff check openbase tests` | All checks passed |
| OpenLLM 单测 | `pytest tests\unit\test_gateway_jwt_external_tenant.py test_external_identity test_outbound_identity_wiring -q` | 27 passed |
| RingBot 记忆簇 | `pytest tests\memory tests\test_openbase_client_isolation.py tests\test_openbase_memory_delegation_agent.py -q` | 138 passed |
| 本轮新增 TDD | OpenBase 4 用例（proxy openllm jwt mode）+ OpenLLM 2 用例 + RingBot 4 用例 + RingBot 流式改造 15 用例（v1.3.0 `test_ivr_ai_stream.py`）+ RingBot LLM 委托空流修复 1 用例（v1.4.0 `test_respond_stream_does_not_delegate_llm`，相关簇 67 passed） | 全绿 |

覆盖率口径：本轮为运维级 E2E 真实验证（非 Step 4 全量测试阶段），未单独执行 `--cov`；基线覆盖率结论以既有 Step 4 报告为准。

### 7.2 缺陷统计

- 新增缺陷 10（P0×2 / P1×6 / P2×2），关闭 10，关闭率 100%。
- 全部缺陷含 symptom / root_cause / fix / verification 四字段留痕（证据 JSON `regressions_found_and_fixed`）。
- v1.1.0 语音补测过程发现 4 项真实环境适配点（488 编解码、超时配置、注入方式、日志），均已处置并留痕于证据 JSON（见 §5.4），未新增未关闭缺陷。
- v1.2.0 延时实测发现 3 项（F1 播报截断 / F2 伪 DTMF 空轮 / F3 预热覆盖现状），F2 已优化消除，F1 登记为改进项（§10），F3 记录现状（见 §5.5）。
- v1.3.0 流式改造验证登记 2 项（F4 抢话后尾段补播边界 / F5 filler 不转发口径），均为已知边界记录（见 §5.6）。
- v1.4.0 前端驱动实测发现并闭环 **P1 缺陷 1 项**（LLM 委托通道空流，symptom/root_cause/fix/verification 四字段留痕于证据 JSON `round_aifree_streaming.defect_found_and_fixed`）；登记观察 5 项 F6-F10（§5.7.4 / §10）。

## 8. 测试跳过项说明

| 跳过项 | 原因 | 影响 | 风险等级 | 补测计划 |
|--------|------|------|----------|----------|
| ~~RingBot 语音实时全链路（TTS/ASR）~~ | **已于 v1.1.0 补测完成**（混合模式呼入实测 10/10 PASS，见 §5.4） | — | — | 已关闭 |
| ~~语音对话延时接近真人对话验证~~ | **已于 v1.2.0 补测完成**（三轮实测 4.7s→2.2s + 分解归因，见 §5.5） | — | — | 已关闭 |
| ~~IVR ai_dialog 流式改造（§5.5 结构性建议）~~ | **已于 v1.3.0 实施并验证完成**（TDD 15 用例 + S1-S3 真实呼入，热态感知延时 1.674-1.769s，见 §5.6） | — | — | 已关闭 |
| ~~AI 自由对话流式 + 前端驱动端到端实测~~ | **已于 v1.4.0 补测完成**（前端走查 4 步 + 双路径真实呼入 + LLM 委托空流缺陷修复，见 §5.7） | — | — | 已关闭 |
| PSTN 真实外呼 | 无运营商通道（FS gw_external NOREG）；本轮呼入链路已覆盖真实 FS/网关拓扑 | 生产外呼验证未覆盖 | 低 | 联调环境具备后补测 |
| FS 呼叫录音（record_session）落盘验证 | 录音文件未落盘为既有现状（12-13 拨测亦无） | 录音存证面未验证 | 低 | 语音批次修复拨号计划 record 路径后补验 |
| OpenBase `--cov` 覆盖率复测 | 本轮为运维级 E2E，基线以 Step 4 报告为准 | 无新增覆盖率结论 | 低 | Step 4 正式周期执行 |
| 生产环境部署验证 | 本轮范围为开发环境 | 生产部署面未覆盖 | 低 | Step 5 执行 |

## 9. E2E 测试证据

- 结构化证据：[doc/test/evidence/ops/e2e-fullchain-20261217.json](evidence/ops/e2e-fullchain-20261217.json)——environment / extended_link_verification（15 项）/ behavioral_notes（7 条）/ regressions_found_and_fixed（R1-R10）/ backend_endpoint_matrix / frontend_walkthrough / test_suite / graph_worker_alert。
- 语音补测证据（v1.1.0）：[doc/test/evidence/ops/ringbot-voice-hybrid-inbound-20261218.json](evidence/ops/ringbot-voice-hybrid-inbound-20261218.json)——scenario=ringbot_voice_hybrid_inbound_e2e；含 IVR 流程/路由准备、TTS 合成产物、时间线 originate、10/10 断言、呼叫终态（call-357a708fe87d / ivrs-83a89c45b83a）、ASR 转写 payload、后端日志证据 8 条（媒体建立/ASR 监听/打断/LLM 审计×2/续跑/转写到达）。
- 语音延时实测证据（v1.2.0）：[doc/test/evidence/ops/ringbot-voice-latency-20261218.json](evidence/ops/ringbot-voice-latency-20261218.json)——scenario=ringbot_voice_hybrid_inbound_latency_e2e；含三轮（A 基线 / B 优化 / C 稳定性）逐轮延时分解与断言、同型 prompt LLM 基准（冷 4562ms / 热 707-1283ms）、优化后延时构成（VAD 650ms + LLM 1413ms + TTS 首句 45ms = 感知 2.206s）、F1-F3 发现、清理彻底性复验（audio-gone / dialplan 还原确认）。
- 流式改造证据（v1.3.0）：[doc/test/evidence/ops/ringbot-voice-streaming-20261218.json](evidence/ops/ringbot-voice-streaming-20261218.json)——scenario=ringbot_voice_hybrid_inbound_streaming_refactor_e2e；含变更文件清单（RingBot `99198b7`，6 文件 +781/-21）、TDD 与回归用例口径、S1-S3 轮逐轮延时（冷 TTFT 2546ms→3.241s / 热态 TTFT 1071ms→1.769s / 1.674s）、S1/S2 会话级流式事件证据（first_token_timeout filler、ai_reply partial=True、ai_exit slots_filled）、F4/F5 发现、清理复验。
- 前端驱动双路径流式实测证据（v1.4.0）：[doc/test/evidence/ops/ringbot-voice-frontend-e2e-20261218.json](evidence/ops/ringbot-voice-frontend-e2e-20261218.json)——scenario=ringbot_voice_frontend_driven_streaming_e2e；含前端走查 4 步（登录/号码池/流程发布激活 ir-a739a47d76fc/路由 route-d59929cd0800 + 模式切换）、Round-IVR S1/S2 逐轮流式断言（partial×2 / barge-in / first_token 2886→1501ms / 感知 3.581→2.196s）、Round-AIFREE 缺陷取证轮（call-901e3d5f1b67 空流×4）→ 修复验证轮（call-99d64cc6bc22 first_token 1081ms）→ 最终轮（call-6c41dcf3b54d first_token 1650ms + 流式出声 + 记忆写回 scope=presales + evidence_id）、根因定位链（llm-proxy 直调对照 5 组 + 委托通道复现）、F6-F10 观察。
- 过程留痕：每轮验证结果经 `git commit` 随证据文件落库（OpenBase `e1bd5ec` → `f3ccd74` → `db1e333` → `3c84266`；RingBot `3476a0b` → `99198b7`；OpenLLM `3a694d0`），均推三远程（origin/backup/github）。
- 浏览器走查通过 Playwright headless 实测（截图为中间产物，验证后随临时脚本清理；结论以 DOM 断言与接口响应码为准）。
- 行为学留痕要点：memory-proxy 委托防串写门禁按设计拒绝 user_id 不一致写入；RingBot v2 chat/send 必须携带 Bearer；OpenMemory `memory_type` 契约为 Literal[auto/session/persistent/episode]，业务类型须归一后出站；语音链路真实 ASR/LLM/TTS 事件与产物可追溯（RingBot logs/ringbot.jsonl）；延时打点以日志 UTC 时间戳差值计算，语音结束时刻由「转写到达 − VAD 端点静音 650ms」反推，方法与对账口径见 §5.5。

## 10. 遗留风险与运维事项

| 项 | 等级 | 说明 | 建议 |
|----|------|------|------|
| **F1 AI 回复播报被收口挂机截断（v1.2.0 新发现）** | 中 | 槽位齐备后流程立即 n-end 收口挂机，回复首句仅播出约 0.5s（证据 §5.5），用户感知「AI 说一半就挂断」；流式下依然存在（§5.6） | 收口前等待播报队列完成（复用「IVR 播报完成回调」机制）或延长收口挂机宽限 |
| ~~IVR ai_dialog 阻塞式 LLM JSON 契约限制感知延时地板~~ | ~~中~~ | **已于 v1.3.0 流式改造落地并验证**（RingBot `99198b7`，热态感知延时 1.674-1.769s，见 §5.6） | 已关闭；残余优化空间在热态 TTFT（≈1000ms，上游方差） |
| ~~F8 OpenLLM ctx-jwt 委托通道空流~~ | ~~中~~ | **v1.4.2 已收口**：三层根因全部修复——①JWKS/aud 配置（v1.4.1）②主体采信（v1.4.1）③IdentityGate JWT 通道强制 UUID(sub) → 外部主体身份（OpenLLM `8ce8a3a`，TDD 2 例）；ctx-jwt 直调 200 + 真实 PSTN 呼入委托链路全通（first_token 261ms，§5.7.5） |
| ~~F9 本地 ollama 未运行（v1.4.0 新发现）~~ | ~~中（环境）~~ | **v1.4.1 误判修正后关闭**：OpenLLM ollama 指向 192.168.0.4 与本机无关；用户通道下 qwen2.5:0.5b fallback 流式复验正常（34 deltas），fallback 链已可用 |
| F6 ai_free 单通会话仅处理 1 轮语音（v1.4.0 新发现） | 低 | timeline 第二段语音转写未触发 turn2（回复播放窗口覆盖），IVR hybrid 轮无此现象 | 评估 ai_free 回复播放期间的转写缓冲策略 |
| F10 OpenBase/OpenLLM 服务日志停写（v1.4.0 新发现） | 低（运维） | 8000 端口 15:59Z 起、8001 端口 11:48Z 起无日志写入，进程存活响应正常（stdout 断流） | 日志句柄巡检纳入运维批次 |
| DEFAULT_LLM_MODEL=qwen3:0.6b 未注册 | 低（已知漂移） | 依赖默认模型的调用会失败，显式选模型可规避 | 统一默认模型口径或注册该模型 |
| service-orchestrator 端口探测陈旧缓存 | 低 | stop 后 start 误报端口占用 | 后续批次修复编排器探测逻辑 |
| oidc-idp / RingBot 前端 vite / RingBot 后端 8088 为手动启动 | 低 | 编排器未纳管这三个进程 | 纳入 orchestrator -Only 清单 |
| RingBot 本地 assistant 会话表已全量清空（20 条测试会话） | 信息 | 属累积测试数据，非用户数据 | 无需处理 |
| FS 拨号计划 `89_ringbot_ai.xml` 含本轮修复（absolute_codec_string=PCMU） | 信息 | 部署在 FS 主机（192.168.0.4），不在 RingBot 仓内 | 后续语音批次将拨号计划纳管入仓（deploy/freeswitch/dialplan） |
| RingBot .env 新增 OBS_LOG_DIR=logs、IVR_AI_TURN_TIMEOUT_SEC=40；v1.2.0 调整 VOICE_DTMF_AS_TURN 1→0 | 信息 | 语音链路运行参数，不入库（.env 不进 git）；DTMF 关闭仅影响「按键即轮次」产品特性，真实按键场景（menu/collect）不受影响 | 下版本评估纳入 .env.example；如需恢复按键即轮次特性可改回 1 |

## 11. 数据卫生

本轮产生的全部测试数据已清理：E2E 服务 Key（4 把，含首轮遗留）按稳定 id 吊销；测试知识库 UI 删除；测试记忆（subject 域 + 136 用户域）经委托/用户 JWT hard forget；RingBot 测试会话删除；v1.1.0 语音实测数据清理（实测 IVR 流程停用、aie2e 路由/号码池行删除、FS 时间线音频删除、拨号计划临时映射还原、13 条遗留测试路由清理）；v1.2.0 延时实测数据清理（三轮 IVR 流程 disable+delete、路由删除、号码池行删除、FS 音频删除、拨号计划还原 + reloadxml，清理彻底性经 FS 侧回调探针复验）；v1.3.0 流式验证数据清理（S1-S3 轮 IVR 流程 disable+delete、路由删除、号码池删除、FS 音频删除、拨号计划还原）。验证用临时脚本（recon/write-path/服务 Key/闭环/语音呼入/延时实测/LLM 基准/流式验证等）验证后即删，不入库。

v1.4.0 批次清理（本轮执行记录）：FS 拨号计划每轮实测后幂等还原 + reloadxml（3 轮 originate 脚本 finally 自动执行，`dialplan_restored` 全 PASS）；FS 时间线音频 `D:/FreeSWITCH/sounds/rb_timeline.wav`、aie2e 号码池行、路由 route-d59929cd0800、流程 IVR-6afe1a7fac5b（disable + delete）经 ESL/HTTP 接口清理；RingBot 诊断对话（3 通 ai_free 测试呼入 call-901e3d5f1b67 / call-6cad1ac433a5 / call-6c41dcf3b54d 与 2 通 IVR 实测会话）与 ringbot.jsonl 日志为测试留痕证据，随证据 JSON 保留；验证用临时脚本（Playwright walk1-w4、ESL 呼入驱动 round_ivr/round_aifree/e2e_common、诊断 diag1-17）位于 workspace 外临时目录，不入库。

## 12. 审批记录

| 环节 | 状态 |
|------|------|
| 测试执行与缺陷闭环 | 完成（AI DevFlow 执行） |
| 语音全链路补测（v1.1.0） | 完成（10/10 ALL_PASS，证据登记） |
| 语音延时实测与优化（v1.2.0） | 完成（三轮实测 4.7s→2.2s + 分解归因 + LLM 基准，证据登记） |
| IVR ai_dialog 流式改造实施与验证（v1.3.0） | 完成（RingBot `99198b7` 推三远程；S1-S3 真实呼入热态 1.674-1.769s，证据登记） |
| 前端驱动双路径流式实测（v1.4.0） | 完成（前端走查 4 步 + Round-IVR/Round-AIFREE 真实呼入；P1 缺陷 LLM 委托空流 TDD 修复推三远程；证据登记） |
| 遗留项处置收口（v1.4.1） | 完成（F9 误判修正关闭；F8 三层根因定位+两层配置修复，第三层登记 OpenLLM 批次；F6 评估完成三种处置口径；证据 `followup_investigation_v1_4_1` 增补） |
| F8 全链收口 + 委托链路恢复（v1.4.2） | 完成（OpenLLM `8ce8a3a` 外部主体身份通道 + RingBot `c91400a` 委托透传恢复；ctx-jwt 直调 200 + 真实 PSTN 呼入复测 first_token 261ms / 感知延时 ≈0.956s 全链闭环；证据 `f8_full_closure_v1_4_2` 增补） |
| 证据落库与三远程推送 | 完成（db1e333 / 3476a0b / 3a694d0；v1.1.0 / v1.2.0 / v1.3.0 见修订历史） |
| 人工审批 | 待批准（本文档状态 [Review]） |

> 审批通过后本文档状态置 [Approved]；后续如有修订按版本管理规范递增修订号并更新修订历史。
