# OpenBase 灾备重建演练报告

| 项目 | 内容 |
|------|------|
| 文档版本 | v1.0.0 |
| 状态 | [Draft]（真机演练段待环境具备后补充并升版；RTO/RPO 推荐目标值待批准） |
| 适用环境 | Dev（离线自检档）/ 真机演练待执行 |
| 编写 | AI 编码助手（DevFlow P7-04 批次） |
| 审批 | 待人工批准 |
| 关联文档 | 《OpenBase-跨系统多租户迭代计划-v1.1.5.md》§5.8；《OpenBase-本地备用基础设施安装与主备切换记录-v1.15.1.md》（§12 主备复刻、修订表数据一致性 P2 项）；《OpenBase-生产化压测报告-v1.0.0.md》 |

## 修订历史

| 版本 | 日期 | 修订人 | 修订说明 |
|------|------|--------|----------|
| v1.0.0 | 2026-12-16 | AI 编码助手 | 首版：P7-04 批次框架——缺口摸底结论（G1~G6）+ 备份/重建工具链三件套交付（D1 备份 / D2 记忆快照 / D3 演练编排）+ framework_check 离线自检实测 + RTO/RPO 推荐目标值（[待批准]）+ 真机演练待执行段 |

---

## 1. 概述与判定依据

本报告对应迭代计划 §5.8 工作项 **P7-04（灾备与重建演练：记忆、图、画像）**，判定依据两处：

1. **P7 验收清单**：「图/记忆/画像均可重建或有备份策略」（迭代计划 §5.8）；
2. **RTO/RPO 达标**（迭代计划 §5.8 退出条件）：主备切换记录 v1.15.1 明确「备用库为主用手工复刻、无数据同步」，RPO/RTO 此前**未定义**（修订表数据一致性列为 P2 待评估项）。

**本版（v1.0.0）交付口径**：灾备重建工具链全部 TDD 交付并离线自检闭环（§4~§6）；真机端到端演练因环境约束登记为**待执行段**（§8），RTO/RPO 给出推荐目标值待批准（§7）。

## 2. 缺口摸底结论

2026-12-16 摸底（P7-04 启动轮），六项缺口：

| 编号 | 缺口 | 摸底证据 | 本轮处置 |
|------|------|----------|----------|
| G1 | RTO/RPO 目标未定义 | 主备切换记录 v1.15.1：「手工复刻、无数据同步、RPO/RTO 待评审」 | §7 推荐目标值（待批准） |
| G2 | PG 无自动备份 | 主备库均无 pg_dump 例行任务 | D1 `scripts/backup_databases.py` |
| G3 | 记忆本体无导出/备份 | OpenMemory `memory_metadata` 无快照通道 | D2 `scripts/memory_snapshot.py` |
| G4 | 画像重算未演练化 | DPS `scripts/p1_recompute_profiles.py` 有重算+旧分快照+回滚入口，未纳入演练编排 | D3 编排环节 `profile_recompute`/`profile_rollback` |
| G5 | 图无真机复验闭环 | OpenMemory `scripts/graph_rebuild.py` 重建骨架已齐（P6-06 验收测试集 10 项），未接入灾备流程 | D3 编排环节 `graph_rebuild` + D2 联动复验 |
| G6 | 无演练报告与 RTO 实测 | 无灾备演练报告文档 | 本报告 + D3 RTO 分段计时 |

## 3. 执行范围与环境约束

| 编号 | 内容 | 环境 | 结论位置 |
|------|------|------|----------|
| D1 | 数据库逻辑备份工具链（pg_dump + sha256 manifest + psql 恢复） | OpenBase scripts（单测 12 项） | §4 |
| D2 | 记忆快照导出/导入工具链（JSONL + 校验和 manifest + 图重建联动复验） | OpenMemory scripts（单测 12 项） | §5 |
| D3 | 演练编排框架（7 环节 + RTO 分段计时 + 一致性断言 + 档位分派） | OpenBase scripts（单测 13 项） | §6 |

**环境约束（真机档位）**：真机演练依赖 PG 主备实例、OpenMemory Neo4j + 关系库、DPS 服务同时可达；环境具备判定见 §8.1。

## 4. D1 数据库逻辑备份工具链（OpenBase v1.15.0）

**落点**：[scripts/backup_databases.py](file:///D:/Trae%20CN/myproject/Dev/OpenBase/scripts/backup_databases.py) + 回归锚点 [tests/test_backup_databases.py](file:///D:/Trae%20CN/myproject/Dev/OpenBase/tests/test_backup_databases.py)（12 项单测，pg_dump/psql 经 runner 注入 mock，不触真库）。

**能力**：

- `backup` 子命令：pg_dump plain SQL 逻辑备份（`--no-owner --no-privileges`）→ 产物 sha256 + bytes 登记 → `manifest.json` 落盘（schema `openbase-db-backup-v1`，含备份完整性自校验结果）；
- `restore` 子命令：恢复前强制 manifest 校验（文件存在 + sha256 匹配，不一致即拒）→ psql `ON_ERROR_STOP=1` 任一语句失败即停；
- **安全口径**：口令只经 `PGPASSWORD` 环境变量传递，不落 argv / 日志 / manifest（AGENTS.md 敏感数据规范）。

**真机执行**：待环境（§8.2 步骤 1~2）。

## 5. D2 记忆快照导出/导入工具链（OpenMemory v7.13.0）

**落点**：[scripts/memory_snapshot.py](file:///D:/Trae%20CN/myproject/Dev/OpenMemory/scripts/memory_snapshot.py) + 回归锚点 [tests/unit/test_memory_snapshot.py](file:///D:/Trae%20CN/myproject/Dev/OpenMemory/tests/unit/test_memory_snapshot.py)（12 项单测；图重建 + P6 验收集回归 26 passed）。

**能力**：

- `export` 子命令：经 `list_memories_paginated` 分页遍历 → JSONL 快照（14 字段全量，与 `_metadata_row_to_dict` 对齐）→ sha256 校验和 + manifest（schema `openmemory-memory-snapshot-v1`，含租户清单）；
- `import` 子命令：导入前强制校验和验证（防篡改/截断）→ `save_memory_metadata` 逐条幂等 upsert（单条失败跳过不阻断整批）；
- **图重建联动复验**：`--rebuild-graph` 导入后联动 `graph_rebuild.rebuild_graph` 幂等重放，导入计数 vs 重放计数一致性断言，不一致退出码 1；
- **口径说明**：导出覆盖活跃记忆（`is_active=True`，与召回可见面一致）；软删除记忆不在快照范围；`updated_at` 由导入时刻刷新（时间戳不回放，内容/归属/评分/活跃位完整还原）。

**真机执行**：待环境（§8.2 步骤 3~4）。

## 6. D3 演练编排框架（OpenBase v1.15.0）

**落点**：[scripts/drill_p7_disaster_recovery.py](file:///D:/Trae%20CN/myproject/Dev/OpenBase/scripts/drill_p7_disaster_recovery.py) + 回归锚点 [tests/test_drill_p7_disaster_recovery.py](file:///D:/Trae%20CN/myproject/Dev/OpenBase/tests/test_drill_p7_disaster_recovery.py)（13 项单测）。

**演练管线（7 环节，逐环节计时形成 RTO 实测）**：

| # | 环节 | 真机实现映射 | RTO 计时覆盖 |
|---|------|--------------|:----:|
| 1 | backup | D1 `backup_database`（pg_dump） | ✅ |
| 2 | wipe | psql 清库（演练库，非生产库） | ✅ |
| 3 | restore | D1 `restore_database`（psql ON_ERROR_STOP） | ✅ |
| 4 | graph_rebuild | OpenMemory `graph_rebuild.py rebuild_graph`（幂等重放） | ✅ |
| 5 | profile_recompute | DPS `p1_recompute_profiles.py` 画像重算 | ✅ |
| 6 | profile_rollback | DPS `p1_recompute_profiles.py` 旧分快照回滚 | ✅ |
| 7 | consistency_assert | 行数/校验和/图重建/画像回滚四项断言 | ✅ |

**一致性断言口径**（`evaluate_consistency`）：备份校验和问题清单为空 + 恢复前后行数一致 + 图重建计数一致 + 画像回滚成功，四项全过才算 `consistent`。

**目标分档**（复用 P7-03 run_perf_p7 档位模式）：

| 档位 | 状态 | 结论 |
|------|------|------|
| `framework_check`（离线自检） | ✅ completed | 7 环节编排全通（fail-fast / skipped / RTO 聚合 / 一致性断言逻辑自检），证据 [doc/test/evidence/p7-drill/framework-check-20261216.json](../test/evidence/p7-drill/framework-check-20261216.json) |
| `full_drill`（真机端到端） | ⏸ pending_environment | 真机环境未具备，7 环节 `real_step` 映射已登记（§8.2） |

## 7. RTO/RPO 推荐目标值 **[待批准]**（仅推荐，不冻结）

| 对象 | 指标 | 推荐值 | 依据 | 状态 |
|------|------|--------|------|------|
| OpenBase PG 主库 | RPO | ≤ 24h | D1 逻辑备份按日例行（暂无 WAL 归档/流复制） | [待批准] |
| OpenBase PG 主库 | RTO | ≤ 30min | pg_dump plain 恢复（库容量 GB 级预估）+ manifest 校验 | [待批准] |
| OpenMemory 记忆 | RPO | ≤ 24h | D2 快照按日例行；软删除记忆不在快照范围（可接受面） | [待批准] |
| OpenMemory 图投影 | RTO | ≤ 30min | 图为派生物，`graph_rebuild` 幂等重放全量（P6-05 退出标准：重建后结果一致） | [待批准] |
| DPS 画像 | RTO | ≤ 30min | 画像为可重算派生物：`p1_recompute_profiles.py` 重算 + 旧分快照回滚 | [待批准] |

**冻结前置条件**：真机 full_drill 实测 RTO 达标（§8.2 步骤 7）+ 例行调度频率确认。批准前本表不作为验收依据。

## 8. 真机演练待执行段

### 8.1 环境具备判定

1. PG 主备实例可达（`OPENBASE_DB_URL`/`POSTGRES_URL` 指向演练库）；
2. OpenMemory 关系库 + Neo4j 可达（快照导出/导入 + 图重建复验）；
3. DPS 服务可达（画像重算/回滚环节）；
4. 演练库与生产库隔离（wipe 环节仅允许作用于演练库）。

### 8.2 待执行步骤（真机 full_drill）

| # | 步骤 | 命令 | 产出 |
|---|------|------|------|
| 1 | 备份 | `python scripts/backup_databases.py backup --out-dir doc/test/evidence/p7-drill/backup-<日期>` | dump.sql + manifest.json |
| 2 | 破坏性验证 | 演练库写入标记数据 → truncate | — |
| 3 | 恢复 | `python scripts/backup_databases.py restore --backup-dir <备份目录>` | 恢复行数 |
| 4 | 记忆快照 | OpenMemory `python scripts/memory_snapshot.py export --out <快照>` | 快照 JSONL + manifest |
| 5 | 记忆导入 + 图复验 | `python scripts/memory_snapshot.py import --in <快照> --rebuild-graph` | 导入/重放计数一致性 |
| 6 | 画像重算/回滚 | DPS `python scripts/p1_recompute_profiles.py`（重算 → 回滚） | 画像一致性 |
| 7 | 全链路演练 | `python scripts/drill_p7_disaster_recovery.py --target full_drill --out doc/test/evidence/p7-drill/full-drill-<日期>.json` | RTO 实测 + 一致性断言 |
| 8 | 报告升版 | 实测数据回填本报告 §4~§7 → v1.1.0 | RTO/RPO 达标判定 |

### 8.3 验收判定（升版条件）

- [ ] backup → wipe → restore 后行数一致；
- [ ] 记忆快照导入计数 = 图重建重放计数；
- [ ] 画像重算/回滚后与旧分快照一致；
- [ ] 全链路 RTO 实测 ≤ §7 批准值；
- [ ] 一致性断言四项全过（consistency_assert consistent=true）。

## 9. 证据索引

| 证据 | 路径 |
|------|------|
| framework_check 离线自检 JSON | [doc/test/evidence/p7-drill/framework-check-20261216.json](../test/evidence/p7-drill/framework-check-20261216.json) |
| D1 回归锚点 | `tests/test_backup_databases.py`（12 项） |
| D2 回归锚点 | OpenMemory `tests/unit/test_memory_snapshot.py`（12 项） |
| D3 回归锚点 | `tests/test_drill_p7_disaster_recovery.py`（13 项） |
| 图重建/P6 验收回归 | OpenMemory `tests/unit/test_graph_rebuild.py` + `test_graph_p6_acceptance.py`（26 passed） |
