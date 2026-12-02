# ============================================================================
# OpenBase 多系统服务编排脚本（service-orchestrator.ps1）
#
# 功能：
#   1) start      ：一键启动全部服务（按依赖拓扑 + 端口预检 + 依赖健康检查）
#   2) startcheck ：一键启动 + 启动后自动全量检查（健康探活 + 深度业务端点检查）
#   3) checkall   ：仅执行全量检查（不启动，对已运行服务做深度体检）
#   4) monitor    ：实时健康检测，发现宕机自动重启（自愈）
#   5) status     ：查询全部服务状态（端口占用 / 健康 / PID）
#   6) stop       ：停止全部服务（按记录的 PID，逆拓扑）
#
# 服务/端口/依赖清单（单一事实源）：doc/design/OpenBase-多系统端口统筹方案-v1.0.0.md
#   8000 OpenBase（固定） | 8001 OpenLLM | 8010 OpenRAG | 8020 OpenMemory
#   8030 DPS | 5166 OpenBase 前端 | 5432 PG / 6333 Qdrant / 6380 Redis（公共基础设施）
#
# 前端端口分配约定（固定分配，启用 strictPort，禁止 Vite 自动递增）：
#   基础设施前端：从 5166 起依次向上（OpenBase=5166，后续 5167/5168...）
#   Agent 前端：从 5173 起依次向上（RingBot=5173，后续 5174/5175...）
#
# 用法示例：
#   .\scripts\service-orchestrator.ps1 -Action start
#   .\scripts\service-orchestrator.ps1 -Action startcheck        # 一键启动 + 全量检查
#   .\scripts\service-orchestrator.ps1 -Action checkall          # 仅全量检查
#   .\scripts\service-orchestrator.ps1 -Action start -Only openbase,frontend
#   .\scripts\service-orchestrator.ps1 -Action monitor -Interval 15 -MaxRestarts 3
#   .\scripts\service-orchestrator.ps1 -Action status
#   .\scripts\service-orchestrator.ps1 -Action stop
#   .\scripts\service-orchestrator.ps1 -Action start -ServiceLogRoot D:\tmp\svc-logs   # 覆盖服务日志采集根目录
#   .\scripts\service-orchestrator.ps1 -Action namecheck        # 采集文件命名实测（不改动任何服务）
#   .\scripts\service-orchestrator.ps1 -Action dbcheck           # 仅探测共享库主备（不启动任何服务）
#   .\scripts\service-orchestrator.ps1 -Action dbcheck -Json     # 机器可读输出（供脚本/流水线消费）
#   .\scripts\service-orchestrator.ps1 -Action start -DbMode standby   # 强制走备用库通道
#
# 共享库（PostgreSQL）启动期主备（P0，2026-10-25）：
#   - 每次 start/startcheck/monitor 前必探测主用；`-DbMode auto`（默认）异常自动切备用；
#     `-DbMode primary|standby|off` 可强制/关闭。备用以**子进程环境覆盖**生效，不改写 `.env`；
#     主备均不可达 ⇒ 拒绝启动（退出码 2）。探测/覆盖/耗时写 `doc/test/evidence/ops/`。
#
# 主备周期复检与公共设施探测（P1，2026-10-25）：
#   - monitor 每 ≥60s（可用 `-DbRecheckSec` 缩短）复检一次：主用恢复/失联只**提示**，
#     **不自动回切**运行中服务（避免连接池漂移），回切需重启编排；
#   - Redis/Qdrant/Neo4j/MinIO 同批探测，仅提示不阻断（PG 为唯一硬门禁），
#     端点取自 `.env.shared-infra`（`REDIS_HOST` / `QDRANT_HOST` / `NEO4J_HOST` / `MINIO_HOST`）。
#
# 数据面探针与四设施切换（2026-10-25，用户决策）：
#   - 判定升级为**数据面**（`scripts/infra_probe.py`，stdlib）：PG `select 1`、Redis `PING+DBSIZE`、
#     Qdrant `GET /collections`、Neo4j `RETURN 1`、MinIO `health/ready`；探针不可用时显式回落 TCP；
#   - **主用数据面不通即切备用**：PG 为硬门禁（双不可达 exit 2）；四设施切本机备用并 WARN；
#   - **数据面同步问题暂时挂起**：切备用后数据可能为空或落后，切换必然留痕告警；
#   - 备用端点：`127.0.0.1` + 各规范端口，可用 `OPENBASE_*_STANDBY_PORT` 覆盖。
#
# 每次启动前的数据面校验（2026-10-25）：
#   - **全量启动、单服务启动（-Only）、monitor 自愈重启**统一走 `Assert-ServiceDataPlane`；
#   - 按服务依赖校验（openbase/openllm=pg+redis、openrag=pg+qdrant、openmemory=pg+redis+qdrant+neo4j、
#     dps=pg、frontend 无依赖）；共享库（当前通道）不可用 ⇒ 拒绝该服务启动；其它设施 DOWN ⇒ WARN 不阻断；
#   - `-ProbeTtlSec`（默认 60s）内复用上次探测结果，过期则按服务依赖按需重探。
#
# 环境要求：Windows PowerShell 5+；各服务 Python 依赖已安装（各项目自有环境）
#
# 服务日志采集（C-6，消 G-2）：
#   start/monitor 启动子进程时，把每个服务的 stdout/stderr 重定向落盘到
#     <ServiceLogRoot>\<service>\<service>-YYYYMMDD.log      （stdout，纯文本流）
#     <ServiceLogRoot>\<service>\<service>-YYYYMMDD.err.log  （stderr，纯文本流）
#   默认 ServiceLogRoot = OpenBase\logs（与 openbase 侧 C-1 JSONL 落盘同根，
#   便于 C-7 聚合脚本一次扫描）。同日重复启动会把上一轮内容归档为
#   <service>-YYYYMMDD-HHmmss[.err].log，避免重定向覆盖历史输出。
#   仅改动「子进程输出去向」，不改启停/健康检查/拓扑语义。
#
# 命名对齐（R-384 / BL-147-04）：
#   四仓日志已于 v1.4.7 结构化（JSON Lines），故对声明了 JsonStream 的服务，
#   其**结构化流**采集文件改用 .jsonl 扩展名（其余流保持 .log）：
#     结构化流为 stdout 的仓（openrag）      → <svc>-YYYYMMDD.jsonl
#     结构化流为 stderr 的仓（dps/openllm/openmemory）→ <svc>-YYYYMMDD.err.jsonl
#   归档命名同步对齐为 <svc>-YYYYMMDD-HHmmss[.err].<ext>（时间戳置于 .err **之前**）：
#   旧形态 <svc>-YYYYMMDD.err-HHmmss.log 不匹配适配器白名单（会被日志中心漏读），已修正。
#   命名契约的**唯一判据** = openbase/modules/logs/repository.py::REPO_LOG_NAME_RE；
#   可用 `-Action namecheck` 做命名实测（见该动作说明）。
# ============================================================================

[CmdletBinding()]
param(
    [ValidateSet('start', 'startcheck', 'monitor', 'status', 'checkall', 'stop', 'namecheck', 'dbcheck')]
    [string]$Action = 'start',
    [string[]]$Only = @(),
    [int]$Interval = 15,
    [int]$HealthTimeout = 60,
    [int]$MaxRestarts = 3,
    # 沙箱/受限环境日志目录覆盖（默认 OpenBase\logs\service-orchestrator）
    [string]$LogRoot = '',
    # 服务子进程日志采集根目录覆盖（默认 OpenBase\logs，见 C-6）
    [string]$ServiceLogRoot = '',
    # 共享库（PostgreSQL）启动期主备策略：
    #   auto=探测主用，异常切备用（默认）；primary=强制主用；standby=强制备用；off=不探测（兼容旧行为）
    [ValidateSet('auto', 'primary', 'standby', 'off')]
    [string]$DbMode = 'auto',
    # 单端点探测超时（秒）
    # 2026-10-26 由 3s 调整为 10s（OBS02-OBS-01）：跨网主用库（192.168.0.151）实测
    # `select 1` 2.1s、Redis 2.5s、Qdrant 4.8s，3s 阈值在抖动时会把主用误判为不可用并
    # 切到备用库（备用库数据落后：api_keys 2 vs 17），表现为「登录成功但数据缺失/401」。
    [int]$DbProbeTimeoutSec = 10,
    # 仅 dbcheck：输出机器可读 JSON（供脚本/流水线消费，不打印人类摘要）
    [switch]$Json,
    # monitor 周期复检间隔（秒）；0 = 自动推算（不小于 60s），仅供联调缩短
    [int]$DbRecheckSec = 0,
    # 探测层级：auto=优先数据面（探针不可用时回落 TCP）；data=仅数据面；tcp=仅端口/握手
    [ValidateSet('auto', 'data', 'tcp')]
    [string]$ProbeLevel = 'auto',
    # 单服务启动前数据面校验的复用窗口（秒）：窗口内复用上次探测结果，过期则按需重探
    [int]$ProbeTtlSec = 60,
    # 服务解释器覆盖（exe 或目录）；不设则按候选链逐个 import 自检（见 Get-PythonCandidates）
    [string]$PythonHome = '',
    # P-01：启动后预热首屏链路（登录 + 首屏聚合/列表端点）；关闭用 -SkipWarmup
    [switch]$SkipWarmup
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if ($LogRoot) {
    $LogDir = $LogRoot
} else {
    $LogDir = Join-Path (Split-Path $PSScriptRoot -Parent) 'logs\service-orchestrator'
}
$PidFile = Join-Path $LogDir 'service-pids.json'
$LogFile = Join-Path $LogDir ("orchestrator-{0}.log" -f (Get-Date -Format 'yyyyMMdd'))
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

# C-6：服务子进程 stdout/stderr 采集根目录（默认 OpenBase\logs\<service>\）
if ($ServiceLogRoot) {
    $ServiceLogDir = $ServiceLogRoot
} else {
    $ServiceLogDir = Join-Path (Split-Path $PSScriptRoot -Parent) 'logs'
}
New-Item -ItemType Directory -Force -Path $ServiceLogDir | Out-Null

# ---------------------------------------------------------------------------
# 共享基础设施环境注入（.env.shared-infra：POSTGRES_URL/REDIS_URL → 服务进程继承）
# 使 openbase 等服务启动时连接共享 PG/Redis（demo_app init_database 真实建表/种子）
# ---------------------------------------------------------------------------
$SharedInfraFile = Join-Path (Split-Path $PSScriptRoot -Parent) '.env.shared-infra'
if (Test-Path $SharedInfraFile) {
    Get-Content $SharedInfraFile | ForEach-Object {
        if ($_ -match '^\s*([A-Z][A-Z0-9_]*)=(.*)\s*$') {
            $k = $Matches[1]
            $v = $Matches[2].Trim().Trim('"').Trim("'")
            if ($v -and -not [Environment]::GetEnvironmentVariable($k, 'Process')) {
                [Environment]::SetEnvironmentVariable($k, $v, 'Process')
            }
        }
    }
}

# ---------------------------------------------------------------------------
# 共享库（PostgreSQL）启动期探测与主备切换（P0，2026-10-25）
#
# 口径：
#   1) 配置文件（.env / .env.shared-infra）**保持主用地址不变**；备用仅在启动期以
#      **子进程环境变量覆盖**生效，不改写任何配置文件；主用恢复后重启即自动回主用。
#   2) 每次 start/startcheck/monitor 前**必探测**；`-Action dbcheck` 为只探测入口。
#   3) 探测判据：`pg_isready`（首选，含服务端握手）→ 不可用/失败回落 **TCP 连通**。
#   4) 失败策略：主备均不可达 ⇒ **不启动任何服务**（退出码 2），避免「半启动」。
#   5) 日志/证据：只记录主机、端口、判定与耗时；DSN **一律脱敏**（口令→***）。
# ---------------------------------------------------------------------------
$ProjectRoot = Split-Path $PSScriptRoot -Parent

function Test-TcpEndpoint {
    param([string]$TargetHost, [int]$TargetPort, [int]$TimeoutSec = 3)

    $startedAt = Get-Date
    if (-not $TargetHost -or $TargetPort -le 0) {
        return @{ Healthy = $false; Method = 'none'; LatencyMs = 0; Detail = 'invalid' }
    }
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $task = $client.ConnectAsync($TargetHost, $TargetPort)
        $completed = $task.Wait([TimeSpan]::FromSeconds($TimeoutSec))
        $connected = $completed -and $client.Connected
        $client.Close()
        # 区分「等待超时」与「连接被拒绝」：前者多为拥塞/冷启动，后者多为端口未监听。
        $detail = if ($connected) { 'ok' } elseif (-not $completed) { 'timeout' } else { 'refused' }
        return @{
            Healthy   = [bool]$connected
            Method    = 'tcp'
            LatencyMs = [int]((Get-Date) - $startedAt).TotalMilliseconds
            Detail    = $detail
        }
    } catch {
        $inner = $_.Exception
        while ($inner -and ($inner -is [System.Management.Automation.MethodInvocationException] -or $inner -is [System.AggregateException])) {
            if (-not $inner.InnerException) { break }
            $inner = $inner.InnerException
        }
        $detail = 'connect_failed'
        if ($inner -is [System.Net.Sockets.SocketException]) {
            if ($inner.SocketErrorCode -eq 'HostNotFound') { $detail = 'dns' }
            elseif ($inner.SocketErrorCode -eq 'ConnectionRefused') { $detail = 'refused' }
        }
        return @{
            Healthy   = $false
            Method    = 'tcp'
            LatencyMs = [int]((Get-Date) - $startedAt).TotalMilliseconds
            Detail    = $detail
        }
    }
}

function Test-PostgresEndpoint {
    param([string]$TargetHost, [int]$TargetPort, [int]$TimeoutSec = 3)

    $startedAt = Get-Date
    $pgIsReady = 'D:\PostgreSQL\17\bin\pg_isready.exe'
    if (Test-Path $pgIsReady) {
        try {
            & $pgIsReady -h $TargetHost -p $TargetPort -t $TimeoutSec *> $null
            $exitCode = $LASTEXITCODE
            return @{
                Healthy   = ($exitCode -eq 0)
                Method    = 'pg_isready'
                LatencyMs = [int]((Get-Date) - $startedAt).TotalMilliseconds
            }
        } catch {
            # 回落 TCP 探测（pg_isready 缺失/异常不作为不可达依据）
        }
    }
    if (-not $TargetHost) {
        return @{ Healthy = $false; Method = 'none'; LatencyMs = 0 }
    }
    return (Test-TcpEndpoint -TargetHost $TargetHost -TargetPort $TargetPort -TimeoutSec $TimeoutSec)
}

function Get-EnvFileValue {
    param([string]$Path, [string]$Key)
    if (-not (Test-Path $Path)) { return '' }
    # 显式 UTF-8 读取：PS 5.1 的 Get-Content 默认按 ANSI 解码，
    # 遇含中文注释的 .env 会出现行错位/乱码（实测 OpenLLM .env 行号偏移）。
    try {
        $lines = [System.IO.File]::ReadAllLines($Path, [System.Text.Encoding]::UTF8)
    } catch {
        return ''
    }
    $prefix = $Key + '='
    foreach ($line in $lines) {
        $trimmed = $line.Trim()
        if ($trimmed.StartsWith($prefix, [System.StringComparison]::Ordinal)) {
            return $trimmed.Substring($prefix.Length).Trim().Trim('"').Trim("'")
        }
    }
    return ''
}

function Set-UrlHostPort {
    param([string]$Url, [string]$TargetHost, [int]$TargetPort)
    if (-not $Url) { return $Url }
    return [regex]::Replace($Url, '@[^/:@]+:\d+', ("@{0}:{1}" -f $TargetHost, $TargetPort))
}

function Hide-DsnSecret {
    param([string]$Value)
    if (-not $Value) { return '' }
    # 覆盖 user:pass@ 与空用户名 :pass@ 两种写法（Redis 常用后者），并兜底掩码 password/pwd 参数。
    $masked = $Value -replace '://([^:@/]*):[^@]*@', '://$1:***@'
    return ($masked -replace '(?i)(password|pwd)=([^;&\s]+)', '$1=***')
}

$script:DbResolution = @{
    Ok            = $true
    RequestedMode = $DbMode
    Mode          = 'off'
    Reason        = '未探测（当前动作不探测基础设施）'
    Primary       = @{}
    Standby       = @{}
}
$script:DbOverrides = @{}
$script:DbAppliedEndpoints = @{}
$script:InfraTargets = [ordered]@{}
$script:InfraStatus = [ordered]@{}

# ---------------------------------------------------------------------------
# 数据面探针基础设施（2026-10-25）
#
# 编排侧只做三件事：组装 spec（**不含明文口令**，只给环境变量名）→ 调 stdlib 探针脚本 →
# 读回每个目标的判定。脚本/解释器不可用时显式降级为 TCP（写入 degraded，不静默）。
# ---------------------------------------------------------------------------
$script:ProbeScript = Join-Path $ProjectRoot 'scripts\infra_probe.py'
$script:ProbeResults = @{}
$script:ProbeStamps = @{}
$script:ProbeMode = 'tcp'
$script:ProbeNotes = @()
$script:InfraSwitched = @()
$script:InfraApplied = @{}
$script:InfraStatus = [ordered]@{}

function Get-ProbePython {
    $candidates = @()
    if ($env:OPENBASE_PROBE_PYTHON) { $candidates += $env:OPENBASE_PROBE_PYTHON }
    $candidates += (Join-Path $ProjectRoot '.venv\shim\python.exe')
    $candidates += 'D:\PostgreSQL\17\pgAdmin 4\python\python.exe'
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path $candidate)) { return $candidate }
    }
    $command = Get-Command python -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    return ''
}

# 公共设施端点：主用取进程环境（.env.shared-infra 已注入），备用=本机 + 各规范端口
function Get-InfraTargets {
    $standbyHost = if ($env:OPENBASE_INFRA_STANDBY_HOST) { $env:OPENBASE_INFRA_STANDBY_HOST } else { '127.0.0.1' }
    $redisPort = if ($env:OPENBASE_REDIS_STANDBY_PORT) { [int]$env:OPENBASE_REDIS_STANDBY_PORT } else { 6380 }
    $qdrantPort = if ($env:OPENBASE_QDRANT_STANDBY_PORT) { [int]$env:OPENBASE_QDRANT_STANDBY_PORT } else { 6333 }
    $qdrantGrpcPort = if ($env:OPENBASE_QDRANT_STANDBY_GRPC_PORT) { [int]$env:OPENBASE_QDRANT_STANDBY_GRPC_PORT } else { 6334 }
    $neo4jHttpPort = if ($env:NEO4J_HTTP_PORT) { [int]$env:NEO4J_HTTP_PORT } else { 7474 }
    $neo4jBoltPort = if ($env:NEO4J_BOLT_PORT) { [int]$env:NEO4J_BOLT_PORT } else { 7687 }
    $neo4jStandbyHttp = if ($env:OPENBASE_NEO4J_STANDBY_HTTP_PORT) { [int]$env:OPENBASE_NEO4J_STANDBY_HTTP_PORT } else { 7474 }
    $neo4jStandbyBolt = if ($env:OPENBASE_NEO4J_STANDBY_BOLT_PORT) { [int]$env:OPENBASE_NEO4J_STANDBY_BOLT_PORT } else { 7687 }
    $minioPort = if ($env:OPENBASE_MINIO_STANDBY_PORT) { [int]$env:OPENBASE_MINIO_STANDBY_PORT } else { 9000 }

    $candidates = [ordered]@{
        redis  = @{
            Primary  = @{ Host = $env:REDIS_HOST; Port = if ($env:REDIS_PORT) { [int]$env:REDIS_PORT } else { 6380 } }
            Standby  = @{ Host = $standbyHost; Port = $redisPort }
            GrpcPort = 0; HttpPort = 0; StandbyHttpPort = 0
        }
        qdrant = @{
            Primary  = @{ Host = $env:QDRANT_HOST; Port = if ($env:QDRANT_PORT) { [int]$env:QDRANT_PORT } else { 6333 } }
            Standby  = @{ Host = $standbyHost; Port = $qdrantPort }
            GrpcPort = $qdrantGrpcPort; HttpPort = 0; StandbyHttpPort = 0
        }
        neo4j  = @{
            Primary  = @{ Host = $env:NEO4J_HOST; Port = $neo4jBoltPort }
            Standby  = @{ Host = $standbyHost; Port = $neo4jStandbyBolt }
            GrpcPort = 0; HttpPort = $neo4jHttpPort; StandbyHttpPort = $neo4jStandbyHttp
        }
        minio  = @{
            Primary  = @{ Host = $env:MINIO_HOST; Port = if ($env:MINIO_PORT) { [int]$env:MINIO_PORT } else { 9000 } }
            Standby  = @{ Host = $standbyHost; Port = $minioPort }
            GrpcPort = 0; HttpPort = 0; StandbyHttpPort = 0
        }
    }
    $result = [ordered]@{}
    foreach ($name in $candidates.Keys) {
        if ($candidates[$name].Primary.Host) { $result[$name] = $candidates[$name] }
    }
    return $result
}

function New-InfraProbeSpec {
    param(
        [string]$PgPrimaryHost,
        [int]$PgPrimaryPort,
        [string]$PgStandbyHost,
        [int]$PgStandbyPort,
        [hashtable]$Endpoints,
        # 需要纳管进 spec 的设施（默认四类；单服务校验只取该服务依赖的子集）
        [string[]]$Include = @('redis', 'qdrant', 'neo4j', 'minio')
    )

    $targets = [ordered]@{
        pg = [ordered]@{
            primary = @{ host = $PgPrimaryHost; port = $PgPrimaryPort; user_env = 'POSTGRES_USER'; password_env = 'POSTGRES_PASSWORD'; database_env = 'POSTGRES_DB' }
            standby = @{ host = $PgStandbyHost; port = $PgStandbyPort; user_env = 'POSTGRES_USER'; password_env = 'POSTGRES_PASSWORD'; database_env = 'POSTGRES_DB' }
        }
    }
    foreach ($name in $Include) {
        $entry = $Endpoints[$name]
        if (-not $entry) { continue }
        $sides = [ordered]@{}
        foreach ($side in @('Primary', 'Standby')) {
            $endpoint = $entry[$side]
            if (-not $endpoint -or -not $endpoint.Host) { continue }
            $sideKey = $side.ToLower()
            if ($name -eq 'redis') {
                # 缺少口令时不猜：该目标回落 TCP，并在证据里留 degraded 说明
                if (-not $env:REDIS_PASSWORD) {
                    $script:ProbeNotes += ("redis.{0}: 缺少 REDIS_PASSWORD，该目标回落 TCP" -f $sideKey)
                    continue
                }
                $sides[$sideKey] = @{ host = $endpoint.Host; port = $endpoint.Port; password_env = 'REDIS_PASSWORD' }
            } elseif ($name -eq 'qdrant') {
                $item = @{ url = ("http://{0}:{1}" -f $endpoint.Host, $endpoint.Port) }
                if ($env:QDRANT_API_KEY) { $item['api_key_env'] = 'QDRANT_API_KEY' }
                $sides[$sideKey] = $item
            } elseif ($name -eq 'neo4j') {
                if (-not $env:NEO4J_PASSWORD) {
                    $script:ProbeNotes += ("neo4j.{0}: 缺少 NEO4J_PASSWORD，该目标回落 TCP" -f $sideKey)
                    continue
                }
                $httpPort = if ($side -eq 'Primary') { $entry.HttpPort } else { $entry.StandbyHttpPort }
                $sides[$sideKey] = @{ host = $endpoint.Host; http_port = $httpPort; user_env = 'NEO4J_USER'; password_env = 'NEO4J_PASSWORD' }
            } else {
                $sides[$sideKey] = @{ host = $endpoint.Host; port = $endpoint.Port }
            }
        }
        if ($sides.Count -gt 0) { $targets[$name] = $sides }
    }
    return [ordered]@{
        timeout_sec = $DbProbeTimeoutSec
        psql        = 'D:\PostgreSQL\17\bin\psql.exe'
        targets     = $targets
    }
}

function Invoke-DataPlaneProbe {
    param($Spec)

    if ($ProbeLevel -eq 'tcp') { return $null }
    if (-not (Test-Path $script:ProbeScript)) {
        $script:ProbeNotes += '探针脚本缺失，回落 TCP'
        return $null
    }
    $python = Get-ProbePython
    if (-not $python) {
        $script:ProbeNotes += '未找到 Python 解释器，回落 TCP'
        return $null
    }

    $tempRoot = [System.IO.Path]::GetTempPath()
    $token = [guid]::NewGuid().ToString('N')
    $specPath = Join-Path $tempRoot ("openbase-probe-{0}.spec.json" -f $token)
    $outPath = Join-Path $tempRoot ("openbase-probe-{0}.out.json" -f $token)
    try {
        ($Spec | ConvertTo-Json -Depth 8) | Set-Content -LiteralPath $specPath -Encoding UTF8
        & $python -S -B $script:ProbeScript --spec $specPath --out $outPath *> $null
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path $outPath)) {
            $script:ProbeNotes += ("探针执行失败（退出码 {0}），回落 TCP" -f $LASTEXITCODE)
            return $null
        }
        $payload = Get-Content -LiteralPath $outPath -Raw -Encoding UTF8 | ConvertFrom-Json
        $results = @{}
        foreach ($property in $payload.targets.PSObject.Properties) {
            $value = $property.Value
            $results[$property.Name] = @{
                Ok        = [bool]$value.ok
                Layer     = [string]$value.layer
                LatencyMs = [int]$value.latency_ms
                Detail    = [string]$value.detail
                Extra     = $value.extra
            }
        }
        # 合并结果（支持分批探测：monitor 只探 PG 时不得冲掉四设施结果）
        $probeAt = Get-Date
        foreach ($key in $results.Keys) {
            $script:ProbeResults[$key] = $results[$key]
            $script:ProbeStamps[$key] = $probeAt
        }
        if ($payload.probe_mode) { $script:ProbeMode = [string]$payload.probe_mode }
        foreach ($note in @($payload.degraded)) {
            if ($note) { $script:ProbeNotes += [string]$note }
        }
        return $payload
    } catch {
        $script:ProbeNotes += ("探针异常：{0}，回落 TCP" -f $_.Exception.Message)
        return $null
    } finally {
        Remove-Item -LiteralPath $specPath, $outPath -ErrorAction SilentlyContinue
    }
}

function Get-TargetHealth {
    param([string]$Key, [string]$TargetHost, [int]$TargetPort, [switch]$Postgres)

    $result = $script:ProbeResults[$Key]
    if ($result) {
        if ($result.Ok) {
            return @{ Healthy = $true; Method = 'data-plane'; LatencyMs = $result.LatencyMs; Detail = $result.Detail }
        }
        if ($result.Layer -eq 'data-plane') {
            # 数据面明确失败：不再回落（避免把「能握手但不可用」判成健康）
            return @{ Healthy = $false; Method = 'data-plane'; LatencyMs = $result.LatencyMs; Detail = $result.Detail }
        }
    }
    if ($ProbeLevel -eq 'data') {
        return @{ Healthy = $false; Method = 'data-plane'; LatencyMs = 0; Detail = '数据面探针不可用（-ProbeLevel data）' }
    }
    if ($Postgres) {
        return (Test-PostgresEndpoint -TargetHost $TargetHost -TargetPort $TargetPort -TimeoutSec $DbProbeTimeoutSec)
    }
    return (Test-TcpEndpoint -TargetHost $TargetHost -TargetPort $TargetPort -TimeoutSec $DbProbeTimeoutSec)
}

# 服务 → 基础设施依赖（单服务启动前按此校验；无依赖的服务不校验）
function Get-ServiceInfraDeps {
    param([hashtable]$Svc)

    $map = @{
        openbase   = @('pg', 'redis')
        dps        = @('pg')
        openllm    = @('pg', 'redis')
        openrag    = @('pg', 'qdrant')
        openmemory = @('pg', 'redis', 'qdrant', 'neo4j')
        'openmemory-graph-worker' = @('pg', 'neo4j')
        frontend   = @()
    }
    $name = [string]$Svc.Name
    if ($map.ContainsKey($name)) { return @($map[$name]) }
    return @()
}

# 按需刷新数据面探测（窗口内复用；monitor 自愈重启前也会走这里）
function Update-DataPlaneProbe {
    param([string[]]$Needed = @('pg'))

    if ($DbMode -eq 'off') { return }
    if (-not $script:DbPrimaryEndpoint -or -not $script:DbStandbyEndpoint) { return }

    $stale = @()
    foreach ($name in $Needed) {
        $keys = if ($name -eq 'pg') {
            @('pg.primary', 'pg.standby')
        } else {
            @(("{0}.primary" -f $name), ("{0}.standby" -f $name))
        }
        foreach ($key in $keys) {
            $stamp = $script:ProbeStamps[$key]
            if (-not $stamp -or ((Get-Date) - $stamp).TotalSeconds -ge $ProbeTtlSec) {
                $stale += $name
                break
            }
        }
    }
    if ($stale.Count -eq 0) { return }

    $include = @($Needed | Where-Object { $_ -ne 'pg' } | Select-Object -Unique)
    $spec = New-InfraProbeSpec -PgPrimaryHost $script:DbPrimaryEndpoint.Host -PgPrimaryPort $script:DbPrimaryEndpoint.Port `
        -PgStandbyHost $script:DbStandbyEndpoint.Host -PgStandbyPort $script:DbStandbyEndpoint.Port `
        -Endpoints $script:InfraTargets -Include $include
    Invoke-DataPlaneProbe -Spec $spec | Out-Null
}

# 单服务启动前的数据面校验：共享库不可用 → 拒绝该服务；其它设施不可用 → WARN 但不阻断
function Assert-ServiceDataPlane {
    param([hashtable]$Svc)

    if ($DbMode -eq 'off') { return $true }
    $deps = Get-ServiceInfraDeps -Svc $Svc
    if ($deps.Count -eq 0) { return $true }

    Update-DataPlaneProbe -Needed $deps

    $parts = @()
    $pgBlocked = $false
    foreach ($name in $deps) {
        if ($name -eq 'pg') {
            $channel = if ($script:DbResolution.Mode -eq 'standby') { 'standby' } else { 'primary' }
            $endpoint = if ($channel -eq 'standby') { $script:DbStandbyEndpoint } else { $script:DbPrimaryEndpoint }
            $health = Get-TargetHealth -Key ("pg.{0}" -f $channel) -TargetHost $endpoint.Host `
                -TargetPort $endpoint.Port -Postgres
            if ($health.Healthy) {
                $parts += ("pg=ok({0},{1})" -f $channel, $health.Method)
            } else {
                $parts += ("pg=DOWN({0})" -f $channel)
                $pgBlocked = $true
            }
            continue
        }
        $item = $script:InfraStatus[$name]
        if (-not $item) { $parts += ("{0}=n/a" -f $name); continue }
        if ($item.Healthy) {
            $state = if ($item.Switched) { 'ok(备用)' } else { 'ok' }
            $parts += ("{0}={1}" -f $name, $state)
        } else {
            $parts += ("{0}=DOWN" -f $name)
            Write-Log 'WARN' ("{0} 启动前数据面校验：{1} 不可达（不阻断该服务启动，功能可能降级）" -f $Svc.Name, $name)
        }
    }

    if ($pgBlocked) {
        Write-Log 'ERROR' ("{0} 启动前数据面校验失败：当前通道共享库不可用，拒绝启动该服务（{1}）" -f `
                $Svc.Name, ($parts -join ' / '))
        return $false
    }
    Write-Log 'INFO' ("{0} 启动前数据面校验：{1}" -f $Svc.Name, ($parts -join ' / '))
    return $true
}

# 主用不可用 → 把该设施指向本机备用（进程环境覆盖，子进程继承；不改写任何 .env）
function Set-InfraStandbyOverrides {
    param([string]$Name, $Entry)

    $standbyHost = $Entry.Standby.Host
    $standbyPort = [int]$Entry.Standby.Port
    $applied = @()
    if ($Name -eq 'redis') {
        $env:REDIS_HOST = $standbyHost
        $env:REDIS_PORT = [string]$standbyPort
        $applied += @('REDIS_HOST', 'REDIS_PORT')
        if ($env:REDIS_URL) {
            $env:REDIS_URL = Set-UrlHostPort -Url $env:REDIS_URL -TargetHost $standbyHost -TargetPort $standbyPort
            $applied += 'REDIS_URL'
        }
        if ($env:OPENBASE_REDIS_URL) {
            $env:OPENBASE_REDIS_URL = Set-UrlHostPort -Url $env:OPENBASE_REDIS_URL -TargetHost $standbyHost -TargetPort $standbyPort
            $applied += 'OPENBASE_REDIS_URL'
        }
        if ($env:OPENMEMORY_CACHE__HOST) {
            $env:OPENMEMORY_CACHE__HOST = $standbyHost
            $env:OPENMEMORY_CACHE__PORT = [string]$standbyPort
            $applied += @('OPENMEMORY_CACHE__HOST', 'OPENMEMORY_CACHE__PORT')
        }
        if ($env:OPENRAG_REDIS_URL -and $env:OPENRAG_REDIS_ENABLED -eq 'true') {
            $env:OPENRAG_REDIS_URL = Set-UrlHostPort -Url $env:OPENRAG_REDIS_URL -TargetHost $standbyHost -TargetPort $standbyPort
            $applied += 'OPENRAG_REDIS_URL'
        }
    } elseif ($Name -eq 'qdrant') {
        $grpcPort = if ($Entry.GrpcPort) { [int]$Entry.GrpcPort } else { 6334 }
        $env:QDRANT_HOST = $standbyHost
        $env:QDRANT_PORT = [string]$standbyPort
        $env:QDRANT_GRPC_PORT = [string]$grpcPort
        $env:QDRANT_URL = ("http://{0}:{1}" -f $standbyHost, $standbyPort)
        $env:OPENRAG_QDRANT_URL = $env:QDRANT_URL
        $env:OPENRAG_QDRANT_GRPC_URL = ("{0}:{1}" -f $standbyHost, $grpcPort)
        $applied += @('QDRANT_HOST', 'QDRANT_PORT', 'QDRANT_GRPC_PORT', 'QDRANT_URL', 'OPENRAG_QDRANT_URL', 'OPENRAG_QDRANT_GRPC_URL')
        if ($env:OPENMEMORY_VECTOR__HOST) {
            $env:OPENMEMORY_VECTOR__HOST = $standbyHost
            $env:OPENMEMORY_VECTOR__PORT = [string]$standbyPort
            $applied += @('OPENMEMORY_VECTOR__HOST', 'OPENMEMORY_VECTOR__PORT')
        }
    } elseif ($Name -eq 'neo4j') {
        $env:NEO4J_HOST = $standbyHost
        $env:NEO4J_BOLT_PORT = [string]$standbyPort
        $env:NEO4J_URI = ("bolt://{0}:{1}" -f $standbyHost, $standbyPort)
        $applied += @('NEO4J_HOST', 'NEO4J_BOLT_PORT', 'NEO4J_URI')
        if ($env:OPENMEMORY_GRAPH__URI) {
            $env:OPENMEMORY_GRAPH__URI = $env:NEO4J_URI
            $applied += 'OPENMEMORY_GRAPH__URI'
        }
    } elseif ($Name -eq 'minio') {
        $env:MINIO_HOST = $standbyHost
        $env:MINIO_PORT = [string]$standbyPort
        $env:MINIO_ENDPOINT = ("http://{0}:{1}" -f $standbyHost, $standbyPort)
        $applied += @('MINIO_HOST', 'MINIO_PORT', 'MINIO_ENDPOINT')
    }
    return @($applied)
}

function Invoke-InfraProbe {
    $status = [ordered]@{}
    foreach ($name in $script:InfraTargets.Keys) {
        $entry = $script:InfraTargets[$name]
        $primary = Get-TargetHealth -Key ("{0}.primary" -f $name) -TargetHost $entry.Primary.Host -TargetPort $entry.Primary.Port
        $standby = Get-TargetHealth -Key ("{0}.standby" -f $name) -TargetHost $entry.Standby.Host -TargetPort $entry.Standby.Port

        $switched = $false
        if (-not $primary.Healthy -and $standby.Healthy) {
            $applied = Set-InfraStandbyOverrides -Name $name -Entry $entry
            $script:InfraSwitched += $name
            $script:InfraApplied[$name] = @($applied)
            $switched = $true
        }

        $status[$name] = @{
            Host           = if ($switched) { $entry.Standby.Host } else { $entry.Primary.Host }
            Port           = if ($switched) { $entry.Standby.Port } else { $entry.Primary.Port }
            Healthy        = if ($switched) { [bool]$standby.Healthy } else { [bool]$primary.Healthy }
            Layer          = if ($switched) { $standby.Method } else { $primary.Method }
            LatencyMs      = if ($switched) { $standby.LatencyMs } else { $primary.LatencyMs }
            Detail         = if ($switched) { '主用不可用，已切备用' } else { $primary.Detail }
            Switched       = $switched
            PrimaryHealthy = [bool]$primary.Healthy
            StandbyHealthy = [bool]$standby.Healthy
        }
    }
    $script:InfraStatus = $status
    return $status
}

function Get-InfraSummary {
    if ($script:InfraStatus.Count -eq 0) { return '' }
    $parts = foreach ($name in $script:InfraStatus.Keys) {
        $item = $script:InfraStatus[$name]
        $state = if ($item.Healthy) { if ($item.Switched) { 'ok(备用)' } else { 'ok' } } else { 'DOWN' }
        ("{0}={1}:{2} {3}[{4}]" -f $name, $item.Host, $item.Port, $state, $item.Layer)
    }
    return ('公共设施探测（{0}）：' -f $script:ProbeMode) + ($parts -join ' / ')
}

function Get-InfraDownNames {
    return @($script:InfraStatus.Keys | Where-Object { -not $script:InfraStatus[$_].Healthy })
}

# 仅在需要门禁/报告的动作上探测：status/stop/checkall/namecheck 不做探测（避免无谓等待）
if ($DbMode -ne 'off' -and $Action -in @('start', 'startcheck', 'monitor', 'dbcheck')) {
    $primaryHost = $env:POSTGRES_HOST
    $primaryPort = if ($env:POSTGRES_PORT) { [int]$env:POSTGRES_PORT } else { 5432 }
    if (-not $primaryHost -and $env:POSTGRES_URL) {
        $match = [regex]::Match($env:POSTGRES_URL, '@([^/:@]+):(\d+)/')
        if ($match.Success) {
            $primaryHost = $match.Groups[1].Value
            $primaryPort = [int]$match.Groups[2].Value
        }
    }
    $standbyHost = if ($env:OPENBASE_PG_STANDBY_HOST) { $env:OPENBASE_PG_STANDBY_HOST } else { '127.0.0.1' }
    # 备用端口默认 5432（PG 规范端口）；不沿用主用端口，避免主用自定义端口时误指向
    $standbyPort = if ($env:OPENBASE_PG_STANDBY_PORT) { [int]$env:OPENBASE_PG_STANDBY_PORT } else { 5432 }

    # 捕获两侧端点：切备用后 $env:POSTGRES_* 已被改写，周期复检必须用初始快照
    $script:DbPrimaryEndpoint = @{ Host = $primaryHost; Port = $primaryPort }
    $script:DbStandbyEndpoint = @{ Host = $standbyHost; Port = $standbyPort }
    $script:InfraTargets = Get-InfraTargets

    # 一次数据面探测覆盖 5 类 × 主备两端；脚本不可用时自动回落 TCP（证据含 degraded）
    $probeSpec = New-InfraProbeSpec -PgPrimaryHost $primaryHost -PgPrimaryPort $primaryPort `
        -PgStandbyHost $standbyHost -PgStandbyPort $standbyPort -Endpoints $script:InfraTargets
    Invoke-DataPlaneProbe -Spec $probeSpec | Out-Null

    $primaryProbe = if ($primaryHost) {
        Get-TargetHealth -Key 'pg.primary' -TargetHost $primaryHost -TargetPort $primaryPort -Postgres
    } else {
        @{ Healthy = $false; Method = 'none'; LatencyMs = 0; Detail = '未配置主机' }
    }
    $standbyProbe = Get-TargetHealth -Key 'pg.standby' -TargetHost $standbyHost -TargetPort $standbyPort -Postgres

    $resolvedMode = $null
    $reason = ''
    switch ($DbMode) {
        'primary' {
            $resolvedMode = if ($primaryProbe.Healthy) { 'primary' } else { '' }
            $reason = '强制主用（-DbMode primary）'
        }
        'standby' {
            $resolvedMode = if ($standbyProbe.Healthy) { 'standby' } else { '' }
            $reason = '强制备用（-DbMode standby）'
        }
        default {
            if ($primaryProbe.Healthy) {
                $resolvedMode = 'primary'
                $reason = '主用可达'
            } elseif ($standbyProbe.Healthy) {
                $resolvedMode = 'standby'
                $reason = '主用不可达，切备用'
            } else {
                $resolvedMode = ''
                $reason = '主备均不可达'
            }
        }
    }

    if (-not $resolvedMode) {
        $script:DbResolution = @{
            Ok            = $false
            RequestedMode = $DbMode
            Mode          = 'unavailable'
            Reason        = $reason
            Primary       = @{ Host = $primaryHost; Port = $primaryPort } + $primaryProbe
            Standby       = @{ Host = $standbyHost; Port = $standbyPort } + $standbyProbe
        }
    } else {
        $script:DbResolution = @{
            Ok            = $true
            RequestedMode = $DbMode
            Mode          = $resolvedMode
            Reason        = $reason
            Primary       = @{ Host = $primaryHost; Port = $primaryPort } + $primaryProbe
            Standby       = @{ Host = $standbyHost; Port = $standbyPort } + $standbyProbe
        }

        if ($resolvedMode -eq 'standby') {
            # 共享键：OpenBase（POSTGRES_URL）与 DPS（定义期读取 $env:POSTGRES_URL）随之切换
            $standbyUrl = if ($env:OPENBASE_PG_STANDBY_URL) {
                $env:OPENBASE_PG_STANDBY_URL
            } else {
                Set-UrlHostPort -Url $env:POSTGRES_URL -TargetHost $standbyHost -TargetPort $standbyPort
            }
            $env:POSTGRES_HOST = $standbyHost
            $env:POSTGRES_PORT = [string]$standbyPort
            if ($standbyUrl) { $env:POSTGRES_URL = $standbyUrl }

            # OpenBase 若在 .env 显式声明 OPENBASE_DB_URL，同等替换（settings 优先级最高）
            $openbaseDbUrl = Get-EnvFileValue -Path (Join-Path $ProjectRoot '.env') -Key 'OPENBASE_DB_URL'
            if ($openbaseDbUrl) {
                $env:OPENBASE_DB_URL = Set-UrlHostPort -Url $openbaseDbUrl -TargetHost $standbyHost -TargetPort $standbyPort
            }

            # 各仓自有 .env 的数据库键（保留各自 scheme/凭据/库名，仅替换主机端口）
            $openllmDbUrl = Get-EnvFileValue -Path 'D:\Trae CN\myproject\Dev\OpenLLM\backend\.env' -Key 'DATABASE_URL'
            $openragDbUrl = Get-EnvFileValue -Path 'D:\Trae CN\myproject\Dev\OpenRAG\.env' -Key 'OPENRAG_DATABASE_URL'
            $script:DbOverrides = @{
                openllm    = @{ DATABASE_URL = (Set-UrlHostPort -Url $openllmDbUrl -TargetHost $standbyHost -TargetPort $standbyPort) }
                openrag    = @{ OPENRAG_DATABASE_URL = (Set-UrlHostPort -Url $openragDbUrl -TargetHost $standbyHost -TargetPort $standbyPort) }
                openmemory = @{ OPENMEMORY_DB__HOST = $standbyHost; OPENMEMORY_DB__PORT = [string]$standbyPort }
            }
            $script:DbAppliedEndpoints = @{
                openbase   = (Hide-DsnSecret $env:POSTGRES_URL)
                dps        = (Hide-DsnSecret $env:POSTGRES_URL)
                openllm    = (Hide-DsnSecret $script:DbOverrides.openllm.DATABASE_URL)
                openrag    = (Hide-DsnSecret $script:DbOverrides.openrag.OPENRAG_DATABASE_URL)
                openmemory = ("{0}:{1}" -f $standbyHost, $standbyPort)
            }
        }
    }

    # -----------------------------------------------------------------------
    # 四设施：主用数据面不通 ⇒ 切备用（用户决策 2026-10-25）
    #
    # 口径：
    #   1) 只对**有消费方**的设施做覆盖（redis/qdrant/neo4j/minio 的共享键 + 各仓自有键）；
    #   2) 数据面同步问题**暂时挂起**：备用数据可能为空或落后，切换必须 WARN 留痕；
    #   3) 不参与启动门禁（PG 是唯一硬门禁），但切换后仍不可用则保留 DOWN 状态供 dbcheck 呈现。
    # -----------------------------------------------------------------------
    if ($Action -in @('start', 'startcheck', 'monitor', 'dbcheck')) {
        Invoke-InfraProbe | Out-Null
    }
}

$script:DbMonitorState = @{ LastMode = $script:DbResolution.Mode; LastNotice = '' }

# ---------------------------------------------------------------------------
# 服务定义表（名称/端口/启动命令/健康检查候选端点/依赖/依赖类型）
# DepType: hard=依赖未健康则不启动；soft=依赖未健康仅告警（OpenBase 上游软依赖）
# ---------------------------------------------------------------------------
$services = @(
    @{
        Name    = 'openllm'
        Port    = 8001
        # 全服务统一脱离会话启动（WMI）：Start-Process 的子进程随启动它的
        # 终端/编排会话结束被回收（实测 openbase 起好后立即消失），因此不再按服务区分。
        Detach  = $true
        # 冷启动（首次导入 torch/transformers 等）实测 193s（2026-11-06 全生命周期走查样本），
        # 原 180s 窗口会在服务实际就绪前先报「启动超时」→ 上调至 300s（2026-11-07）。
        HealthWait = 300
        Cwd     = 'D:\Trae CN\myproject\Dev\OpenLLM\backend'
        Command = 'python'
        Args    = @('-m', 'uvicorn', 'main:app', '--host', '127.0.0.1', '--port', '8001')
        # DPS 目标系统**租户/组织码值互译表**（`CR-148-029`）：DPS 以
        # `dps-org-001`/`dps-tenant-001` 作为**独立联调演示码空间**（`DPS-S5` §Q-DPS-7，
        # 有意与 OpenBase `tenants.code` 空间隔离并做碰撞防护）→ 本仓 → DPS **直连路径**
        # 必须桥接码值；否则 DPS 侧 403「组织不存在」→ 画像段恒降级
        # （`segment_tokens.profile=0`，实测 2026-09-26）。取值与本仓
        # `OPENBASE_DPS_ORG_MAP`/`OPENBASE_DPS_TENANT_MAP` 对齐（同一联调口径）。
        Env     = @{
            PORT = '8001'
            PYTHONDONTWRITEBYTECODE = '1'
            DPS_ORG_CODE_MAP = '{"org-1":"dps-org-001","11111111-1111-1111-1111-111111111111":"dps-org-001"}'
            DPS_TENANT_CODE_MAP = '{"tenant-1":"dps-tenant-001"}'
        }
        Health  = @('http://127.0.0.1:8001/health', 'http://127.0.0.1:8001/api/v1/system/health')
        Depends = @()
        DepType = 'hard'
        # R-384/BL-147-04：JSON Lines 走 stderr（JsonLineFormatter → StreamHandler()）→ .err.jsonl
        JsonStream = 'stderr'
        Desc    = 'OpenLLM 大模型网关'
        Checks  = @(
            @{ Name = '健康检查';      Method = 'GET'; Path = '/health';              Expect = 200 }
            @{ Name = 'API 状态';     Method = 'GET'; Path = '/api/v1/status';       Expect = 200 }
            # 开源模型列表需 JWT 鉴权，未带 token 返回 401 属正常（端点存在 + 门禁生效）
            @{ Name = '开源模型列表(401=门禁)'; Method = 'GET'; Path = '/api/v1/open-models'; Expect = 401 }
        )
    },
    @{
        Name    = 'openrag'
        Port    = 8010
        Detach  = $true
        # 冷启动实测 >60s（加载嵌入/索引组件），健康等待放宽到 180s
        HealthWait = 180
        Cwd     = 'D:\Trae CN\myproject\Dev\OpenRAG'
        Command = 'python'
        Args    = @('-m', 'uvicorn', 'openrag.main:app', '--app-dir', 'src', '--host', '127.0.0.1', '--port', '8010')
        # PYTHONDONTWRITEBYTECODE 绕过沙箱禁止写 __pycache__ 的限制（与 DPS 一致）
        # R-384/BL-147-05 修复（DEF-BE-147-002）：① 开启 JSONL（否则请求日志为 structlog
        # 控制台文本，日志中心看不到「应用日志行」）② 声明受信代理来源，使入站
        # X-Request-Id 走「受信透传复用」分支（否则忽略并本地重生成 → 跨系统串联断链）。
        Env     = @{
            OPENRAG_API_PORT = '8010'
            PYTHONDONTWRITEBYTECODE = '1'
            OPENRAG_LOG_JSON = 'true'
            # 注意：该字段为 list[str]，pydantic-settings 会在 field_validator 之前先按 JSON 解码
            # EnvSettingsSource 的值 → **必须传 JSON 数组形态**；传逗号分隔串会导致
            # SettingsError（首轮实测：OpenRAG 启动即崩、rag-proxy 全 502）。
            #
            # 【受信来源补齐：openbase-orchestrator】OpenLLM 以「真实契约」直连 OpenRAG
            # （OPENRAG_BASE_URL=http://127.0.0.1:8010，B 通道编排出站统一来源
            # = openbase-orchestrator，见 OpenLLM app/identity/outbound.py）；
            # 而 OpenRAG 的 M2 角色守卫按**方法**分类（POST=写），检索端点
            # `POST /api/v1/collections/{id}/query/retrieve` 因此被判「匿名写」→
            # 403 PERM_SERVICE_KEY_WRITE_DENIED（实测日志 m2_anonymous_write_denied）。
            # 仅信任 openbase-rag-proxy 时，OpenLLM 直连检索恒失败 → rag 组件每次降级。
            # 故将 OpenLLM 出站来源一并纳入受信白名单（不改写任何来源常量值）。
            OPENRAG_IDENTITY_TRUSTED_PROXY_SOURCES = '["openbase-rag-proxy","openbase-orchestrator"]'
        }
        Health  = @('http://127.0.0.1:8010/api/v1/system/health')
        Depends = @()
        DepType = 'hard'
        # R-384/BL-147-04：JSON Lines 走 stdout（structlog → sys.stdout）→ 采集文件 .jsonl
        JsonStream = 'stdout'
        Desc    = 'OpenRAG 知识库/检索'
        Checks  = @(
            @{ Name = '系统健康';   Method = 'GET'; Path = '/api/v1/system/health';  Expect = 200 }
            # M1 认证落地后业务端点需 X-API-Key（同 OpenRAG .env service_api_key）
            @{ Name = '集合列表';   Method = 'GET'; Path = '/api/v1/collections';     Expect = 200; Headers = @{ 'X-API-Key' = 'openbase-rag-gw-key-20260901' } }
            @{ Name = '系统统计';   Method = 'GET'; Path = '/api/v1/system/stats';    Expect = 200; Headers = @{ 'X-API-Key' = 'openbase-rag-gw-key-20260901' } }
        )
    },
    @{
        Name    = 'openmemory'
        Port    = 8020
        Detach  = $true
        # 服务级健康等待窗口（秒）：本服务 /health 需在四后端初始化（Qdrant/PG/Redis/Neo4j）
        # 与 CPU 模型预热（CLIP ViT-B/32 + faster-whisper base/int8）之后才可用。
        # 冷启动实测 48s / 55s / 125s / 137s（2026-09-20 四次样本），全局默认 60s 窗口会误报超时。
        # 原先仅在注释中声明「健康探测需放宽等待」，未落到代码；此处改为服务级强制生效。
        HealthWait = 300
        Cwd     = 'D:\Trae CN\myproject\Dev\OpenMemory'
        Command = 'python'
        # complete 模式（Qdrant + PG + Redis + Neo4j 真实后端，依赖 192.168.0.151 共享基础设施）。
        # 首次启动会预载 faster-whisper/CLIP 模型，耗时较长（约 2~4 分钟），健康探测需放宽等待
        Args    = @('scripts\start_openmemory.py')
        # PYTHONDONTWRITEBYTECODE 绕过沙箱禁止写 __pycache__ 的限制（与 openrag/dps 一致）
        # R-384/BL-147-05 修复（DEF-BE-147-003）：声明受信代理来源。OpenMemory 的
        # IdentityGate 仅在受信来源下才允许复用入站 X-Request-Id；白名单为空时业务路径
        # （/api/v1/monitor）会本地重生成——而 /health 在 whitelist_paths 内直接放行、
        # 由 StructuredLogMiddleware 回退复用合规头，故此前表现为「探活命中、业务路径不命中」。
        # 同样必须以 JSON 数组形态传值（list[str] 字段先经 pydantic-settings JSON 解码）。
        Env     = @{
            PYTHONDONTWRITEBYTECODE = '1'
            # 2026-11-08：stdout/stderr 重定向到文件时为块缓冲，预热日志在结束前不落盘，
            # 导致排障时 tail 永远停在 "Uvicorn running" 一行；强制行缓冲以便实时观测。
            PYTHONUNBUFFERED = '1'
            # 2026-11-08：CLIP 权重缺失时，transformers 即便 local_files_only=True 仍会
            # 反复尝试连接 HF_ENDPOINT（实测 13min 才放弃），严重拖慢预热并饿死事件循环。
            # 显式离线：缓存缺失立即失败，走既有 hash 降级（秒级）。
            HF_HUB_OFFLINE = '1'
            TRANSFORMERS_OFFLINE = '1'
            OPENMEMORY_IDENTITY_TRUSTED_PROXY_SOURCES = '["openbase-memory-proxy"]'
            # C1-a（2026-10-08，跨仓修复）：**登记 OpenBase 租户码空间为已配置组织**。
            # 背景（实测）：OpenMemory 的 RBAC 组织策略 fail-closed——未登记组织一律
            # 403「组织 'X' 不存在或未配置策略」（PermissionMatrix.check_permission）。
            # 其 .env 仅登记了 `default`，故 X-Tenant-ID=tenant-1 / tenant-2 → 403，
            # 这直接阻塞 OpenBase 侧「统一码空间终态」（memory 目标无法切换到非保留码）。
            # 登记口径：与 .env 既有条目一致（default_role=user —— 该角色含
            # `*/remember` POST 等写权限，无需额外用户绑定即可读写），并按
            # OPENBASE_PROXY_CODE_MAP 的 memory 目标码空间（tenant-1/tenant-2）逐项登记。
            # 显式声明（非静默）：进程环境变量优先于 .env，故此声明即本联调环境的登记事实。
            OPENMEMORY_RBAC__ORG_POLICIES = '{"default":{"enabled":true,"default_role":"user"},"tenant-1":{"enabled":true,"default_role":"user"},"tenant-2":{"enabled":true,"default_role":"user"}}'
        }
        Health  = @('http://127.0.0.1:8020/health')
        Depends = @()
        DepType = 'hard'
        # R-384/BL-147-04：JSON Lines 走 stderr（JsonLineFormatter → StreamHandler()）→ .err.jsonl
        JsonStream = 'stderr'
        Desc    = 'OpenMemory 记忆服务（complete 模式，Qdrant+PG+Redis+Neo4j）'
        Checks  = @(
            @{ Name = '健康检查';     Method = 'GET'; Path = '/health';             Expect = 200 }
            @{ Name = '就绪探针';     Method = 'GET'; Path = '/health/readiness';   Expect = 200 }
            @{ Name = '存活探针';     Method = 'GET'; Path = '/health/liveness';    Expect = 200 }
            @{ Name = 'V1 健康别名';  Method = 'GET'; Path = '/api/v1/health';      Expect = 200 }
        )
    },
    @{
        # P-02：图投影 worker（无监听端口）。存活判据 = 心跳文件新鲜 + 心跳 PID 进程存在。
        # 单实例互斥由 worker 自身 PG advisory lock 保证（重复启动第二实例自动退出）。
        Name       = 'openmemory-graph-worker'
        Kind       = 'worker'
        Detach     = $true
        HealthWait = 60
        Cwd        = 'D:\Trae CN\myproject\Dev\OpenMemory'
        Command    = 'python'
        Args       = @('scripts\graph_projection_worker.py', '--interval', '2',
            '--heartbeat', (Join-Path $ServiceLogDir 'openmemory-graph-worker\graph-worker.heartbeat'))
        Env        = @{ PYTHONDONTWRITEBYTECODE = '1'; PYTHONUNBUFFERED = '1' }
        Heartbeat  = (Join-Path $ServiceLogDir 'openmemory-graph-worker\graph-worker.heartbeat')
        HeartbeatMaxAgeSec = 120
        Depends    = @('openmemory')
        DepType    = 'hard'
        Desc       = 'OpenMemory 图投影 worker（graph_outbox → Neo4j）'
    },
    @{
        Name    = 'oidc-idp'
        Port    = 8090
        Detach  = $true
        Cwd     = 'D:\Trae CN\myproject\Dev\OpenBase'
        Command = 'python'
        # 本地标准 OIDC IdP（scripts/oidc-idp/idp_server.py，开发/联调用，OB-AUTH-OIDC）
        Args    = @('scripts\oidc-idp\idp_server.py')
        Env     = @{ PYTHONDONTWRITEBYTECODE = '1' }
        Health  = @('http://127.0.0.1:8090/health', 'http://127.0.0.1:8090/.well-known/openid-configuration')
        Depends = @()
        DepType = 'hard'
        Desc    = '本地 OIDC IdP（标准授权码流程，演示用户池）'
        Checks  = @(
            @{ Name = '健康检查'; Method = 'GET'; Path = '/health'; Expect = 200 }
            @{ Name = 'Discovery'; Method = 'GET'; Path = '/.well-known/openid-configuration'; Expect = 200 }
            @{ Name = 'JWKS';      Method = 'GET'; Path = '/jwks';  Expect = 200 }
        )
    },
    @{
        Name    = 'dps'
        Port    = 8030
        Detach  = $true
        Cwd     = 'D:\Trae CN\myproject\Dev\DPS'
        # DPS 依赖 OpenRAG .venv3（asyncpg/aiosqlite/pypinyin 等经 cross-libs.pth 注入）；
        # 固定解释器路径，避免 PATH / 候选链漂移导致启动到错误 Python。
        Command = 'D:\Trae CN\myproject\Dev\OpenRAG\.venv3\python.exe'
        Args    = @('-m', 'uvicorn', 'rest_api.app:app', '--app-dir', 'src', '--host', '127.0.0.1', '--port', '8030')
        # 强制共享 PostgreSQL（不使用 SQLite）：DATABASE_URL ← 共享 .env.shared-infra 的
        # POSTGRES_URL（上方第 49-60 行已注入进程环境，子进程继承）；
        # SQLITE_FALLBACK=false 禁止任何 SQLite 回退；DPS_DEMO_SEED 不再启用
        # （seed_demo.py 为 SQLite 专用；PG 幂等种子见 DPS scripts/seed-shared-infra.py）。
        Env     = @{
            API_PORT = '8030'
            DATABASE_URL = $env:POSTGRES_URL
            SQLITE_FALLBACK = 'false'
            PYTHONDONTWRITEBYTECODE = '1'
            # R-384/BL-147-05 修复（DEF-BE-147-001）：声明受信代理来源，使入站
            # X-Request-Id 走「受信透传复用」分支（白名单为空时 DPS 会忽略网关 id
            # 并本地重生成 → 跨系统串联断链）。取值示例见 DPS 仓 src/config.py:194。
            TRUSTED_PROXY_SOURCES = 'openbase-dps-proxy,openbase-orchestrator'
        }
        Health  = @('http://127.0.0.1:8030/health/liveness')
        Depends = @()
        DepType = 'hard'
        # R-384/BL-147-04：JSON Lines 走 stderr（JsonLineFormatter → StreamHandler()）→ .err.jsonl
        JsonStream = 'stderr'
        Desc    = 'DPS 数据画像系统'
        Checks  = @(
            @{ Name = '存活探针';   Method = 'GET'; Path = '/health/liveness'; Expect = 200 }
            # DPS /openapi.json 受权限中间件保护，无身份返回 401 属正常（门禁生效）
            @{ Name = 'API 文档(401=门禁)'; Method = 'GET'; Path = '/openapi.json'; Expect = 401 }
        )
    },
    @{
        Name    = 'openbase'
        Port    = 8000
        Detach  = $true
        # 冷启动实测 >60s（PG 建表 + 迁移 + 种子），健康等待放宽到 180s
        HealthWait = 180
        Cwd     = 'D:\Trae CN\myproject\Dev\OpenBase'
        Command = 'python'
        Args    = @('-m', 'uvicorn', 'openbase.demo_app:app', '--host', '127.0.0.1', '--port', '8000')
        # P0-3（评审 Q5）：OpenBase dps_upstream_base 默认已对齐 DPS 源码 8000；本编排将 DPS
        # 置于 8030（同机避免与 OpenBase 8000 冲突），故显式注入环境变量覆盖默认值。
        # P1-1（2026-09-06）：OpenBase 侧 org-1/tenant-1（默认兜底）与 tenant_code claim
        # （tenant-1）→ DPS 预建 code（dps-org-001/dps-tenant-001，共享 PG 种子）映射，
        # 修复 dps-proxy 画像族 403「组织不存在」（DPS 中间件双形态解析并规范化 UUID）。
        Env     = @{
            # 2026-11-08：stdout/stderr 重定向到文件时为块缓冲，冷启动期间日志文件长期 0 字节，
            # 无法定位耗时分布（本次 168s 冷启动只能靠进程启动时间推断）。强制行缓冲。
            PYTHONUNBUFFERED = '1'
            OPENBASE_DPS_UPSTREAM_BASE = 'http://127.0.0.1:8030'
            OPENBASE_DPS_ORG_MAP = '{"org-1":"dps-org-001","tenant-1":"dps-org-001"}'
            OPENBASE_DPS_TENANT_MAP = '{"org-1":"dps-tenant-001","tenant-1":"dps-tenant-001"}'
            # R-387 收口 + A 批 A1/A2：恢复 rag-proxy 身份头注入，并以**统一码空间登记入口**
            # 显式声明各目标出站租户码（非静默；settings 启动即校验，非法即拒绝启动）。
            # 根因（出站头矩阵实测，doc/test/evidence/manual/）：
            #   ① 仅服务密钥、不注入身份头（v1.4.7 方案 B）→ OpenRAG M2 视作匿名服务密钥写
            #      → 全部写类端点 403 PERM_SERVICE_KEY_WRITE_DENIED（读通写断）；
            #   ② 受信入站但**省略** X-Tenant-ID（主体无租户声明的真实形态）→ 上游按保留码
            #      default 处理 → 读、写皆 400；
            #   ③ 受信入站 + 非保留码（tenant-1）→ 读 200 且写 200（唯一自洽形态）。
            # 故不再声明 OPENBASE_RAG_INJECT_IDENTITY_HEADERS='false'（该开关保留为应急回滚杠杆）。
            # 各目标码空间（保留码/兜底码）：**统一码空间终态**（C1-a 闭环后，2026-10-08）——
            # rag 与 memory 兜底码同为非保留码 `tenant-1`，身份空间不再出现保留码 `default`。
            # memory 兜底须为上游已登记组织码：已由本服务块的
            # OPENMEMORY_RBAC__ORG_POLICIES 登记 tenant-1/tenant-2（见上方 C1-a 注释）。
            OPENBASE_PROXY_CODE_MAP = '{"schema_version":1,"source_of_truth":"openbase.tenants.code","targets":{"rag":{"reserved_codes":["default","openrag-local"],"default_tenant_code":"tenant-1"},"memory":{"reserved_codes":[],"default_tenant_code":"tenant-1"}}}'
        }
        Health  = @('http://127.0.0.1:8000/openapi.json')
        Depends = @('openllm', 'openrag', 'openmemory', 'dps')
        DepType = 'soft'
        Desc    = 'OpenBase 统一底座（JWT 门禁 + 四 proxy）'
        Checks  = @(
            @{ Name = 'OpenAPI 文档';  Method = 'GET'; Path = '/openapi.json';    Expect = 200 }
            # 真实健康端点：/health 无需鉴权，返回 {status: ok}。
            # 修正（走查 v1.0.0 次要项）：原用 /api/v1/health 期望 401——该路径**非真实端点**，
            # 其 401 仅来自鉴权门禁对未知 /api 路径的拦截（弱断言/假阳性）→ 改用真实端点。
            @{ Name = '健康检查';      Method = 'GET'; Path = '/health';          Expect = 200 }
            @{ Name = '登录端点';      Method = 'GET'; Path = '/api/v1/auth/login'; Expect = 405 }
        )
    },
    @{
        Name    = 'frontend'
        Port    = 5166
        # 冷启动实测约 26s（vite 依赖预构建），健康等待放宽到 120s
        HealthWait = 120
        Cwd     = 'D:\Trae CN\myproject\Dev\OpenBase\openbase-ui'
        # 直调 vite（node + vite.js）：`npm.cmd run dev` 在 WMI/Start-Process 下会静默退出（实测 exit 1）
        Command = 'node'
        Args    = @('node_modules\vite\bin\vite.js', '--host', '::', '--port', '5166', '--strictPort')
        # 走查 v1.0.0 提示项修复：以 WMI 脱离当前会话启动，规避沙箱 Job Object
        # kill-on-close 导致子进程（vite）随编排器会话结束被回收。
        Detach  = $true
        Env     = @{}
        # `--host ::` 为 IPv6 通配，Windows 双栈默认接受 IPv4-mapped，使 127.0.0.1 与 localhost(::1) 均可访问；
        # 若仅绑 127.0.0.1，浏览器访问 localhost 会优先走 ::1 连接失败（net::ERR_ABORTED）。
        Health  = @('http://localhost:5166/')
        CheckBase = 'http://localhost:5166'
        Depends = @('openbase')
        DepType = 'hard'
        Desc    = '统一前端（vite dev，proxy → 8000）'
        Checks  = @(
            @{ Name = '首页 HTML'; Method = 'GET'; Path = '/';          Expect = 200 }
            @{ Name = '入口脚本';  Method = 'GET'; Path = '/index.html'; Expect = 200 }
        )
    }
)

# 备用库通道：把覆盖键合并进各服务 Env（启动时随子进程环境生效；不改写 .env）
if ($script:DbOverrides.Count -gt 0) {
    foreach ($svc in $services) {
        if (-not $script:DbOverrides.ContainsKey($svc.Name)) { continue }
        if (-not $svc.Env) { $svc.Env = @{} }
        foreach ($key in $script:DbOverrides[$svc.Name].Keys) {
            $svc.Env[$key] = $script:DbOverrides[$svc.Name][$key]
        }
    }
}

# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------

function Write-Log {
    param([string]$Level, [string]$Message)
    $line = "{0} [{1}] {2}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Level, $Message
    Write-Host $line
    Add-Content -Path $LogFile -Value $line -Encoding UTF8
}

function Get-ServiceDef {
    param([string]$Name)
    return $services | Where-Object { $_.Name -eq $Name } | Select-Object -First 1
}

function Get-ServiceLogDir {
    param([string]$Name)
    return (Join-Path $ServiceLogDir $Name)
}

# C-6：准备服务 stdout/stderr 采集文件（R-384/BL-147-04 命名对齐）。
# 命名契约（唯一判据 = openbase/modules/logs/repository.py::REPO_LOG_NAME_RE）：
#   结构化流（JsonStream 声明所在流）→ <svc>-YYYYMMDD.jsonl / <svc>-YYYYMMDD.err.jsonl
#   非结构化流                        → <svc>-YYYYMMDD.log   / <svc>-YYYYMMDD.err.log
# 同日重复启动时先把上一轮非空内容归档为 <svc>-YYYYMMDD-HHmmss[.err].<ext>
# （时间戳须在 .err **之前**，否则适配器按目录扫描会漏读），因为 Start-Process 的
# 重定向是「覆盖写」，不归档会丢历史输出。
function Get-ServiceLogFileName {
    param([hashtable]$Svc, [string]$Day)
    # 结构化流扩展名：声明 JsonStream 的服务，其结构化流采集文件用 .jsonl
    $outExt = if ($Svc.JsonStream -eq 'stdout') { '.jsonl' } else { '.log' }
    $errExt = if ($Svc.JsonStream -eq 'stderr') { '.jsonl' } else { '.log' }
    return @{
        Out = ("{0}-{1}{2}" -f $Svc.Name, $Day, $outExt)
        Err = ("{0}-{1}.err{2}" -f $Svc.Name, $Day, $errExt)
    }
}

function Get-ServiceLogArchiveName {
    param([string]$LeafName, [string]$Stamp)
    # 归档名 = <svc>-<date>-<HHmmss>[.err]<ext>：保留扩展名，时间戳置于 .err 之前
    $leaf = [System.IO.Path]::GetFileName($LeafName)
    $extension = [System.IO.Path]::GetExtension($leaf)                    # .jsonl / .log
    $stem = [System.IO.Path]::GetFileNameWithoutExtension($leaf)          # dps-20260919[.err]
    $isErrStream = $stem.EndsWith('.err')
    $baseName = if ($isErrStream) { $stem.Substring(0, $stem.Length - 4) } else { $stem }
    $errTag = if ($isErrStream) { '.err' } else { '' }
    return ("{0}-{1}{2}{3}" -f $baseName, $Stamp, $errTag, $extension)
}

function Initialize-ServiceLogTarget {
    param([hashtable]$Svc)
    $svcDir = Get-ServiceLogDir $Svc.Name
    New-Item -ItemType Directory -Force -Path $svcDir | Out-Null
    $day = Get-Date -Format 'yyyyMMdd'
    $names = Get-ServiceLogFileName -Svc $Svc -Day $day
    $outPath = Join-Path $svcDir $names.Out
    $errPath = Join-Path $svcDir $names.Err
    $archiveStamp = Get-Date -Format 'HHmmss'
    foreach ($path in @($outPath, $errPath)) {
        if (-not (Test-Path $path)) { continue }
        if ((Get-Item $path).Length -le 0) { continue }
        $archivePath = Join-Path (Split-Path $path -Parent) (Get-ServiceLogArchiveName -LeafName $path -Stamp $archiveStamp)
        Move-Item -Path $path -Destination $archivePath -Force
        Write-Log 'INFO' ("{0} 上一轮日志已归档：{1}" -f $Svc.Name, $archivePath)
    }
    return @{ Out = $outPath; Err = $errPath }
}

# worker 类服务存活判定（无监听端口）：心跳文件新鲜 + 心跳 PID 进程存在。
# Detail 取值：ok / no_heartbeat / stale_heartbeat / process_exited
function Test-WorkerHealth {
    param([hashtable]$Svc)

    $heartbeatPath = [string]$Svc.Heartbeat
    if (-not $heartbeatPath -or -not (Test-Path $heartbeatPath)) {
        return @{ Healthy = $false; Detail = 'no_heartbeat'; LatencyMs = 0; HeartbeatAgeSec = $null; HeartbeatPid = $null }
    }
    $item = Get-Item $heartbeatPath
    $ageSec = [int]((Get-Date) - $item.LastWriteTime).TotalSeconds
    $maxAge = if ($Svc.HeartbeatMaxAgeSec) { [int]$Svc.HeartbeatMaxAgeSec } else { 120 }
    $heartbeatPid = $null
    try {
        $payload = Get-Content $heartbeatPath -Raw | ConvertFrom-Json
        if ($null -ne $payload.pid) { $heartbeatPid = [int]$payload.pid }
    }
    catch {
        # 半截/损坏 JSON：按心跳陈旧处理，等待下一轮原子写覆盖
        return @{ Healthy = $false; Detail = 'stale_heartbeat'; LatencyMs = 0; HeartbeatAgeSec = $ageSec; HeartbeatPid = $null }
    }
    if ($heartbeatPid -and -not (Get-Process -Id $heartbeatPid -ErrorAction SilentlyContinue)) {
        return @{ Healthy = $false; Detail = 'process_exited'; LatencyMs = 0; HeartbeatAgeSec = $ageSec; HeartbeatPid = $heartbeatPid }
    }
    if ($ageSec -gt $maxAge) {
        return @{ Healthy = $false; Detail = 'stale_heartbeat'; LatencyMs = 0; HeartbeatAgeSec = $ageSec; HeartbeatPid = $heartbeatPid }
    }
    return @{ Healthy = $true; Detail = 'ok'; LatencyMs = 0; HeartbeatAgeSec = $ageSec; HeartbeatPid = $heartbeatPid }
}

function Test-HealthProbe {
    param([hashtable]$Svc, [int]$TimeoutSec = 5)
    if ($Svc.Kind -eq 'worker') {
        return (Test-WorkerHealth -Svc $Svc)
    }
    $lastDetail = 'no_endpoint'
    foreach ($uri in $Svc.Health) {
        $startedAt = Get-Date
        try {
            $resp = Invoke-WebRequest -Uri $uri -Method Get -TimeoutSec $TimeoutSec -UseBasicParsing -ErrorAction Stop
            if ($resp.StatusCode -eq 200) {
                return @{
                    Healthy   = $true
                    Detail    = 'ok'
                    LatencyMs = [int]((Get-Date) - $startedAt).TotalMilliseconds
                    Url       = $uri
                }
            }
            $lastDetail = ("http_{0}" -f $resp.StatusCode)
        }
        catch {
            $exception = $_.Exception
            if ($exception -is [System.Net.WebException]) {
                switch ($exception.Status) {
                    'Timeout'               { $lastDetail = 'timeout' }
                    'ConnectFailure'        { $lastDetail = 'connect_refused' }
                    'NameResolutionFailure' { $lastDetail = 'dns' }
                    default                 { $lastDetail = 'http_error' }
                }
            } elseif ($exception.Message -match '超时|timed out') {
                $lastDetail = 'timeout'
            } else {
                $lastDetail = 'error'
            }
        }
    }
    return @{ Healthy = $false; Detail = $lastDetail; LatencyMs = 0; Url = '' }
}

function Test-Health {
    param([hashtable]$Svc, [int]$TimeoutSec = 5)
    return [bool](Test-HealthProbe -Svc $Svc -TimeoutSec $TimeoutSec).Healthy
}

# status 展示口径：把探针细节翻译为可读原因，避免「失败」一律显示为服务不可用。
function Format-HealthDetail {
    param([string]$Detail)
    if (-not $Detail) { return '未知原因' }
    if ($Detail -match '^http_(\d+)$') { return ("HTTP {0}" -f $Matches[1]) }
    switch ($Detail) {
        'ok'              { return '正常' }
        'ok_retry'        { return '重试后正常' }
        'timeout'         { return '健康探测超时' }
        'connect_refused' { return '连接被拒绝' }
        'connect_failed'  { return '连接失败' }
        'dns'             { return '域名解析失败' }
        'no_endpoint'     { return '未配置健康端点' }
        'no_heartbeat'    { return '心跳文件缺失' }
        'stale_heartbeat' { return '心跳超时' }
        'process_exited'  { return '进程已退出' }
        default           { return $Detail }
    }
}

function Get-PortPid {
    # 反查监听端口的 PID。
    # 背景（2026-11-09）：本机 Get-NetTCPConnection 单次实测 4~6s，且高负载时出现过
    # 「端口已在监听却返回空」，健康循环因此重复探测，把判定开销计入了「冷启动耗时」
    # （openbase 168s 中虚增 31s）。故改为 netstat（实测 ~180ms）优先，CIM 查询兜底。
    param([int]$Port)

    $netstat = Join-Path $env:SystemRoot 'System32\netstat.exe'
    if (Test-Path $netstat) {
        $table = @(& $netstat -ano -p TCP 2>$null)
        if ($table.Count -gt 0) {
            $listenPids = @()
            $otherStatePids = @()
            foreach ($line in $table) {
                $fields = ($line.Trim() -split '\s+')
                if ($fields.Count -lt 5 -or $fields[0] -ne 'TCP') { continue }
                $localAddress = $fields[1]
                $localPort = $localAddress.Substring($localAddress.LastIndexOf(':') + 1)
                if ($localPort -ne [string]$Port) { continue }
                if ($fields[4] -notmatch '^\d+$') { continue }
                if ($fields[3] -eq 'LISTENING') { $listenPids += [int]$fields[4] }
                else { $otherStatePids += [int]$fields[4] }
            }
            if ($listenPids.Count -gt 0) { return $listenPids[0] }
            # 状态词随系统语言本地化时不出现 LISTENING：退化为「本地端口匹配」的首行
            if ($otherStatePids.Count -gt 0) { return $otherStatePids[0] }
            # 完整枚举且无匹配行 ⇒ 端口未监听；直接返回，不再付 CIM 查询的秒级开销
            return $null
        }
    }

    $conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($conn) { return ($conn | Select-Object -First 1).OwningProcess }
    return $null
}

function Get-LastPid {
    param([string]$Name)
    if (Test-Path $PidFile) {
        try {
            $data = Get-Content $PidFile -Raw | ConvertFrom-Json
            if ($null -ne $data.$Name) { return [int]$data.$Name }
        }
        catch { }
    }
    return $null
}

function Save-Pid {
    param([string]$Name, [int]$ProcessId)
    $data = @{}
    if (Test-Path $PidFile) {
        try {
            $json = Get-Content $PidFile -Raw | ConvertFrom-Json
            foreach ($prop in $json.PSObject.Properties) { $data[$prop.Name] = [int]$prop.Value }
        }
        catch { }
    }
    $data[$Name] = $ProcessId
    ($data | ConvertTo-Json) | Set-Content $PidFile -Encoding UTF8
}

function Remove-Pid {
    param([string]$Name)
    if (Test-Path $PidFile) {
        try {
            $data = @{}
            $json = Get-Content $PidFile -Raw | ConvertFrom-Json
            foreach ($prop in $json.PSObject.Properties) { $data[$prop.Name] = [int]$prop.Value }
            $data.Remove($Name)
            ($data | ConvertTo-Json) | Set-Content $PidFile -Encoding UTF8
        }
        catch { }
    }
}

function Start-DetachedProcess {
    # 走查 v1.0.0 提示项修复：以 WMI Win32_Process.Create + -EncodedCommand 脱离当前会话启动，
    # 规避沙箱 Job Object kill-on-close（子进程随编排器会话结束被回收）。返回新进程 PID。
    #
    # 环境继承（2026-10-26 修复）：WMI 创建的子进程**不继承**调用方进程环境，
    # 若不显式传递，`.env.shared-infra` 注入的 POSTGRES_URL/REDIS_URL 等全部丢失
    # （实测 openbase 退化为内存模式：`/auth/me`、`/api/v1/users` 全部 500）。
    # 不能整份快照：环境过大时 Win32_Process.Create 返回 8（命令行超限），
    # 故只白名单传递「系统运行必需 + 共享基础设施 + 各仓前缀」键；`$Svc.Env` 仍可覆盖。
    param([hashtable]$Svc, [hashtable]$LogTarget)
    $lines = @("Set-Location '$($Svc.Cwd)'")
    $fixedKeys = @(
        'PATH', 'PATHEXT', 'SystemRoot', 'SystemDrive', 'windir', 'TEMP', 'TMP', 'COMSPEC',
        'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'PROGRAMDATA', 'PROGRAMFILES', 'HOMEDRIVE',
        'HOMEPATH', 'NUMBER_OF_PROCESSORS', 'OS', 'PROCESSOR_ARCHITECTURE', 'COMPUTERNAME', 'USERNAME'
    )
    $prefixes = @(
        'POSTGRES_', 'REDIS_', 'QDRANT_', 'NEO4J_', 'MINIO_', 'SQLITE_', 'OLLAMA_',
        'OPENBASE_', 'OPENMEMORY_', 'OPENRAG_', 'OPENLLM_', 'DPS_', 'PYTHON', 'VIRTUAL_ENV'
    )
    $snapshot = [Environment]::GetEnvironmentVariables('Process')
    foreach ($entry in $snapshot.GetEnumerator()) {
        $name = [string]$entry.Key
        if (-not $name) { continue }
        $matched = ($fixedKeys -contains $name)
        if (-not $matched) {
            foreach ($prefix in $prefixes) {
                if ($name.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)) { $matched = $true; break }
            }
        }
        if (-not $matched) { continue }
        $val = ([string]$entry.Value) -replace "'", "''"
        $lines += "`$env:$name = '$val'"
    }
    foreach ($key in $Svc.Env.Keys) {
        $val = ([string]$Svc.Env[$key]) -replace "'", "''"
        $lines += "`$env:$key = '$val'"
    }
    # 2026-11-24：壳内改用 Start-Process 后台启动并立即返回，避免壳前台驻留长期占用可见控制台窗口；
    # 重定向 stdout/stderr 使服务不继承壳的控制台，壳退出后服务独立存活（Windows 无子进程随父死亡语义）。
    # Windows 命令行引号：含空格的参数须显式用双引号包裹（Start-Process 不会自动加引号，
    # 否则如 `D:\Trae CN\...` 这类含空格路径会被子进程参数解析器拆断）。
    $argLine = (($Svc.Args | ForEach-Object { if ($_ -match '\s') { '"' + ($_ -replace '"', '\"') + '"' } else { "$_" } }) -join ' ')
    $argLineEscaped = ($argLine -replace "'", "''")
    $commandEscaped = ($Svc.Command -replace "'", "''")
    $cwdEscaped = ($Svc.Cwd -replace "'", "''")
    $outEscaped = ($LogTarget.Out -replace "'", "''")
    $errEscaped = ($LogTarget.Err -replace "'", "''")
    $lines += "`$null = Start-Process -FilePath '$commandEscaped' -ArgumentList '$argLineEscaped' -WorkingDirectory '$cwdEscaped' -RedirectStandardOutput '$outEscaped' -RedirectStandardError '$errEscaped' -WindowStyle Hidden -PassThru"
    $inner = $lines -join "`n"
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($inner))
    $psExe = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
    # 2026-11-24：-WindowStyle Hidden 让壳自身控制台窗口不可见；壳内 Start-Process 启动服务后即退出。
    # 注：WMI Create 传 Win32_ProcessStartup(CREATE_NO_WINDOW) 在本机返回 ReturnValue=21(Invalid Parameter)，故改用此方式。
    $startCmd = "`"$psExe`" -NoProfile -NonInteractive -WindowStyle Hidden -EncodedCommand $encoded"
    $result = ([wmiclass]"\\.\root\cimv2:Win32_Process").Create($startCmd)
    if ($result.ReturnValue -ne 0) {
        throw ("Win32_Process.Create 失败，ReturnValue={0}" -f $result.ReturnValue)
    }
    return [int]$result.ProcessId
}

# ---------------------------------------------------------------------------
# 服务解释器解析（2026-10-25，消 D-05「宿主缺少裸 python」）
#
# 解析顺序（每个候选都做 import 自检，避免"能启动但缺依赖"）：
#   1) OPENBASE_<SVC>_PYTHON（服务级覆盖，如 OPENBASE_OPENMEMORY_PYTHON）
#   2) -PythonHome（全局覆盖；可为 exe 或目录）
#   3) OPENBASE_PYTHON（全局环境变量）
#   4) 各仓默认 venv（openbase: D:\venvs\openbase；openrag: .venv3）
#   5) 系统 Python（D:\Python\python.exe，需自检通过）
#   6) 现有 3.13 桥接（pgAdmin python + `.venv`，经 OPENBASE_PY_DEPS/ROOT 门控 sitecustomize）
#   7) PATH 上的 python
# 关键：pgAdmin 内嵌 3.13 与系统 3.12 不能共用同一个 `.venv`（`.pyd` 是 cp313 ABI），
#       所以 4) 必须是**用系统 Python 新建的 venv**，不能直接给 3.12 加 `PYTHONPATH=.venv`。
# ---------------------------------------------------------------------------
$script:ResolvedPython = @{}

function Test-PythonRuntime {
    param([string]$Exe, [string]$ImportName = 'uvicorn')

    if (-not $Exe -or -not (Test-Path $Exe)) { return $false }
    # pgAdmin 内嵌 3.13 必须带门控环境才看得到 `.venv` 依赖（否则自检必然失败）
    if ($Exe -like '*pgAdmin*') {
        $env:OPENBASE_PY_DEPS = Join-Path $ProjectRoot '.venv'
        $env:OPENBASE_PY_ROOT = $ProjectRoot
    }
    try {
        & $Exe -c "import $ImportName" *> $null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

function Get-PythonCandidates {
    param([hashtable]$Svc)

    $name = [string]$Svc.Name
    $envKey = 'OPENBASE_{0}_PYTHON' -f $name.ToUpper().Replace('-', '_')
    $candidates = @()
    foreach ($value in @(
            [Environment]::GetEnvironmentVariable($envKey, 'Process'),
            $PythonHome,
            $env:OPENBASE_PYTHON
        )) {
        if (-not $value) { continue }
        $exe = if (Test-Path $value -PathType Container) { Join-Path $value 'python.exe' } else { $value }
        $candidates += $exe
    }

    if ($name -eq 'openbase') { $candidates += 'D:\venvs\openbase\Scripts\python.exe' }
    if ($name -eq 'openllm') { $candidates += 'D:\venvs\openllm\Scripts\python.exe' }
    if ($name -eq 'openmemory') { $candidates += 'D:\venvs\openmemory\Scripts\python.exe' }
    # P-02：图投影 worker 与 openmemory 共用同一运行环境（sqlalchemy/neo4j 依赖）
    if ($name -eq 'openmemory-graph-worker') { $candidates += 'D:\venvs\openmemory\Scripts\python.exe' }
    if ($name -eq 'openrag') { $candidates += 'D:\Trae CN\myproject\Dev\OpenRAG\.venv3\python.exe' }
    # DPS 的依赖在 `.venv\libs`（由 OpenRAG .venv3 的 cross-libs.pth 注入），运行时即 OpenRAG 的 3.11
    if ($name -eq 'dps') { $candidates += 'D:\Trae CN\myproject\Dev\OpenRAG\.venv3\python.exe' }
    $candidates += 'D:\Python\python.exe'
    $candidates += 'D:\PostgreSQL\17\pgAdmin 4\python\python.exe'

    $command = Get-Command python -ErrorAction SilentlyContinue
    if ($command) { $candidates += $command.Source }
    return @($candidates | Where-Object { $_ } | Select-Object -Unique)
}

function Get-ServicePython {
    param([hashtable]$Svc)

    $name = [string]$Svc.Name
    if ($script:ResolvedPython.ContainsKey($name)) { return $script:ResolvedPython[$name] }

    foreach ($exe in Get-PythonCandidates -Svc $Svc) {
        if (-not (Test-Path $exe)) { continue }
        if (-not (Test-PythonRuntime -Exe $exe)) { continue }

        $env = @{}
        # pgAdmin 内嵌解释器必须靠门控 sitecustomize 才能看到 `.venv` 依赖
        if ($exe -like '*pgAdmin*') {
            $env['OPENBASE_PY_DEPS'] = Join-Path $ProjectRoot '.venv'
            $env['OPENBASE_PY_ROOT'] = $ProjectRoot
        }
        $result = @{ Exe = $exe; Env = $env }
        $script:ResolvedPython[$name] = $result
        return $result
    }
    return $null
}

function Start-Service {
    param([hashtable]$Svc, [switch]$FromMonitor)
    $isWorker = ($Svc.Kind -eq 'worker')
    # 1) 存活/端口预检
    if ($isWorker) {
        # worker 无监听端口：心跳新鲜且进程在 → 视为已运行（幂等，不重复启动）
        $workerHealth = Test-WorkerHealth -Svc $Svc
        if ($workerHealth.Healthy) {
            Write-Log 'INFO' ("{0} 已在运行（心跳 PID {1}，{2}s 前）" -f $Svc.Name, $workerHealth.HeartbeatPid, $workerHealth.HeartbeatAgeSec)
            if ($workerHealth.HeartbeatPid) { Save-Pid $Svc.Name ([int]$workerHealth.HeartbeatPid) }
            return $true
        }
        # 陈旧 PID 记录（进程不在）→ 清理，避免 stop 误杀复用 PID 的无关进程
        $stalePid = Get-LastPid $Svc.Name
        if ($stalePid -and -not (Get-Process -Id $stalePid -ErrorAction SilentlyContinue)) {
            Remove-Pid $Svc.Name
        }
    }
    else {
        # 端口被其他进程占用（非本服务记录 PID）→ 拒绝启动
        $portPid = Get-PortPid $Svc.Port
        $lastPid = Get-LastPid $Svc.Name
        if ($portPid -and $portPid -ne $lastPid) {
            Write-Log 'WARN' ("{0} 端口 {1} 被进程 {2} 占用，跳过启动（视为已运行）" -f $Svc.Name, $Svc.Port, $portPid)
            return $false
        }
        if ($portPid -and $portPid -eq $lastPid) {
            Write-Log 'INFO' ("{0} 已在运行（PID {1}，端口 {2}）" -f $Svc.Name, $portPid, $Svc.Port)
            return $true
        }
    }
    # 2) 数据库/基础设施数据面校验（每次真正启动服务前都执行；start 全量/单服务与 monitor 自愈一致）
    if (-not (Assert-ServiceDataPlane -Svc $Svc)) {
        return $false
    }
    # 3) 依赖健康检查
    foreach ($depName in $Svc.Depends) {
        $dep = Get-ServiceDef $depName
        if (-not $dep) { continue }
        $depHealthy = Test-Health $dep
        if (-not $depHealthy) {
            if ($Svc.DepType -eq 'hard') {
                Write-Log 'ERROR' ("{0} 依赖 {1} 未健康，跳过启动（硬依赖）" -f $Svc.Name, $depName)
                return $false
            }
            Write-Log 'WARN' ("{0} 依赖 {1} 未健康（软依赖，继续尝试启动）" -f $Svc.Name, $depName)
        }
    }
    # 4) 解释器解析（仅 python 类服务）：自检失败即拒绝启动，替代裸 `python` 的隐式失败
    if ($Svc.Command -eq 'python') {
        $resolved = Get-ServicePython -Svc $Svc
        if (-not $resolved) {
            $envHint = 'OPENBASE_{0}_PYTHON' -f ([string]$Svc.Name).ToUpper().Replace('-', '_')
            Write-Log 'ERROR' ("{0} 启动前运行环境校验失败：未找到可用 Python（已尝试 {1} / -PythonHome / OPENBASE_PYTHON / 各仓 venv / 系统 Python / 3.13 桥接）" -f $Svc.Name, $envHint)
            return $false
        }
        $Svc.Command = $resolved.Exe
        if (-not $Svc.Env) { $Svc.Env = @{} }
        foreach ($key in $resolved.Env.Keys) { $Svc.Env[$key] = $resolved.Env[$key] }
        Write-Log 'INFO' ("{0} 解释器：{1}" -f $Svc.Name, $resolved.Exe)
    }
    # 5) 设置环境变量（Start-Process 继承启动瞬间环境，串行启动无污染）
    $oldEnv = @{}
    foreach ($key in $Svc.Env.Keys) {
        $oldEnv[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
        [Environment]::SetEnvironmentVariable($key, [string]$Svc.Env[$key], 'Process')
    }
    try {
        # C-6：把子进程 stdout/stderr 落盘采集（消 G-2），日志路径写编排器日志便于检索
        $logTarget = Initialize-ServiceLogTarget $Svc
        Write-Log 'INFO' ("启动 {0}（{1}）：{2} {3}（cwd={4}）" -f $Svc.Name, $Svc.Desc, $Svc.Command, ($Svc.Args -join ' '), $Svc.Cwd)
        $proc = $null
        $launchedPid = 0
        if ($Svc.Detach) {
            # 走查 v1.0.0 提示项修复：脱离当前会话启动（规避 Job Object kill-on-close）
            $launchedPid = Start-DetachedProcess -Svc $Svc -LogTarget $logTarget
            Save-Pid $Svc.Name $launchedPid
            Write-Log 'INFO' ("{0} 已脱离会话启动（WMI，PID {1}），日志 stdout={2}，stderr={3}" -f $Svc.Name, $launchedPid, $logTarget.Out, $logTarget.Err)
        } else {
            $proc = Start-Process -FilePath $Svc.Command -ArgumentList $Svc.Args -WorkingDirectory $Svc.Cwd -WindowStyle Hidden -RedirectStandardOutput $logTarget.Out -RedirectStandardError $logTarget.Err -PassThru
            $launchedPid = $proc.Id
            Save-Pid $Svc.Name $launchedPid
            Write-Log 'INFO' ("{0} 进程已创建（PID {1}），日志 stdout={2}，stderr={3}" -f $Svc.Name, $launchedPid, $logTarget.Out, $logTarget.Err)
        }
        # 等待窗口：服务级 HealthWait 优先（如 openmemory 冷启动需数分钟），否则用全局 -HealthTimeout。
        # 修复背景：全局 60s 对冷启动慢的服务必然误报超时（且下游「软依赖未健康」告警会提前触发）。
        $wait = if ($Svc.HealthWait) { [int]$Svc.HealthWait } else { $HealthTimeout }
        $waitSource = if ($Svc.HealthWait) { 'service HealthWait' } else { 'global -HealthTimeout' }
        Write-Log 'INFO' ("{0} 等待健康检查（超时 {1}s，来源：{2}）..." -f $Svc.Name, $wait, $waitSource)
        $stopwatch = [System.Diagnostics.Stopwatch]::StartNew()
        $deadline = (Get-Date).AddSeconds($wait)
        while ((Get-Date) -lt $deadline) {
            Start-Sleep -Seconds 2
            if (Test-Health $Svc) {
                if ($isWorker) {
                    $workerInfo = Test-WorkerHealth -Svc $Svc
                    if ($workerInfo.HeartbeatPid) {
                        Save-Pid $Svc.Name ([int]$workerInfo.HeartbeatPid)
                        $launchedPid = [int]$workerInfo.HeartbeatPid
                    }
                    Write-Log 'INFO' ("{0} 心跳就绪 ✅（PID {1}，无端口，冷启动耗时 {2}s）" -f $Svc.Name, $launchedPid, [int]$stopwatch.Elapsed.TotalSeconds)
                    return $true
                }
                # 记录**真实监听进程** PID（D-04）：脱离会话启动时 `$launchedPid` 是包装
                # powershell，直接落它会令 `stop` 只杀包装、留下占用端口的 python 孤儿。
                $listenPid = Get-PortPid $Svc.Port
                if (-not $listenPid -and $launchedPid -gt 0) {
                    # 端口已在监听但反查 PID 失败时，以启动 PID 兜底并立即判定通过：
                    # 不再整轮回退重试，避免把「判定开销」计入冷启动耗时（2026-11-09）。
                    $listenPid = $launchedPid
                    Write-Log 'WARN' ("{0} 端口 {1} 已在监听，但反查监听 PID 失败，回退为启动 PID {2}" -f $Svc.Name, $Svc.Port, $launchedPid)
                }
                if ($listenPid) {
                    Save-Pid $Svc.Name ([int]$listenPid)
                    $launchedPid = [int]$listenPid
                }
                Write-Log 'INFO' ("{0} 健康检查通过 ✅（PID {1}，端口 {2}，冷启动耗时 {3}s）" -f $Svc.Name, $launchedPid, $Svc.Port, [int]$stopwatch.Elapsed.TotalSeconds)
                return $true
            }
            if ($proc -and $proc.HasExited) {
                Write-Log 'ERROR' ("{0} 进程提前退出（exit={1}），请查看 stderr 日志：{2}" -f $Svc.Name, $proc.ExitCode, $logTarget.Err)
                Remove-Pid $Svc.Name
                return $false
            }
            if ($isWorker -and $launchedPid -gt 0 -and -not (Get-Process -Id $launchedPid -ErrorAction SilentlyContinue)) {
                # 脱离启动（WMI）时 $proc 为空：以启动 PID 消失判定提前退出（如锁冲突被其它实例占用）
                Write-Log 'ERROR' ("{0} 进程提前退出（PID {1}），请查看 stderr 日志：{2}" -f $Svc.Name, $launchedPid, $logTarget.Err)
                Remove-Pid $Svc.Name
                return $false
            }
        }
        if ($isWorker) {
            Write-Log 'WARN' ("{0} 心跳等待超时（进程仍在，PID {1}，已等待 {2}s/{3}s，心跳文件：{4}）" -f $Svc.Name, $launchedPid, [int]$stopwatch.Elapsed.TotalSeconds, $wait, $Svc.Heartbeat)
            return $false
        }
        # 健康超时也要落盘真实监听 PID：否则进程稍后才就绪时，`stop` 只会杀掉包装
        # powershell（D-04 同族缺陷，实测 openllm/openrag 健康超时后端口仍在监听）。
        $listenPidOnTimeout = Get-PortPid $Svc.Port
        if ($listenPidOnTimeout) { Save-Pid $Svc.Name ([int]$listenPidOnTimeout) }
        Write-Log 'WARN' ("{0} 健康检查超时（进程仍在，PID {1}，已等待 {2}s/{3}s）" -f $Svc.Name, $launchedPid, [int]$stopwatch.Elapsed.TotalSeconds, $wait)
        return $false
    }
    finally {
        foreach ($key in $oldEnv.Keys) {
            [Environment]::SetEnvironmentVariable($key, $oldEnv[$key], 'Process')
        }
    }
}

function Stop-Service {
    param([hashtable]$Svc)
    if ($Svc.Kind -eq 'worker') {
        # worker 无端口：按「记录 PID + 心跳 PID + 命令行兜底」三路收集，避免残留消费进程
        $targets = @()
        $recordedPid = Get-LastPid $Svc.Name
        if ($recordedPid -and (Get-Process -Id $recordedPid -ErrorAction SilentlyContinue)) { $targets += [int]$recordedPid }
        $heartbeatPid = (Test-WorkerHealth -Svc $Svc).HeartbeatPid
        if ($heartbeatPid -and ($targets -notcontains [int]$heartbeatPid) -and (Get-Process -Id $heartbeatPid -ErrorAction SilentlyContinue)) {
            $targets += [int]$heartbeatPid
        }
        $workerProcesses = @(Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -like '*graph_projection_worker.py*' })
        foreach ($process in $workerProcesses) {
            if ($targets -notcontains [int]$process.ProcessId) { $targets += [int]$process.ProcessId }
        }
        if ($targets.Count -gt 0) {
            foreach ($target in $targets) {
                Stop-Process -Id $target -Force -ErrorAction SilentlyContinue
            }
            Write-Log 'INFO' ("{0} 已停止（PID {1}，无端口）" -f $Svc.Name, ($targets -join ','))
            Remove-Pid $Svc.Name
        }
        else {
            Write-Log 'INFO' ("{0} 未运行，无需停止" -f $Svc.Name)
        }
        if ($Svc.Heartbeat -and (Test-Path $Svc.Heartbeat)) {
            Remove-Item -LiteralPath $Svc.Heartbeat -Force -ErrorAction SilentlyContinue
        }
        return
    }
    # 同时处理「记录的 PID」与「端口占用 PID」：脱离启动时记录值可能是包装 powershell，
    # 只杀包装会留下占用端口的孤儿（实测 openllm/openrag 健康超时场景）。两处都杀才闭环。
    $targets = @()
    $pidToKill = Get-LastPid $Svc.Name
    if ($pidToKill -and (Get-Process -Id $pidToKill -ErrorAction SilentlyContinue)) { $targets += [int]$pidToKill }
    $portPid = Get-PortPid $Svc.Port
    if ($portPid -and ($targets -notcontains [int]$portPid)) { $targets += [int]$portPid }
    if ($targets.Count -gt 0) {
        foreach ($target in $targets) {
            Stop-Process -Id $target -Force -ErrorAction SilentlyContinue
        }
        Write-Log 'INFO' ("{0} 已停止（PID {1}，端口 {2}）" -f $Svc.Name, ($targets -join ','), $Svc.Port)
        Remove-Pid $Svc.Name
    }
    else {
        Write-Log 'INFO' ("{0} 未运行，无需停止" -f $Svc.Name)
    }
}

function Get-AllStatus {
    foreach ($svc in $services) {
        if ($svc.Kind -eq 'worker') {
            $workerProbe = Test-WorkerHealth -Svc $svc
            $status = if ($workerProbe.Healthy) {
                '健康 ✅'
            }
            elseif ($workerProbe.Detail -eq 'no_heartbeat') {
                '未启动'
            }
            else {
                ('未启动（{0}）' -f (Format-HealthDetail $workerProbe.Detail))
            }
            $pidInfo = if ($workerProbe.HeartbeatPid) { "PID=$($workerProbe.HeartbeatPid)" } else { 'PID=-' }
            "{0,-11} {1,-6} {2,-30} {3} {4}" -f $svc.Name, '-', $svc.Desc, $status, $pidInfo
            continue
        }
        $portPid = Get-PortPid $svc.Port
        $probe = Test-HealthProbe -Svc $svc
        # 单次探测超时不足以判定不可用：端口在监听时按 10s 预算重试一次（冷启动/GC 抖动）。
        if (-not $probe.Healthy -and $probe.Detail -eq 'timeout' -and $portPid) {
            $probe = Test-HealthProbe -Svc $svc -TimeoutSec 10
            if ($probe.Healthy) { $probe.Detail = 'ok_retry' }
        }
        $lastPid = Get-LastPid $svc.Name
        $status = '未启动'
        if ($portPid) { $status = '运行中' }
        if ($probe.Healthy) {
            $status = if ($probe.Detail -eq 'ok_retry') { '健康 ✅（重试后）' } else { '健康 ✅' }
        }
        elseif ($portPid) {
            $status = ('运行中（不健康 ⚠️：{0}）' -f (Format-HealthDetail $probe.Detail))
        }
        elseif ($lastPid) {
            $status = '未启动（进程在，端口未监听）'
        }
        $pidInfo = if ($portPid) { "PID=$portPid" } else { 'PID=-' }
        "{0,-11} {1,-6} {2,-30} {3} {4}" -f $svc.Name, $svc.Port, $svc.Desc, $status, $pidInfo
    }
}

# ---------------------------------------------------------------------------
# 拓扑排序（依赖分层，用于 start/stop 顺序）
# ---------------------------------------------------------------------------

$script:topoOrder = @()

function Get-TopoOrder {
    $script:topoOrder = @()
    $visited = @{}
    function Visit([string]$Name) {
        if ($visited[$Name]) { return }
        $visited[$Name] = $true
        $svc = Get-ServiceDef $Name
        foreach ($depName in $svc.Depends) { Visit $depName }
        $script:topoOrder += $Name
    }
    foreach ($svc in $services) { Visit $svc.Name }
    return $script:topoOrder
}

# ---------------------------------------------------------------------------
# Action 分发
# ---------------------------------------------------------------------------

function Get-EvidenceDir {
    if ($env:OPENBASE_EVIDENCE_ROOT) { return $env:OPENBASE_EVIDENCE_ROOT }
    return (Join-Path $ProjectRoot 'doc\test\evidence\ops')
}

function New-EvidencePath {
    param([string]$ActionName)
    $evidenceDir = Get-EvidenceDir
    New-Item -ItemType Directory -Force -Path $evidenceDir | Out-Null
    return (Join-Path $evidenceDir ("db-startup-probe-{0}-{1}.json" -f (Get-Date -Format 'yyyyMMdd-HHmmss'), $ActionName))
}

function New-DbEvidencePayload {
    param([string]$ActionName)
    return [ordered]@{
        schema_version    = 3
        tool              = 'service-orchestrator.ps1'
        action            = $ActionName
        generated_at      = (Get-Date).ToString('yyyy-MM-ddTHH:mm:sszzz')
        requested_mode    = $script:DbResolution.RequestedMode
        resolved_mode     = $script:DbResolution.Mode
        ok                = $script:DbResolution.Ok
        reason            = $script:DbResolution.Reason
        primary           = $script:DbResolution.Primary
        standby           = $script:DbResolution.Standby
        # 数据面探针原始结果（每目标 ok/layer/detail）+ 已切换设施 + 降级说明
        data_plane        = [ordered]@{
            probe_mode = $script:ProbeMode
            switched   = @($script:InfraSwitched)
            applied    = $script:InfraApplied
            degraded   = @($script:ProbeNotes)
            targets    = $script:ProbeResults
        }
        # 公共设施判定结果（PG 为唯一硬门禁；四设施仅告警/切换）
        dependencies      = $script:InfraStatus
        override_services = @($script:DbOverrides.Keys | Sort-Object)
        applied_endpoints = $script:DbAppliedEndpoints
        note              = '数据面探针（PG select 1 / Redis PING+DBSIZE / Qdrant collections / Neo4j RETURN 1 / MinIO ready）；DSN 脱敏；不改写 .env；切备用的数据同步问题暂时挂起'
    }
}

function Write-DbEvidence {
    param([string]$ActionName)
    $path = New-EvidencePath -ActionName $ActionName
    $payload = New-DbEvidencePayload -ActionName $ActionName
    ($payload | ConvertTo-Json -Depth 6) | Set-Content -LiteralPath $path -Encoding UTF8
    return $path
}

function Write-DbRecheckEvidence {
    param([string]$CurrentMode, [string]$DesiredMode, $PrimaryProbe, $StandbyProbe, [string]$Notice)

    $evidenceDir = Get-EvidenceDir
    New-Item -ItemType Directory -Force -Path $evidenceDir | Out-Null
    $path = Join-Path $evidenceDir ("db-monitor-recheck-{0}.json" -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
    $payload = [ordered]@{
        schema_version = 1
        tool           = 'service-orchestrator.ps1'
        action         = 'monitor-recheck'
        generated_at   = (Get-Date).ToString('yyyy-MM-ddTHH:mm:sszzz')
        current_mode   = $CurrentMode
        desired_mode   = $DesiredMode
        notice         = $Notice
        primary        = $PrimaryProbe
        standby        = $StandbyProbe
        dependencies   = $script:InfraStatus
        note           = '周期复检只提示、不自动回切运行中服务（避免连接池漂移）；回切需重启编排'
    }
    ($payload | ConvertTo-Json -Depth 6) | Set-Content -LiteralPath $path -Encoding UTF8
    return $path
}

function Get-DbSummary {
    $p = $script:DbResolution.Primary
    $s = $script:DbResolution.Standby
    return ("共享库探测：primary={0}:{1} healthy={2}（{3}，{4}ms）/ standby={5}:{6} healthy={7}（{8}，{9}ms）⇒ mode={10}（{11}）" -f `
        $p.Host, $p.Port, $p.Healthy, $p.Method, $p.LatencyMs, `
        $s.Host, $s.Port, $s.Healthy, $s.Method, $s.LatencyMs, `
        $script:DbResolution.Mode, $script:DbResolution.Reason)
}

function Assert-DbReadyOrExit {
    param([string]$ActionName)

    if ($DbMode -eq 'off') {
        Write-Log 'WARN' '共享库启动探测已关闭（-DbMode off），按配置文件地址启动'
        return
    }
    $evidence = Write-DbEvidence -ActionName $ActionName
    if ($script:DbResolution.Ok) {
        Write-Log 'INFO' (Get-DbSummary)
        if ($script:DbResolution.Mode -eq 'standby') {
            Write-Log 'WARN' ("备用库通道已启用（启动期环境覆盖，不改写 .env），覆盖服务：{0}" -f `
                ((@($script:DbOverrides.Keys) | Sort-Object) -join ','))
        }
        $infraSummary = Get-InfraSummary
        if ($infraSummary) { Write-Log 'INFO' $infraSummary }
        $infraSwitched = @($script:InfraSwitched)
        if ($infraSwitched.Count -gt 0) {
            Write-Log 'WARN' ("公共设施已切备用：{0}（数据面同步问题暂时挂起——备用数据可能为空或落后，请人工核对）" -f ($infraSwitched -join ','))
        }
        $infraDown = Get-InfraDownNames
        if ($infraDown.Count -gt 0) {
            Write-Log 'WARN' ("公共设施不可达：{0}（不阻断启动；可执行 D:\infra\start-infra.ps1 启动本机备用）" -f ($infraDown -join ','))
        }
        if ($script:ProbeMode -ne 'data-plane' -and @($script:ProbeNotes).Count -gt 0) {
            Write-Log 'WARN' ("数据面探针降级为 {0}：{1}" -f $script:ProbeMode, ((@($script:ProbeNotes) | Select-Object -First 3) -join '；'))
        }
        Write-Log 'INFO' "共享库探测证据：$evidence"
        return
    }
    Write-Log 'ERROR' (Get-DbSummary)
    Write-Log 'ERROR' "共享库探测证据：$evidence"
    if ($script:DbResolution.RequestedMode -in @('primary', 'standby')) {
        Write-Log 'ERROR' ("强制模式（{0}）目标不可达，拒绝启动任何服务（退出码 2）" -f $script:DbResolution.RequestedMode)
    } else {
        Write-Log 'ERROR' '主备均不可达，拒绝启动任何服务（退出码 2）；请先恢复主用或启动备用基础设施'
    }
    exit 2
}

function Invoke-DbChannelRecheck {
    # 周期复检（monitor）：只判定 + 提示，**不自动回切**运行中服务。
    if ($DbMode -eq 'off') { return }

    $primary = $script:DbPrimaryEndpoint
    $standby = $script:DbStandbyEndpoint

    # 复检同样走数据面（只探 PG 两端，避免每分钟把四设施也打一遍）
    $pgSpec = New-InfraProbeSpec -PgPrimaryHost $primary.Host -PgPrimaryPort $primary.Port `
        -PgStandbyHost $standby.Host -PgStandbyPort $standby.Port -Endpoints @{}
    Invoke-DataPlaneProbe -Spec $pgSpec | Out-Null

    $primaryProbe = Get-TargetHealth -Key 'pg.primary' -TargetHost $primary.Host -TargetPort $primary.Port -Postgres
    $standbyProbe = Get-TargetHealth -Key 'pg.standby' -TargetHost $standby.Host -TargetPort $standby.Port -Postgres

    $desiredMode = if ($primaryProbe.Healthy) { 'primary' } elseif ($standbyProbe.Healthy) { 'standby' } else { 'unavailable' }
    $currentMode = $script:DbResolution.Mode

    $notice = ''
    $level = 'WARN'
    if ($currentMode -eq 'standby' -and $primaryProbe.Healthy) {
        $notice = ("主用共享库已恢复（{0}:{1}），当前运行在备用通道；回切需在维护窗口重启编排（不自动回切）" -f $primary.Host, $primary.Port)
        $level = 'INFO'
    } elseif ($currentMode -eq 'standby' -and -not $standbyProbe.Healthy) {
        $notice = ("备用库通道亦不可达（primary healthy=false / standby {0}:{1} healthy=false），请立即恢复主用或本机备用" -f $standby.Host, $standby.Port)
        $level = 'ERROR'
    } elseif ($currentMode -eq 'primary' -and -not $primaryProbe.Healthy) {
        $notice = ("主用共享库失联（{0}:{1}），当前连接池仍指向主用；建议重启编排进入备用通道（standby healthy={2}）" -f `
            $primary.Host, $primary.Port, $standbyProbe.Healthy)
        $level = 'ERROR'
    }

    if (-not $notice) {
        $script:DbMonitorState.LastNotice = ''
        return
    }
    if ($script:DbMonitorState.LastNotice -eq $notice) { return }
    $script:DbMonitorState.LastNotice = $notice
    Write-Log $level $notice
    $evidence = Write-DbRecheckEvidence -CurrentMode $currentMode -DesiredMode $desiredMode `
        -PrimaryProbe (@{ Host = $primary.Host; Port = $primary.Port } + $primaryProbe) `
        -StandbyProbe (@{ Host = $standby.Host; Port = $standby.Port } + $standbyProbe) `
        -Notice $notice
    Write-Log 'INFO' "周期复检证据：$evidence"
}

function Invoke-DbCheck {
    param([switch]$AsJson)

    if ($DbMode -eq 'off') {
        if (-not $AsJson) { Write-Log 'WARN' '共享库启动探测已关闭（-DbMode off）' }
        if ($AsJson) {
            $offPayload = [ordered]@{
                schema_version = 3
                action         = 'dbcheck'
                ok             = $true
                requested_mode = $DbMode
                resolved_mode  = 'off'
                reason         = '探测关闭（-DbMode off）'
                data_plane     = [ordered]@{ probe_mode = 'off'; switched = @(); degraded = @(); targets = @{} }
            }
            Write-Host ($offPayload | ConvertTo-Json -Depth 5)
        }
        return 0
    }
    $evidence = Write-DbEvidence -ActionName 'dbcheck'
    if ($AsJson) {
        $payload = New-DbEvidencePayload -ActionName 'dbcheck'
        $payload['evidence_path'] = $evidence
        Write-Host ($payload | ConvertTo-Json -Depth 8)
        if (-not $script:DbResolution.Ok) { return 2 }
        return 0
    }
    Write-Host (Get-DbSummary)
    $infraSummary = Get-InfraSummary
    if ($infraSummary) { Write-Host $infraSummary }
    $infraSwitched = @($script:InfraSwitched)
    if ($infraSwitched.Count -gt 0) {
        Write-Host ("  公共设施已切备用：{0}（数据面同步挂起，备用数据可能为空或落后）" -f ($infraSwitched -join ','))
        foreach ($name in $infraSwitched) {
            $keys = @($script:InfraApplied[$name])
            if ($keys.Count -gt 0) { Write-Host ("    {0,-7} 覆盖键：{1}" -f $name, ($keys -join ',')) }
        }
    }
    $infraDown = Get-InfraDownNames
    if ($infraDown.Count -gt 0) {
        Write-Host ("  公共设施不可达：{0}（不阻断启动；可执行 D:\infra\start-infra.ps1）" -f ($infraDown -join ','))
    }
    if ($script:ProbeMode -ne 'data-plane' -and @($script:ProbeNotes).Count -gt 0) {
        Write-Host ("  数据面探针降级为 {0}：{1}" -f $script:ProbeMode, ((@($script:ProbeNotes) | Select-Object -First 3) -join '；'))
    }
    if ($script:DbAppliedEndpoints.Count -gt 0) {
        Write-Host '  备用通道生效目标（口令已脱敏）：'
        foreach ($key in ($script:DbAppliedEndpoints.Keys | Sort-Object)) {
            Write-Host ("    {0,-11} → {1}" -f $key, $script:DbAppliedEndpoints[$key])
        }
    }
    Write-Host ("  证据：{0}" -f $evidence)
    if (-not $script:DbResolution.Ok) {
        Write-Log 'ERROR' '主备均不可达（dbcheck 判定失败）'
        return 2
    }
    return 0
}

# 启动期环境一致性自检：把跨系统地址/超时等易漏配键的**实际生效值**写入启动日志，
# 避免「代码读 A 键、环境配 B 键」导致运行期才暴露（如 DPS_BASE_URL 与
# OPENBASE_DPS_UPSTREAM_BASE 语义不同）。口令一律脱敏，仅登记来源与取值。
function Write-EffectiveEnvSnapshot {
    $keys = @(
        'OPENBASE_LLM_UPSTREAM_BASE',
        'OPENBASE_RAG_UPSTREAM_BASE',
        'OPENBASE_MEMORY_UPSTREAM_BASE',
        'OPENBASE_DPS_UPSTREAM_BASE',
        'OPENBASE_MEMORY_UPSTREAM_TIMEOUT',
        'DEFAULT_LLM_MODEL',
        'DPS_BASE_URL',
        'OPENRAG_BASE_URL',
        'POSTGRES_URL',
        'REDIS_URL'
    )
    $envFile = Join-Path $ProjectRoot '.env'
    Write-Log 'INFO' '启动期环境生效值（优先级：进程环境 > .env.shared-infra > OpenBase/.env；口令已脱敏）：'
    foreach ($key in $keys) {
        $value = [Environment]::GetEnvironmentVariable($key, 'Process')
        $source = '进程环境'
        if (-not $value) {
            $value = Get-EnvFileValue -Path $SharedInfraFile -Key $key
            $source = '.env.shared-infra'
        }
        if (-not $value) {
            $value = Get-EnvFileValue -Path $envFile -Key $key
            $source = 'OpenBase/.env'
        }
        if (-not $value) {
            Write-Log 'WARN' ("  环境未设置 {0}（由服务自身 .env 或代码默认值兜底）" -f $key)
            continue
        }
        Write-Log 'INFO' ("  {0} = {1}（{2}）" -f $key, (Hide-DsnSecret $value), $source)
    }
}

function Invoke-Start {
    param([switch]$WithCheck)
    Assert-DbReadyOrExit -ActionName 'start'
    Write-EffectiveEnvSnapshot
    $targets = if ($Only.Count -gt 0) { $Only } else { ($services | ForEach-Object { $_.Name }) }
    $topo = Get-TopoOrder | Where-Object { $targets -contains $_ }
    Write-Log 'INFO' ("一键启动开始，服务拓扑序：{0}" -f ($topo -join ' → '))
    foreach ($name in $topo) {
        $svc = Get-ServiceDef $name
        if (-not $svc) { Write-Log 'WARN' "未知服务：$name"; continue }
        Start-Service $svc
    }
    # P-01：所有服务健康后预热首屏真实依赖链路（失败不阻断启动）
    Invoke-StackWarmup -Targets $targets | Out-Null
    Write-Log 'INFO' "一键启动完成，最终状态："
    Get-AllStatus
    if ($WithCheck) {
        Write-Log 'INFO' "开始全量服务检查..."
        Invoke-CheckAll
    }
}

# P-01：启动预热。健康探针只覆盖轻端点（/health、/openapi.json），前端首屏依赖的
# 聚合/列表查询仍处冷态（DPS 模板注册表惰性加载、OpenLLM dashboard 跨表聚合）。
# 本函数在全部服务启动后以真实身份串行请求首屏端点，把冷启动成本前移到启动阶段；
# 登录失败/单端点失败只告警，不改变启动结果（证据落 doc/test/evidence/ops/）。
function Invoke-StackWarmup {
    param([string[]]$Targets)

    if ($SkipWarmup) {
        Write-Log 'INFO' '启动预热已跳过（-SkipWarmup）'
        return $true
    }
    if (-not ($Targets -contains 'openbase')) {
        Write-Log 'INFO' '启动预热跳过：本次启动目标不含 openbase'
        return $true
    }

    $base = 'http://127.0.0.1:8000'
    $user = if ($env:OPENBASE_WARMUP_USER) { $env:OPENBASE_WARMUP_USER } else { 'admin' }
    $password = if ($env:OPENBASE_WARMUP_PASSWORD) { $env:OPENBASE_WARMUP_PASSWORD } else { 'admin123' }
    $stopwatch = [System.Diagnostics.Stopwatch]::StartNew()
    $token = $null
    try {
        $loginBody = @{ username = $user; password = $password } | ConvertTo-Json -Compress
        $login = Invoke-RestMethod -Uri "$base/api/v1/auth/login" -Method Post -ContentType 'application/json' -Body $loginBody -TimeoutSec 15
        $token = [string]$login.access_token
    }
    catch {
        Write-Log 'WARN' ("启动预热登录失败（不影响启动）：{0}" -f $_.Exception.Message)
    }
    $loginOk = [bool]$token

    # 顺序执行：dashboard 最慢且最影响首屏观感，放在模板/画像之前完成
    $endpoints = @(
        @{ Name = '平台用户数';     Path = '/api/v1/users' },
        # 通用代理通道：前端 governance.ts 的 OPENLLM = '/proxy/openllm/api/v1'
        @{ Name = 'Dashboard KPI'; Path = '/api/v1/proxy/openllm/api/v1/monitoring/dashboard?time_range=24h' },
        @{ Name = '画像模板列表';   Path = '/api/v1/dps-proxy/templates' },
        @{ Name = '画像列表';       Path = '/api/v1/dps-proxy/portraits' },
        @{ Name = '知识库集合';     Path = '/api/v1/rag-proxy/collections' },
        @{ Name = '记忆列表';       Path = '/api/v1/memory-proxy/memories' }
    )
    $items = @()
    if ($loginOk) {
        $headers = @{ Authorization = "Bearer $token" }
        foreach ($endpoint in $endpoints) {
            $itemWatch = [System.Diagnostics.Stopwatch]::StartNew()
            $status = $null
            $errorMessage = ''
            try {
                $response = Invoke-WebRequest -Uri ($base + $endpoint.Path) -Method Get -Headers $headers -TimeoutSec 30 -UseBasicParsing -ErrorAction Stop
                $status = [int]$response.StatusCode
            }
            catch {
                $exception = $_.Exception
                if ($exception.Response) { try { $status = [int]$exception.Response.StatusCode } catch { } }
                $errorMessage = $exception.Message
            }
            $itemWatch.Stop()
            $ok = ($null -ne $status -and $status -ge 200 -and $status -lt 300)
            $items += [ordered]@{
                name       = $endpoint.Name
                url        = $base + $endpoint.Path
                status     = $status
                elapsed_ms = [int]$itemWatch.Elapsed.TotalMilliseconds
                ok         = $ok
                error      = $errorMessage
            }
            $statusText = if ($null -ne $status) { [string]$status } else { 'n/a' }
            $suffix = if ($ok) { '' } else { '（' + $errorMessage + '）' }
            $level = if ($ok) { 'INFO' } else { 'WARN' }
            Write-Log $level ("预热 {0}：status={1} {2}ms{3}" -f $endpoint.Name, $statusText, [int]$itemWatch.Elapsed.TotalMilliseconds, $suffix)
        }
    }
    $stopwatch.Stop()

    $evidenceDir = Get-EvidenceDir
    New-Item -ItemType Directory -Force -Path $evidenceDir | Out-Null
    $evidencePath = Join-Path $evidenceDir ("startup-warmup-{0}.json" -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
    $payload = [ordered]@{
        schema_version   = 1
        action           = 'startup-warmup'
        generated_at     = (Get-Date).ToString('yyyy-MM-ddTHH:mm:sszzz')
        login_ok         = $loginOk
        items            = @($items)
        total_elapsed_ms = [int]$stopwatch.Elapsed.TotalMilliseconds
    }
    ($payload | ConvertTo-Json -Depth 5) | Set-Content -LiteralPath $evidencePath -Encoding UTF8

    $failed = @($items | Where-Object { -not $_.ok })
    if (-not $loginOk -or $failed.Count -gt 0) {
        Write-Log 'WARN' ("启动预热完成（登录={0}，失败项 {1}/{2}），证据：{3}" -f $loginOk, $failed.Count, @($items).Count, $evidencePath)
        return $false
    }
    Write-Log 'INFO' ("启动预热完成（{0} 个端点，总耗时 {1}ms），证据：{2}" -f @($items).Count, [int]$stopwatch.Elapsed.TotalMilliseconds, $evidencePath)
    return $true
}

function Invoke-Monitor {
    Assert-DbReadyOrExit -ActionName 'monitor'
    $recheckEvery = if ($DbRecheckSec -gt 0) { $DbRecheckSec } else { [Math]::Max(60, $Interval) }
    Write-Log 'INFO' ("监控模式启动：Interval={0}s，MaxRestarts={1}/服务，共享库周期复检={2}s" -f $Interval, $MaxRestarts, $recheckEvery)
    $restartCount = @{}
    $nextRecheckAt = (Get-Date).AddSeconds($recheckEvery)
    while ($true) {
        if ((Get-Date) -ge $nextRecheckAt) {
            Invoke-DbChannelRecheck
            $nextRecheckAt = (Get-Date).AddSeconds($recheckEvery)
        }
        foreach ($svc in $services) {
            if ($Only.Count -gt 0 -and $Only -notcontains $svc.Name) { continue }
            $healthy = Test-Health $svc
            # worker 无监听端口：健康由心跳判定，$portPid 恒为空（宕机即走重启分支）
            $portPid = if ($svc.Kind -eq 'worker') { $null } else { Get-PortPid $svc.Port }
            if ($healthy) {
                if ($restartCount.ContainsKey($svc.Name)) { $restartCount.Remove($svc.Name) }
                continue
            }
            if (-not $portPid) {
                # 服务未运行 → 启动
                $reason = if ($svc.Kind -eq 'worker') {
                    '心跳失效（{0}）' -f (Test-WorkerHealth -Svc $svc).Detail
                }
                else {
                    '端口 {0} 无监听' -f $svc.Port
                }
                Write-Log 'WARN' ("检测到 {0} 宕机（{1}），自动重启..." -f $svc.Name, $reason)
                $ok = Start-Service $svc
                if (-not $ok) {
                    $n = [int]$restartCount[$svc.Name] + 1
                    $restartCount[$svc.Name] = $n
                    Write-Log 'WARN' ("{0} 重启失败（第 {1}/{2} 次）" -f $svc.Name, $n, $MaxRestarts)
                    if ($n -ge $MaxRestarts) {
                        Write-Log 'ERROR' ("{0} 连续重启 {1} 次失败，停止自动重启（需人工介入）" -f $svc.Name, $MaxRestarts)
                        $restartCount[$svc.Name] = 0
                    }
                }
            }
            else {
                Write-Log 'WARN' ("{0} 端口 {1} 有监听但健康检查失败（PID {2}），跳过重启避免误杀" -f $svc.Name, $svc.Port, $portPid)
            }
        }
        Start-Sleep -Seconds $Interval
    }
}

function Invoke-CheckAll {
    param([switch]$OnlyAfterStart)
    $targets = if ($Only.Count -gt 0) { $Only } else { ($services | ForEach-Object { $_.Name }) }
    "===== 全量服务检查报告（{0}）=====" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
    $totalPass = 0; $totalFail = 0; $totalSkip = 0

    foreach ($svc in $services) {
        if ($targets -notcontains $svc.Name) { continue }
        if ($svc.Kind -eq 'worker') {
            ""  # 空行分隔
            "---- [{0}] {1}（worker，无端口）----" -f $svc.Name, $svc.Desc
            $workerProbe = Test-WorkerHealth -Svc $svc
            if ($workerProbe.Healthy) {
                $totalPass++
                "  [PASS] 心跳正常（PID {0}，{1}s 前）" -f $workerProbe.HeartbeatPid, $workerProbe.HeartbeatAgeSec
            }
            else {
                $totalFail++
                "  [FAIL] 心跳异常（{0}；文件：{1}）" -f (Format-HealthDetail $workerProbe.Detail), $svc.Heartbeat
            }
            continue
        }
        $baseUrl = if ($svc.CheckBase) { $svc.CheckBase } else { "http://127.0.0.1:{0}" -f $svc.Port }
        $portPid = Get-PortPid $svc.Port
        $up = [bool]$portPid

        ""  # 空行分隔
        "---- [{0}] {1}（端口 {2}）----" -f $svc.Name, $svc.Desc, $svc.Port
        if (-not $up) {
            $totalSkip++
            "  [SKIP] 服务未运行（端口 {0} 无监听）" -f $svc.Port
            continue
        }
        "  [INFO] 端口 {0} 监听中（PID {1}）" -f $svc.Port, $portPid

        # 1) 健康探活
        $healthy = Test-Health $svc
        if ($healthy) {
            $totalPass++
            "  [PASS] 健康探活 OK（{0}）" -f ($svc.Health -join ' / ')
        }
        else {
            $totalFail++
            "  [FAIL] 健康探活失败（{0}）" -f ($svc.Health -join ' / ')
        }

        # 2) 深度业务检查
        if ($svc.Checks) {
            foreach ($check in $svc.Checks) {
                $uri = $baseUrl + $check.Path
                try {
                    $params = @{
                        Uri = $uri
                        Method = $check.Method
                        TimeoutSec = 8
                        UseBasicParsing = $true
                        ErrorAction = 'Stop'
                    }
                    if ($check.Headers) { $params['Headers'] = $check.Headers }
                    $resp = Invoke-WebRequest @params
                    $code = [int]$resp.StatusCode
                    # 405 表示端点存在但方法不允许：对 GET 检查端点存在性场景按预期处理
                    if ($code -eq $check.Expect -or ($code -eq 405 -and $check.Expect -eq 405)) {
                        $totalPass++
                        "  [PASS] {0}（{1} {2} → {3}）" -f $check.Name, $check.Method, $check.Path, $code
                    }
                    else {
                        $totalFail++
                        "  [FAIL] {0}（{1} {2} → {3}，期望 {4}）" -f $check.Name, $check.Method, $check.Path, $code, $check.Expect
                    }
                }
                catch {
                    $err = $_.Exception
                    $msg = $err.Message
                    # 解析 HTTP 错误响应码（如 401/403/404/405）
                    $statusCode = $null
                    if ($err.Response) {
                        try { $statusCode = [int]$err.Response.StatusCode } catch { }
                    }
                    if ($statusCode -eq $check.Expect) {
                        $totalPass++
                        "  [PASS] {0}（{1} {2} → {3}，符合预期）" -f $check.Name, $check.Method, $check.Path, $statusCode
                    }
                    else {
                        $totalFail++
                        $detail = if ($statusCode) { "HTTP $statusCode" } else { $msg }
                        "  [FAIL] {0}（{1} {2} → {3}，期望 {4}）" -f $check.Name, $check.Method, $check.Path, $detail, $check.Expect
                    }
                }
            }
        }
    }

    "" 
    "===== 汇总：PASS {0} | FAIL {1} | SKIP {2} =====" -f $totalPass, $totalFail, $totalSkip
    if ($totalFail -gt 0) {
        Write-Log 'WARN' ("全量检查完成：{0} PASS / {1} FAIL / {2} SKIP" -f $totalPass, $totalFail, $totalSkip)
    }
    else {
        Write-Log 'INFO' ("全量检查完成：{0} PASS / {1} FAIL / {2} SKIP" -f $totalPass, $totalFail, $totalSkip)
    }
}

function Invoke-Status {
    "===== 多系统服务状态（{0}）=====" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
    "{0,-11} {1,-6} {2,-30} {3} {4}" -f '服务', '端口', '说明', '状态', 'PID'
    Get-AllStatus
    "================================="
    "脚本日志：$LogFile"
}

# R-384/BL-147-04：归档命名自检（**在系统临时目录内**完成，不触碰真实采集目录）。
# 目的：让「同日重复启动 → 归档改名」这条真实路径被实际执行并校验——
# 旧实现产出 <svc>-YYYYMMDD.err-HHmmss.log（适配器白名单不匹配、日志中心漏读），
# 新实现须产出 <svc>-YYYYMMDD-HHmmss[.err].<ext>。
function Test-ServiceLogArchiveSelfCheck {
    param([string]$VerifierPath)
    $selfCheckRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("openbase-namecheck-{0}" -f ([Guid]::NewGuid().ToString('N').Substring(0, 8)))
    $day = Get-Date -Format 'yyyyMMdd'
    $originalRoot = $script:ServiceLogDir
    $archiveLeaves = @()
    try {
        $script:ServiceLogDir = $selfCheckRoot
        foreach ($svc in ($services | Where-Object { $_.JsonStream })) {
            $svcDir = Get-ServiceLogDir $svc.Name
            New-Item -ItemType Directory -Force -Path $svcDir | Out-Null
            $names = Get-ServiceLogFileName -Svc $svc -Day $day
            foreach ($leaf in @($names.Out, $names.Err)) {
                # 造出「上一轮非空内容」→ 触发归档分支
                Set-Content -Path (Join-Path $svcDir $leaf) -Value '{"ts":"2026-01-01T00:00:00Z"}' -Encoding UTF8
            }
            $target = Initialize-ServiceLogTarget $svc
            foreach ($leaf in @($names.Out, $names.Err)) {
                if (Test-Path (Join-Path $svcDir $leaf)) {
                    throw ("归档自检失败：{0}/{1} 未被归档（重定向会覆盖历史输出）" -f $svc.Name, $leaf)
                }
            }
            foreach ($archived in @(Get-ChildItem -Path $svcDir -File)) {
                $archiveLeaves += ("{0}/{1}" -f $svc.Name, $archived.Name)
            }
            if (($target.Out -notlike ("*" + $names.Out)) -or ($target.Err -notlike ("*" + $names.Err))) {
                throw ("归档自检失败：{0} 返回目标与实际命名不一致" -f $svc.Name)
            }
        }
        $cliArgs = @($VerifierPath)
        foreach ($leaf in $archiveLeaves) { $cliArgs += @('--file', $leaf) }
        & python @cliArgs
        if ($LASTEXITCODE -ne 0) {
            throw "归档自检失败：归档文件名存在适配器不可见的形态"
        }
        "  [PASS] 归档自检通过：{0} 个归档文件全部被适配器白名单接受" -f $archiveLeaves.Count
    }
    finally {
        $script:ServiceLogDir = $originalRoot
        if (Test-Path $selfCheckRoot) { Remove-Item -Recurse -Force $selfCheckRoot -ErrorAction SilentlyContinue }
    }
}

# R-384/BL-147-04：采集文件命名实测（**不启停任何服务**；归档自检在系统临时目录内完成）。
# ① 打印各服务将产出的采集文件名（含归档样例），并把四仓条目交由
#    scripts/verify_repo_log_naming.py 以适配器白名单（REPO_LOG_NAME_RE，唯一判据）
#    逐条校验——非 0 退出即抛错（命名漂移不得静默放过）；
# ② 对在盘日志目录做一次实测扫描（修复前旧归档命名按 legacy 登记，不阻断）；
# ③ 归档命名自检（临时目录内实跑 Initialize-ServiceLogTarget）。
function Invoke-NameCheck {
    $day = Get-Date -Format 'yyyyMMdd'
    $stamp = Get-Date -Format 'HHmmss'
    $verifier = Join-Path (Split-Path $PSScriptRoot -Parent) 'scripts\verify_repo_log_naming.py'
    if (-not (Test-Path $verifier)) {
        throw "缺少命名校验脚本：$verifier"
    }
    "===== 采集文件命名实测（{0}）=====" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
    "采集根目录（ServiceLogRoot）：$ServiceLogDir"
    "{0,-11} {1,-10} {2,-30} {3,-30} {4}" -f '服务', '结构化流', 'stdout 采集文件', 'stderr 采集文件', '归档样例（stdout / stderr）'
    $entries = @()
    foreach ($svc in $services) {
        $names = Get-ServiceLogFileName -Svc $svc -Day $day
        $archiveOut = Get-ServiceLogArchiveName -LeafName $names.Out -Stamp $stamp
        $archiveErr = Get-ServiceLogArchiveName -LeafName $names.Err -Stamp $stamp
        $stream = if ($svc.JsonStream) { $svc.JsonStream } else { '-' }
        "{0,-11} {1,-10} {2,-30} {3,-30} {4} / {5}" -f $svc.Name, $stream, $names.Out, $names.Err, $archiveOut, $archiveErr
        foreach ($leaf in @($names.Out, $names.Err, $archiveOut, $archiveErr)) {
            $entries += ("{0}/{1}" -f $svc.Name, $leaf)
        }
    }
    "" 
    "---- ① 编排器命名校验（唯一判据 = REPO_LOG_NAME_RE）----"
    $cliArgs = @($verifier)
    foreach ($entry in $entries) { $cliArgs += @('--file', $entry) }
    & python @cliArgs
    if ($LASTEXITCODE -ne 0) {
        Write-Log 'ERROR' ("采集文件命名实测失败（退出码 {0}）：存在适配器不可见的命名" -f $LASTEXITCODE)
        throw "采集文件命名未对齐：请修正 Get-ServiceLogFileName / Get-ServiceLogArchiveName"
    }
    "" 
    "---- ② 在盘日志实测扫描（历史旧命名按 legacy 登记）----"
    & python $verifier --logs-root $ServiceLogDir --tolerate-legacy-err-archive
    if ($LASTEXITCODE -ne 0) {
        Write-Log 'WARN' ("在盘日志扫描存在不可见文件（退出码 {0}），请核对是否为新命名漂移" -f $LASTEXITCODE)
    }
    "" 
    "---- ③ 归档命名自检（临时目录内实跑归档路径）----"
    Test-ServiceLogArchiveSelfCheck -VerifierPath $verifier
    "" 
    "===== 命名实测完成（① 全部通过；② 结果见上；③ 归档自检已通过）====="
    "脚本日志：$LogFile"
}

function Invoke-Stop {
    $targets = if ($Only.Count -gt 0) { $Only } else { ($services | ForEach-Object { $_.Name }) }
    $topo = Get-TopoOrder | Where-Object { $targets -contains $_ }
    $reverse = @($topo | Select-Object -Last ($topo.Count)) | Select-Object -First $topo.Count
    [array]::Reverse($reverse)
    Write-Log 'INFO' ("停止服务（逆拓扑）：{0}" -f ($reverse -join ' ← '))
    foreach ($name in $reverse) {
        $svc = Get-ServiceDef $name
        if ($svc) { Stop-Service $svc }
    }
    Write-Log 'INFO' '停止完成'
}

switch ($Action) {
    'start'      { Invoke-Start }
    'startcheck' { Invoke-Start -WithCheck }
    'monitor'    { Invoke-Monitor }
    'status'     { Invoke-Status }
    'checkall'   { Invoke-CheckAll }
    'namecheck'  { Invoke-NameCheck }
    'stop'       { Invoke-Stop }
    'dbcheck'    { exit (Invoke-DbCheck -AsJson:$Json) }
}
