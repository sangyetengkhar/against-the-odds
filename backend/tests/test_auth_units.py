"""Unit tests for the authentication building blocks: tokens, settings, passwords, validation,
the rate limiter and the client address. No database, no network."""

import base64
import json
import threading
import time
import warnings
from typing import Any

import jwt
import pytest
from api_support import JWT_SECRET, api_settings
from jwt.warnings import InsecureKeyLengthWarning
from pydantic import ValidationError

from app.api.request_values import client_address
from app.auth.passwords import dummy_hash, hash_password, password_bytes, password_matches
from app.auth.rate_limit import FixedWindowRateLimiter, client_key
from app.auth.tokens import InvalidTokenError, TokenService, token_lifetime_seconds
from app.auth.validation import validate_login, validate_register
from app.errors import AppError

NOW_MS = 1_796_000_000_123
NOW_S = NOW_MS // 1000


class Clock:
    def __init__(self, now_ms: float = NOW_MS) -> None:
        self.now_ms = now_ms

    def __call__(self) -> float:
        return self.now_ms


def tokens(clock: Clock | None = None, expires_in: str = "7d") -> TokenService:
    return TokenService(JWT_SECRET, expires_in, clock=clock or Clock())


def forged(payload: dict[str, Any], *, secret: str = JWT_SECRET, algorithm: str = "HS256") -> str:
    with warnings.catch_warnings():
        # The synthetic secret is shorter than PyJWT recommends for HS384; this forges a token
        # with the real secret and another algorithm, which verification must refuse.
        warnings.simplefilter("ignore", InsecureKeyLengthWarning)
        return jwt.encode(payload, secret, algorithm=algorithm)


# ---- Tokens ----


def pad(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def test_a_token_has_expresss_header_and_claims_in_order() -> None:
    token = tokens().sign(7)
    header, payload, _signature = token.split(".")
    assert pad(header) == b'{"alg":"HS256","typ":"JWT"}'
    assert json.loads(pad(payload)) == {"sub": "7", "iat": NOW_S, "exp": NOW_S + 604800}
    assert list(json.loads(pad(payload))) == ["sub", "iat", "exp"]


def test_a_token_is_valid_until_the_second_it_expires() -> None:
    clock = Clock()
    service = tokens(clock, "1h")
    token = service.sign(5)
    clock.now_ms = (NOW_S + 3600) * 1000 - 1
    assert service.verify(token) == 5
    clock.now_ms = (NOW_S + 3600) * 1000  # jsonwebtoken: expired once now >= exp
    with pytest.raises(InvalidTokenError):
        service.verify(token)


@pytest.mark.parametrize(
    "token",
    [
        forged({"sub": "1", "iat": NOW_S, "exp": NOW_S + 60}, secret="another-secret-of-at-least-32-bytes!"),  # noqa: S106 - synthetic
        forged({"sub": "1", "iat": NOW_S, "exp": NOW_S + 60}, algorithm="HS384"),
        forged({"sub": "1", "exp": NOW_S + 60}),
        forged({"sub": "1", "iat": NOW_S}),
        forged({"iat": NOW_S, "exp": NOW_S + 60}),
        forged({"sub": 1, "iat": NOW_S, "exp": NOW_S + 60}),
        forged({"sub": "0", "iat": NOW_S, "exp": NOW_S + 60}),
        forged({"sub": "-1", "iat": NOW_S, "exp": NOW_S + 60}),
        forged({"sub": "01", "iat": NOW_S, "exp": NOW_S + 60}),
        forged({"sub": "1.0", "iat": NOW_S, "exp": NOW_S + 60}),
        forged({"sub": " 1", "iat": NOW_S, "exp": NOW_S + 60}),
        forged({"sub": "\u0661", "iat": NOW_S, "exp": NOW_S + 60}),  # an Arabic-Indic digit
        forged({"sub": "2147483648", "iat": NOW_S, "exp": NOW_S + 60}),
        forged({"sub": "1", "iat": NOW_S + 5, "exp": NOW_S + 60}),  # issued in the future
        forged({"sub": "1", "iat": "now", "exp": NOW_S + 60}),
        forged({"sub": "1", "iat": NOW_S, "exp": True}),
        forged({"sub": "1", "iat": NOW_S, "exp": NOW_S + 60, "nbf": NOW_S + 1}),
        "not.a.token",
        "",
        "a.b",
    ],
)
def test_invalid_tokens_are_refused_without_a_reason(token: str) -> None:
    with pytest.raises(InvalidTokenError) as raised:
        tokens().verify(token)
    assert str(raised.value) == ""
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None


def test_an_unsigned_token_is_refused() -> None:
    header = base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').rstrip(b"=").decode()
    body = base64.urlsafe_b64encode(json.dumps({"sub": "1", "iat": NOW_S, "exp": NOW_S + 60}).encode())
    with pytest.raises(InvalidTokenError):
        tokens().verify(f"{header}.{body.rstrip(b'=').decode()}.")


def test_the_largest_user_id_and_a_reached_nbf_are_accepted() -> None:
    token = forged({"sub": "2147483647", "iat": NOW_S, "exp": NOW_S + 60, "nbf": NOW_S})
    assert tokens().verify(token) == 2147483647


def test_secrets_shorter_than_32_bytes_are_refused_and_never_shown() -> None:
    with pytest.raises(ValueError, match="at least 32 bytes") as raised:
        TokenService("short-secret", "7d", clock=Clock())
    assert "short-secret" not in str(raised.value)
    assert "short-secret" not in repr(tokens())


@pytest.mark.parametrize(
    ("text", "seconds"),
    [("7d", 604800), ("12h", 43200), ("90m", 5400), ("1.5s", 1), ("3600", 3), ("1000", 1), ("100y", 3155760000)],
)
def test_token_lifetimes(text: str, seconds: int) -> None:
    assert token_lifetime_seconds(text) == seconds


@pytest.mark.parametrize("text", ["abc", "7 days later", "999", "-1d", "0", "101y", "1e3", "\u0667d"])
def test_invalid_lifetimes_are_refused_at_startup_without_the_value(text: str) -> None:
    with pytest.raises(ValidationError) as raised:
        api_settings(jwt_expires_in=text)
    assert "JWT_EXPIRES_IN" in str(raised.value)
    if len(text) > 2:
        assert text not in str(raised.value)


# ---- Passwords ----


def test_hashes_use_work_factor_12_and_never_contain_the_password() -> None:
    hashed = hash_password("secret123")
    assert hashed.startswith("$2b$12$")
    assert "secret123" not in hashed
    assert password_matches("secret123", hashed)
    assert not password_matches("secret124", hashed)


def test_the_dummy_hash_is_made_once_and_matches_no_ordinary_password() -> None:
    assert dummy_hash() is dummy_hash()
    assert dummy_hash().startswith("$2b$12$")
    assert not password_matches("secret123", dummy_hash())


def test_password_bytes_keep_lone_surrogates_and_nul() -> None:
    assert password_bytes("a\ud800b") == b"a\xed\xa0\x80b"
    assert password_bytes("a\x00b") == b"a\x00b"
    assert len(password_bytes("\u00e9" * 100)) == 72


# ---- Validation ----


def details(error: pytest.ExceptionInfo[AppError]) -> Any:
    assert error.value.status_code == 400
    assert error.value.message == "Please fix the highlighted fields"
    return error.value.details


def test_register_reports_every_invalid_field() -> None:
    with pytest.raises(AppError) as raised:
        validate_register({"name": "A", "email": "bad", "password": "short"})
    assert details(raised) == {
        "name": "Name must be between 2 and 60 characters",
        "email": "Enter a valid email address",
        "password": "Password must be between 8 and 72 characters",
    }


@pytest.mark.parametrize("body", [None, [], ["name"], "text", 5, {"name": 5, "email": ["a"], "password": True}])
def test_bodies_that_are_not_objects_or_fields_that_are_not_text_count_as_empty(body: object) -> None:
    with pytest.raises(AppError) as raised:
        validate_register(body)
    assert set(details(raised)) == {"name", "email", "password"}
    with pytest.raises(AppError) as raised:
        validate_login(body)
    assert details(raised) == {"email": "Email is required", "password": "Password is required"}


def test_register_normalises_like_express() -> None:
    data = validate_register({"name": "\u00a0 Alice \ufeff", "email": "  ALICE@Example.COM\n", "password": "secret123"})
    assert (data.name, data.email, data.password) == ("Alice", "alice@example.com", "secret123")


@pytest.mark.parametrize(
    ("password", "message"),
    [
        ("abcdefgh", "Password must contain at least one letter and one number"),
        ("12345678", "Password must contain at least one letter and one number"),
        ("\u00e9\u00e9\u00e9\u00e9\u00e9\u00e9\u00e91", "Password must contain at least one letter and one number"),
        ("abcdefg\u0661", "Password must contain at least one letter and one number"),  # JS \d: ASCII only
        ("\U0001f600\U0001f600\U0001f600a", "Password must be between 8 and 72 characters"),  # 7 code units
        ("a" * 71 + "\U0001f600", "Password must be between 8 and 72 characters"),  # 73 code units
    ],
)
def test_password_rules_count_utf16_units_and_ascii_classes(password: str, message: str) -> None:
    with pytest.raises(AppError) as raised:
        validate_register({"name": "Alice", "email": "alice@example.com", "password": password})
    assert details(raised) == {"password": message}


def test_passwords_of_8_and_72_utf16_units_are_accepted() -> None:
    for password in ("\U0001f600\U0001f600\U0001f600a1", "a1" + "\U0001f600" * 35):
        assert validate_register({"name": "Al", "email": "a@b.cd", "password": password}).password == password


@pytest.mark.parametrize(
    ("email", "valid"),
    [
        ("a@b.cd", True),
        ("a@b.c", False),
        ("a b@c.de", False),
        ("a@b@c.de", False),
        ("a@b.\U0001f600", True),  # one emoji is two UTF-16 units, so it passes {2,} as in JavaScript
        ("a@b.\u00e9", False),
        ("a\u2028b@c.de", False),  # JavaScript's \s includes the line separator
        ("x" * 243 + "@example.com", True),  # 255 units
        ("x" * 244 + "@example.com", False),  # 256 units
    ],
)
def test_email_pattern_matches_javascript(email: str, valid: bool) -> None:
    body = {"name": "Alice", "email": email, "password": "secret123"}
    if valid:
        assert validate_register(body).email == email.lower()
    else:
        with pytest.raises(AppError) as raised:
            validate_register(body)
        assert details(raised) == {"email": "Enter a valid email address"}


def test_name_length_counts_utf16_units() -> None:
    assert validate_register({"name": "\U0001f600", "email": "a@b.cd", "password": "secret123"}).name == "\U0001f600"
    with pytest.raises(AppError):
        validate_register({"name": "\U0001f600" * 31, "email": "a@b.cd", "password": "secret123"})


def test_login_keeps_the_password_as_given() -> None:
    data = validate_login({"email": " A@B.CD ", "password": "  spaced  "})
    assert (data.email, data.password) == ("a@b.cd", "  spaced  ")


# ---- Rate limiter ----


def test_the_window_starts_at_the_first_attempt_and_counts_twenty() -> None:
    clock = Clock()
    limiter = FixedWindowRateLimiter(clock=clock)
    results = [limiter.hit("203.0.113.5") for _ in range(21)]
    assert [result.remaining for result in results[:3]] == [19, 18, 17]
    assert not results[19].exceeded
    assert results[20].exceeded
    assert results[20].remaining == 0
    assert results[20].headers(limiter.window_ms) == [
        ("ratelimit-policy", "20;w=900"),
        ("ratelimit", "limit=20, remaining=0, reset=900"),
        ("retry-after", "900"),
    ]
    clock.now_ms += 899_001
    assert limiter.hit("203.0.113.5").reset_seconds == 1
    clock.now_ms += 999  # the window has ended: a new one starts
    fresh = limiter.hit("203.0.113.5")
    assert (fresh.remaining, fresh.reset_seconds, fresh.exceeded) == (19, 900, False)


def test_clients_are_counted_separately_but_an_ipv6_slash_56_shares_one_counter() -> None:
    limiter = FixedWindowRateLimiter(limit=2, clock=Clock())
    assert not limiter.hit("2001:db8:1:100::1").exceeded
    assert not limiter.hit("2001:db8:1:1ff:abcd::2").exceeded
    assert limiter.hit("2001:db8:1:100::3").exceeded
    assert not limiter.hit("2001:db8:1:200::1").exceeded
    assert not limiter.hit("198.51.100.1").exceeded
    assert not limiter.hit("::ffff:198.51.100.1").exceeded
    assert limiter.hit("198.51.100.1").exceeded


@pytest.mark.parametrize(
    ("address", "key"),
    [
        ("127.0.0.1", "127.0.0.1"),
        ("::ffff:127.0.0.1", "127.0.0.1"),
        ("::1.2.3.4", "1.2.3.4"),
        ("::1", "::/56"),
        ("2001:db8:1234:5678::1", "2001:db8:1234:5600::/56"),
        ("fe80::1%en0", "fe80::/56"),
        ("testclient", "testclient"),
    ],
)
def test_client_keys_match_express_rate_limit(address: str, key: str) -> None:
    assert client_key(address) == key


def test_expired_clients_are_removed_once_per_window() -> None:
    clock = Clock()
    limiter = FixedWindowRateLimiter(clock=clock)
    for index in range(500):
        limiter.hit(f"198.51.{index // 256}.{index % 256}")
    assert limiter.tracked_clients() == 500
    clock.now_ms += 15 * 60 * 1000
    limiter.hit("203.0.113.9")
    assert limiter.tracked_clients() == 1


def test_concurrent_attempts_are_all_counted() -> None:
    limiter = FixedWindowRateLimiter(limit=1000, clock=time.time)
    barrier = threading.Barrier(8)

    def attempt() -> None:
        barrier.wait()
        for _ in range(100):
            limiter.hit("203.0.113.7")

    threads = [threading.Thread(target=attempt) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert limiter.hit("203.0.113.7").remaining == 1000 - 801


# ---- Client address ----


def scope(peer: str | None, *forwarded: str) -> dict[str, Any]:
    headers = [(b"x-forwarded-for", value.encode()) for value in forwarded]
    return {"client": (peer, 5000) if peer else None, "headers": headers}


def test_forwarded_headers_are_ignored_by_default() -> None:
    assert client_address(scope("10.0.0.1", "203.0.113.1"), 0) == "10.0.0.1"
    forwarded = [(b"forwarded", b"for=203.0.113.1")]
    assert client_address({"client": ("10.0.0.1", 1), "headers": forwarded}, 1) == "10.0.0.1"


def test_one_trusted_hop_takes_the_address_its_proxy_added() -> None:
    # The client sent "1.1.1.1" itself; the proxy appended the real address 203.0.113.1.
    assert client_address(scope("10.0.0.1", "1.1.1.1, 203.0.113.1"), 1) == "203.0.113.1"
    assert client_address(scope("10.0.0.1", "1.1.1.1", "203.0.113.1"), 1) == "203.0.113.1"
    assert client_address(scope("10.0.0.1", "1.1.1.1, 198.51.100.2, 203.0.113.1"), 2) == "198.51.100.2"
    assert client_address(scope("10.0.0.1", "203.0.113.1"), 5) == "203.0.113.1"  # shorter chain: the leftmost
    assert client_address(scope("10.0.0.1"), 1) == "10.0.0.1"
    assert client_address(scope(None), 0) == ""
