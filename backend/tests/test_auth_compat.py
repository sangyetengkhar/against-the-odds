"""Password and token compatibility with Express (bcryptjs, jsonwebtoken and ms).

The recorded vectors (tests/auth_compat/vectors.json, exported from Express's own libraries)
need no Node.js, so these checks keep working after Express is retired. Two further tests run
the live libraries with Node 26 while server/ exists: the vectors are current, and Express
accepts what Python makes.
"""

import json
from pathlib import Path
from typing import Any

import bcrypt
import pytest
from express_parity import SERVER_DIR, run_node_script

from app.auth.passwords import hash_password, password_bytes, password_matches
from app.auth.tokens import InvalidTokenError, TokenService, duration_ms

COMPAT_DIR = Path(__file__).resolve().parent / "auth_compat"
VECTORS: dict[str, Any] = json.loads((COMPAT_DIR / "vectors.json").read_text(encoding="utf-8"))
SECRET: str = VECTORS["secret"]
ISSUED_AT_MS: int = VECTORS["issuedAtMs"]


def service(expires_in: str = "7d", *, now_ms: float = ISSUED_AT_MS) -> TokenService:
    return TokenService(SECRET, expires_in, clock=lambda: now_ms)


@pytest.mark.parametrize("entry", VECTORS["durations"], ids=lambda entry: repr(entry["text"])[:20])
def test_durations_are_read_as_the_ms_package_reads_them(entry: dict[str, Any]) -> None:
    assert duration_ms(entry["text"]) == entry["ms"]


@pytest.mark.parametrize("entry", VECTORS["passwords"], ids=lambda entry: repr(entry["password"])[:24])
def test_bcryptjs_hashes_are_reproduced_and_verified(entry: dict[str, Any]) -> None:
    password: str = entry["password"]
    # Same salt, same hash: the bytes hashed are the same as bcryptjs's.
    assert bcrypt.hashpw(password_bytes(password), entry["salt"].encode()).decode() == entry["hash"]
    assert password_matches(password, entry["hash"])
    assert not password_matches(password + "x" if len(password_bytes(password)) < 72 else "different1", entry["hash"])


def test_only_the_first_72_bytes_count_as_in_bcryptjs() -> None:
    long = next(entry for entry in VECTORS["passwords"] if entry["password"] == "a" * 72 + "b")
    assert password_matches("a" * 72 + "anything else", long["hash"])
    cut = next(entry for entry in VECTORS["passwords"] if entry["password"] == "a" * 71 + "\u00e9")
    # The 72nd byte is the first byte of the accent: bcryptjs keeps only that byte.
    assert password_bytes(cut["password"]) == b"a" * 71 + b"\xc3"


@pytest.mark.parametrize("entry", VECTORS["tokens"], ids=lambda entry: entry["expiresIn"])
def test_express_tokens_are_accepted_and_reproduced_byte_for_byte(entry: dict[str, Any]) -> None:
    assert entry["express"] == {"accepted": True, "userId": 42}
    tokens = service(entry["expiresIn"])
    assert tokens.verify(entry["token"]) == 42
    assert tokens.sign(42) == entry["token"]


@pytest.mark.parametrize("entry", VECTORS["stricter"], ids=lambda entry: entry["case"])
def test_tokens_express_accepts_but_python_refuses(entry: dict[str, Any]) -> None:
    """Recorded differences (approved for 4B): HS256 only, and sub, iat and exp required, sub a
    string. Express (jsonwebtoken.verify with a secret) accepts all of these."""
    assert entry["express"]["accepted"] is True
    with pytest.raises(InvalidTokenError):
        service().verify(entry["token"])


def test_the_vectors_are_current() -> None:
    if not (SERVER_DIR / "node_modules" / "jsonwebtoken").is_dir():
        pytest.skip("server/node_modules is not installed")
    completed = run_node_script(COMPAT_DIR / "generate_vectors.mjs", "--check")
    assert "vectors.json is current" in completed.stdout


def test_express_accepts_python_hashes_and_tokens(tmp_path: Path) -> None:
    if not (SERVER_DIR / "node_modules" / "jsonwebtoken").is_dir():
        pytest.skip("server/node_modules is not installed")
    passwords = [entry["password"] for entry in VECTORS["passwords"][::2]]
    hashes = [hash_password(password, rounds=4) for password in passwords]
    wrong = hash_password("not-the-password1", rounds=4)
    tokens = [service(expires_in).sign(user_id) for expires_in, user_id in (("7d", 1), ("1h", 2147483647))]
    expired = service("1h", now_ms=ISSUED_AT_MS - 3_600_000).sign(3)  # expires exactly at the check time
    payload = {
        "secret": SECRET,
        "nowSeconds": ISSUED_AT_MS // 1000,
        "passwords": [
            *({"password": password, "hash": hashed} for password, hashed in zip(passwords, hashes, strict=True)),
            {"password": "secret123", "hash": wrong},
        ],
        "tokens": [*tokens, expired],
    }
    (tmp_path / "input.json").write_text(json.dumps(payload), encoding="utf-8")  # lone surrogates as \\u escapes

    result = json.loads(run_node_script(COMPAT_DIR / "check_python_values.mjs", str(tmp_path / "input.json")).stdout)

    assert result["passwords"] == [True] * len(passwords) + [False]
    assert result["tokens"] == [
        {"accepted": True, "sub": "1"},
        {"accepted": True, "sub": "2147483647"},
        {"accepted": False, "error": "TokenExpiredError"},
    ]
    with pytest.raises(InvalidTokenError):
        service("1h").verify(expired)  # the same boundary in Python
