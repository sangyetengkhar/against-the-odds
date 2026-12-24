"""Password hashing compatible with Express's bcryptjs (3.x), at work factor 12.

Hashes made here (`$2b$12$...`) are checked by bcryptjs, and hashes bcryptjs made (`$2a$`,
`$2b$` or `$2y$`) are checked here: for the same salt the two give the same hash.

The password's bytes are what bcryptjs hashes: UTF-8, with a lone UTF-16 surrogate (possible
in JSON, as "\\ud800") written as three bytes, which is Python's "surrogatepass" encoding, and
embedded NUL characters kept. bcrypt uses only the first 72 bytes; bcryptjs ignores the rest,
and Python's bcrypt refuses longer input, so the bytes are cut at 72 here. The validators allow
72 UTF-16 code units, which can be up to 216 bytes: characters after the 72nd byte do not
change the hash. That is how existing accounts work, so it is kept; changing it (for example by
pre-hashing long passwords) is future authentication hardening and would need a migration.

Hashing takes about a quarter of a second of CPU. FastAPI runs the synchronous endpoints in a
thread pool and bcrypt releases the GIL while it works, so other requests keep running. Never
hash inside a database transaction (the connection would be held for that time).
"""

from functools import cache
from typing import Final

import bcrypt

WORK_FACTOR: Final = 12
MAX_PASSWORD_BYTES: Final = 72


def password_bytes(password: str) -> bytes:
    """The bytes bcryptjs hashes for this password."""
    return password.encode("utf-8", "surrogatepass")[:MAX_PASSWORD_BYTES]


def hash_password(password: str, *, rounds: int = WORK_FACTOR) -> str:
    return bcrypt.hashpw(password_bytes(password), bcrypt.gensalt(rounds=rounds, prefix=b"2b")).decode("ascii")


def password_matches(password: str, password_hash: str) -> bool:
    """bcrypt.compare. A stored value that is not a bcrypt hash raises ValueError (a 500)."""
    return bcrypt.checkpw(password_bytes(password), password_hash.encode("ascii"))


@cache
def dummy_hash() -> str:
    """A hash to check unknown emails against, so login takes as long whether or not the account
    exists (Express: DUMMY_HASH). Made once, on first use, at the same work factor."""
    return hash_password("not-a-real-password")
