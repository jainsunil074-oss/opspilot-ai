import pytest

from backend.core.redaction import REDACTED, redact_text


@pytest.mark.parametrize(
    ("text", "secret", "kind"),
    [
        ("key AKIAIOSFODNN7EXAMPLE used", "AKIAIOSFODNN7EXAMPLE", "aws_access_key"),
        (
            "OPENAI sk-proj-abcdefghijklmnopqrstuvwx1234",
            "sk-proj-abcdefghijklmnopqrstuvwx1234",
            "openai_key",
        ),
        (
            "token ghp_abcdefghijklmnopqrstuvwxyz0123456789",
            "ghp_abcdefghijklmnopqrstuvwxyz0123456789",
            "github_token",
        ),
        ("slack xoxb-1234567890-abcdefghij", "xoxb-1234567890-abcdefghij", "slack_token"),
        ("Authorization: Bearer abcdef123456ghijkl", "abcdef123456ghijkl", "bearer_token"),
        ("password=hunter22 user=bob", "hunter22", "key_value_secret"),
        ('{"api_key": "AbC123xyz"}', "AbC123xyz", "key_value_secret"),
        ("postgres://app:S3cret!@db:5432/x", "S3cret!", "url_credentials"),
        ("card 4111 1111 1111 1111 charged", "4111 1111 1111 1111", "credit_card"),
        ("user jane.doe@example.com failed", "jane.doe@example.com", "email"),
    ],
)
def test_redacts_known_secret_types(text: str, secret: str, kind: str) -> None:
    result = redact_text(text)
    assert secret not in result.text
    assert REDACTED in result.text
    assert result.by_type.get(kind, 0) >= 1


def test_jwt_is_redacted() -> None:
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"
    assert jwt not in redact_text(f"token {jwt}").text


def test_private_key_block_is_redacted() -> None:
    text = "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\nabc\n-----END RSA PRIVATE KEY-----"
    result = redact_text(text)
    assert "MIIEow" not in result.text
    assert result.by_type["private_key"] == 1


def test_non_luhn_number_is_kept() -> None:
    # 16-digit order id failing the Luhn check must not be treated as a card number.
    assert "1234567812345678" in redact_text("order 1234567812345678").text


def test_plain_log_line_untouched() -> None:
    line = "2026-11-27T09:14:08Z ERROR [order-service] Database connection timeout after 3000ms"
    result = redact_text(line)
    assert result.text == line
    assert result.count == 0


def test_emails_can_be_kept() -> None:
    assert "a@b.io" in redact_text("from a@b.io", redact_emails=False).text
