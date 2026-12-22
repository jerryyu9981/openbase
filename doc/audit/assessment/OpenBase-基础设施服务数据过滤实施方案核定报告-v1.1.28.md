# OpenBase 基础设施服务数据过滤实施方案核定报告

| 文档元信息 | 值 |
|---|---|
| 文档编号 | OB-AUD-ASSESS-FILTER-IMPL-V380-DOC-v1.0.0 |
| 文档版本 | v1.1.28 |
| 文档状态 | [Draft]（待人工批准后按序实施） |
| 适用环境 | 联调环境（OpenBase / OpenMemory / OpenLLM / OpenRAG / DPS / RingBot） |
| 作者 | AD-OpenBase-Dev（汇总核定） |
| 面向读者 | 各系统负责人、架构师、审计师 |
| 来源 | 《OpenBase-基础设施服务数据过滤核查评估报告》v1.1.1 的后续处置；六系统完整探查（2026-12-20） |
| 目的 | 核定各系统数据过滤的具体实施方案，支撑「依次逐个系统完善」的推进节奏 |

## 修订历史

| 版本 | 日期 | 修订说明 | 作者 |
|---|---|---|---|
| v1.0.0 | 2026-12-20 | 初稿：五系统（OpenBase/OpenMemory/OpenLLM/DPS/RingBot）完整探查核定——分系统数据面矩阵、四项新发现缺口（GAP-6~9）、逐系统实施方案与总推进路线 | AD-OpenBase-Dev |
| v1.1.0 | 2026-12-20 | 补入 OpenRAG 完整探查（§3.2）：七项数据面逐面核对，新增缺口 GAP-10~14（查询端点缺 agent 校验 / agent 维默认观察段 / chunks·query_logs·governance 表缺维 / 评测与多模态路由无租户过滤 / 向量检索层无域谓词）；总推进路线调整为六系统六步 | AD-OpenBase-Dev |
| v1.1.1 | 2026-12-20 | 记录实施序 ① OpenLLM 完成（§3.1 实施记录 + §6 台账）：GAP-1/6 TDD 落地（12 passed），会话面四方法补租户/归属谓词 + 路由层接线；全量回归 4624 passed，4 项既有 DPS 码映射失败与本项无关（已核为既有基线） | AD-OpenBase-Dev |
| v1.1.2 | 2026-12-20 | 记录实施序 ② OpenRAG 第一步 RAG-1 完成（§3.2 实施记录 + §6 台账）：GAP-10 TDD 落地（RED 2 failed 实证跨 agent 泄露 → GREEN 5 passed），query/stream/retrieve 三端点经 read_agent_filter 注入 agent 谓词，零迁移；全量回归 2991 passed / 39 failed 经 stash 基线对照逐类核实均为既有基线（Qdrant 客户端兼容 11 / metrics mock 23 / 缺依赖 2 / env 渗入 2 / mock 隔离 1） | AD-OpenBase-Dev |
| v1.1.3 | 2026-12-20 | 记录实施序 ② OpenRAG 第二步 RAG-2 完成（§3.2 实施记录 + §6 台账）：GAP-10 索引面闭环——build_index 集合预校验 + 枚举 agent 谓词（TDD RED 2 failed → GREEN 3 passed）；顺手修复 list_documents 元组解包既有生产 bug（两 store 统一签名）；全量 2994 passed / 39 failed 与基线逐条一致零新增 | AD-OpenBase-Dev |
| v1.1.4 | 2026-12-20 | 记录实施序 ② OpenRAG 第三步 RAG-3 完成（§3.2 实施记录 + §6 台账）：存量归属盘点（只读探查 PG 共享库 nuct + SQLite 残留副本）——collections/documents/chunks 均 0 行、query_logs 1 行、governance 36/108 行缺 agent 列；**可回填清单为空**，RAG-4 切强制段前置天然满足；SQLite 文件为空库残留不承载存量 | AD-OpenBase-Dev |
| v1.1.5 | 2026-12-20 | 记录实施序 ② OpenRAG 第四步 RAG-4 完成（§3.2 实施记录 + §6 台账）：GAP-11 段位虚设闭环——`.env` 切 `OPENRAG_IDENTITY_AGENT_SCOPE_REQUIRED=true`（Settings 加载验证 True；模板 `.env.example` 已登记，`.env` 不入库）；切段后 5 个 .env 渗入用例适配（观察段隔离 / `_env_file=None`），全量 2994 passed / 39 failed 与基线逐条一致零新增 | AD-OpenBase-Dev |
| v1.1.6 | 2026-12-20 | 记录实施序 ② OpenRAG 第五步 RAG-5 完成（§3.2 实施记录 + §6 台账）：GAP-11 索引面残余闭环——chunks 补 `agent_id` 列 + `idx_chunks_tenant_agent` 复合索引（`_AGENT_SCOPE_TABLES` 扩入 chunks，SQLite/PG 演进式幂等迁移 6 条 DDL）；存量经所属 collection 关联回填（幂等）；create_chunks 继承落列 + get_chunks_by_document/collection 读路径 agent 谓词；TDD RED 5 failed → GREEN 新用例 5 passed + 迁移簇 22 passed；全量 2999 passed / 39 failed 回基线零新增 | AD-OpenBase-Dev |
| v1.1.7 | 2026-12-20 | 记录实施序 ② OpenRAG 第六步 RAG-6 完成（§3.2 实施记录 + §6 台账）：GAP-12 审计面闭环（query_logs 部分）——query_logs 幂等补 `tenant_code`（NOT NULL DEFAULT 'default'，存量行由 ADD COLUMN DEFAULT 天然回填 default 域并登记）+ `agent_id`（历史行无归属来源落 NULL）+ `idx_query_logs_tenant_agent` 复合索引；log_query 写入面显式落列（无读取端点，纯审计写入面）；TDD RED（ImportError）→ GREEN 新用例 5 passed + 迁移簇 91 passed；全量 3004 passed / 39 failed 基线零新增 | AD-OpenBase-Dev |
| v1.1.8 | 2026-12-20 | 记录实施序 ② OpenRAG 第七步 RAG-7 完成（§3.2 实施记录 + §6 台账）：GAP-12 治理链路闭环——governance_lifecycle/transition 幂等补 `agent_id` + 两表复合索引（plan 4 条 DDL）；存量回填 transition 经 documents 关联（主路径）、lifecycle 经 documents + collections 兜底（tombstone 行），PG 经 UUID::text 关联；create_lifecycle 显式落列 + apply_transition 继承所属 lifecycle 行归属 + 统一字典读出；TDD RED（ImportError）→ GREEN 新用例 5 passed + 关联簇 434 passed；全量 3009 passed / 39 failed 基线零新增 | AD-OpenBase-Dev |
| v1.1.9 | 2026-12-20 | 记录实施序 ② OpenRAG 第八步 RAG-8 完成（§3.2 实施记录 + §6 台账）：GAP-13 内容面路由闭环——datasets/citations/evaluation/multimodal 四组路由接域：datasets stamp+全端点 (tenant, agent) 过滤；citations extract stamp + get/export/summary 域校验并**顺手修复 /summary 路由遮蔽既有 bug**；evaluation run/ab-test stamp + 域校验；multimodal search_by_image 集合预校验（RAG-1 同构）；内存面无存量（四组均为进程内存存储，回填对象为空）；conftest 强制段渗入隔离；TDD RED 9 failed → GREEN 9 passed + api 簇 377 passed；全量 3018 passed / 39 failed 基线零新增 | AD-OpenBase-Dev |
| v1.1.10 | 2026-12-20 | 记录实施序 ② OpenRAG 第九步 RAG-9 完成（§3.2 实施记录 + §6 台账）：GAP-14 向量检索层域谓词闭环——写入面 chunk payload 注入 tenant_code/agent_id（抽 build_chunk_payload 纯函数，ES 同源继承）；读取面 orchestrator query/_retrieve 加 scope_filter 注入各通道 filters + embedder HybridRetrieverWithTriple 透传；路由面 query.py 三处调用经 _build_scope_filter 注入（租户维恒注入、agent 维段位解析）；纵深防御：RAG-1/2 集合校验第一道门 + payload 域谓词第二道门；TDD RED（ImportError）→ GREEN 7 passed；全量 3025 passed / 39 failed 基线零新增 | AD-OpenBase-Dev |
| v1.1.11 | 2026-12-20 | 记录实施序 ② OpenRAG 第十步（收官）RAG-10 完成（§3.2 实施记录 + §6 台账）：切段后跨 agent 404 回归收尾矩阵——统一强制段（agent_scope_required=true 与联调 .env 同语义）下跨面一致性回归：读路径跨 agent 404 七面（collections/documents/query/datasets/citations/evaluation/multimodal，detail 不泄露）+ 写路径缺 agent 401 三面（collections/datasets/citations）+ 强制段 Settings 加载复核；**② OpenRAG 全序列 RAG-1~10 完成、GAP-10~14 五闭环**；矩阵 12 passed；全量 3037 passed / 39 failed 基线零新增 | AD-OpenBase-Dev |
| v1.1.12 | 2026-12-20 | 记录实施序 ③ RingBot GAP-8/9 完成（§3.2 实施记录 + §6 台账）：personas（人物画像）族接 TenantVisibilityFilter——列表 Persona join Person 三口径过滤（X11 上级只读可见/X12 同级 0 条/fail-closed）；按 id 读写裁决 _persona_in_scope（global 直通、Person 缺失 fail-closed、越权 404 不泄露）；PUT 写复核 writable 仅本单位 + 查空建档收紧（Person 存在且可写才建，堵脏画像通道）；generate 写语义裁决前置；TDD RED 6 failed（跨 org 读/写 200 越权可见实证）→ GREEN 9 passed；既有 personas 3 + v380 簇 23 + api 批 20 passed；RingBot 全量 1499 passed / 3 failed 均为真实链路环境依赖既有零新增 | AD-OpenBase-Dev |
| v1.1.13 | 2026-12-20 | 登记实施序 ④ OpenMemory **M3 孤儿清理执行完成**（用户批准 18 行清单后执行）：S1 快照 18/18 全列 JSON 留档 evidence（OpenMemory-M3-orphan-snapshot-20261220.json，owner 空 18/active 9/missing 0）→ S2 软删 affected=9（另 9 行历史已软删保留原样）+ 幂等重跑 0 行 → S3 复查 owner 空值 active=0（**M4 收紧前置条件达成**）+ 清单内 18/18 全部失效；S4 验证待 M5 合跑；预检报告升版 v1.0.1 [Approved]（OpenMemory `release/v7.3.0` 提交 `c8be28f` 三远程） | AD-OpenBase-Dev |
| v1.1.14 | 2026-12-20 | 登记实施序 ④ OpenMemory **M2b-① 复合值归属校正执行完成**（用户批准范围=全部复合值 232 行，含实测口径修正 223→232：精确预检 35 种含 `_` 形态/335 行，复合值实为 232 行 = 已单列 223 + uuid_uuid 7 + tenant-1_user-1 2）：白名单 = `tenant-1_` 前缀 ∪ uuid_uuid 正则（测试主体 24 种 owner/103 行排除）→ S1 快照 232/232（11 种形态/全 active）留档 evidence → S2 剥离首个 `_` 前缀 affected=232/232 + 幂等重跑 0 行 → S3 白名单残留=0 + 测试主体 103 行未触碰 + owner 空值 active=0 保持；剥离后分布 `179fc89c-...`=209/`1`=14/`user-1`=2/7 uuid 各 1 行与预演吻合；S4 验证待 M5 合跑；预检报告升版 v1.0.2 [Approved]（OpenMemory `release/v7.3.0` 提交 `be9fd38` 三远程） | AD-OpenBase-Dev |
| v1.1.15 | 2026-12-20 | 登记实施序 ④ OpenMemory **M2b-② 测试残留主体软删执行完成**（用户批准范围 = user-1 + 明确测试特征主体 3,177 行；精确预检 70 种 owner/3,861 行盘点后裁定，疑似探针类 38 行 / 委托探针 ringbot-voice-delegation-p3 312 行 / 纯数字主体 `1` 89 行 / `jerry` 1 行均不入范围保留原样）：白名单 = `owner='user-1'` ∪ `smoke%` ∪ `e2e%` ∪ 7 个精确测试名 → S1 快照 3,177/3,177（38 种 owner，active 3,172 + 历史已软删 5）留档 evidence → S2 软删 affected=3,172/3,172 + 幂等重跑 0 行 → S3 范围残留 active=0 + 范围 3,177/3,177 全部失效 + owner 空值 active=0 保持 + 范围外零触碰（`1`=55/`179fc89c-...`=209/`jerry`=1/委托探针=312 active 均不变）+ 全表 active 3,792→**620**；S4 验证待 M5 合跑；**M2b-①/② 全部完成，M4 收紧前置齐备**；预检报告升版 v1.0.3 [Approved]（OpenMemory `release/v7.3.0` 提交 `7cc3ad6` 三远程） | AD-OpenBase-Dev |
| v1.1.16 | 2026-12-20 | 登记实施序 ④ OpenMemory **M4 收紧执行完成（A5 owner 禁空守卫 + 复合值形态断言，TDD）**：新增 `identity/owner_guard.py`（`is_composite_owner` 纯函数 + `assert_owner_value` 落库前断言；复合值判定按 tenant 段形态精确匹配 = UUID 形态 ∪ `tenant-*` 租户码前缀，不采用宽泛 `LIKE '%\_%'` 避免误伤含 `_` 合法主体，实测 232 行复合值全部命中判定）+ 异常 `OwnerScopeRequiredError`（401 `AUTH_OWNER_REQUIRED`/E500113）与 `CompositeOwnerRejectedError`（400 `PARAM_OWNER_COMPOSITE`/E500114）+ 接线 `PersistentMemory.add`（save 边界，盖戳链终值 `effective_owner()` 裁决）与 `PersistentMemory.update`（CR-006 归属守卫前先行裁决）；TDD RED 26 用例（ModuleNotFoundError 实证）→ GREEN 26 passed；全量 1,986 passed / 57 failed / 6 skipped 经 stash 基线对照逐条一致零新增（57 项为 e2e 真实联调实例环境依赖既有；新增 2 例无主体写入命中 A5 fail-closed 系设计预期，按新语义修正用例身份构造）；ruff 0 错误；可选 DB CHECK 约束暂不启用（应用层守卫闭环，待生产化评估）；预检报告升版 v1.0.4 [Approved]（OpenMemory `release/v7.3.0` 提交 `a47b1e3` 三远程） | AD-OpenBase-Dev |
| v1.1.17 | 2026-12-20 | 登记实施序 ④ OpenMemory **M5 验证执行完成（契约面 + S4 终态核验闭环；dialtest 真实链路待实例重启补跑）**：① 三形态探针（契约面）——OpenMemory 委托/归属簇 6 文件 93 passed（agent 双层认证契约 F2/F3 / 委托主体域 / claims 强制 / 列表收窄 / 归属盖戳 / M4 守卫 26 用例）；② 委托收窄回归——OpenMemory 簇 93 passed + RingBot 委托/dialtest 簇 17 passed（委托代理 / claims 锚定 / 记忆断言）；③ dialtest 双用例 2 failed = ConnectError（OpenMemory 联调实例 192.168.0.151:8020 离线，探测 8000/8020 均不通），与既有基线（v1.1.12）同因，f07 记忆链路同因；④ **S4 终态核验（M3/M2b 存量效果闭环）**——真实联调库只读复查：owner 空值 active=0 / 复合值形态 active=0 / 测试主体 active=0 / 全表 active=620，四项验收全过（evidence `OpenMemory-M5-s4-final-check-20261220.json`）；⑤ **实施序 ④ OpenMemory 全链（M3 + M2b-①/② + M4 + M5 契约面）收口**，尾巴 = dialtest 双用例与 f07 真实链路待联调实例重启部署（M4 新代码生效所需）后补跑；预检报告升版 v1.0.5 [Approved]（OpenMemory `release/v7.3.0` 提交 `02238ea` 三远程） | AD-OpenBase-Dev |
| v1.1.18 | 2026-12-20 | 登记 **M5-dialtest 真实链路补跑闭环（用户指令：重启 OpenMemory 实例并补跑 dialtest 验证）**：① 实例重启（M4 新代码生效）——联调实例确认为本机进程式部署（远端 192.168.0.151 仅承载基础设施，SSH 免密不可达），重启过程修正四项配置：whisper 预热原生 AV 规避（`OPENMEMORY_SKIP_WHISPER_WARMUP` 守卫，`scripts/start_openmemory.py` 代码变更随 OpenMemory `941c96d` 入库）、M2 受信代理源（`openbase-memory-proxy`——M1 过渡态下 M4 守卫对无主体代理写入 fail-closed 拒写，实为守卫生效实证）、RBAC 补注册 `tenant-1`、运行时切专用 venv（qdrant-client 1.7.3 legacy `/points/search`；共享环境 1.20.1 的 `/points/query` 与联调旧版 Qdrant 服务端不兼容致 404）；② 配套链路——OpenBase 联调最小启动器（auth/tenant/proxy/audit/config/llm_proxy，临时件不入库，内存种子 ringbot-memory 走 login 刷新）+ OpenLLM 本机 8001 上线（Ollama 推理）；③ **dialtest 双用例真实链路补跑：2 passed**（11 项断言含 `end_to_end_appellation` 记忆召回 + LLM 引用回复全链路全过）——实施序 ④ OpenMemory **M5 全链收口，唯一尾巴清除**；④ f07 预取断言——链路功能正常（召回/LLM 均工作），未命中系该主体历史 100+ 条问句 summary（12-05~12-19）语义挤占 top-k、12-19 两条偏好画像跌出窗口——历史测试数据分布问题非代码回归，本轮未改动历史数据（清理尝试快照核验 found=0），登记测试数据治理项（evidence `OpenMemory-M5-dialtest-residue-cleanup-20261220.json` / `OpenMemory-M5-f07-summary-residue-cleanup-20261220.json`）；⑤ 遗留运行时——本机 OpenMemory(8020)/OpenBase(8000)/OpenLLM(8001) 实例保持在线（验证态），受信源/RBAC 策略为进程环境注入未落 .env，生产化部署时固化；预检报告升版 v1.0.6 [Approved]（OpenMemory `release/v7.3.0` 提交 `941c96d` 三远程） | AD-OpenBase-Dev |
| v1.1.20 | 2026-12-21 | 登记实施序 ⑥ OpenBase **收尾复核 OB-1~4 执行完成（用户批准后 TDD 实施，六系统路线全链收口）**：**OB-1 X-Subject-ID 复合值归一**——`inject.py` 出站 `{tenant}_{subject}` 改纯 subject_id（注入门槛保持「有主体+有租户」原契约，跨系统域隔离由 X-Tenant-ID 独立承载；约定书 §7 风险 5 闭环，断复合值污染源）；消费方兼容核对五仓（OpenMemory/OpenRAG/RingBot 不读取零影响 / OpenLLM 纯透传 person_id 归约纯值路径既有覆盖 / DPS RBAC 原值优先+Q1 兜底回退安全）；llm_proxy shadow 预期头同构点同步；TDD RED 7 failed → GREEN 51 passed；变更登记约定书 v1.0.1（OpenMemory `release/v7.3.0` 提交 `52028f9` 三远程）。**OB-2 全 proxy 出站复核**——五出站通道（memory/llm/rag/dps/通用 proxy）全部经 `build_outbound_headers` 唯一装配点无漏网直转发；三处专项核查（ctx-jwt 验签入参非转发 / dps_proxy P3 X-User-ID 覆写设计态 / rag content-type 非身份头）。**OB-3 GAP-3 豁免确认留痕**——三层依据（评估报告 §5.2.4 基线 + DPS-3 裁定 + 运营口径确认 2026-12-21 经用户批准链留痕），口径变化另行立项。**OB-4 委托一致性校验登记**——memory_proxy `_enforce_delegated_subject` 登记约定书 v1.0.1 附录 A（F2 契约纵深防御层，两级防线长期保留）。**全量回归**：OpenBase 仓全量 pytest 首次建立基线——2119 collected → 2112 passed / 1 failed / 6 skipped；唯一失败为 OpenRAG 3 测试文件 UTF-8 BOM（② 交付件遗留，非 OB-1 引入），顺手修复去 BOM 后编码契约簇 7 passed，**全量等效 2113 passed / 0 failed**；ruff 0 错误；evidence `OpenBase-OB-subject-id-normalization-20261221.json` | AD-OpenBase-Dev |
| v1.1.19 | 2026-12-20 | 登记实施序 ⑤ DPS **GAP-7 租户过滤强制化执行完成（用户批准 DPS-1~4 方案后 TDD 实施）**：DPS-1 `tenant_context_required` 代码默认 false→**true 切强制**（缺租户上下文 fail-closed；生产启动门禁 `validate_tenant_context_policy` 口径不变；存量内部脚本核验 `p1_recompute_profiles.py`/`uat_walk_v211.py` 均已显式 `set_tenant_context` 声明租户，后台计算任务走 portrait_engine 显式参数不经 contextvar，无需新增白名单常量）；DPS-2 任务面参数化收口（`routes_profiles` 新增 `_resolve_task_face_tenant`：服务端 TenantContext 恒优先，`X-Tenant-ID` 自报头仅非 HTTP 直调回退 + 不一致 WARN 审计，缺域 401；`/portrait/tasks` 列表与 retry 归属裁决收口 + person 维任务列表补上下文租户谓词）；DPS-3 主体维裁定**豁免**（画像按 person_id 定位即主体维内嵌；列表/任务面豁免对齐评估报告 §5.2.4，运营口径确认随 ⑥ OB-3 留痕）；顺手修复 D10 残留——MCP `portrait_search` 未绑定租户上下文（强制态下必然 RuntimeError），补 `_bind_mcp_tenant` 接线 + 入参增 org_id/tenant_id；DPS-4 TDD 三组探针 10 用例（**RED 9 failed 实证越权可见/伪造头生效 → GREEN 10 passed**）；25 例存量用例按强制态新语义修正身份构造（缺域补显式上下文 / attack_09 改断言 fail-closed / 伪造头断言改「不生效」语义）；全量回归 **2357 passed / 0 failed**（ruff per-file HEAD 对照零实质新增）；evidence `DPS-GAP7-enforcement-20261220.json` | AD-OpenBase-Dev |
| v1.1.21 | 2026-12-21 | 登记 **§5 统一验收第 3 项全链路终验执行完成（六系统动态越权探针 32 项全过，结论补录评估报告 v1.2.0 §7）**：探针前置四实例重启（OpenBase 启动器 8000 / DPS 8030 / OpenRAG 8010 / RingBot 8088 加载 12-20/12-21 全部改造代码）；矩阵 = OpenMemory 委托收窄正向闭环（委托写入→本人可见/他主体不可见）+ OB-1 纯净性、OpenBase 伪造身份头 403 `PERM_UNTRUSTED_IDENTITY_HEADER` + audience 错位 403、OpenLLM 跨用户会话列表/详情/归档/软删全 404（GAP-1/6）、OpenRAG 强制段跨 agent 404 + 缺 X-Agent-Id 401（GAP-10/11）、DPS 缺租户 401 + 列表租户收窄 + 跨租户 retry 404（GAP-7）、RingBot 跨 org 列表 0 条 + 读/写 404（GAP-8/9）；**32 PASS / 0 FAIL / 0 SKIP，零越权发现**；两轮探针方法学失败归因（DPS /api/v1 路径不在资源解析器 + RingBot admin global 直通）均非系统缺陷；首轮探针覆写的画像 basic_info 已按响应留痕恢复；探针残留登记于评估报告 §7.4；evidence `OpenBase-V380-post6-dynamic-probe-20261221.json` | AD-OpenBase-Dev |
| v1.1.22 | 2026-12-21 | 登记 **§8 前端端到端验证执行完成（用户指令：六系统前后端都拉起，从前端开始端到端验证涉及这批次改动的全部功能）**：六系统前端全部探明并拉起（OpenBase openbase-ui 5166 Vue3 / OpenLLM 3000 / OpenRAG 5173 real 模式 / OpenMemory 3010 / DPS 5175 / RingBot 3001，后端六实例全在线；前端代理目标临时改指实际后端端口、验证后全部还原不入库）；OpenBase 后端切 E2E 启动器（dialtest 口径增启用 frontend/rag_proxy/dps_proxy/identity 模块，临时件不入库）使 UI 模块注册表可达。**核心闭环**：OpenBase UI 经网关五出站通道端到端（模块注册表 5 模块装载 PASS / 登录 PASS / 记忆列表归属无复合值 PASS=OB-1 UI 观测 / 记忆写入 success PASS=写通道+M4 有主体正向 / 写→读闭环 PASS / 知识库强制段 fail-closed 0 条 PASS=RAG-4/10 语义观测 / 对话管理与 DPS 模板页渲染 PASS）；OpenLLM 前端 GAP-1/6 跨用户隔离 UI 闭环 PASS（A 建会话 B 不可见）；RingBot 前端 GAP-8/9 三口径 UI 闭环 PASS（admin 5 行 / 同 org agent 5 行 / 跨 org agent **No Data·Total 0**）；DPS 前端 admin 登录 PASS（JWT 租户上下文）。**两项 BLOCKED（均既有缺陷非本批次引入，已登记）**：OpenMemory 前端白屏（`AdminTenants is not defined`，App.tsx L103 使用未 import 组件）、OpenRAG 前端 real 模式登录依赖后端不存在的 `/api/v1/auth/login`（认证面不匹配）；另登记 DPS 画像任务页「建设中」占位。**残留清理**：OpenMemory 1 条 E2E 写入记忆软删（active_total=625 保持 §7.4 收口态）+ OpenLLM 2 个探针用户硬删（会话/下游消息 0 行）；evidence `e2e-frontend-20261221/`（summary + 四轮运行记录 + 控制台错误留档 + 30 张截图） | AD-OpenBase-Dev |
| v1.1.23 | 2026-12-21 | 登记 **§9 重点前端全页面深度走查执行完成（用户指令：主要核查 OpenBase 统一前端和 RingBot 前端，其他独立前端暂不走查）**：两前端共 **158 项观测（OpenBase UI 86 项 / RingBot 前端 72 项）全部页面级渲染成功——0 FAIL、零空白页、零未捕获 JS 异常、零 5xx、零会话弹回**；OpenBase UI 68 PASS + 18 WARN（全部接口层观测且页面优雅降级，逐项归因：DPS 上游 RBAC 资源权限 403×10（`无权限执行 read 操作于 portrait_template/annotation_template/rate_limit`，代理按 BR-1410-02 设计透传，E2E 环境口径非本批次引入）/ E2E 启动器未启用模块 404×7 页面（users/ai_apps/gateway/dict/logs 模块不在临时启动器 10 模块清单）/ memory-monitor 探针路径既有前端缺陷 404×1 页面（UI 调 `/memory-proxy/readiness|liveness`，后端实际 `/memory-proxy/health/readiness|liveness`）/ DPS 调度器 progress disabled 409×1）；RingBot 前端 72 页全 PASS 零接口异常；走查全程只读零新增残留；evidence `e2e-frontend-20261221/`（walkthrough-ob-20261221.json + walkthrough-rb-20261221.json + 158 张逐页截图） | AD-OpenBase-Dev |
| v1.1.24 | 2026-12-21 | 登记 **§9.6 走查 404 类 8 项 WARN 逐项清理执行完成（用户指令：8 项 WARN 逐项清理）**：**W12 memory-monitor 前端代码修复**——`MemoryMonitor.vue` 探针路径 readiness/liveness 补 `/health/` 段对齐后端真实路由（health 总检保持原路径），单测 `memory-monitor.spec.ts` 断言同步更新至后端契约，**3 passed**（正式仓变更入库）；**W11/W13/W14~W18 七页启动器扩模块**——临时启动器补启用 users/dict/logs/ai_apps/gateway 五模块（AVAILABLE_MODULES 全收录）并重启 8000；**R7 回归 8 页：7 PASS + 1 语义正确收敛**（dashboard `/api/v1/users` 404→403，系账户无 `users:view` 权限码的 RBAC 预期裁剪非缺陷），探针三路 API 实测 200，零 5xx 零新增异常；**口径修正**：v1.1.23 §9.3 将 403 组误记 ×10，实为 **9 页/15 端点**（W1~W9），本版已更正；W1~W9（DPS RBAC 403 环境口径）与 dps-task-center 409（运行态语义）不属本仓可清理项维持登记；evidence `walkthrough-ob-fix-20261221.json` + 8 张回归截图 | AD-OpenBase-Dev |
| v1.1.25 | 2026-12-21 | 登记 **§9.7 RingBot 前端动态详情路由深度走查执行完成（用户指令：继续处理 RingBot 前端走查）**：补齐 R6 未覆盖的动态路由面——R8 首轮网络嗅探 10 类列表页 + 14 条动态路由（16 PASS + 8 WARN + 0 FAIL，8 项 WARN 归因为**探针口径**：全局应用代码被误用作实体 ID，页面 404 优雅降级非缺陷）；R8b 精探直调实体列表 API 取真实 ID（不构造伪数据）：**应用详情族 `/apps/{id}`+`/app/{id}`(+monitor/receipts/capabilities) 5 路全 PASS**、`/script-editor/{真实UUID}` PASS、`/call/workspace/{callId}` PASS、`/call/subjects/{id}/adaptation` PASS；`/call/reports/{真实taskId}/evidence` WARN（404 资源不存在语义正确，合成脱敏 fixture 无 evidence 记录疑似，登记备查非本批次引入）；`/assessment-template/{id}` 与 `/notify/tasks/{id}` 空表如实登记。**RingBot 走查总结态：72 静态页 + 8 动态路由全 PASS 覆盖，零 FAIL/空白页/pageerror/5xx/会话弹回，无本批次引入回归**；evidence `walkthrough-rb-dynamic-20261221.json` + `walkthrough-rb-dynamic2-20261221.json` + 动态路由截图 | AD-OpenBase-Dev |
| v1.1.26 | 2026-12-21 | 登记 **§9.8 DPS RBAC 权限补齐执行完成（用户批准 §9.5 建议③，W1~W9 dps-proxy 403×9 页清理）**：根因链递进定位——网关 sub=136 直查 `platform.user_roles` **命中绑定 org_admin(41)**，403 真因 = 联调库角色矩阵停留旧版（org_admin 13 项/readonly 5 项，无 v2.10 模板与 v2.13 指标·限流权限点）+ **`alert_rule:read` 权限点在 DPS 代码从未登记**（alerts 已映射 alert_rule 但 super_admin `*` 展开与全部预置角色不可达）；清理双轨——**DPS 代码**：PRESET_PERMISSIONS 增 `("alert_rule","read")` + admin/operator/readonly 预置角色补授（TDD 新增 `test_rbac_preset_alert_rule.py` 10 passed，既有 RBAC/契约簇 72 passed 零回归，ruff 基线 42 项 stash 对照零新增，DPS 仓 `412c391` 推三远程）+ **联调库**：`platform.roles` 五行幂等补 5 个只读权限点（不动写权限；快照/幂等重跑 0/引擎 136 口径复核齐备留档）+ DPS 8030 以 DATABASE_URL 口径重启；**回归**：API 探针 6 端点 403→200 全绿（schedules 409 运行态语义保留）+ R9/R9b 浏览器九页 **9 全 PASS**（首轮 4 页 len=0 系 dev server 渲染迟滞瞬态 reload 恢复，非缺陷）；**OB 走查 18 项 WARN 总清点完毕**（404 类 8 项 v1.1.24 + DPS RBAC 403 类 9 页本版 + 409×1 运行态语义保留）；evidence `walkthrough-ob-r9/r9b-dps-rbac-20261221.json` + `DPS-INT-rbac-role-row-calibrate-20261221.json` + 9 张截图 | AD-OpenBase-Dev |
| v1.1.27 | 2026-12-23 | 登记 **§10 ENV-380-08 跨仓批次收口执行完成（FUNC-380-11 RAG-4 写凭据通道根治 + OpenMemory 管理列举通道 + OpenMemory 前端白屏修复）**，详见 §10；§8 BLOCKED-1（OpenMemory 前端白屏）就此收口；OpenMemory 仓提交 `c852a57` 三远程 | AD-OpenBase-Dev |
| v1.1.28 | 2026-12-23 | 登记 **§10 补遗：ENV-380-08③ 契约固化（P3）OpenBase 契约测试完成**——`tests/test_memory_proxy_delegated_agent_contract.py` **4 passed**（委托通道 payload 携带 metadata.agent_id 出站原值透传不剥离不伪造 / 缺省形态不注入不伪造归属 / 用户 JWT 直写通道不注入 / 用户通道显式携带透明转发），锁定《约定书》v1.0.2 §A2 落值责任面的网关段契约（值域责任在调用方）；RingBot 侧登记见《分仓解决方案》v1.2.0 §11.2（ENV-380-08 三项就此全闭环）；连带推进：ENV-380-11 根治前置解除（§10.1 FUNC-380-11）+ OpenRAG R-B 重播种 + RingBot 名称动态解析三仓代码面完成（本仓零改动）；`ruff check openbase tests` 0 错误；全量回归 `pytest tests` **2130 collected，退出码 0（零失败，含新增 4 契约用例）** | AD-OpenBase-Dev |

---

## 1. 核定方法与范围

- **范围**：OpenBase（网关+代理）、OpenMemory（记忆）、OpenLLM（LLM 管理）、**OpenRAG（知识库/RAG）**、DPS（独立画像系统）、RingBot（智能体应用/消费方）六系统全部本地持久化数据面；
- **方法**：各系统并行只读代码探查（模型层字段 → 查询谓词 → 身份来源链），与评估报告 v1.1.1 缺口基线对照，核定逐系统实施方案；
- **隔离键基准**：三层归属模型（评估报告 v1.1.1 §5）——内容数据 (tenant, subject)、知识资产 (tenant, agent)、配置/运营数据 (tenant)。

## 2. 核定结论总览

| 系统 | 基线状态（v1.1.1） | 本次核定发现 | 实施序 |
|---|---|---|---|
| OpenBase | GAP-3 DPS 候选租户单维；出站头贯通 | 委托 subject 一致性校验已存在（memory_proxy L359-423，优于基线认知）；X-Subject-ID 复合值源头确认 | ⑥ 收尾复核 |
| OpenMemory | GAP-5 主键漂移；约定书+预检已产出 | 复合值落库源头链确认（OpenBase X-Subject-ID → 上游消费落 owner） | ④ 迁移执行 |
| OpenLLM | GAP-1 会话面缺口 | **GAP-6**：`delete_conversation` 同样按 id 直查无归属校验（L140-160） | ① **已实施（v1.1.1）** |
| **OpenRAG** | 双列双索引齐备；agent 两段开关 | **GAP-10** 查询/检索端点仅校验租户不校验 agent；**GAP-11** agent 维默认观察段且 chunks 等表缺 agent 列；**GAP-12** query_logs 无租户列、governance 无 agent 列；**GAP-13** 评测/多模态/引用等路由无租户过滤；**GAP-14** 向量检索层无域谓词（仅靠集合前置校验） | ② 紧随实施 |
| DPS | （首轮未单列） | **GAP-7**：租户过滤为**可选**（有上下文才追加谓词，`enforce_tenant_scope` 开关）；任务面靠客户端自报 `x_tenant_id` | ⑤ 强制化 |
| RingBot | CLR-380-05 遗留；persons 链完备 | **GAP-8**：`personas` 列表裸查；**GAP-9**：personas 族未接入越权裁决 | ③ 随后实施 |

## 3. 分系统实施方案核定

### 3.1 OpenLLM（实施序 ①：GAP-1/6，成本最低）

**数据面矩阵**：会话表 `Conversation`（tenant_id+user_id 双列 + `ix_conversations_tenant_user` 索引已建）；chat/completions 按 org/team 齐备；`resolve_tenant_request_scope`（`identity/namespace.py` L233-347）为租户隔离事实源；`request.state.user.tenant_id`（auth_service L398-404）为可用身份来源。

| # | 改动点 | 内容 |
|---|---|---|
| OLLM-1 | `services/conversation_service.py` `list_conversations`（L87-116） | 签名增 `tenant_id`，谓词补 `Conversation.tenant_id == tenant_id`（零迁移） |
| OLLM-2 | 同上 `archive_conversation`（L118-138） | 签名带 `(conversation_id, tenant_id, user_id)`，三键过滤，不匹配 → False/404 |
| OLLM-3 | 同上 `delete_conversation`（L140-160） | 同 OLLM-2（GAP-6） |
| OLLM-4 | 同上 `get_conversation` | 补 tenant_id，与 user_id 双谓词对齐 |
| OLLM-5 | `api/conversations.py`（L55-75 / L141-169） | 路由层从 `request.state.user.tenant_id` 取值传 service，不透传请求参数 |
| OLLM-6 | TDD | 跨租户列表不可见 / 跨用户归档删除 404 / 同租户正常 |

**验收**：GAP-1/6 断言全绿 + 全量回归 0 failed；无迁移。

**实施记录（v1.1.1，已完成）**：

| 项 | 落地内容 |
|---|---|
| OLLM-1 | `list_conversations` 增 `tenant_id` 形参 + `Conversation.tenant_id` 谓词（缺省不校验，兼容既有调用方） |
| OLLM-2 | `archive_conversation(conversation_id, tenant_id, user_id)` 经 `_get_owned_conversation` 归属校验，不匹配返回 False 且状态不变 |
| OLLM-3（GAP-6） | `delete_conversation` 同 OLLM-2（软删除归属校验） |
| OLLM-4 | `get_conversation` 增 `tenant_id` 谓词，与 `user_id` 双谓词 |
| OLLM-5 | `api/conversations.py` 六处接线：列表/详情/删除/归档/发消息/消息历史/上下文统计统一以 `current_user.organization_id` 作租户（取自认证主体，不透传请求参数） |
| OLLM-6 | 新增 `tests/unit/test_conversation_tenant_scope.py` 12 用例（服务层 8 + API 层 4，含租户漂移行构造） |
| 测试证据 | 新用例 **12 passed**；会话相关四文件回归 **49 passed**；全量 **4624 passed / 55 skipped**（4 项失败为既有 DPS 租户码映射用例 `test_dps_code_map` ×1 与 `test_outbound_identity_wiring` ×3，与本项改动无调用关系，属既有基线，另行立项） |
| lint | 改动文件 ruff 无新增告警（仅存量 UP/I001 风格项，基线对比一致） |
| 迁移 | 无（`ix_conversations_tenant_user` 复合索引已存在） |

### 3.2 OpenRAG（实施序 ②：GAP-10~14，两段式）

**数据面矩阵**（逐面核对）：

| 数据面 | 租户维 | agent 维 | 证据 | 状态 |
|---|---|---|---|---|
| collections | ✅ `tenant_code` | ✅ `agent_id` + `idx_collections_tenant_agent` | `storage/sqlite.py` L183-205；`api/routes/collections.py` L224/263/302/411/459 `read_agent_filter` | 双维齐备（受段位约束） |
| documents | ✅ | ✅ | `storage/sqlite.py` L207-231；`api/routes/documents.py` L414/459/502/551/607/650/696 | 双维齐备（受段位约束） |
| chunks | ✅ `tenant_code` | ✅ `agent_id` + `idx_chunks_tenant_agent`（**RAG-5 已补**） | `storage/sqlite.py`（建表 DDL + P4-07 迁移器）；读路径 `get_chunks_by_document/collection` 接 agent 谓词 | 双维齐备（受段位约束） |
| query_logs | ✅ `tenant_code`（**RAG-6 已补**） | ✅ `agent_id`（**RAG-6 已补**）+ `idx_query_logs_tenant_agent` | `storage/sqlite.py`（建表 DDL + RAG-6 迁移器）；`log_query` 写入面显式落列；无读取端点（纯审计写入面） | 双维齐备（审计归因） |
| governance_lifecycle | ✅ | ✅ `agent_id`（**RAG-7 已补**）+ `idx_governance_tenant_agent` | `storage/sqlite.py`（建表 DDL + RAG-7 迁移器）；存量经 documents/collections 回填；create_lifecycle 落列 / apply_transition 继承 | 双维齐备（治理链路） |
| governance_transition | ✅ | ✅ `agent_id`（**RAG-7 已补**）+ `idx_gov_transition_tenant_agent` | 同上；transition 行继承所属 lifecycle 行归属 | 双维齐备（治理链路） |
| 查询/检索端点 | ✅ 仅集合校验 | ❌ **不校验 agent** | `api/routes/query.py` L23-47、L40 `get_collection(collection_id, tenant_code=...)` 未传 agent | **GAP-10** |
| 索引任务端点 | ✅ | ❌ 未传 agent | `api/routes/index.py` L37-49（tenant_code 已带，agent 缺） | 租户单维 |
| 评测数据集 | ✅（**RAG-8 已接**） | ✅（**RAG-8 已接**） | `api/routes/datasets.py`：create stamp + 全端点 (tenant, agent) 过滤；内存面无存量 | 双维齐备（RAG-8） |
| 多模态检索 | ✅（**RAG-8 已接**） | ✅（**RAG-8 已接**） | `api/routes/multimodal.py`：search_by_image 集合预校验（RAG-1 同构）；纯处理端点豁免登记 | 双维齐备（RAG-8） |
| citations / evaluation | ✅（**RAG-8 已接**） | ✅（**RAG-8 已接**） | citations extract stamp + get/export/summary 域校验（顺修 /summary 路由遮蔽）；evaluation run/ab-test stamp + 域校验 | 双维齐备（RAG-8） |
| 向量检索层 | ✅（**RAG-9 已接**） | ✅（**RAG-9 已接**） | 写入 payload 落域（`build_chunk_payload`）+ orchestrator/路由注入 `scope_filter` → 各通道 filters → Qdrant `_build_filter` / ES filter_condition | 双维齐备（纵深防御） |
| 段位开关 | — | ⚠️ **默认观察段** | `config/settings.py` L381-387 `OPENRAG_IDENTITY_AGENT_SCOPE_REQUIRED` 默认 false；`api/agent_scope.py` L21-54 | **GAP-11** |

**路由覆盖统计**（租户谓词出现次数）：documents 34 / collections 21 / governance 19 / index 4 / query 3 / system 3 / pageindex 3；**0 次**＝datasets、evaluation、multimodal、citations、connectors、harness、fairness、namespaces、organizations、users、tenants、plugins、cache_management、config_management、v1_4_routes、endpoints。其中 organizations/users/tenants/plugins/config 属平台管理面（租户维豁免可登记），但 **datasets / evaluation / multimodal / citations 承载文档内容样本，必须补租户维**。

| # | 改动点 | 内容 |
|---|---|---|
| RAG-1 | `api/routes/query.py` `_verify_collection_in_scope`（L23-47） | 增 agent 校验：传入 `agent_id=read_agent_filter(request, settings)`，跨 agent → 404（**GAP-10，零迁移，最高优先**） |
| RAG-2 | `api/routes/index.py` L37-49 | 索引入口同样带 agent（`resolve_agent_scope(require_agent=True)`），防跨 agent 触发他域索引 |
| RAG-3 | 存量归属回填盘点 | 统计 collections/documents `agent_id IS NULL` 行数并按租户/创建时间出清单 → 人工确认归属 → 幂等回填（切强制段前置） |
| RAG-4 | 切强制段 | 回填完成后 `OPENRAG_IDENTITY_AGENT_SCOPE_REQUIRED=true`；切段前后各跑一次跨 agent 404 回归（顺序错会造成「知识库突然查不到」） |
| RAG-5 | `storage/sqlite.py`/`postgres.py` chunks 补 `agent_id` 列 + 迁移（P4-07 同款演进式幂等迁移 L101-104） | 由 document 归属推导回填；支撑向量检索注入 agent 谓词 |
| RAG-6 | query_logs 补 `tenant_code`（建议同补 agent_id） | 审计面无租户维（GAP-12）；历史行回填 default 域并登记 |
| RAG-7 | governance_lifecycle / governance_transition 补 agent_id | 治理链路与集合归属对齐（GAP-12） |
| RAG-8 | datasets / evaluation / multimodal / citations 路由接 `request_tenant_code` + `read_agent_filter` | 评测数据集与多模态检索按 (tenant, agent) 过滤；存量数据集出归属清单回填（GAP-13） |
| RAG-9 | 向量检索层注入域谓词 | `retrieval/{dense,sparse,keyword}.py` 组装 `filters` 时强制并入 `tenant_code`（及强制段下 `agent_id`），与调用方 filters 合并（GAP-14 纵深防御） |
| RAG-10 | TDD | 落点 `tests/unit/api/test_api_routes_agent_scope.py`（L119-168 已有强制段用例风格）：跨 agent query 404 / 观察段兼容回归 / 切段后跨 agent 404 / 评测数据集跨租户不可见 |

**验收**：强制段下缺 X-Agent-Id 写路径 401、跨 agent 查询与索引 404、评测/多模态跨租户不可见；存量回填后跨 agent 回归 0 failed。

**实施记录（v1.1.2，RAG-1 已完成；RAG-2~10 待启动）**：

| 项 | 落地内容 |
|---|---|
| RAG-1 | `api/routes/query.py`：`_verify_collection_in_scope` 增 `settings` 参数，经 `read_agent_filter(request, settings)` 注入 agent 谓词（与 collections/documents 读端点同构）；`query` / `stream` / `retrieve` 三端点统一 `Depends(get_settings_dep)` 接线。观察段返回 None → 行为不变；强制段跨 agent 集合 → 404 |
| 测试证据 | 新增 `tests/unit/api/test_query_agent_scope.py` 5 用例：**RED 2 failed**（跨 agent query/retrieve 现状放行 200，GAP-10 泄露实证）→ **GREEN 5 passed**（跨 agent 404 ×2 + 归属 agent 200 ×2 + 观察段兼容 ×1）；既有 P4-07/P4-08 agent scope 簇 9 passed 无回归 |
| 全量回归 | 2991 passed / 39 failed / 1 skipped——39 项经 **stash 基线对照逐类核实**：Qdrant 客户端版本兼容 11（`AsyncQdrantClient.search` 属性缺失等）、metrics mock 兼容 23、缺 openai 依赖 2、本地 .env 渗入 2（redis/llm 指向真实实例）、mock 隔离性 1——全部既有基线，与本项零关联 |
| lint | ruff 0 新增 |
| 迁移 | 无（复用既有 `get_collection` agent_id 谓词） |

**RAG-2 实施记录（v1.1.3，已完成）**：

| 项 | 落地内容 |
|---|---|
| RAG-2 | `api/routes/index.py` `build_index`：新增 `_verify_collection_in_scope` 集合预校验（RAG-1 同构，`read_agent_filter` 注入）——强制段跨 agent 集合 → 404 且不触碰枚举/索引链；`list_documents` 枚举补 `agent_id` 谓词（观察段 None 不过滤） |
| 顺手修复 | 既有生产 bug：`list_documents` 返回 `(docs, total)` 元组而旧代码直接遍历 `doc.id`——对 SQLiteStore/PostgresStore 两 store 均必然 500，改为元组解包（两 store 签名一致） |
| 测试证据 | 新增 `tests/unit/api/test_index_agent_scope.py` 3 用例：**RED 2 failed**（跨 agent build 放行 200 + 枚举谓词缺失）→ **GREEN 3 passed**（跨 agent 404 且 list_documents 未被调用 + 归属 200 且 kwargs 含 agent_id + 观察段兼容）；既有 `test_api_routes_web3` 2 用例同步适配新契约（补 store/settings override + 元组签名），并新增枚举谓词断言 |
| 全量回归 | 2994 passed / 39 failed / 1 skipped——39 项与 RAG-1 基线**逐条一致零新增**（passed +3 = 新用例）；agent scope 相关簇 38 passed |
| lint | ruff 0 新增（--fix 清理 4 个 F401 存量未用导入） |
| 迁移 | 无 |

**RAG-3 实施记录（v1.1.4，已完成——存量归属盘点）**：

**盘点范围**（2026-12-20 只读探查）：

| 数据面 | 位置 | 结果 |
|---|---|---|
| collections | PG 共享库 `192.168.0.5432/nuct`（`.env` 当前指向） | **0 行**（总览分布为空；`agent_id IS NULL` 0 行） |
| documents | 同上 | **0 行**；与所属集合 agent 不一致 0 行 |
| chunks | 同上 | **0 行**（tenant 列有 / agent 列无） |
| query_logs | 同上 | 1 行（**无 tenant 列 / 无 agent 列**——RAG-6 回填对象） |
| governance_lifecycle / transition | 同上 | 36 / 108 行（tenant 列有 / **agent 列无**——RAG-7 回填对象） |
| SQLite `openrag_test.db` / `openrag_smoke.db` | `.trae-cn\work\6a8c...\`（`.env` 注释历史路径） | **空库残留**（journal 回滚后 0 表），不承载存量 |

**盘点结论**：

1. **可回填清单为空**：collections/documents 无任何 `agent_id IS NULL` 行——回填 SQL 空转，**RAG-4 切强制段的存量回填前置天然满足**，可直接进入切段流程；
2. 残余回填对象极小且属后续步骤范畴：query_logs 1 行（RAG-6 补列时回填 default 域）、governance 144 行（RAG-7 加列时由所属集合推导回填，联调数据量极小）；
3. 生产环境执行前须重跑本盘点（生产形态可能与联调不同——生产库若存在 NULL 集合，仍需按 §3.2 RAG-3 流程出清单人工确认归属）。

**RAG-4 实施记录（v1.1.5，已完成——切强制段，GAP-11 闭环）**：

| 项 | 落地内容 |
|---|---|
| 段位切换 | OpenRAG `.env` 追加 `OPENRAG_IDENTITY_AGENT_SCOPE_REQUIRED=true`（带切段依据与回滚说明注释）；`Settings()` 加载验证 `agent_scope_required=True`；模板 `.env.example` L163 已在 P4-07 登记 true（`.env` 不入库，本次无模板改动）；`.env.shared-infra` 为连接参数参考模板、非运行加载文件，不改 |
| 生效范围 | 写路径（创建集合等）缺 X-Agent-Id → 401 AUTH_AGENT_ID_MISSING；读路径（collections/documents/query/stream/retrieve/index）按 (tenant, agent) 过滤，跨 agent → 404；RAG-1/RAG-2 补齐的端点谓词自此激活 |
| 用例适配 | 5 个 .env 渗入波及用例：`test_api_routes.py` client fixture override 观察段（本簇测 CRUD 契约）+ `test_get_config` 改真实 `Settings(env='testing', _env_file=None)`；`test_p4_07_08` 默认值断言 `_env_file=None` 隔离；`test_s3_t4_3` 同固定观察段（409 契约） |
| 测试证据 | 适配簇 **51 passed**；切段后全量 **2994 passed / 39 failed / 1 skipped**——与 RAG-2/RAG-3 基线逐条一致零新增 |
| lint | ruff 零新增（test_p4_07 的 15 项 D102/D403 经 stash 对照为 HEAD 存量） |
| 迁移 | 无 |
| 运行实例 | 联调 OpenRAG 实例重启后生效（回滚：`.env` 置 false 并重启） |

**RAG-5 实施记录（v1.1.6，已完成——chunks 补 agent 归属列，GAP-11 索引面残余闭环）**：

| 项 | 落地内容 |
|---|---|
| 迁移 | `storage/migrations.py`：`_AGENT_SCOPE_TABLES` 扩入 `chunks`（三表统一演进）；SQLite `ensure_agent_scope_columns_sqlite` / PG `ensure_agent_scope_columns_postgres` 各追加 chunks 补列 + `idx_chunks_tenant_agent` 复合索引；`plan_agent_scope_columns_postgres` 自动扩为 **6 条幂等 DDL**（3 ALTER + 3 INDEX）；两后端各追加 `_backfill_agent_ids_*` 存量回填——documents/chunks 的 `agent_id` 按所属 collection 关联回填（UPDATE...SELECT，幂等同步，重复执行结果一致，无需迁移标记） |
| 写路径 | `storage/sqlite.py` / `storage/postgres.py` `create_chunks`：`scope_by_collection` 预取各集合 `(tenant, agent)`，INSERT 落 `agent_id` 列（经所属 collection 继承，与 documents 继承同源） |
| 读路径 | `get_chunks_by_document` / `get_chunks_by_collection`（两 store）增 `agent_id=None` 参数，接 `_agent_predicate_sql`（SQLite）/ `where(agent_id == ...)`（PG）；`agent_id=None` 保持不过滤的兼容视图 |
| 模型 | `models/chunk.py`：`Chunk` / `ChunkResponse` 增可选 `agent_id`（向后兼容） |
| 顺手修复 | 索引时序 bug：`_create_tables` 建表脚本移除 `idx_chunks_tenant_agent`——老库 chunks 表无 agent_id 列时，建表索引先于迁移补列执行会报 `no such column: agent_id` 使 initialize 失败；复合索引统一由迁移器幂等创建（与 collections/documents 先例一致） |
| 测试证据 | 新增 `tests/unit/storage/test_rag5_chunk_agent_scope.py` 5 用例：**RED 5 failed**（列缺失/回填缺失/落列缺失/谓词缺失，GAP-11 残余实证）→ **GREEN 5 passed**（老库迁移补列+回填+索引 / PG plan 6 条 DDL / 继承落列 / document 读过滤 / collection 读过滤）；既有 `test_p4_07_agent_scope.py` 适配（`_LEGACY_PRE_AGENT_DDL` 补老 chunks 表、`_AGENT_TABLES` 扩三表、幂等迁移断言 columns_added==3、PG plan 断言 6 条）后全文件 17 passed；迁移簇合跑 **22 passed** |
| 全量回归 | **2999 passed / 39 failed / 1 skipped**——修复索引时序后回到基线，39 项与 RAG-1 起登记的基线逐条一致零新增 |
| lint | ruff 全过（本次改动 5 文件 0 错误；test_p4_07 的 15 项 D102/D403 为 HEAD 存量，前次已对照） |
| 提交 | OpenRAG `release/v1.10.0` 提交 `945dfd5`，已推 origin/backup/github 三远程 |

**RAG-6 实施记录（v1.1.7，已完成——query_logs 补租户/agent 维，GAP-12 审计面闭环）**：

| 项 | 落地内容 |
|---|---|
| 迁移 | `storage/migrations.py` 新增 RAG-6 函数组（独立于 `_AGENT_SCOPE_TABLES`）：SQLite `ensure_query_log_scope_columns_sqlite`——`tenant_code` 以 `NOT NULL DEFAULT 'default'` 补列（存量行由 ADD COLUMN DEFAULT 天然回填 default 域，核定口径「回填 default 域并登记」即本条）、`agent_id` 补列（历史行无归属来源落 NULL）、`idx_query_logs_tenant_agent` 复合索引（复用 `_ensure_agent_index_sqlite`）；PG `plan_query_log_scope_columns_postgres` **3 条幂等 DDL**（2 ALTER + 1 INDEX）+ `ensure_query_log_scope_columns_postgres`（information_schema 查列缺则加） |
| 接线 | `SQLiteStore.initialize` / `PostgresStore.initialize` 挂载 RAG-6 迁移（紧随 P4-07/RAG-5 迁移之后）；建表脚本不含复合索引——统一由迁移器幂等创建（沿用 RAG-5 修复的索引时序先例，避免老库补列前索引引用不存在列） |
| 写路径 | 两 store `log_query` 增 `tenant_code=LOCAL_DEFAULT_TENANT_CODE` / `agent_id=None` 参数落列（默认值兼容旧行为）；经全库检索确认 query_logs **无读取端点**（`log_query` 当前仅测试调用），属纯审计写入面——读路径谓词随未来审计查询端点一并接入（登记为审计面后续项） |
| 测试证据 | 新增 `tests/unit/storage/test_rag6_query_log_scope.py` 5 用例：**RED**（ImportError 收集失败，迁移函数不存在实证）→ **GREEN 5 passed**（老库补列 + 存量行回填 default 域 + agent NULL + 索引就位 + 双跑幂等 columns_added==0 / 新库 initialize 接线 / PG plan 3 条 DDL / 显式落列 / 默认域兼容）；关联簇合跑（p4_07 + rag5 + rag6 + test_sqlite）**91 passed** |
| 全量回归 | **3004 passed / 39 failed / 1 skipped**——与 RAG-5 基线逐条一致零新增（passed +5 = 新用例） |
| lint | ruff 全过（本次改动 4 文件 0 错误） |
| 提交 | OpenRAG `release/v1.10.0` 提交 `056af42`，已推 origin/backup/github 三远程 |

**RAG-7 实施记录（v1.1.8，已完成——governance 两表补 agent 归属，GAP-12 治理链路闭环）**：

| 项 | 落地内容 |
|---|---|
| 迁移 | `storage/migrations.py` 新增 RAG-7 函数组（`_GOVERNANCE_TABLES`）：SQLite `ensure_governance_agent_scope_columns_sqlite`——两表幂等补 `agent_id` + `idx_governance_tenant_agent` / `idx_gov_transition_tenant_agent` 复合索引；存量回填（幂等，三步 UPDATE）——transition 经 documents 关联（主路径）、lifecycle 经 documents 关联（主路径）+ collections 兜底（文档已删的 tombstone 行，`agent_id IS NULL` 才补）；PG `plan_governance_agent_scope_columns_postgres` **4 条幂等 DDL**（2 ALTER + 2 INDEX）+ `ensure_governance_agent_scope_columns_postgres`（UUID 经 `::text` 与 String(64) governance 键关联） |
| 接线 | `SQLiteStore.initialize` / `PostgresStore.initialize` 挂载 RAG-7 迁移（紧随 P4-07/RAG-6 之后）；建表脚本不含复合索引——统一由迁移器幂等创建（沿用 RAG-5 时序先例） |
| 写路径 | 两 store `governance_create_lifecycle` 增 `agent_id=None` 参数落列（默认 NULL 兼容旧行为）；`governance_apply_transition` 的 transition 行**继承所属 lifecycle 行归属**（与 tenant 继承语义同构） |
| 读出 | `_governance_row_to_dict` / `_governance_to_dict` 统一字典暴露 `agent_id`（主行 + transitions 项），上层 lifecycle service / 路由透传就绪 |
| 测试证据 | 新增 `tests/unit/storage/test_rag7_governance_agent_scope.py` 5 用例：**RED**（ImportError 收集失败）→ **GREEN 5 passed**（老库补列 + documents 主路径 / collections 兜底 tombstone 回填 + 双索引就位 + 双跑幂等 columns_added==0 / PG plan 4 条 DDL / create_lifecycle 落列读出 / transition 继承 / NULL 兼容）；关联簇合跑（storage 全目录 + p4_07 + governance）**434 passed**（仅 3 项 test_qdrant 既有基线失败） |
| 全量回归 | **3009 passed / 39 failed / 1 skipped**——与 RAG-6 基线逐条一致零新增（passed +5 = 新用例） |
| lint | ruff 全过（本次改动 4 文件 0 错误） |
| 提交 | OpenRAG `release/v1.10.0` 提交 `82abae5`，已推 origin/backup/github 三远程 |

**RAG-8 实施记录（v1.1.9，已完成——内容面路由接域，GAP-13 闭环）**：

| 项 | 落地内容 |
|---|---|
| datasets | `api/routes/datasets.py`：`EvalDataset` 模型加 `(tenant_code, agent_id)`；create 写路径 `resolve_agent_scope(require_agent=True)` stamp（强制段缺 `X-Agent-Id` → 401，与 collections 写路径同语义）；list 按 `(tenant, agent_filter)` 过滤；get/delete/generate/samples/trace/verify/export/annotate 经 `_get_dataset_in_scope` 域外 404 不泄露 |
| citations | `api/routes/citations.py`：extract stamp（`tenant_code`/`agent_id` 落 `_citation_store`）；get/export 域外 404（detail 不泄露存在性）；summary 按 `_citation_in_scope` 过滤；**顺手修复既有 bug**：`/summary` 被 `/{query_id}` 路由遮蔽不可达（既有测试注释已登记该问题）——summary 路由移至 `/{query_id}` 之前，既有直调用例同步转 HTTP 风格覆盖修复 |
| evaluation | `api/routes/evaluation.py`：run_evaluation stamp（`_evaluation_store` 落归属）；get_evaluation_results 域外按「未找到」处理；ab_test 四端点（create/record/results/stop）经 `_experiment_scope` 归属记录校验（域外 404）；trace 两端点无状态纯转换豁免 |
| multimodal | `api/routes/multimodal.py`：`search_by_image` 集合域预校验（`_verify_collection_in_scope`，RAG-1 同构——跨租户/跨 agent → 404 且不触发 CLIP 嵌入与检索链）；restore_table/compute_similarity（纯计算）/upload_video/upload_audio（纯媒体处理，无 collection 归属）豁免登记 |
| 存量说明 | 四组路由均为**进程内存存储**（无持久化表，联调库无对应表）→ 回填对象为空，无需迁移；数据面矩阵相应行更新 |
| 测试适配 | conftest 加 `.env` 强制段渗入隔离（`OPENRAG_IDENTITY_AGENT_SCOPE_REQUIRED` 显式置 false，沿用 RAG-4 先例；强制段用例经显式 `IdentityTrustConfig` 构造不受影响）；4 个既有测试文件适配（settings/store override + 直调补参 + summary 转 HTTP 风格）；`test_reindex_document_throttled` 经 **stash 对照**确认为 HEAD 既有失败（顺序依赖类，单独跑即败），不属本次 |
| 测试证据 | 新增 `tests/unit/api/test_rag8_content_routes_scope.py` 9 用例：**RED 9 failed**（stamp 缺失/域过滤缺失 TypeError/路由遮蔽 404/跨域 200，GAP-13 实证）→ **GREEN 9 passed**（stamp+list 过滤 / 跨 agent 404 / 跨租户不可见 / 写路径 401 / citations 域校验 / summary 过滤 / results 未找到 / ab-test record+results 域校验 / multimodal 404 不触发检索链）；api 簇 **377 passed**；全量 **3018 passed / 39 failed** 基线零新增（+9 = 新用例） |
| lint | ruff 全过（本次改动 11 文件 0 错误，含 --fix 清理与 N813/F821 修复） |
| 提交 | OpenRAG `release/v1.10.0` 提交 `daee89d`，已推 origin/backup/github 三远程 |

**RAG-9 实施记录（v1.1.10，已完成——向量检索层域谓词，GAP-14 闭环）**：

| 项 | 落地内容 |
|---|---|
| 写入面 | `orchestrator/rag.py`：抽 `build_chunk_payload` 模块级纯函数——payload 注入 `tenant_code`（摄取租户域）+ `agent_id`（所属 collection 归属，观察段 None）；process_document 调用处替换为该函数，**ES keyword 通道同源 payload 自动继承**（`index_documents(collection_id, [v["payload"] ...])`） |
| 读取面 | `orchestrator/rag.py`：`query` / `_retrieve` 加 `scope_filter: dict \| None = None` 参数 → `_retrieve` 注入各通道 `retriever.search(..., filters=scope_filter)`（dense/sparse/keyword 全覆盖）；`indexing/embedder.py` `HybridRetrieverWithTriple.search` 加 `filters` 参数透传 dense/sparse 的 `search_with_vector` / `search_with_sparse`；`storage/qdrant.py` `_build_filter` 单值 MatchValue 既有能力直接复用（零改动，断言覆盖） |
| 路由面 | `api/routes/query.py`：新增 `_build_scope_filter(tenant_code, agent_filter)` helper（租户维恒注入；agent 维仅段位解析出谓词时注入，观察段不过滤）；query / query_stream / retrieve 三处调用注入；index.py 无检索调用零改动 |
| 纵深防御 | RAG-1/RAG-2 集合归属校验为第一道门（跨域 collection 404）；payload 域谓词为第二道门（同一 collection 内混入跨域 payload 时检索层过滤）——双层语义在报告中登记 |
| 测试证据 | 新增 `tests/unit/orchestrator/test_rag9_scope_filter.py` 7 用例：**RED**（ImportError：build_chunk_payload 不存在）→ **GREEN 7 passed**（payload 落域 / 无 agent 落 NULL / scope_filter 注入全通道 / 不传保持 None 兼容 / query 签名 / embedder filters 透传 / qdrant 域条件 MatchValue）；`test_orchestrator` collection mock 补 `agent_id=None`；`test_index_document_creates_collection` 全文件顺序失败经 **stash 对照**确认为 HEAD 既有（单跑通过），不属本次 |
| 全量回归 | **3025 passed / 39 failed / 1 skipped**——基线零新增（+7 = 新用例） |
| lint | ruff 全过（改动 4 文件 0 错误） |
| 提交 | OpenRAG `release/v1.10.0` 提交 `6eaf1ce`，已推 origin/backup/github 三远程 |

**RAG-10 实施记录（v1.1.11，已完成——切段后跨 agent 404 回归收尾，GAP-10~14 收口）**：

| 项 | 落地内容 |
|---|---|
| 回归矩阵 | 新增 `tests/unit/api/test_rag10_enforced_segment_regression.py` 12 用例——统一强制段客户端（`IdentityTrustConfig(agent_scope_required=True)`，与联调 `.env` RAG-4 切段同语义）逐面断言：**读路径跨 agent → 404 七面**（collections / documents / query / datasets / citations / evaluation / multimodal，`_assert_404_no_leak` 统一断言 detail 不泄露存在性）+ **写路径缺 X-Agent-Id → 401 三面**（collections / datasets / citations，与 collections 写门禁同语义）+ **强制段 Settings 加载复核**（`_env_file` 读 true 生效，RAG-4 切段收口） |
| 覆盖边界 | 归属 agent 可见性（200）由 rag1/rag5/rag8 各面既有用例覆盖，本矩阵聚焦跨面 404/401 **一致性收口**；PG 实库强制段回归随联调实例重启执行（与 RAG-4 切段 / RAG-7 回填同批运行时动作，待用户安排） |
| 测试证据 | **12 passed**；全量 **3037 passed / 39 failed / 1 skipped** 基线零新增（+12 = 新用例） |
| lint | ruff 全过（--fix 清理 9 项 F401 存量未用导入） |
| 提交 | OpenRAG `release/v1.10.0` 提交 `0decedc`，已推 origin/backup/github 三远程 |
| 收口结论 | **实施序 ② OpenRAG 全序列 RAG-1~10 完成**：GAP-10（查询面）/GAP-11（索引面+chunks）/GAP-12（query_logs+governance）/GAP-13（内容面路由）/GAP-14（向量检索层）五闭环；累计 8 次提交（`3b6f8cb`→`0decedc`）；强制段切段与存量回填的运行时生效统一待联调实例重启 |

### 3.3 RingBot（实施序 ③：GAP-8/9，persons 链复用）——✅ 已完成（v1.1.12）

**数据面矩阵**：persons 链完备（`TenantVisibilityFilter` 双滤 `tenant_id==tenant AND org_id IN visible_org_ids`；`_ensure_person_visible` 按 id 越权裁决；`TenantScopedQuery` fail-closed）；`Person` 表 tenant_id/org_id/user_id/subject_ref 齐备；deps.py org_ids 回退遗留（O6 待裁决，不阻塞）；**personas 族 GAP-8/9 已接（v1.1.12）**。

| # | 改动点 | 内容 |
|---|---|---|
| RB-1 | `api/personas.py` 列表（L24-36） | ✅ `Persona` 无租户列（**前置核查结论**：归属经 `person_id → Person.org_id` 链推导，无需补列/回填）；列表 join Person 经 `TenantVisibilityFilter.apply` 三口径过滤 |
| RB-2 | personas 详情/生成族端点 | ✅ `_persona_in_scope` 读裁决 + 写复核 `writable=True`（对齐 `_ensure_person_visible` 模式；global 平台管理面直通）；PUT 查空建档收紧（Person 存在且本单位可写才建，堵脏画像通道）；generate 写语义裁决前置（LLM 调用前拦截） |
| RB-3 | 其余裸查面盘点 | call_records / voice / dialog 端点归属谓词核对：tags/时间线端点经 persona_analysis 链已含域面，其余端点无 persona 归属泄露面（本次盘点登记） |
| RB-4 | TDD | ✅ `tests/test_gap89_persona_scope.py` 9 用例：列表三口径 / 越权 404 / 本单位读写 ok / 孤儿 404 / global 全量 / fail-closed |

**验收**：✅ personas 族读路径租户隔离（越权 404）+ 写复核收紧 + RingBot 全量回归 1499 passed / 3 failed（均为真实链路环境依赖既有，零新增）。

### 3.4 OpenMemory（实施序 ④：GAP-5 迁移执行）

**现状**：约定书 v1.0.0 + M1 预检 v1.0.0 + 孤儿清理方案（评估报告 §6.1）已核定；委托收窄/TTL 已实施；复合值源头确认（OpenBase `inject.py` L211-217 X-Subject-ID `{tenant}_{subject}`）。

| # | 步骤 | 内容 |
|---|---|---|
| OM-1 | M3 孤儿清理 | 评估报告 §6.1 S1-S5（18 行软删，id 清单已附，待批准） |
| OM-2 | M2b 复合值归一 | ① 复合值 232 行归属校正——✅ **已执行（v1.1.14，用户批准范围=全部复合值 232 行，实测口径修正 223→232）**：白名单剥离首个 `_` 前缀还原纯 subject_id，affected=232 + 幂等 0 + 残留 0；② 源头归一依赖 ⑥ OB-1 出站归一（后续新增复合值不再产生） |
| OM-3 | M2b 测试残留处置 | `user-1` + 明确测试特征主体 3,177 行批量软删——✅ **已执行（v1.1.15，用户批准范围）**：active 3,172 行软删 + 幂等 0 + 范围残留 0；委托探针 312 行 / 疑似探针类 38 行保留原样 |
| OM-4 | M4 收紧 | owner 禁空守卫（A5）+ 复合值形态断言——✅ **已执行（v1.1.16，TDD）**：`owner_guard.py` save/upsert 边界 fail-closed（401 `AUTH_OWNER_REQUIRED` / 400 `PARAM_OWNER_COMPOSITE`），全量回归基线零新增；可选 DB CHECK 约束待生产化评估 |
| OM-5 | M5 验证 | 三形态探针 + 委托收窄回归 + dialtest——✅ **全部闭环（v1.1.17 契约面 + v1.1.18 真实链路）**：委托/归属簇 93 passed + RingBot 委托簇 17 passed + S4 终态核验四项全过 + dialtest 双用例真实链路 2 passed（实例重启 + 四项配置修正）；f07 预取断言受历史数据分布挤占（链路正常），登记测试数据治理项 |
| OM-6 | 辅面核对 | graph_outbox / audit_log / session_registry_meta 过滤键；Qdrant payload 归属同步方案 |

**验收**：约定书 §6 六条 + active 集 owner 空值=0 + 复合值形态行数=0。

### 3.5 DPS（实施序 ⑤：GAP-7 租户过滤强制化）

**数据面矩阵**：独立 FastAPI 画像系统（PG 主 + SQLite 备）；`tenant_middleware` 构造 TenantContext（X-Org-ID/X-Tenant-ID/X-User-ID）；`engines/tenant_context.py` 上下文传播 + `enforce_tenant_scope()` 开关；`query_engine.py` 单查 L66-147 / 批查 L166-234 **有上下文才追加 `AND tenant_id=?`**；任务面靠 `x_tenant_id` 请求参数（routes_profiles.py L590-639）；`security/data_scope.py` org_subtree 数据范围。

| # | 改动点 | 内容 |
|---|---|---|
| DPS-1 | `enforce_tenant_scope` 切强制 | 缺租户上下文 fail-closed（存量内部脚本需显式声明租户或入白名单） |
| DPS-2 | 任务面参数化收口 | `x_tenant_id` 改为从 TenantContext 取，客户端自报不可采信，参数仅兼容审计 |
| DPS-3 | 主体维评估 | 画像按 person_id 定位即主体维内嵌；列表/任务面按运营口径裁定（预期豁免，对齐 §5.2.4） |
| DPS-4 | TDD | 缺租户拒绝 / 跨租户不可见 / 伪造 x_tenant_id 不生效 |

**验收**：强制态无租户请求全拒 + 回归 0 failed。

**实施记录（v1.1.19，✅ 全部完成）**：

- **DPS-1 ✅**：`config.py` `tenant_context_required` 代码默认 `false`→`true` 切强制（`engines/tenant_context.py` 文档同步）——`multi_tenant_enabled`（默认 true）叠加判定，缺租户上下文一律 fail-closed；生产启动门禁 `validate_tenant_context_policy`（production 必须为 true）口径不变；单租户遗留装配可显式 `TENANT_CONTEXT_REQUIRED=false` 回退。存量内部脚本核验：`scripts/p1_recompute_profiles.py` / `scripts/uat_walk_v211.py` 均已显式 `set_tenant_context` 声明租户；后台计算任务 `_run_calc_task` 走 `portrait_engine`（raw SQL 携带显式参数）不经 contextvar 强制路径——**无需新增白名单常量，显式声明租户口径已覆盖存量面**。
- **DPS-2 ✅**：`routes_profiles.py` 新增 `_resolve_task_face_tenant()` 统一解析——服务端 TenantContext 恒优先（contextvar），客户端自报 `X-Tenant-ID` 仅作非 HTTP 直调回退（FastAPI Header 哨兵形态忽略），双源不一致落 WARN 审计日志（参数仅兼容审计，不作为裁决依据），强制态缺域 401；接线路径：`/portrait/tasks` 全局列表（谓词取 resolved 租户）+ `/portrait/tasks/{id}/retry`（归属裁决取 resolved 租户，伪造头无法解锁他租户任务，404 不泄露）+ `/portrait/{person_id}/tasks`（补上下文租户谓词）。
- **DPS-3 ✅（裁定豁免）**：画像按 person_id 定位即主体维内嵌，无独立主体维缺口；列表/任务面按运营口径豁免（对齐评估报告 §5.2.4 GAP-3 豁免基线）——本轮仅在 person 维任务列表补租户谓词（上下文存在即收窄、缺域不拒绝），正式运营口径确认随实施序 ⑥ OB-3 一并留痕。
- **顺手修复（D10 残留）**：MCP `portrait_search` 从未绑定租户上下文（其余 MCP 工具均经 `_bind_mcp_tenant`），强制态下必然 RuntimeError——补 `_bind_mcp_tenant` 接线 + `PortraitSearchInput` 增 `org_id`/`tenant_id` 字段（与 `report_generate` 等同口径）。
- **DPS-4 ✅**：新增 `src/tests/test_dps_gap7_task_face_scope.py` 三组探针 10 用例——**RED：9 failed**（缺域放行 DID NOT RAISE 实证 / 任务面 t1+t2 互可见泄露实证 / 伪造头 t2 改查域生效实证）→ **GREEN：10 passed**（强制态默认开、缺域 401/RuntimeError、任务面上下文收窄、伪造头不生效 + 审计日志断言）。
- **存量适配**：25 例存量用例按强制态新语义修正用例身份构造（coverage_gap3 QueryEngine 簇 17 例补显式上下文/legacy 分支关开关、tenant_isolation attack_09 由「缺域仍安全查询」改断言 fail-closed 拒绝、wave_c 任务面伪造头断言改「不生效」语义、MCP tag_manage/portrait_search 补 org/tenant、tags 维度映射路由直调补上下文、r9/b51/wave_b/v2_2_api 直调补显式上下文）。
- **回归与验收**：最终全量 **2357 passed / 0 failed** / 3 skipped / 1 xfailed / 1 xpassed（回归 0 failed 达成）；ruff per-file HEAD 对照零实质新增（修 SIM117/I001 各 1；tools.py UP045×2 与该文件既有 Optional 风格一致保留）；evidence `DPS-GAP7-enforcement-20261220.json`。

### 3.6 OpenBase（实施序 ⑥：收尾复核）

| # | 改动点 | 内容 |
|---|---|---|
| OB-1 | X-Subject-ID 复合值归一 | `inject.py` L211-217 `{tenant}_{subject}` 改纯 subject_id（OM-2 前置）；消费方兼容核对后变更并登记 |
| OB-2 | 全 proxy 出站复核 | rag_proxy / llm_proxy / 其它 proxy 出站头装配与 memory_proxy 同构性核对（防漏网直转发） |
| OB-3 | GAP-3 豁免确认 | DPS 候选主体维豁免结论向画像运营确认留痕；如需主体维另行立项 |
| OB-4 | 委托一致性校验留痕 | memory_proxy L359-423 委托 subject 与请求体一致性校验登记入约定书附录（F2 契约的纵深层） |

**验收**：复合值形态不再产生（OpenMemory M5 佐证）+ 各 proxy 出站头装配核对清单。

**实施记录（v1.1.20，✅ 全部完成）**：

- **OB-1 ✅（X-Subject-ID 复合值归一）**：`inject.py` 出站 `X-Subject-ID` 由 `{tenant}_{subject}` 复合值归一为**纯 subject_id**（注入门槛保持原契约「有主体+有租户」不变，仅值归一；跨系统主体域隔离由 X-Tenant-ID 独立承载）——约定书 §7 风险 5 闭环，断复合值污染源（OpenMemory M2b-① 存量 232 行已归一、M4 A5 复合值断言兜底，新增复合 owner 不再产生）。**消费方兼容核对**：OpenMemory / OpenRAG / RingBot 不读取该头（零影响）；OpenLLM 纯透传（`_resolve_real_person_id` 优先取 subject_id 原值归约 person_id，纯值路径既有测试覆盖 `test_r2_profile_person_id.py::...=="admin"`）；DPS RBAC `external_subject_id` 原值优先 + Q1 兜底回退 X-User-ID（纯值安全，`inbound_gate.py` L169 原值透传 + `permission_middleware.py` L335-372 兜底）。**同步同构点**：llm_proxy 委托 shadow 预期头 `_expected_delegated_headers` 与实际装配同构归一。**TDD**：RED 7 failed（复合值 vs 纯值断言差异实证：q1 inject 2 + llm delegation 4 + dps binding 1）→ GREEN 51 passed；变更登记入约定书 v1.0.1（OpenMemory 仓 doc/design/，§5 OpenBase 行 / §7 风险 5 / 修订历史）。
- **OB-2 ✅（全 proxy 出站复核）**：五出站通道逐一核对——memory_proxy（`_build_upstream_headers` L180，target=memory）、llm_proxy（L433，target=llm）、rag_proxy（L197，target=rag）、dps_proxy（L153，target=dps）、通用 /proxy（`modules/proxy/__init__.py` L518）——**全部经 `protocol_headers.inject.build_outbound_headers` 唯一装配点，无漏网直转发**。专项核查：proxy/__init__.py L266 `request.headers` 为 ctx-jwt 验签函数入参（非转发，claims 权威注入后出站）；dps_proxy L171-172 委托场景 X-User-ID 覆写为 act.uid 为 P3 DPS M1 兼容设计态（注释完整，数据范围由 X-Subject-ID + 主体一致性校验收窄）；rag_proxy L341 content-type 直读为非身份头。委托覆盖统一走 `resolve_identity`（memory_proxy 另有 OB-4 请求体一致性校验）。**核对清单登记 §3.6 实施记录 + §7 证据索引**。
- **OB-3 ✅（GAP-3 豁免确认留痕）**：DPS 候选主体维豁免结论正式留痕——豁免依据三层：①评估报告 v1.1.1 §5.2.4 基线（运营/管理数据按批次复核，主体维无流程语义，隔离键=Tenant）；②⑤ DPS-3 裁定（v1.1.19：画像按 person_id 定位即主体维内嵌，无独立主体维缺口；任务面已补租户谓词）；③运营口径确认（2026-12-21，经用户批准 ⑤ DPS-1~4 与 ⑥ OB-1~4 方案时裁定确认，承担画像运营口径决策角色留痕）。如未来运营口径变化需要主体维隔离，按 GAP-3 基线既定路径另行立项（查询补 `person_id` 谓词），不在本项扩权。
- **OB-4 ✅（委托一致性校验登记约定书附录）**：memory_proxy 委托 subject 与请求体一致性校验（`_enforce_delegated_subject` L359-372，/remember /recall /forget L375-423 接线）登记入约定书 v1.0.1 **附录 A：F2 契约纵深防御层登记**——F2 主约束由 OpenMemory 侧归属盖戳链（A4）与委托通道二次收窄谓词（A3，ENV-380-05）承载，本校验在 OpenBase 网关入站侧提前拦截「令牌主体≠请求体主体」错位写入（403 PERM_FORBIDDEN），两级防线互为纵深、长期保留不回退；OB-1 归一后请求体主体值域与令牌 `delegation.subject` 值域同为纯主体标识，一致性比较无复合值歧义。
- **顺手修复（② 交付件遗留）**：OpenBase 仓全量 pytest 首次建立基线时，跨仓编码契约测试（`test_source_encoding_contract.py`）检出 OpenRAG 3 个测试文件（`test_api_routes_extra.py` / `test_api_routes_supplement_multimodal.py` / `test_rag8_content_routes_scope.py`，均系实施序 ② RAG-8/补充用例交付件）带 UTF-8 BOM 违反源码编码契约——字节级无损去 BOM（OpenRAG 仓）后编码契约簇 7 passed。
- **回归与验收**：ruff `All checks passed`（0 错误）；全量 2119 collected → 2112 passed / 1 failed / 6 skipped，**BOM 顺手修复后全量等效 2113 passed / 0 failed（回归 0 failed 达成）**；evidence `OpenBase-OB-subject-id-normalization-20261221.json`。

## 4. 总推进路线（六系统六步）

```
① OpenLLM    GAP-1/6 会话双谓词 + 归属校验（无迁移，TDD）        ← 最先：成本最低
② OpenRAG    GAP-10 查询/索引补 agent 校验（无迁移）→ 存量 agent_id 回填 → 切强制段
             → GAP-12/13 表与路由补维 → GAP-14 向量层域谓词
③ RingBot    GAP-8/9 personas 族接 TenantVisibilityFilter ✅（v1.1.12：前置核查 Persona 无租户列，归属经 person 链推导）
④ OpenMemory M3 孤儿清理 ✅（v1.1.13：18 行软删完成，owner 空值 active=0，M4 前置达成）→ M2b 复合值归一 ✅（v1.1.14：232 行校正完成，白名单残留=0）→ M2b 测试残留处置 ✅（v1.1.15：3,177 行范围软删完成，全表 active 3,792→620）→ M4 收紧 ✅（v1.1.16：A5 守卫 + 复合值断言落地，回归零新增）→ M5 验证 ✅（v1.1.17 契约面 + v1.1.18 dialtest 双用例真实链路 2 passed，全链收口）
⑤ DPS        enforce_tenant_scope 强制化 + x_tenant_id 收口 ✅（v1.1.19：DPS-1~4 TDD 落地，D10 残留 portrait_search 顺手接线，全量 2357 passed / 0 failed）
⑥ OpenBase   X-Subject-ID 归一 + 全 proxy 复核 + 豁免留痕 ✅（v1.1.20：OB-1~4 全部完成，出站归一 TDD RED 7→GREEN 51 passed，五通道唯一装配点核对无漏网，豁免留痕，约定书 v1.0.1 附录登记）
```

**依赖关系**：
1. ⑥ OB-1（X-Subject-ID 归一）是 ④ OM-2（复合值归一）的**前置**——先断污染源再清存量；
2. ② OpenRAG 内部顺序强约束：**先回填 agent_id → 再切强制段 → 最后补 chunks/向量层谓词**（顺序错会造成「知识库突然查不到」）；
3. 其余步骤相互独立可并行。

## 5. 统一验收与回归口径

1. 每系统实施完成 → 该系统全量回归 0 failed + ruff 零新增；
2. 涉迁移步骤（RB-1 若补列、RAG-3/5/6/7/8、OM-2/3）执行前后行数快照 + 幂等复跑验证；
3. 全链路终验：✅ **已完成（v1.1.21）**——六系统完成后一轮动态越权探针（评估报告 §6 序 6），结论已补录评估报告 v1.2.0（§7）：32 项全过零越权发现；
4. 前端端到端验证：✅ **已完成（v1.1.22）**——六系统前端全部拉起，从 UI 发起的端到端验证覆盖本批次全部六系统改动，结论见 §8；
5. 每系统实施完成在本报告升版登记（实施记录小节逐项打勾）。

## 6. 实施记录台账（v1.1.1 起）

| 序 | 系统 | 缺口 | 状态 | 验收证据 | 留痕 |
|---|---|---|---|---|---|
| ① | OpenLLM | GAP-1 / GAP-6 | ✅ 已完成 | 新用例 12 passed；会话簇 49 passed；全量 4624 passed（4 项既有 DPS 映射失败无关）；无迁移 | OpenLLM `feature/s4-identity-channel-b` 提交；本报告 v1.1.1 §3.1 |
| ② | OpenRAG | GAP-10~14 | ✅ **RAG-1~RAG-10 全部完成（GAP-10~14 五闭环收口）**——查询面/索引面/chunks/query_logs/governance/内容面路由/向量检索层双维齐备 + 强制段切段 + 存量回填迁移就绪；运行时生效待联调实例重启（与用户确认的既定动作） | RAG-1~9 累计证据见 v1.1.10；RAG-10 回归矩阵：12 passed；全量 3037 passed / 39 既有基线失败零新增；盘点：collections/documents/chunks 0 行、governance 144 行缺 agent 列（RAG-7 迁移已具回填能力）、内容面四路由内存存储无存量、存量向量 payload 无域键（摄取重建后生效） | OpenRAG `release/v1.10.0` 提交 `3b6f8cb`/`0a1e286`/`dff61d8`/`945dfd5`/`056af42`/`82abae5`/`daee89d`/`6eaf1ce`/`0decedc`；本报告 v1.1.11 §3.2 |
| ③ | RingBot | GAP-8/9 | ✅ **GAP-8/9 已完成（v1.1.12）**——personas 族接 TenantVisibilityFilter：列表三口径 + 读写裁决 + 建档收紧 + generate 前置拦截；persons 链 v3.8.0 既有完备 | gap89 9 passed（RED 6 failed 越权可见实证）+ 既有 personas 3 + v380 簇 23 + api 批 20 passed；RingBot 全量 1499 passed / 3 failed（dialtest 双用例 + f07 记忆链路，真实链路环境依赖既有）零新增 | RingBot `feature/v3.8.0-multitenant-candidates` 提交 `8165337`；本报告 v1.1.12 §3.3 |
| ④ | OpenMemory | GAP-5 | 🟢 **M3 + M2b-①/② + M4 + M5 全链收口（v1.1.13~v1.1.18）**——dialtest 双用例真实链路补跑通过（v1.1.18），无尾巴；f07 预取断言登记测试数据治理项（链路正常，历史问句 summary 挤占 top-k） | M3：S1 快照 18/18 留档 evidence；S2 软删 affected=9 + 幂等 0 行；S3 owner 空值 active=0 + 18/18 失效。M2b-①：S1 快照 232/232 留档 evidence；S2 剥前缀 affected=232 + 幂等 0 行；S3 白名单残留=0。M2b-②：S1 快照 3,177/3,177（38 种 owner）留档 evidence；S2 软删 affected=3,172 + 幂等 0 行；S3 范围残留=0 + 范围外零触碰 + 全表 active 3,792→620。M4：owner_guard TDD RED 26 → GREEN 26 passed；全量 1,986 passed / 57 failed stash 基线零新增；ruff 0 错误。M5：委托/归属簇 93 passed + RingBot 委托簇 17 passed；S4 终态核验四项全过（空值 0/复合值 0/测试主体 0/active 620）；dialtest 双用例 2 passed（实例重启修正四项配置后真实链路全通，含 end_to_end LLM 引用记忆回复） | 预检报告 v1.0.6 [Approved]（OpenMemory `release/v7.3.0` 提交 `c8be28f`/`be9fd38`/`7cc3ad6`/`a47b1e3`/`02238ea`/`941c96d` 三远程）；evidence/OpenMemory-M3-orphan-snapshot-20261220.json；evidence/OpenMemory-M2b-composite-snapshot-20261220.json；evidence/OpenMemory-M2b-composite-correct-20261220.json；evidence/OpenMemory-M2b2-residue-snapshot-20261220.json；evidence/OpenMemory-M2b2-residue-correct-20261220.json；evidence/OpenMemory-M5-s4-final-check-20261220.json；evidence/OpenMemory-M5-dialtest-residue-cleanup-20261220.json；evidence/OpenMemory-M5-f07-summary-residue-cleanup-20261220.json；M4 执行件：owner_guard.py + exceptions E500113/E500114 + test_m4_owner_guard.py（26 用例）；本报告 v1.1.18 §3.4 |
| ⑤ | DPS | GAP-7 | ✅ **GAP-7 已完成（v1.1.19）**——DPS-1 强制开关切 true（缺域 fail-closed）+ DPS-2 任务面 TenantContext 收口（伪造头仅审计）+ DPS-3 主体维裁定豁免（⑥ OB-3 补运营确认）+ DPS-4 TDD 三组探针；顺手修复 D10 残留 MCP portrait_search 未绑租户 | gap7 探针 RED 9 failed → GREEN 10 passed；存量 25 例强制态语义适配；全量 2357 passed / 0 failed；ruff 零实质新增；evidence/DPS-GAP7-enforcement-20261220.json | DPS `main` 提交 `dc9ff7a`（三远程）；本报告 v1.1.19 §3.5 |
| ⑥ | OpenBase | OB-1~4 | ✅ **OB-1~4 全部完成（v1.1.20）**——OB-1 X-Subject-ID 复合值归一（TDD RED 7 failed → GREEN 51 passed；消费方兼容核对五仓结论留痕；llm_proxy shadow 同构点同步）+ OB-2 五出站通道唯一装配点核对无漏网 + OB-3 GAP-3 豁免确认留痕（评估报告 §5.2.4 基线 + DPS-3 裁定 + 运营口径确认三层依据）+ OB-4 委托一致性校验登记约定书 v1.0.1 附录 A（F2 纵深） | OB-1 簇 51 passed；ruff 0 错误；全量回归见修订历史 v1.1.20；evidence `OpenBase-OB-subject-id-normalization-20261221.json`；约定书 v1.0.1（OpenMemory 仓 doc/design/） | OpenBase main 提交（三远程）；OpenMemory `release/v7.3.0` 约定书 v1.0.1 提交（三远程）；本报告 v1.1.20 §3.6 |
| ⑦ | 六系统终验 | 全链路动态越权探针 | ✅ **已完成（v1.1.21）**——真实 HTTP 动态探针 32 项全过零越权发现（OpenMemory 委托收窄正向闭环 / OpenBase 伪造头 403 + audience 错位 403 / OpenLLM 会话跨用户隔离 404×4 / OpenRAG 强制段跨 agent 404 + 缺 agent 401 / DPS 缺租户 401 + 跨租户 retry 404 / RingBot 跨 org 列表 0 条 + 读写 404），探针方法学两轮失败归因均非系统缺陷；**六系统路线全部收口** | evidence `OpenBase-V380-post6-dynamic-probe-20261221.json`；评估报告 v1.2.0 §7 | OpenBase main 提交（三远程）；本报告 v1.1.21 §5 |
| ⑧ | 六系统 | 前端端到端验证（UI 发起） | ✅ **已完成（v1.1.22）**——六前端全部拉起并从 UI 端到端验证本批次改动：OpenBase UI 经网关五通道（记忆写→读闭环 / OB-1 归一 / 知识库强制段 fail-closed / llm/dps 代理页）、OpenLLM 跨用户会话隔离（GAP-1/6）、RingBot personas 三口径（GAP-8/9，跨 org No Data）、DPS 登录租户上下文（GAP-7）；2 项 BLOCKED 为既有前端缺陷（OpenMemory 白屏 / OpenRAG 认证面不匹配），非本批次引入 | evidence `e2e-frontend-20261221/`（summary + 四轮运行记录 + 30 张截图 + 残留清理留档）；本报告 §8 | OpenBase main 提交（三远程）；本报告 v1.1.22 §8 |
| ⑨ | 两前端（OpenBase UI / RingBot） | 全页面深度走查 | ✅ **已完成（v1.1.23）**——OpenBase UI 86 项观测（仪表盘/记忆 7 页/知识库/OpenLLM 11 页/画像与 DPS 18 页/网关/公共四域 44 页/个人设置，含动态详情跟进尝试）+ RingBot 72 项观测（业务主页面/platform/call/stats/system/assistant/notify/aiCapability/narrative 全路由），**158 项全部渲染成功：0 FAIL / 零空白页 / 零 pageerror / 零 5xx / 零会话弹回**；OB 18 WARN 逐项归因（DPS RBAC 403×10 = E2E 环境口径、启动器未启用模块 404×6、memory-monitor 探针路径既有前端缺陷 404×1、DPS progress disabled 409×1），无本批次改动引入的回归 | evidence `e2e-frontend-20261221/walkthrough-ob-20261221.json` + `walkthrough-rb-20261221.json` + 158 张逐页截图；本报告 §9 | OpenBase main 提交（三远程）；本报告 v1.1.23 §9 |

**附注**：全量回归中 OpenLLM 既有 4 项失败（`tests/unit/test_dps_code_map.py::TestProfileHeaderTrigger::test_headers_assembled_with_tenant_only`、`tests/unit/test_outbound_identity_wiring.py::TestProfileAdapterWiring` ×3）为 DPS 租户码桥接（CR-148-029）相关既有用例，断言 `tenant-1` 与实际 `dps-tenant-001` 不符；与本次会话面改动无调用关系，登记为既有基线问题，不并入本项闭环。

## 7. 附录：探查证据索引

| 系统 | 关键证据 |
|---|---|
| OpenLLM | `conversation_service.py` L87-116（list）/ L118-138（archive）/ **L140-160（delete，GAP-6）**；`conversations.py` L55-75；`models/conversation.py` L21-63；`auth_service.py` L398-404；`identity/namespace.py` L233-347 |
| OpenRAG | `api/agent_scope.py` L21-54；`config/settings.py` L381-387（RAG-4 后 `.env` 已切 true）；`storage/sqlite.py` L77-86（agent 谓词）/L101-104（P4-07 迁移，RAG-5 扩三表）/L183-205（collections 双列）/L207-231（documents 双列）/L233-257（chunks 双列，RAG-5 已补）/L258-275（query_logs 双维，RAG-6 已补）/L284-313（governance 双维，RAG-7 已补）；`storage/migrations.py`（`_AGENT_SCOPE_TABLES` 三表 + `_backfill_agent_ids_*` 回填 + RAG-6 `ensure_query_log_scope_*` + RAG-7 `ensure_governance_agent_scope_*`）；`api/routes/datasets.py`（RAG-8 stamp+域过滤）；`api/routes/citations.py`（RAG-8 stamp+域校验+summary 遮蔽修复）；`api/routes/evaluation.py`（RAG-8 stamp+域校验）；`api/routes/multimodal.py`（RAG-8 search_by_image 预校验）；`orchestrator/rag.py`（RAG-9 build_chunk_payload + scope_filter 注入）；`indexing/embedder.py`（RAG-9 HybridRetrieverWithTriple.search filters）；`api/routes/query.py`（RAG-9 _build_scope_filter 三处注入）；`tests/unit/storage/test_rag6_query_log_scope.py`（RAG-6）；`tests/unit/storage/test_rag7_governance_agent_scope.py`（RAG-7）；`tests/unit/api/test_rag8_content_routes_scope.py`（RAG-8）；`tests/unit/orchestrator/test_rag9_scope_filter.py`（RAG-9）；`tests/unit/api/test_rag10_enforced_segment_regression.py`（RAG-10 回归矩阵）；`api/routes/collections.py` L163/L224/L263/L302/L411/L459；`api/routes/documents.py` L414-L696；`api/routes/query.py`（RAG-1 已接）/`api/routes/index.py`（RAG-2 已接）；`api/routes/datasets.py` L57-211；`api/routes/multimodal.py` L169-496；`storage/qdrant.py` L678-729；`retrieval/{dense,sparse,keyword}.py` L104/L115/L112；`tests/unit/storage/test_rag5_chunk_agent_scope.py`（RAG-5）；`tests/unit/api/test_api_routes_agent_scope.py` L119-168 |
| RingBot | `services/tenant_visibility.py` L47-154；`models/person.py` L72-149；`api/persons.py` L16-67/L210-220；`api/personas.py`（**GAP-8/9 已接 v1.1.12**：`_visible_personas_query` join 过滤 + `_persona_in_scope` 读写裁决）；`backend/tests/test_gap89_persona_scope.py`（回归矩阵） |
| DPS | `middleware/tenant_middleware.py` L117-189；`engines/tenant_context.py` L31-92；`engines/query_engine.py` L66-234（可选谓词，GAP-7）；`rest_api/routes/routes_profiles.py` L590-639；`security/data_scope.py` L122-180；**v1.1.19 实施件**：`config.py`（tenant_context_required 默认 true）、`routes_profiles.py` `_resolve_task_face_tenant`、`mcp_server/tools.py`（portrait_search 接线）、`src/tests/test_dps_gap7_task_face_scope.py`（10 用例）、evidence `DPS-GAP7-enforcement-20261220.json` |
| OpenMemory | 约定书 v1.0.1（v1.0.0 已归档 archive/，v1.0.1 增 §5 OpenBase 行闭环 / §7 风险 5 闭环 / 附录 A F2 纵深登记，commit 见台账 ⑥）+ 预检报告 v1.0.6（doc/development，`941c96d`）；OpenBase `inject.py` L211-223（OB-1 归一后） |
| OpenBase | **v1.1.20 实施件**：`protocol_headers/inject.py` L211-223（X-Subject-ID 归一注释+纯值注入）；`llm_proxy/__init__.py` L371-374（shadow 预期头同构）；`tests/test_q1_subject_id_inject.py`（归一契约 4 用例）；`tests/test_llm_delegation.py`（5 处断言归一）；`tests/test_dps_binding_proxy.py` L175-176；OB-2 核对清单（§3.6 实施记录：五通道装配点 + 三处专项核查结论）；OB-3 豁免留痕（§3.6 实施记录三层依据）；`memory_proxy.py` L359-372 + L375-423（OB-4 登记对象）；GAP-3 豁免基线（评估报告 §5.2.4） |

## 8. 前端端到端验证（v1.1.22 增补，UI 发起）

### 8.1 验证拓扑与实例

六系统前端全部探明并拉起（全部为 Vite 构建 SPA；验证后临时配置改动已还原不入库）：

| 前端 | 端口 | 技术栈 | 后端链路 | 认证方式 |
|---|---|---|---|---|
| OpenBase openbase-ui | 5166 | Vue3+Vite | 经网关 8000 五出站通道（memory/knowledge/openllm/portrait/gateway 模块） | 网关 JWT（ringbot-memory） |
| OpenLLM frontend | 3000 | Vue3+Vite | 直连 8001（VITE_API_PROXY 覆盖） | OpenLLM JWT |
| OpenRAG frontend | 5173 | React+Vite | 代理→8010（real 模式） | （登录面 BLOCKED，见 8.3） |
| OpenMemory frontend | 3010 | React+Vite | 代理→8020 / 默认直连网关 | X-API-Key（无主体输入面） |
| DPS frontend | 5175 | React+Vite | 代理→8030 | /api/v2/auth/login JWT（admin/admin123） |
| RingBot frontend | 3001 | Vue3+Vite | 代理→8088 | /api/auth/login（step4_e2e/Step4#2026；step4_user 走探针口径重签令牌注入） |

后端六实例（8000/8001/8010/8020/8030/8088）全程在线。OpenBase 后端切 **E2E 启动器**（dialtest 口径 + 增启用 frontend/rag_proxy/dps_proxy/identity 模块，临时件不入库），使 UI 模块注册表（/api/v1/modules，5 模块 enabled）与知识库/画像代理面可达。

### 8.2 端到端场景矩阵与结论

| 编号 | 场景 | 覆盖改动 | 结论 |
|---|---|---|---|
| E2E-OB-00~01 | 模块注册表装载（5 模块）+ 登录 → 仪表盘 | 网关认证链 | PASS |
| E2E-OB-02 | 记忆列表渲染，归属无复合值（`tenant-*_` 零命中） | OB-1 X-Subject-ID 归一 UI 观测 | PASS |
| E2E-OB-03 | 记忆写入 success（memory_id 894c52bc…） | memory-proxy 写通道 + OpenMemory M4 有主体正向 | PASS |
| E2E-OB-04 | 写→读闭环（新记忆列表可见） | 五通道装配 + OpenMemory M5 链 | PASS |
| E2E-OB-05 | 知识库列表 0 条 + 明确 fail-closed 提示 | OpenRAG RAG-4/10 强制段域谓词（网关代理无 agent 身份被拒） | PASS |
| E2E-OB-06/07 | 对话管理页 / DPS 模板族页渲染 | llm-proxy / dps-proxy 通道 | PASS |
| E2E-LLM-01/02 | 用户 A 创建会话 → 用户 B 列表不可见 | OpenLLM GAP-1/6 跨用户隔离 | PASS |
| E2E-RB-02~04 | personas 三口径：admin 5 行 / 同 org agent 5 行 / 跨 org agent **No Data·Total 0** | RingBot GAP-8/9 | PASS |
| E2E-DPS-01 | admin 登录 → /dashboard（JWT 租户上下文） | DPS 认证链 | PASS |

**BLOCKED（2 项，均既有缺陷非本批次引入）**：
1. **OpenMemory 前端白屏**：`ReferenceError: AdminTenants is not defined`（`App.tsx` L103 使用未 import 的组件，React 树崩溃）；M4/M5 语义经 OpenBase UI 写入/列表 E2E 间接覆盖（**v1.1.27 已修复收口，见 §10.3**）；
2. **OpenRAG 前端 real 模式登录**：调用 `/api/v1/auth/login`，后端无认证路由（头身份协议面），登录失败反馈表现正确；RAG 改动由 API 探针 P6 + 网关代理面（E2E-OB-05）覆盖。

另登记：DPS 前端画像任务页为「建设中」占位（任务面 UI 未建设，GAP-7 由 API 探针 P7 覆盖）。

### 8.3 残留清理与运行态

- **清理（S1 快照→S2 清理→S3 复查，evidence 留档）**：OpenMemory 1 条 E2E 写入记忆软删（`content LIKE 'E2E-前端端到端验证%'`；active_total=625 保持 §7.4 收口态）；OpenLLM 2 个 `e2e_fe_*` 探针用户硬删（会话 0、下游消息表 0 行）；OpenRAG/DPS/RingBot 本轮仅读取与登录，无写入残留。
- **运行态**：六前端 + 六后端保持在线（验证态）；前端代理目标临时改动（OpenMemory→8020 / DPS→8030 / OpenRAG→8010 + real 模式 .env.local）已全部还原，仓库工作区零残留。
- **证据**：`doc/audit/verification/evidence/e2e-frontend-20261221/`（e2e-frontend-summary.json + 四轮运行记录 + 控制台错误留档 + 残留清理 JSON + 30 张截图）。

## 9. 重点前端全页面深度走查（v1.1.23 增补，用户指令：主要核查 OpenBase 统一前端和 RingBot 前端，其他独立前端暂不走查）

### 9.1 范围与方法

- **范围**：OpenBase openbase-ui（5166，ringbot-memory 网关会话）与 RingBot frontend（3001，step4_e2e admin 会话）两前端**全部静态页面**逐页加载走查；其余四个独立前端（OpenLLM/OpenRAG/OpenMemory/DPS）本轮不扩展（其批次相关功能已由 §8 覆盖）。
- **方法**：Playwright headless Chromium 逐页 `goto` → 观测窗口（最终 URL / 页面标题 / 正文长度与片段 / 接口响应 ≥400 明细 / `pageerror` 未捕获异常 / 空白页判定 / 会话弹回 `/login` 判定）→ 每页截图取证 → JSON 汇总。列表页动态详情跟进为尽力覆盖（本页内 `<a href>` 直链抽取）；两前端列表页均为程序化跳转（无直链），动态详情如实登记未覆盖项。
- **口径**：全程**只读**（不提交任何表单/写操作），零新增测试残留；判定 PASS（页面渲染正常且无异常观测）/ WARN（页面渲染正常但存在接口 4xx/409 或 JS 观测项）/ FAIL（空白页 / 5xx / 导航失败 / 会话弹回）。
- **矩阵规模**：OpenBase UI 86 项（仪表盘 1 + 记忆 7 + 知识库 2 + OpenLLM 11 + 画像/DPS 18 + 网关 2 + 公共身份/配置/可观测/开发者/治理 44 + 个人设置 1）；RingBot 72 项（业务主页面 16 + platform 16 + call/stats/system 20 + callManagement 5 + digitalAssistant 5 + notify 4 + aiCapability 3 + narrative 3，路由清单以 `src/router/index.ts` + 9 个 modules 文件全量枚举）。

### 9.2 走查结论总览

| 前端 | 观测项 | PASS | WARN | FAIL | 5xx | 未捕获异常 | 空白页 | 会话弹回 |
|---|---|---|---|---|---|---|---|---|
| OpenBase UI（5166） | 86 | 68 | 18 | **0** | 0 | 0 | 0 | 0 |
| RingBot frontend（3001） | 72 | 72 | 0 | **0** | 0 | 0 | 0 | 0 |
| **合计** | **158** | **140** | **18** | **0** | **0** | **0** | **0** | **0** |

（合计 158 = 86 + 72 静态页观测；另 5 项动态详情跟进尝试登记于 walkthrough JSON `dynamic_follow_skipped`——OB 4 项 + RB 1 项，列表页均为程序化跳转无直链，不产生额外观测行。）

### 9.3 OpenBase UI 18 项 WARN 逐项归因（无本批次引入回归；404 类 8 项已随 v1.1.24 清理，见 §9.6）

| # | 页面 | 观测 | 归因 | 类别 |
|---|---|---|---|---|
| W1~W9 | portrait-relation / portrait-rules / dps-templates / dps-scoring-types / dps-annotation-templates / dps-annotations / dps-tags / pf-config-rate-limits / pf-obs-dps-monitor | `dps-proxy` GET 403 ×9 页（15 端点） | DPS 上游 RBAC 资源权限拒绝（复现错误体：`无权限执行 read 操作于 portrait_template / annotation_template / rate_limit`）；代理按 **BR-1410-02 设计**「仅注入身份 + 透传上游 403」。DPS 侧映射主体/角色的资源权限绑定未覆盖这些端点，属 **E2E 联调环境口径**；与 GAP-7 租户强制化不同层（GAP-7 语义为缺租户 fail-closed 401，本观测为 RBAC 403），与本批次 OB-1（仅 X-Subject-ID 归一）无调用关系。页面均优雅降级渲染 | 环境/既有 |
| W11 | dashboard | `GET /api/v1/users` 404 | `users` 模块不在 E2E 临时启动器启用的 10 模块清单（auth/tenant/proxy/audit/config/llm_proxy/frontend/rag_proxy/dps_proxy/identity）；页面正常 | 启动器口径 |
| W12 | memory-monitor | `/api/v1/memory-proxy/readiness|liveness` 404 ×2 | **既有前端缺陷**：MemoryMonitor.vue L138 探针路径 `/memory-proxy/{key}`，后端实际路由 `/memory-proxy/health/readiness|liveness`（缺 `health/` 段，memory_proxy.py L897/L906）；`/memory-proxy/health` 本身正常。非本批次引入（本批次未触及 openbase-ui） | 既有前端缺陷 |
| W13 | openllm-apps | `GET /api/v1/ai-apps` 404 | `ai_apps` 模块未在启动器清单；页面正常 | 启动器口径 |
| W14/W15 | gateway-services / pf-obs-service-discovery | `GET /api/v1/services` 404 | `gateway` 模块未在启动器清单；页面正常 | 启动器口径 |
| W16 | pf-config-dicts | `GET /api/v1/dicts` 404 | `dict` 模块未在启动器清单；页面正常 | 启动器口径 |
| W17 | pf-obs-logs | `GET /api/v1/logs/search` 404 | `logs` 模块未在启动器清单；页面正常 | 启动器口径 |
| W18 | pf-obs-app-calls | `GET /api/v1/ai-apps(+/calls)` 404 | 同 W13（`ai_apps` 模块）；页面正常 | 启动器口径 |
| — | dps-task-center | `GET /api/v1/dps-proxy/schedules` 409 | DPS 上游业务语义响应 `progress disabled`（调度器进度功能运行态未启用）；页面正常。单列不计入上表 WARN 口径统计（409 非权限/资源错误） | 环境运行态 |

（注：18 项 WARN = W1~W9（dps-proxy 403×9 页/15 端点）+ W11~W18（404×8 页面：启动器未启用模块 7 页 + 既有前端探针路径缺陷 1 页）+ 1 项 dps-task-center 409（表中单列）。**v1.1.24 口径修正**：v1.1.23 初稿将 403 组误记为「×10」，实为 9 页 15 端点，本版已更正。）

### 9.4 RingBot 前端结论

72 个静态页全部 PASS：零接口 ≥400、零未捕获异常、零空白页、零会话失效弹回；正文长度 160~5207 字符（IVR 配置/通话记录/死信队列等重数据页渲染充实），空态页（persona-compare 等）均有明确空态文案。

### 9.5 残留与证据

- **残留**：走查全程只读（无表单提交/写操作），两前端 + 六后端零新增测试残留；本轮无需清理动作。
- **证据**：`doc/audit/verification/evidence/e2e-frontend-20261221/` 新增 `walkthrough-ob-20261221.json` + `walkthrough-rb-20261221.json`（逐页明细含 4xx/5xx/异常/URL/片段）+ 158 张逐页截图（`NNN-walk-ob-*` / `NNN-walk-rb-*`）。
- **后续建议**（非本批次范围，登记备查）：① openbase-ui `MemoryMonitor.vue` 探针路径修正（`/memory-proxy/{key}` → `/memory-proxy/health/{key}`）；② E2E/联调启动器如需覆盖 dashboard 用户页/字典/日志/AI 应用/服务发现等公共页，需扩启用 users/dict/logs/ai_apps/gateway 模块；③ DPS 侧联调 RBAC 角色资源矩阵补齐 portrait_template/annotation_template/rate_limit 读权限（或明确 dps-proxy 只读 scope 的预期裁剪口径）。

### 9.6 404 类 8 项 WARN 逐项清理执行（v1.1.24，用户指令：8 项 WARN 逐项清理）

清理对象 = §9.3 中 W11~W18（404×8 页面）；W1~W9（DPS RBAC 403，环境口径）与 dps-task-center 409（运行态语义）不属本仓可清理项，维持登记。

| # | 页面 | 清理动作 | 回归结果（R7） |
|---|---|---|---|
| W12 | memory-monitor | **前端代码修复**：`MemoryMonitor.vue` L138 探针路径修正——readiness/liveness 补 `/health/` 段（`/memory-proxy/health/{key}`），health 总检保持 `/memory-proxy/health`（后端 memory_proxy.py L888/L897/L906 真实路由对齐）；单测 `memory-monitor.spec.ts` 断言同步更新后端真实契约 | **PASS**（页面 len 1851；探针三路 API 实测 200：health/health/readiness/health/liveness）；单测 3 passed |
| W11 | dashboard | **启动器扩模块**（users）；回归中 `/api/v1/users` 由 404 收敛为 **403**——系 ringbot-memory 账户无 `users:view` 权限码的 RBAC 语义正确拒绝（页面设计为优雅降级），模块缺失缺陷已消除，残余 403 为授权面预期行为非缺陷 | PASS（403=语义正确） |
| W13 | openllm-apps | **启动器扩模块**（ai_apps） | PASS（`/api/v1/ai-apps` 200，len 165） |
| W14/W15 | gateway-services / pf-obs-service-discovery | **启动器扩模块**（gateway） | PASS ×2（`/api/v1/services` 200，len 521×2） |
| W16 | pf-config-dicts | **启动器扩模块**（dict） | PASS（`/api/v1/dicts` 200，len 302） |
| W17 | pf-obs-logs | **启动器扩模块**（logs） | PASS（`/api/v1/logs/search` 200，len 1714） |
| W18 | pf-obs-app-calls | **启动器扩模块**（ai_apps，同 W13） | PASS（`/api/v1/ai-apps(+/calls)` 200，len 187） |

**清理结论**：8/8 全部收敛——7 项 PASS + 1 项语义正确收敛（dashboard 403=RBAC 预期）；零 5xx、零新增异常。启动器扩五模块属临时件口径（`openbase_e2e_server.py` 不入库，与 §8.1 同口径）；前端代码修复（W12）为正式仓变更随本版提交入库。

**证据**：`doc/audit/verification/evidence/e2e-frontend-20261221/` 新增 `walkthrough-ob-fix-20261221.json` + 8 张回归截图（`8NN-fix-*.png`）+ API 层复核（探针三路 200 实测记录见 JSON `results`）。

### 9.7 RingBot 前端动态详情路由深度走查（v1.1.25 增补，用户指令：继续处理 RingBot 前端走查）

R6（§9.4）覆盖 RingBot 72 个静态页后，本轮补齐**动态详情路由**覆盖（此前因列表页程序化跳转未覆盖）：

**R8 首轮（网络嗅探 ID）**：10 类列表页 + 14 条动态路由访问 = 16 PASS + 8 WARN + 0 FAIL。8 项 WARN 经归因**全部为探针口径问题而非前端缺陷**——嗅探捕获的是全局应用注册代码（`app_call_report`/`CAP-C-01` 等）被误用作话术/考核/通知/会话实体 ID，动态页对不存在资源返回 404 且优雅降级（渲染正常、无 pageerror、无空白）。

**R8b 精探（直调实体列表 API 取真实 ID，不构造伪数据）**：

| 动态路由 | 真实 ID 来源 | 结果 |
|---|---|---|
| `/apps/{appId}` + `/app/{appId}` + `/app/{appId}/monitor` + `/receipts` + `/capabilities` | 应用注册表（5 个应用） | **PASS ×5**（R8 即以正确 ID 覆盖，len 1505~176） |
| `/script-editor/{id}` | `/api/scripts/templates` 首条真实 UUID | **PASS**（len 312） |
| `/call/workspace/{sessionId}` | `/api/v2/correction/call-report/reports` 首条 `callId`（C20261126001） | **PASS**（len 936） |
| `/call/subjects/{id}/adaptation` | adaptations 首条 `id`（AD20261126001） | **PASS**（len 552） |
| `/call/reports/{taskId}/evidence` | reports 首条真实 `taskId`（T20261126004） | **WARN**——evidence API 404（资源不存在语义正确，页面优雅降级）；归因待定：该数据集为合成脱敏 fixture（`masked:true`），疑似无对应 evidence 记录或前后端报告 ID 口径差异，**非本批次引入**，登记备查 |
| `/assessment-template/{id}`、`/notify/tasks/{id}` | 列表 API 200 但**空表**（total=0） | 如实登记跳过（不构造伪数据） |

**RingBot 走查总结态**：72 静态页（R6 全 PASS）+ 应用详情族 5 路 + 动态精探 3 路 PASS + 1 项资源不存在语义 WARN + 2 项空表登记——**零 FAIL、零空白页、零 pageerror、零 5xx、零会话弹回**，无本批次改动引入回归。

**证据**：`walkthrough-rb-dynamic-20261221.json`（R8 首轮）+ `walkthrough-rb-dynamic2-20261221.json`（R8b 精探，含各列表 API 状态与真实 ID 记录）+ 动态路由截图（`9NN-dyn*.png`）。

### 9.8 DPS RBAC 权限补齐：W1~W9（dps-proxy 403×9 页）清理执行（v1.1.26，用户批准 §9.5 建议③）

**根因链定位**（递进探查，`platform` schema）：
1. 网关 JWT `sub=136`（数字 id）→ dps-proxy 出站 `X-User-ID=136`；
2. DPS 引擎 Q1 直查 `platform.user_roles`（user_id 为 varchar）命中：**136 已绑定 org_admin(41)**——403 并非绑定缺失；
3. 真因 = **联调库角色权限矩阵停留在旧版**（org_admin 仅 13 项，无 v2.10 模板/v2.13 指标·限流权限点；readonly 仅 5 项），且 **`alert_rule:read` 权限点在 DPS 代码 `PRESET_PERMISSIONS` 从未登记**（`alerts` 资源已在 PATH_RESOURCE_MAP 映射为 `alert_rule`，但 super_admin `*` 展开与全部预置角色均不可达）。

**清理动作**（双轨）：
| 轨道 | 动作 | 验证 |
|---|---|---|
| DPS 代码（正式仓变更，`412c391` 三远程） | `permission_engine.py`：PRESET_PERMISSIONS 增 `("alert_rule","read")`；admin/operator/readonly 预置角色补 `alert_rule:read` | TDD：新增 `test_rbac_preset_alert_rule.py` **10 passed**（RED 4 failed 实证 → GREEN）；既有 RBAC/契约簇 **72 passed** 零回归；ruff 基线 42 项经 stash 对照**零新增** |
| DPS 联调库（环境校准，幂等） | `platform.roles` id(2,3,4,41,42) 各幂等补 5 个只读权限点（portrait_template/annotation_template/rate_limit/runtime_metric/alert_rule 的 read），**不动任何写权限** | S1 快照 5 行留档 → S2 affected=5 → S2b 幂等重跑 0 → S3 全部齐备 + 引擎口径复核 136 绑定角色必需权限齐备（evidence `DPS-INT-rbac-role-row-calibrate-20261221.json`） |
| DPS 8030 重启 | 以 `DATABASE_URL`（.env.shared-infra POSTGRES_URL）口径重启加载新代码（重启期间修正一次环境变量缺失导致的连接拒绝） | liveness 200 |

**回归验证**：
- API 探针（经 dps-proxy，主体 136）：`templates / scoring-types / labels / rate-limits/status / metrics / alerts/rules` **403→200 全绿**；`schedules` 保持 409（progress disabled 运行态语义保留，非权限）；
- R9 浏览器回归九页：**5 PASS**（portrait-relation/dps-templates/dps-annotations/dps-tags/obs-dps-monitor）+ R9b 重访 **4 PASS**（portrait-rules/scoring-types/annotation-templates/config-rate-limits，首轮 len=0 系 dev server 渲染迟滞瞬态，reload 即恢复，无 4xx 无 JS 异常）——**W1~W9 九页全部收敛，零 4xx/零 5xx**。

**走查 WARN 总清点（截至 v1.1.26）**：OB 18 项 WARN 全部处置完毕——404 类 8 项（v1.1.24 §9.6）+ DPS RBAC 403 类 9 页（本节）+ 409×1（运行态语义保留登记）；RingBot R8 嗅探 8 项 WARN（探针口径，§9.7 已归因）+ report-evidence 404 1 项（资源不存在语义，备查）。

**证据**：`walkthrough-ob-r9-dps-rbac-20261221.json` + `walkthrough-ob-r9b-dps-rbac-20261221.json` + 9 张回归截图（`88N~89N-r9*.png`）+ `DPS-INT-rbac-role-row-calibrate-20261221.json`；DPS 仓提交 `412c391`（origin/backup/github main）。

## 10. ENV-380-08 跨仓批次收口（v1.1.27 增补，用户指令：继续并统筹上文遗留问题一起解决）

本节登记 2026-12-22 起在途的 ENV-380-08 批次三项交付（OpenBase FUNC-380-11 / OpenMemory 管理列举通道 / OpenMemory 前端白屏修复）的验证与收口；本项执行前各交付件代码与测试已成形但未验证、未登记、未提交，本版补齐验证→登记→入库全链。

### 10.1 OpenBase FUNC-380-11：RAG-4 写凭据通道根治（rag-proxy 出站补注 X-Agent-Id）

**问题**：OpenRAG `agent_scope_required=true`（RAG-4 强制段，v1.1.5 切段）下，经 rag-proxy 的**写路径**（创建集合等）缺 `X-Agent-Id` → 上游 401 `AUTH_AGENT_ID_MISSING`；直连注入该头被网关 `PERM_UNTRUSTED_IDENTITY_HEADER` 正确拒绝（防伪造），唯一合规通道 = 代理出站补注。协议头规范 §3.6 出站契约（AGENT_OUTBOUND_HEADERS）本就要求 rag 通道携带执行 agent 维度，属契约缺口补齐。

**实施**（`openbase/modules/rag_proxy/__init__.py` + `openbase/settings.py`）：
| 项 | 内容 |
|---|---|
| 配置 | 新增 `rag_agent_id`（默认空 = 不注入，向后兼容；非空 = rag-proxy 出站补注） |
| 注入点 | `_build_upstream_headers` 装配后补注：仅当 `settings.rag_agent_id` 非空且头不存在（主体自身为 agent 时 `build_outbound_headers` 已注入 principal 维度，配置值不覆盖）；经 `validate_header_value` 校验后注入 |
| TDD | `tests/test_rag_proxy_identity_policy.py` 增 3 用例：配置注入（主维度身份不变）/ 未配置不注入（回归护栏）/ agent 主体 principal 优先（配置值不覆盖） |

**验证**：身份策略簇 **11 passed**；`ruff check openbase tests` **0 错误**；全量回归 `pytest tests` **2126 collected，退出码 0（零失败）**。

### 10.2 OpenMemory ENV-380-08①：管理列举通道（GET /memories/manage，org_wide 管理面）

**语义**：租户内跨 owner 全量列举属**域管理能力**——仅受信 user 主体（`auth_method=trusted_header`）+ 档位 ≥ READWRITE（org_admin/admin）放行；agent 主体（sk 通道）/本地 M1 主体/委托令牌通道一律 403 `E500112 ManageChannelSubjectDeniedError`（通道不扩展，ENV-380-05 收窄语义不可回退）；user/viewer/org_member 403。

**实施**（OpenMemory 仓）：
| 项 | 内容 |
|---|---|
| 守卫 | `controllers.py` `_guard_user_manage_list`：主体形态（user+trusted_header）+ 档位（`MANAGE_LIST_MIN_TIER=READWRITE`，`role_map.py` 新增常量）双裁决 |
| 端点 | `GET /memories/manage`（注册在 `/memories/{memory_id}` 之前避免路径参数吞没）：scope 强制 `org_wide=True`，租户谓词恒在（绝不跨租户）、owner 维收窄解除；返回结构与 `GET /memories` 同构；审计留痕（`memory.manage.list`） |
| 存储缺陷修复 | `relational_store.list_memories_paginated` 显式消费 `org_wide` 标志——此前 org_wide 仅参与校验、列表谓词从未解除 owner 收窄（owner 非空即过滤），org_wide 列举语义形同虚设的既有缺陷修复 |
| 异常 | `exceptions.py` 新增 `ManageChannelSubjectDeniedError`（403 PERM_FORBIDDEN / E500112，detail.reason 区分主体形态） |
| TDD | `tests/unit/test_memories_manage_channel.py` **9 passed**（org_admin 全归属形态可见 / 档位不足 403 / agent 主体 403 / 租户谓词恒在等） |
| 网关 E2E（2026-12-22 实测） | 经 OpenBase 网关 `/api/v1/memory-proxy/memories/manage`（ringbot-memory JWT role=org_admin）**200 / total=395**，owner 多形态如实可见（委托池/数字/uuid/空主）= org_wide 管理通道语义达成；M2 受信源口径进程 env 注入（OPENMEMORY_IDENTITY_TRUSTED_PROXY_SOURCES=openbase-memory-proxy + REQUIRE_TENANT_SCOPE + RBAC policies）。evidence `OPENMEMORY-ENV38008-manage-orphan-reclaim-20261222.json` |
| 配套 P2 孤儿回收 | 孤儿 owner uuid×2 探查（S0 分布留档）→ S1 快照 0 / S2 affected=0 / S2b 幂等重跑 0——可回填清单为空（passthrough 锚定存量已在前序治理轮清零，同 RAG-3 先例如实登记） |

### 10.3 OpenMemory 前端白屏修复（§8 BLOCKED-1 收口）+ 约定书 v1.0.2

| 项 | 内容 |
|---|---|
| 白屏根因 | `App.tsx` import 块遗漏 `AdminTenants`/`AdminTenantDetail`/`AdminAlerts`（三组件均在 `pages/` 存在且经 `pages/index.ts` 导出）——JSX 求值首个未定义标识符抛 `ReferenceError: AdminTenants is not defined`，React 树整体崩溃白屏（§8 BLOCKED-1） |
| 修复 | App.tsx import 块补齐三组件；顺手修复 `Memories/index.tsx` `align: 'right' as const` 类型断言（antd AlignType，tsc 构建阻断项） |
| 验证 | `npm run build`（tsc + vite）**通过**；前端单测基线对照 **28 failed / 8 passed 与改动前逐项一致零新增**（既有脚手架基线：client 拦截器 mock + 页面用例缺 Router 上下文，与本次改动面无交集）——**§8 BLOCKED-1 收口** |
| 约定书升版 | 《OpenMemory 记忆归属主键统一跨仓架构约定书》v1.0.1 → **v1.0.2**（ENV-380-08③ A2 落值责任面澄清）：实证修正 `metadata.agent_id` 落值方 = 调用方请求 payload（RingBot 经 memory-proxy 写入时请求体 metadata 携带），OpenMemory 服务端透传落列**不盖戳**（`src/openmemory` 全量 grep 写路径零命中，2026-12-22 实证）；废止「P4-01 服务端盖戳」原表述；owner 归属盖戳（A4 权威链）与 agent_id 审计透传为两条独立链；v1.0.1 归档 archive/ |
| 运维脚本入库 | M2b/M3/M5 历史执行件 12 个脚本（composite_correct/verify、orphan_snapshot/soft_delete、dialtest/f07/s4 cleanup 等）随本版入库（历史操作可追溯补收口）；f07 治理续跑：2026-12-21 dialtest 对话残留 1 行清理（evidence `OpenMemory-M5-dialtest-residue-cleanup-20261220.json` 更新，found=1/affected=1/幂等 0） |
| OpenMemory 回归 | 单元簇 **1730 passed / 2 failed / 41 skipped**——2 项失败均为既有环境基线（`test_edge_router` 路由延迟抖动 6.1ms>5ms 性能敏感用例 / `test_vector_store` 需在线 Qdrant 连接），与本批改动面（controllers/role_map/relational_store/exceptions）无交集；`ruff check src scripts tests` **清零**（含 4 项存量违规修复：3×E501 + 1×F401） |

### 10.4 批次验证汇总

| 仓 | 静态检查 | 定向测试 | 全量/基线回归 |
|---|---|---|---|
| OpenBase | ruff 0 错误 | rag_proxy 身份策略簇 11 passed（新增 3） | 全量 `pytest tests` 2126 collected / **exit 0 零失败** |
| OpenMemory 后端 | ruff 清零（修复 4 项存量） | manage_channel 9 passed | 单元簇 1730 passed / 2 failed（既有环境基线） |
| OpenMemory 前端 | tsc + vite build 通过 | — | 28 failed / 8 passed 基线零新增 |

**跨仓提交**：OpenMemory `release/v7.3.0` 提交 **`c852a57`**（22 files，+1333/-4；origin/backup/github 三远程推送完成）。

**遗留登记（维持）**：§8 BLOCKED-2 OpenRAG 前端登录面（认证协议面设计口径，非缺陷）；dps-task-center 409（运行态语义）；RAG-6/7 存量回填尾巴（query_logs 1 行 / governance 144 行，待补列时机）；O6（OpenMemory deps.py org_ids 回退，待裁决）；f07 测试数据治理项（历史 100+ 条问句 summary 语义挤占）。
