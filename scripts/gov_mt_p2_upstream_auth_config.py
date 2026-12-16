"""GOV-MT P2 收口：OpenLLM 出站鉴权部署配置生成器（JWKS 配置 + SUBJECT_MAP）.

背景：OpenBase llm_proxy 出站鉴权切换（``OPENBASE_LLM_UPSTREAM_AUTH`` 三档，
v1.16.0）启用 ``jwt`` 档前，OpenLLM 直连消费侧需配置三个环境变量：

- ``OPENBASE_JWKS_URL``      ：OpenBase JWKS 端点（GET /.well-known/jwks.json）
- ``OPENBASE_JWT_AUDIENCE``  ：收口口径固定 ``openllm``（ctx-jwt-v1 受众）
- ``OPENBASE_SUBJECT_MAP``   ：OpenBase 主体 → OpenLLM 本地用户 UUID 映射
  （未映射即拒绝，fail-closed；见 OpenLLM openbase_jwt.local_subject_for）

本工具从两侧用户库生成 ``OPENBASE_SUBJECT_MAP`` 并输出可核对的部署配置块：

用法:
    python scripts/gov_mt_p2_upstream_auth_config.py                # username 精确匹配
    python scripts/gov_mt_p2_upstream_auth_config.py --manual m.json # 人工对照
    python scripts/gov_mt_p2_upstream_auth_config.py --probe-jwks    # 附带 JWKS 自检

人工对照 JSON（OpenLLM username 缺省取 OpenBase 同名）：
    {"agent-ringbot": "alice"}
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# ---------------------------------------------------------------------------
# 纯函数（单测覆盖）
# ---------------------------------------------------------------------------

JWKS_PATH = "/.well-known/jwks.json"
DEFAULT_AUDIENCE = "openllm"


def build_subject_map(
    ob_users: list[dict], llm_users: list[dict]
) -> tuple[dict[str, str], list[dict], list[dict]]:
    """OpenBase/OpenLLM 用户按 username 精确匹配生成 SUBJECT_MAP.

    Args:
        ob_users: OpenBase 用户 ``{sub, username, subject_type}``。
        llm_users: OpenLLM 用户 ``{uuid, username}``。

    Returns:
        ``(mapping, matched, unmatched)``：``mapping`` 形如
        ``{"<ob_user_id>": "<openllm_uuid>"}``；``matched``/``unmatched``
        为 OpenBase 侧命中/未命中清单（供人工核对与补充对照）。
    """
    llm_by_username = {
        str(item.get("username") or ""): str(item.get("uuid") or "")
        for item in llm_users
    }
    mapping: dict[str, str] = {}
    matched: list[dict] = []
    unmatched: list[dict] = []
    for user in ob_users:
        username = str(user.get("username") or "")
        local_uuid = llm_by_username.get(username) or ""
        if local_uuid:
            mapping[str(user.get("sub"))] = local_uuid
            matched.append(user)
        else:
            unmatched.append(user)
    return mapping, matched, unmatched


def build_subject_map_from_manual(
    pairs: dict[str, str],
    ob_users: list[dict],
    llm_users: list[dict],
) -> tuple[dict[str, str], list[dict], list[dict]]:
    """按人工对照（OpenBase username → OpenLLM username）解析 id 映射.

    OpenLLM username 缺省取 OpenBase 同名；任一 username 在对应用户库不存在
    → ``ValueError``（列出全部未知项，fail-fast 避免静默漏配）。
    """
    ob_by_username = {
        str(item.get("username") or ""): item for item in ob_users
    }
    llm_by_username = {
        str(item.get("username") or ""): str(item.get("uuid") or "")
        for item in llm_users
    }
    unknown = sorted(
        {
            name
            for ob_name, llm_name in pairs.items()
            if ob_name not in ob_by_username
            or (llm_name or ob_name) not in llm_by_username
            for name in ({ob_name, llm_name or ob_name})
        }
    )
    if unknown:
        raise ValueError(f"对照表中未知 username：{unknown}")

    mapping: dict[str, str] = {}
    matched: list[dict] = []
    for ob_name, llm_name in pairs.items():
        ob_user = ob_by_username[ob_name]
        mapping[str(ob_user.get("sub"))] = llm_by_username[llm_name or ob_name]
        matched.append(ob_user)
    return mapping, matched, []


def render_env_block(
    jwks_url: str, subject_map: dict[str, str], audience: str = DEFAULT_AUDIENCE
) -> str:
    """渲染 OpenLLM 侧环境变量块（紧凑 JSON、键序稳定、可逐字节复核）."""
    subject_json = json.dumps(
        dict(sorted(subject_map.items())), ensure_ascii=False, separators=(",", ":")
    )
    return "\n".join(
        (
            f"OPENBASE_JWKS_URL={jwks_url.rstrip('/')}{JWKS_PATH}",
            f"OPENBASE_JWT_AUDIENCE={audience}",
            f"OPENBASE_SUBJECT_MAP={subject_json}",
        )
    )


def validate_jwks_document(document: dict, expected_kid: str) -> list[str]:
    """校验 JWKS 文档结构与 kid 一致性；返回错误清单（空 = 通过）."""
    errors: list[str] = []
    keys = document.get("keys")
    if not isinstance(keys, list) or not keys:
        return ["JWKS 文档缺少非空 keys 数组"]
    kids = set()
    for entry in keys:
        if not isinstance(entry, dict) or entry.get("kty") != "RSA":
            errors.append("存在非 RSA 公钥项")
            continue
        kids.add(str(entry.get("kid") or ""))
    if expected_kid and expected_kid not in kids:
        errors.append(
            f"JWKS 未包含 OpenBase 签发 kid={expected_kid!r}（实际：{sorted(kids)}）"
        )
    return errors


# ---------------------------------------------------------------------------
# DB / IO（运行期）
# ---------------------------------------------------------------------------

ACTIVE_STATUS = 1
ACTIVE_STATE = "active"

OB_USERS_SQL = (
    "SELECT id, username, subject_type FROM openbase.users "
    "WHERE status = :status AND status_state = :state ORDER BY id"
)
LLM_USERS_SQL = "SELECT id, username FROM public.users ORDER BY username"


def resolve_db_url(explicit: str = "", root: Path | None = None) -> str:
    """解析共享 PG 连接串：显式参数 > 进程环境 > .env.shared-infra > 本地默认.

    OpenBase（openbase schema）与 OpenLLM（public schema）共用同一 PostgreSQL
    （.env.shared-infra POSTGRES_URL 约定）；SQL 已带 schema 前缀，同一连接串
    可同时服务两侧查询。
    """
    import os

    raw = (
        explicit
        or os.environ.get("OPENBASE_DB_URL")
        or os.environ.get("POSTGRES_URL")
        or ""
    )
    if not raw:
        env_file = (root or Path(__file__).resolve().parent.parent) / ".env.shared-infra"
        if env_file.exists():
            for line in env_file.read_text(encoding="utf-8").splitlines():
                if line.strip().startswith("POSTGRES_URL="):
                    raw = line.split("=", 1)[1].strip().strip('"').strip("'")
                    break
    if not raw:
        return "postgresql+asyncpg://postgres:postgres@localhost:5432/openbase"
    if raw.startswith("postgresql://"):
        raw = raw.replace("postgresql://", "postgresql+asyncpg://", 1)
    return raw


async def _fetch_users(db_url: str, sql: str) -> list[dict]:
    """按共享 PG 连接串执行用户查询（SQL 自带 schema 前缀）."""
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(db_url)
    try:
        async with engine.connect() as conn:
            result = await conn.execute(
                text(sql),
                {"status": ACTIVE_STATUS, "state": ACTIVE_STATE}
                if ":status" in sql
                else {},
            )
            return [dict(row._mapping) for row in result]
    finally:
        await engine.dispose()


def _probe_jwks(base_url: str, expected_kid: str) -> int:
    """拉取 JWKS 端点自检（kid 与 OpenBase 签发配置一致）；返回退出码."""
    import httpx

    from openbase.settings import get_settings

    settings = get_settings()
    url = f"{base_url.rstrip('/')}{JWKS_PATH}"
    try:
        response = httpx.get(url, timeout=5.0)
        response.raise_for_status()
    except Exception as exc:  # noqa: BLE001 - 自检工具，失败原因直出
        print(f"[fail] JWKS 拉取失败 {url}：{exc}")
        return 1
    errors = validate_jwks_document(
        response.json(), (settings.jwt_signing_kid or "").strip() or expected_kid
    )
    if errors:
        for item in errors:
            print(f"[fail] {item}")
        return 1
    print(f"[ok] JWKS 端点自检通过：{url}")
    return 0


async def _run(args: argparse.Namespace) -> int:
    from openbase.settings import get_settings

    settings = get_settings()
    ob_db_url = resolve_db_url(args.db_url)
    ob_users = await _fetch_users(ob_db_url, OB_USERS_SQL)
    llm_users = await _fetch_users(ob_db_url, LLM_USERS_SQL)
    ob_users = [
        {
            "sub": str(row["id"]),
            "username": str(row["username"] or ""),
            "subject_type": str(row.get("subject_type") or "user"),
        }
        for row in ob_users
    ]
    llm_users = [
        {"uuid": str(row["id"]), "username": str(row["username"] or "")}
        for row in llm_users
    ]

    if args.manual:
        pairs = json.loads(Path(args.manual).read_text(encoding="utf-8"))
        mapping, matched, unmatched = build_subject_map_from_manual(
            pairs, ob_users, llm_users
        )
    else:
        mapping, matched, unmatched = build_subject_map(ob_users, llm_users)

    print("=== 命中（自动映射） ===")
    for item in matched:
        print(
            f"  ob_sub={item['sub']}  {item['username']}  "
            f"({item['subject_type']}) -> {mapping[item['sub']]}"
        )
    print("=== 未命中（需人工对照后 --manual 补充） ===")
    for item in unmatched:
        print(f"  ob_sub={item['sub']}  {item['username']}  ({item['subject_type']})")

    print()
    print("=== OpenLLM 侧环境变量（.env 追加） ===")
    print(render_env_block(args.openbase_base_url, mapping))
    print()
    print("=== OpenBase 侧核对项 ===")
    print(
        f"  RS256 材料: key_path={'已配置' if settings.jwt_rsa_private_key_path else '未配置'}"
        f"  kid={settings.jwt_signing_kid or '未配置'}"
    )
    print(f"  出站档位目标: OPENBASE_LLM_UPSTREAM_AUTH={args.target_mode}")
    print("  联调顺序建议: shadow（观测）→ jwt（切换）→ 吊销静态 Key")
    if args.probe_jwks:
        print()
        return _probe_jwks(args.openbase_base_url, "")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="GOV-MT P2：OpenLLM 出站鉴权部署配置生成器（JWKS + SUBJECT_MAP）"
    )
    parser.add_argument(
        "--manual", help="人工对照 JSON（OpenBase username → OpenLLM username）"
    )
    parser.add_argument(
        "--db-url",
        default="",
        help="共享 PG 连接串（缺省：进程环境 > .env.shared-infra > 本地默认）",
    )
    parser.add_argument(
        "--openbase-base-url",
        default="http://127.0.0.1:8000",
        help="OpenBase 服务基址（JWKS 端点所在）",
    )
    parser.add_argument(
        "--target-mode",
        default="shadow",
        choices=("shadow", "jwt"),
        help="出站档位目标（输出核对项用）",
    )
    parser.add_argument(
        "--probe-jwks",
        action="store_true",
        help="附带 JWKS 端点自检（拉取并核对 kid）",
    )
    args = parser.parse_args()
    return asyncio.run(_run(args))


if __name__ == "__main__":
    sys.exit(main())
