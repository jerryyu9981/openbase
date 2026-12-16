# OpenBase 生产化压测报告

| 项目 | 内容 |
|------|------|
| 文档版本 | v1.0.0 |
| 状态 | [Draft]（真机压测段待环境具备后补充并升版） |
| 适用环境 | Dev（进程内微基准）/ 真机压测待执行 |
| 编写 | AI 编码助手（DevFlow P7-03 批次） |
| 审批 | 待人工批准 |
| 关联文档 | 《OpenBase-跨系统多租户迭代计划-v1.1.3.md》§5.8；《非功能设计说明-v1.4.8》v1.2.0 §1.1；《OpenBase-性能测试记录-v1.4.8.md》 |

## 修订历史

| 版本 | 日期 | 修订人 | 修订说明 |
|------|------|--------|----------|
| v1.0.0 | 2026-12-16 | AI 编码助手 | 首版：P7-03 批次框架——认证授权增量微基准（D1）实测结论 + 语音打断不回退专项回归（D3）结论 + 压测框架与档位登记（D2）+ 历史 TT-038/039 数据汇总；真机压测（图查询/召回/并发档位）登记为待执行段 |

---

## 1. 概述与判定依据

本报告对应迭代计划 §5.8 工作项 **P7-03（容量与压测：认证增量、召回、图查询、并发）**，判定依据两处：

1. **P7 验收清单**：「认证授权增量 P95 <10ms；语音打断不回退」（迭代计划 §5.8）；
2. **12 项分级性能目标 P-1~P-12**（《非功能设计说明-v1.4.8》v1.2.0 §1.1，口径＝本仓步骤耗时）。

**本版（v1.0.0）交付口径**：进程内可测目标全部实测闭环（§3 认证授权增量 / §5 语音打断）；真机档位（图查询 / 召回 / 并发）因环境约束登记为**待执行段**（§7），历史 TT-038/039 数据汇总留档（§6）。

## 2. 执行范围与环境约束

### 2.1 本轮已执行

| 编号 | 内容 | 环境 | 结论位置 |
|------|------|------|----------|
| D1 | 认证授权增量进程内微基准（RS256 上下文令牌验签 + jti 重放缓存 + HS256 用户 JWT 解码 + RBAC 权限解析） | 进程内（离线可执行） | §3 |
| D2 | 压测框架 `scripts/run_perf_p7.py`（分档采样 + 分位数统计 + JSON 报告） | 进程内 + CLI | §4 |
| D3 | RingBot 语音打断「不回退」专项回归（对话层取消屏障 + 媒体层代际丢弃） | RingBot backend 单测 | §5 |

### 2.2 真机档位约束（引用《性能测试记录-v1.4.8》§2.2/§3）

| 编号 | 约束 | 对 P7-03 真机档位的影响 |
|------|------|--------------------------|
| C-1 | 网关全局限流（v1.5.0 起专用实例已解除：`RATE_LIMIT_PER_SECOND=10000 / burst=100000`） | 并发档位须在提高限流的专用压测实例执行 |
| C-2 | 语义缓存（阈值 0.92，键 (user_id, query)） | 采样须注入唯一 nonce；命中样本不计入分位数 |
| C-3 | DPS 不可用（健康探针 ~2s；未计量差额 ~2.4~2.6s） | 端到端与本仓开销无法逐样本分离 |
| C-4 | 模型池含未部署模型 + 成本优先选中 | 对话端点错误率与 P-1 归因须按 v1.1.0 更正口径 |

**环境具备判定**：专用压测实例（限流解除 + 启动日志实证）+ OpenMemory 图查询/召回端点真机可达 + DPS 可用。

## 3. 认证授权增量微基准（D1 实测）

**执行方式**：`python -m scripts.run_perf_p7 --target auth_increment --samples 1000`（临时基准密钥，`key_source=ephemeral`，只测算法开销）。

**证据**：[doc/test/evidence/p7-perf/auth-micro-20261216.json](evidence/p7-perf/auth-micro-20261216.json)

**结果（n=1000，2026-12-16，Windows/Python 3.12）**：

| 指标 | 环节 | P50 | P95 | P99 | max | 目标 | 判定 |
|------|------|----:|----:|----:|----:|------|:----:|
| context_token_verify_rs256_ms | 上下文令牌 RS256 验签（kid + claims + 头一致性 + 租户注册表） | 1.121 ms | **1.357 ms** | 1.485 ms | 1.85 ms | P95 <10 ms | ✅ 达标 |
| jti_replay_cache_ms | jti 重放缓存 contains/add | 0.001 ms | **0.001 ms** | 0.001 ms | 0.001 ms | P95 <10 ms | ✅ 达标 |
| access_token_decode_hs256_ms | 用户 JWT HS256 解码验签 | 1.172 ms | **1.437 ms** | 1.623 ms | 1.938 ms | P95 <10 ms | ✅ 达标 |
| rbac_resolve_ms | RBAC 权限解析（角色-权限并集 + 通配判定） | 0.001 ms | **0.001 ms** | 0.001 ms | 0.009 ms | P95 <10 ms | ✅ 达标 |

**结论**：认证授权增量各环节 P95 均 <2 ms，远低于 10 ms 验收线（**P7 验收清单第 1 句达标**）。回测锚点：`tests/test_auth_perf_micro.py::test_auth_chain_full_benchmark_p95_under_10ms`（1000 采样断言入回归）。

**口径限制**：微基准不含网络 RTT 与 DB 会话获取（进程内）；含 INFO 级审计日志开销（与生产一致）。DB 权限矩阵路径（`PermissionService.permissions_for`）依赖真机 PG，归真机档位复测。

## 4. 压测框架与档位登记（D2）

**框架**：[scripts/run_perf_p7.py](../../scripts/run_perf_p7.py)

```bash
python -m scripts.run_perf_p7 --target auth_increment --samples 1000 \
    --out doc/test/evidence/p7-perf/<date>.json
```

- 分位数统计口径复用 OpenLLM `run_perf_batch.py`（**最近秩 nearest-rank**），纯函数可单测（`tests/test_run_perf_p7.py`）；
- 报告 schema `openbase-perf-p7`，targets 按档位名索引；
- 档位登记：

| 档位 | 状态 | 说明 |
|------|------|------|
| auth_increment | ✅ 已执行（§3） | 进程内，无需真机 |
| graph_query | ⏸ pending_environment | OpenMemory 图查询真机 P95（OpenBase memory-proxy 透传链路） |
| recall | ⏸ pending_environment | 召回链路真机压测（含 RingBot graph+向量混合召回） |
| concurrency | ⏸ pending_environment | 并发档位（须专用压测实例，约束 C-1） |

## 5. 语音打断「不回退」专项回归（D3 实测）

**验收口径**：P7 验收清单「语音打断不回退」＝打断后旧响应不得覆盖最终轮次。

**测试集**：RingBot `backend/tests/test_voice_barge_in_no_regression.py`（3 用例，全绿）：

| 用例 | 守卫层 | 断言 |
|------|--------|------|
| test_late_stale_turn_cancelled_and_never_overwrites_final_turn | 对话层 `GatewayDialog.dialog_turn` | 旧代际（turn_generation 低于最终轮次）迟到响应返回 CANCEL；LLM 不再被调用；history 保持 4 条（旧回合 + 最终回合），最后一条 assistant 为最终轮次回复 |
| test_interrupted_media_session_drops_old_generation_frames | 媒体层 `Session.interrupt()` | 代际递增 1→2；停播确认针对旧代际；旧代际帧 `dropped_old` 不回流渠道；新代际帧正常播出（channel.outputs 仅含 gen=2） |
| test_interrupt_resets_turn_to_listening_for_next_final_turn | 回合状态机 | 打断后回 LISTENING，最终轮次可重新走完 begin→thinking→speaking→complete→listening 生命周期 |

**结论**：打断「不回退」由三层既有守卫承载（对话层取消屏障 `voice_dialog.py:1525` / 媒体层代际丢弃 `speech_engine/session.py:259` / 编排层代际递增 `voice_runtime.py:817`），专项回归测试入 RingBot v3.9.1（**P7 验收清单第 2 句达标**）。

## 6. 历史 TT-038/TT-039 数据汇总（引用）

完整记录见《OpenBase-性能测试记录-v1.4.8.md》（判定依据 v1.2.0 §1.1）。关键终态：

| 指标 | 最新实测 | 目标 | 状态 |
|------|----------|------|:----:|
| P-1 同步本仓开销 | 单飞 2629.4/2964.6/3615.6 ms；归因画像拉取 ≈2.04 s/请求（发现 #9） | 50/100/200 ms | ❌ 未达标（**未闭环**） |
| P-6 回执查询 @140 行 | P50 112.6 ms（v1.5.0 DEBUG=false 后 132.1 ms 量级） | P50 ≤100 ms | ❌ P50 未达标（**未闭环**） |
| P-7 回执查询 @1e4 行 | 236.5/664.0/864.8 ms | P95 ≤1000 / P99 ≤1500 | ✅ 达标 |
| P-8 计量导出 | 185.6/274.9/786.7 ms | P95 ≤500 / P99 ≤2000 | ✅ 达标 |
| P-9 消息查询 | 85.0/118.3/128.4 ms | P50 ≤100 / P95 ≤300 / P99 ≤500 | ✅ 达标 |
| P-10 回写同步耗时 | P99 0.036/0.063 ms（v1.9.0 起） | P99 ≤5 ms | ✅ 达标 |
| P-11 吞吐 | 9.317 req/s（并发 8 档，基线 1.578 → 5.9×） | ≥ 基线 80% | ✅ 达标 |
| P-12 错误率 | 并发档 1.45%（含 1 例 5xx） | <0.1% | ❌ 未达标（**未闭环**） |
| P-3/P-4 流式首包 | 达标（v1.10.0/v1.11.0 双档判定） | — | ✅ 达标 |

**历史未闭环项处置**：P-1（画像拉取归因）、P-6（P50 尾差）、P-12（错误率）随真机压测段（§7）在专用实例上复测定标。

## 7. 真机压测待执行段

环境具备（§2.2 判定）后按以下清单执行并升版本报告：

| 序号 | 事项 | 档位 | 通过标准 |
|------|------|------|----------|
| 1 | OpenMemory 图查询真机 P95（经 OpenBase memory-proxy 只读链路） | graph_query | 非功能设计 §1.1 对应分级目标 |
| 2 | 召回链路真机压测（RingBot 混合召回 + OpenBase 代理） | recall | 同上 |
| 3 | 并发档位全端点（限流解除实例 + 启动日志实证） | concurrency | P-11 吞吐 ≥ 基线 80%；P-12 <0.1% |
| 4 | P-1 复测（画像拉取专项：隔离探针 + timeline 步骤计量） | concurrency | 50/100/200 ms |
| 5 | DB 权限矩阵路径 RBAC P95（真实 PG 会话链路） | auth_increment 真机档 | P95 <10 ms |
| 6 | OpenMemory 图查询 CPU 冒烟 → 真机延迟基线（P6-06 遗留口径） | graph_query | 真机 P95 达 §1.1 分级目标 |

## 8. 结论与残余风险

**本版结论**：

1. 认证授权增量 P95 <10 ms ✅（进程内实测 + 回归锚点）；
2. 语音打断不回退 ✅（三层守卫 + 专项回归入 RingBot v3.9.1）；
3. 真机档位（图查询/召回/并发）⏸ 待环境具备（约束 C-1~C-4 已登记，执行清单 §7）。

**残余风险**：

- P-1/P-6/P-12 历史未闭环项须在真机档位复测后才能给出 P7-03 最终「达目标 P95」结论；
- 进程内微基准不覆盖 DB 会话获取与网络 RTT，真机认证链路（含 verify_principal 状态门禁）延迟另行测定；
- 真机压测执行依赖专用压测实例的运维排期。
