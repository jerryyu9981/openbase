"""统一错误码定义."""

from enum import Enum


class ErrorCode(str, Enum):
    """OpenBase 统一错误码.

    分段规则：AUTH_* 鉴权授权 / PARAM_* 参数 / BIZ_* 业务 / SYS_* 系统 / STORAGE_* 存储。
    """

    # ---- 成功 ----
    OK = "0"

    # ---- 鉴权/授权 ----
    AUTH_UNAUTHORIZED = "AUTH_401"
    AUTH_FORBIDDEN = "AUTH_403"
    AUTH_TOKEN_EXPIRED = "AUTH_401_EXPIRED"
    AUTH_TOKEN_INVALID = "AUTH_401_INVALID"
    AUTH_RATE_LIMITED = "AUTH_429"
    AUTH_USER_DISABLED = "AUTH_401_DISABLED"

    # ---- 参数 ----
    # v1.4.6 Step 4 裁定（DEF-BE-146-006 / TD-新增-016）：请求参数校验失败统一
    # 返回 HTTP 400 + 码字面值 `PARAM_400`，对齐《OpenBase-API接口设计文档-v1.4.6》§5
    # （source 非法 / page 越界 / page_size 越界 / q 超长 / 时间窗非法 / 导出超限 同码）。
    # 原全局口径 `PARAM_422`（HTTP 422，FastAPI 默认语义）废止；因「导出超限」与
    # 「参数校验失败」共用同一码字面值，故合并为同一枚举成员（后者为兼容别名）。
    PARAM_VALIDATION_ERROR = "PARAM_400"
    PARAM_NOT_FOUND = "PARAM_404"
    PARAM_INVALID = "PARAM_INVALID"
    PARAM_AGGREGATE_STEP_INVALID = "PARAM_AGGREGATE_STEP_INVALID"
    # 需求 v1.1.0 AC-2.3 / AC-4.1：主体绑定 subject_type 非法、批量 >500 → 422
    # （与 DPS 侧 Pydantic 校验语义对齐：请求已到达绑定语义层但字段取值非法）
    PARAM_DPS_BINDING_INVALID = "PARAM_DPS_BINDING_INVALID"
    # 兼容别名：导出命中数超上限（> 10000）→ 与上同码（HTTP 400，detail 含 {matched, limit}）
    PARAM_EXPORT_LIMIT_EXCEEDED = "PARAM_400"

    # ---- 业务 ----
    BIZ_TENANT_EXISTS = "BIZ_TENANT_EXISTS"
    BIZ_TENANT_NOT_FOUND = "BIZ_TENANT_NOT_FOUND"
    BIZ_USER_EXISTS = "BIZ_USER_EXISTS"
    BIZ_ROLE_IN_USE = "BIZ_ROLE_IN_USE"
    BIZ_CONFIG_CONFLICT = "BIZ_CONFIG_CONFLICT"
    BIZ_NOT_FOUND = "BIZ_404"
    BIZ_CONFLICT = "BIZ_CONFLICT"
    BIZ_MODEL_QUOTA = "BIZ_MODEL_QUOTA"
    BIZ_AGGREGATE_PARTIAL_FAILURE = "BIZ_AGGREGATE_PARTIAL_FAILURE"
    # 需求 v1.1.0 §5.3：DPS 主体绑定上游不可达 → 502（区别于上游业务错误透传）
    BIZ_DPS_BINDING_UPSTREAM_ERROR = "BIZ_DPS_BINDING_UPSTREAM_ERROR"

    # ---- 权限（PERM_ 前缀，四维管理域） ----
    PERM_FORBIDDEN = "PERM_FORBIDDEN"
    # v1.4.6 契约对齐（设计 §5 错误码表）：日志/模块端点的权限不足统一字面值
    # `PERM_403`（原 AUTH_403 实现偏离设计，裁定「仅对齐 v1.4.6 面」）。历史遗留
    # PERM_FORBIDDEN / AUTH_403 保持现状，记入技术债务总表。
    PERM_403 = "PERM_403"
    # 需求 v1.1.0 §5.3：DPS 主体绑定端点权限不足 → 403
    PERM_DPS_BINDING_FORBIDDEN = "PERM_DPS_BINDING_FORBIDDEN"
    # E3-1 三权分立（G-02）：同一主体授予互斥职责 → 409（fail-closed）
    PERM_DUTY_CONFLICT = "PERM_DUTY_CONFLICT"

    # ---- P2-1 协议头/信任链（设计草案 §3.8 错误码表） ----
    # 非受信来源携带身份头（V-5 定案/D-V5）：门禁后入口校验 / 下游 K02 落地
    PERM_UNTRUSTED_IDENTITY_HEADER = "PERM_UNTRUSTED_IDENTITY_HEADER"
    # 委托请求 + DB 不可达/行缺失无法证明不变式（V-2/V-3 fail-closed）
    PERM_DELEGATION_VERIFY_UNAVAILABLE = "PERM_DELEGATION_VERIFY_UNAVAILABLE"
    # 规范头格式/类型非法（validate_identity_headers）
    PARAM_HEADER_FORMAT_INVALID = "PARAM_HEADER_FORMAT_INVALID"
    # 未绑定服务账号的 ob_k_/X-API-Key 匿名业务写被拒（D-V6，K03 收口后）
    PERM_SERVICE_KEY_WRITE_DENIED = "PERM_SERVICE_KEY_WRITE_DENIED"
    # X-Org-ID ≠ X-Tenant-ID 别名（§7.1 强模式，开关化；批次 2/T7 接线）
    BIZ_ORG_ALIAS_MISMATCH = "BIZ_ORG_ALIAS_MISMATCH"

    # ---- 存储 ----
    STORAGE_FILE_NOT_FOUND = "STORAGE_404"

    # ---- 系统 ----
    SYS_INTERNAL_ERROR = "SYS_500"
    SYS_UPSTREAM_ERROR = "SYS_502"
    SYS_TIMEOUT = "SYS_TIMEOUT"
    # v1.4.6 日志中心（INT-146-001）：单源不可用必须显式失败，不得静默返回空集。
    # 契约字面值取自《OpenBase-API接口设计文档-v1.4.6》§5「数据源不可用 → SYS_503 | 503 |
    # detail={"source":"<源>"}」，与《OpenBase-非功能设计说明-v1.4.6》§5 同口径。
    SYS_SOURCE_UNAVAILABLE = "SYS_503"

    # ---- 网关权限（PERM_ 前缀，统一网关域） ----
    PERM_GATEWAY_REGISTER = "PERM_GATEWAY_REGISTER"
    PERM_GATEWAY_AGGREGATE = "PERM_GATEWAY_AGGREGATE"
    PERM_GATEWAY_VIEW = "PERM_GATEWAY_VIEW"

    # ---- v1.4.1 服务 Key 认证 ----
    AUTH_API_KEY_INVALID = "AUTH_API_KEY_INVALID"
    PERM_API_KEY_SCOPE = "PERM_API_KEY_SCOPE"

    # ---- U1 统一身份收口（设计草案 §10.3，RA-01/OB-1 起逐步启用） ----
    AUTH_PRINCIPAL_DISABLED = "AUTH_PRINCIPAL_DISABLED"
    AUTH_TOKEN_STALE = "AUTH_TOKEN_STALE"
    BIZ_STATE_TRANSITION_INVALID = "BIZ_STATE_TRANSITION_INVALID"
    PERM_DELEGATION_CROSS_TENANT = "PERM_DELEGATION_CROSS_TENANT"
    PERM_DELEGATION_ROLE = "PERM_DELEGATION_ROLE"
    BIZ_PURGE_AUTH_REQUIRED = "BIZ_PURGE_AUTH_REQUIRED"
    BIZ_NOT_PURGEABLE = "BIZ_NOT_PURGEABLE"

    # ---- v1.4.6 模块启停（ADR-146-07 Step 3 定案：先留痕后生效） ----
    # 留痕通道不可用（OPENBASE_AUDIT_DB_PERSIST=0 或 audit_logs 落库失败）
    # → 拒绝变更并保持模块状态不变（fail-closed，不产生无留痕的状态漂移）
    BIZ_MODULE_SWITCH_AUDIT_UNAVAILABLE = "BIZ_MODULE_SWITCH_AUDIT_UNAVAILABLE"

    # ---- v1.4.6 日志中心导出（BL-146-06 / AC-146-06-4，ADR-146-04） ----
    # 导出留痕通道显式不可用（OPENBASE_AUDIT_DB_PERSIST=0）→ 拒绝导出并保持
    # 「导出 ⇔ 留痕」不变式（口径与 module.switch 的 fail-closed 一致）
    BIZ_LOG_EXPORT_AUDIT_UNAVAILABLE = "BIZ_LOG_EXPORT_AUDIT_UNAVAILABLE"


# HTTP 状态码映射
ERROR_HTTP_MAP: dict[ErrorCode, int] = {
    ErrorCode.AUTH_UNAUTHORIZED: 401,
    ErrorCode.AUTH_FORBIDDEN: 403,
    ErrorCode.AUTH_TOKEN_EXPIRED: 401,
    ErrorCode.AUTH_TOKEN_INVALID: 401,
    ErrorCode.AUTH_RATE_LIMITED: 429,
    ErrorCode.AUTH_USER_DISABLED: 401,
    # 参数校验失败（含导出超限，同码字面值）→ 400（v1.4.6 Step 4 裁定）
    ErrorCode.PARAM_VALIDATION_ERROR: 400,
    ErrorCode.PARAM_NOT_FOUND: 404,
    ErrorCode.PARAM_INVALID: 400,
    ErrorCode.PARAM_AGGREGATE_STEP_INVALID: 400,
    ErrorCode.PARAM_DPS_BINDING_INVALID: 422,
    ErrorCode.BIZ_TENANT_EXISTS: 409,
    ErrorCode.BIZ_TENANT_NOT_FOUND: 404,
    ErrorCode.BIZ_USER_EXISTS: 409,
    ErrorCode.BIZ_ROLE_IN_USE: 409,
    ErrorCode.BIZ_CONFIG_CONFLICT: 409,
    ErrorCode.BIZ_NOT_FOUND: 404,
    ErrorCode.BIZ_CONFLICT: 409,
    ErrorCode.BIZ_MODEL_QUOTA: 402,
    ErrorCode.BIZ_AGGREGATE_PARTIAL_FAILURE: 200,
    ErrorCode.BIZ_DPS_BINDING_UPSTREAM_ERROR: 502,
    ErrorCode.PERM_FORBIDDEN: 403,
    ErrorCode.PERM_403: 403,
    ErrorCode.PERM_DPS_BINDING_FORBIDDEN: 403,
    ErrorCode.PERM_DUTY_CONFLICT: 409,
    # P2-1 协议头/信任链
    ErrorCode.PERM_UNTRUSTED_IDENTITY_HEADER: 403,
    ErrorCode.PERM_DELEGATION_VERIFY_UNAVAILABLE: 403,
    ErrorCode.PARAM_HEADER_FORMAT_INVALID: 400,
    ErrorCode.PERM_SERVICE_KEY_WRITE_DENIED: 403,
    ErrorCode.BIZ_ORG_ALIAS_MISMATCH: 403,
    ErrorCode.STORAGE_FILE_NOT_FOUND: 404,
    ErrorCode.SYS_INTERNAL_ERROR: 500,
    ErrorCode.SYS_UPSTREAM_ERROR: 502,
    ErrorCode.SYS_TIMEOUT: 503,
    # 单源不可用（数据源/DB 连接失败）→ 503（不静默降级为 200 + 空集）
    ErrorCode.SYS_SOURCE_UNAVAILABLE: 503,
    ErrorCode.PERM_GATEWAY_REGISTER: 403,
    ErrorCode.PERM_GATEWAY_AGGREGATE: 403,
    ErrorCode.PERM_GATEWAY_VIEW: 403,
    ErrorCode.AUTH_API_KEY_INVALID: 401,
    ErrorCode.PERM_API_KEY_SCOPE: 403,
    # U1 统一身份收口（§10.3）
    ErrorCode.AUTH_PRINCIPAL_DISABLED: 401,
    ErrorCode.AUTH_TOKEN_STALE: 401,
    ErrorCode.BIZ_STATE_TRANSITION_INVALID: 400,
    ErrorCode.PERM_DELEGATION_CROSS_TENANT: 403,
    ErrorCode.PERM_DELEGATION_ROLE: 403,
    ErrorCode.BIZ_PURGE_AUTH_REQUIRED: 403,
    ErrorCode.BIZ_NOT_PURGEABLE: 400,
    # v1.4.6 模块启停：留痕通道不可用 → 503（依赖不可用，变更被拒绝且状态不变）
    ErrorCode.BIZ_MODULE_SWITCH_AUDIT_UNAVAILABLE: 503,
    # v1.4.6 日志导出：留痕通道不可用 → 503（同口径 fail-closed：拒绝导出，不产出无留痕文件）
    ErrorCode.BIZ_LOG_EXPORT_AUDIT_UNAVAILABLE: 503,
}
