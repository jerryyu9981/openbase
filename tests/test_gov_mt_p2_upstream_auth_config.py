"""GOV-MT P2 收口：出站鉴权部署配置生成器单测（JWKS 配置 + SUBJECT_MAP）.

覆盖 scripts/gov_mt_p2_upstream_auth_config.py 的纯函数：
- build_subject_map：OpenBase/OpenLLM 用户按 username 精确匹配生成
  ``{"<ob_user_id>": "<openllm_uuid>"}`` 映射，输出命中/未命中清单；
- build_subject_map_from_manual：人工对照（username → username）解析为
  id 映射，未知 username 报错并列出；
- render_env_block：渲染 OpenLLM 侧环境变量块（JWKS_URL/aud/SUBJECT_MAP
  紧凑 JSON，键序稳定）；
- validate_jwks_document：JWKS 文档结构校验（keys 数组 / RSA / kid 匹配）。
"""

from __future__ import annotations

import pytest

from scripts.gov_mt_p2_upstream_auth_config import (
    build_subject_map,
    build_subject_map_from_manual,
    render_env_block,
    resolve_db_url,
    validate_jwks_document,
)

OB_USERS = [
    {"sub": "42", "username": "alice", "subject_type": "user"},
    {"sub": "7", "username": "bob", "subject_type": "user"},
    {"sub": "9", "username": "agent-ringbot", "subject_type": "agent"},
]
LLM_USERS = [
    {"uuid": "11111111-1111-1111-1111-111111111111", "username": "alice"},
    {"uuid": "22222222-2222-2222-2222-222222222222", "username": "bob"},
]


def test_build_subject_map_matches_by_username() -> None:
    mapping, matched, unmatched = build_subject_map(OB_USERS, LLM_USERS)
    assert mapping == {
        "42": "11111111-1111-1111-1111-111111111111",
        "7": "22222222-2222-2222-2222-222222222222",
    }
    assert {item["username"] for item in matched} == {"alice", "bob"}
    assert {item["username"] for item in unmatched} == {"agent-ringbot"}


def test_build_subject_map_empty_inputs() -> None:
    mapping, matched, unmatched = build_subject_map([], [])
    assert mapping == {} and matched == [] and unmatched == []


def test_build_subject_map_from_manual_resolves_ids() -> None:
    pairs = {"agent-ringbot": "alice"}
    mapping, matched, unmatched = build_subject_map_from_manual(pairs, OB_USERS, LLM_USERS)
    assert mapping == {"9": "11111111-1111-1111-1111-111111111111"}
    assert len(matched) == 1 and unmatched == []


def test_build_subject_map_from_manual_unknown_username() -> None:
    with pytest.raises(ValueError) as exc_info:
        build_subject_map_from_manual({"ghost": "alice"}, OB_USERS, LLM_USERS)
    assert "ghost" in str(exc_info.value)


def test_render_env_block_stable_and_compact() -> None:
    block = render_env_block(
        "http://127.0.0.1:8000/.well-known/jwks.json",
        {"42": "11111111-1111-1111-1111-111111111111"},
    )
    assert "OPENBASE_JWKS_URL=http://127.0.0.1:8000/.well-known/jwks.json" in block
    assert "OPENBASE_JWT_AUDIENCE=openllm" in block
    assert (
        'OPENBASE_SUBJECT_MAP={"42":"11111111-1111-1111-1111-111111111111"}'
        in block
    )
    # 渲染稳定：两次输出逐字节一致（键序确定）
    assert block == render_env_block(
        "http://127.0.0.1:8000/.well-known/jwks.json",
        {"42": "11111111-1111-1111-1111-111111111111"},
    )


def test_validate_jwks_document_accepts_matching_kid() -> None:
    document = {
        "keys": [
            {"kty": "RSA", "kid": "ob-ctx-2026a", "n": "x", "e": "AQAB"},
        ]
    }
    assert validate_jwks_document(document, "ob-ctx-2026a") == []


def test_validate_jwks_document_rejects_missing_kid_or_structure() -> None:
    errors = validate_jwks_document({"keys": [{"kty": "RSA", "kid": "other"}]}, "k1")
    assert any("kid" in item for item in errors)
    assert validate_jwks_document({}, "k1") != []
    assert validate_jwks_document({"keys": "bad"}, "k1") != []


def test_resolve_db_url_prefers_explicit_and_converts_driver(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.delenv("OPENBASE_DB_URL", raising=False)
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    assert (
        resolve_db_url("postgresql+asyncpg://u:p@h:5432/d", root=tmp_path)
        == "postgresql+asyncpg://u:p@h:5432/d"
    )
    env_file = tmp_path / ".env.shared-infra"
    env_file.write_text(
        'POSTGRES_URL=postgresql://nuct:secret@192.168.0.151:5432/nuct\n',
        encoding="utf-8",
    )
    assert (
        resolve_db_url("", root=tmp_path)
        == "postgresql+asyncpg://nuct:secret@192.168.0.151:5432/nuct"
    )
    assert resolve_db_url("", root=tmp_path).startswith("postgresql+asyncpg://")
