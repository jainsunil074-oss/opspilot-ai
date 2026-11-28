from datetime import UTC, datetime, timedelta

import jwt
import pytest

from backend.core.config import Settings, get_settings
from backend.core.exceptions import UnauthorizedError
from backend.core.llm import estimate_cost
from backend.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)


def test_password_hash_roundtrip() -> None:
    hashed = hash_password("correct horse battery")
    assert hashed != "correct horse battery"
    assert verify_password("correct horse battery", hashed)
    assert not verify_password("wrong", hashed)
    assert not verify_password("x" * 100, hashed)


def test_overlong_password_rejected() -> None:
    with pytest.raises(ValueError):
        hash_password("x" * 73)


def test_token_roundtrip() -> None:
    token, expires_in = create_access_token("user-1", tenant_id="t-1", role="admin")
    claims = decode_access_token(token)
    assert claims["sub"] == "user-1" and claims["tid"] == "t-1" and claims["role"] == "admin"
    assert expires_in > 0


def test_tampered_and_expired_tokens_rejected() -> None:
    token, _ = create_access_token("u", tenant_id="t", role="viewer")
    with pytest.raises(UnauthorizedError):
        decode_access_token(token[:-2] + ("AA" if not token.endswith("AA") else "BB"))
    settings = get_settings()
    expired = jwt.encode(
        {
            "sub": "u",
            "tid": "t",
            "role": "viewer",
            "iss": "opspilot-ai",
            "exp": datetime.now(UTC) - timedelta(minutes=1),
        },
        settings.secret_key,
        algorithm="HS256",
    )
    with pytest.raises(UnauthorizedError, match="expired"):
        decode_access_token(expired)
    forged = jwt.encode(
        {
            "sub": "u",
            "tid": "t",
            "role": "admin",
            "iss": "opspilot-ai",
            "exp": datetime.now(UTC) + timedelta(hours=1),
        },
        "x" * 40,
        algorithm="HS256",
    )
    with pytest.raises(UnauthorizedError):
        decode_access_token(forged)


def test_database_url_normalisation() -> None:
    assert (
        Settings(database_url="postgres://u:p@h:5432/d").database_url
        == "postgresql+psycopg://u:p@h:5432/d"
    )
    assert (
        Settings(database_url="postgresql://u:p@h/d").database_url == "postgresql+psycopg://u:p@h/d"
    )


def test_csv_settings_parsing() -> None:
    s = Settings(cors_origins="http://a, http://b", critical_services="pay,auth")  # type: ignore[arg-type]
    assert s.cors_origins == ["http://a", "http://b"]
    assert s.critical_services == ["pay", "auth"]


def test_production_requires_real_secrets() -> None:
    with pytest.raises(ValueError, match="SECRET_KEY"):
        Settings(app_env="production")
    with pytest.raises(ValueError, match="ADMIN_PASSWORD"):
        Settings(app_env="production", secret_key="s" * 40)
    assert Settings(
        app_env="production", secret_key="s" * 40, admin_password="Another-Strong-Pass1"
    )


def test_llm_disabled_without_key() -> None:
    assert not Settings(openai_api_key="").llm_enabled
    assert Settings(openai_api_key="sk-test").llm_enabled


def test_cost_estimation() -> None:
    assert estimate_cost("gpt-4o-mini", 1_000_000, 0) == pytest.approx(0.15)
    assert estimate_cost("gpt-4o-mini-2024-07-18", 0, 1_000_000) == pytest.approx(0.60)
    assert estimate_cost("unknown-model", 1000, 1000) == 0.0
