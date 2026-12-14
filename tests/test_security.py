from __future__ import annotations

from app.security import (
    clear_login_failures,
    hash_password,
    login_allowed,
    register_login_failure,
    safe_next_url,
    verify_password,
)


def test_password_hash_roundtrip() -> None:
    stored = hash_password("un-mot-de-passe-solide")

    assert stored.startswith("pbkdf2_sha256$390000$")
    assert verify_password("un-mot-de-passe-solide", stored) is True
    assert verify_password("mauvais-mot-de-passe", stored) is False


def test_verify_password_rejects_malformed_hashes() -> None:
    assert verify_password("x", "") is False
    assert verify_password("x", "plain-text") is False
    assert verify_password("x", "bcrypt$12$salt$hash") is False
    assert verify_password("x", "pbkdf2_sha256$not-a-number$salt$hash") is False


def test_safe_next_url_blocks_external_redirects() -> None:
    assert safe_next_url("/offers?q=solaire") == "/offers?q=solaire"
    assert safe_next_url("//evil.example") == "/"
    assert safe_next_url("https://evil.example") == "/"
    assert safe_next_url("javascript:alert(1)") == "/"
    assert safe_next_url("/ok\r\nLocation: https://evil.example") == "/"
    assert safe_next_url(None) == "/"


def test_login_throttling_per_ip() -> None:
    ip = "203.0.113.9"
    clear_login_failures(ip)

    for _ in range(7):
        assert login_allowed(ip) is True
        register_login_failure(ip)

    assert login_allowed(ip) is True
    register_login_failure(ip)
    assert login_allowed(ip) is False
    assert login_allowed("198.51.100.4") is True

    clear_login_failures(ip)
    assert login_allowed(ip) is True
