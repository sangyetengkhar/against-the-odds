"""JSON request bodies, read as express.json({ limit: '20kb' }) reads them, before routing.

Express parses the body of every request with a JSON content type before it looks for a
route, so a broken body is answered first (also on an unknown route or a route that takes no
body). The same order is kept here:

1. only a request that has a body (Content-Length or Transfer-Encoding) and whose media type
   is application/json is read; any other body is left unread (Express: req.body undefined);
2. a charset other than UTF-8 -> 415 'unsupported charset "<CHARSET>"';
3. a Content-Encoding other than identity -> 415 'unsupported content encoding "<encoding>"';
4. a declared Content-Length over 20480 bytes -> 413 at once, without reading; otherwise the
   body is read chunk by chunk and refused (413) as soon as it passes 20480 bytes, with or
   without a Content-Length;
5. an empty body is {}; otherwise the text must start with { or [ (strict mode) and be valid
   JSON, else 400 "Request body must be valid JSON". NaN and Infinity are refused, as
   JSON.parse refuses them. Invalid UTF-8 becomes U+FFFD and a leading byte order mark is
   dropped, as iconv-lite decodes the body.

The parsed value is left in the request's state (see request_values.json_body) and the raw
bytes are passed on, so a route could still read them. Error responses never repeat the body.

Deliberate differences from Express (approved for Stage 4A): compressed bodies (gzip, deflate,
br) are refused with 415 instead of being inflated, and only UTF-8 is accepted (Express also
decodes UTF-16 and other "utf-" charsets). No client sends either. A body nested so deeply that
Python's parser gives up (thousands of levels; JavaScript accepts it) counts as invalid JSON.
"""

import json
import re
from typing import Final

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.request_values import JSON_BODY_KEY, node_header
from app.api.responses import error_response

JSON_BODY_LIMIT_BYTES: Final = 20 * 1024  # bytes.parse('20kb'), the limit given to express.json
INVALID_JSON_MESSAGE: Final = "Request body must be valid JSON"
TOO_LARGE_MESSAGE: Final = "request entity too large"

_BYTE_ORDER_MARK: Final = chr(0xFEFF)
_TOKEN: Final = r"[!#$%&'*+.^_`|~0-9A-Za-z-]+"  # noqa: S105 - an RFC 7230 token, not a password
_MEDIA_TYPE: Final = re.compile(f"{_TOKEN}/{_TOKEN}")
_PARAMETER: Final = re.compile(rf'\s*({_TOKEN})\s*=\s*({_TOKEN}|"(?:[^"\\]|\\.)*")\s*')
_JSON_WHITESPACE: Final = " \t\n\r"
_DIGITS: Final = re.compile("[0-9]+")


class BodyError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


class _ClientDisconnectedError(Exception):
    pass


def json_charset(content_type: str | None) -> str | None:
    """The lower-cased charset if the media type is application/json, '' if it has none.

    None means the body is not JSON (another media type, or a header that cannot be parsed,
    which Express's type-is also treats as no match).
    """
    if content_type is None:
        return None
    media_type, *parameters = content_type.split(";")
    if not _MEDIA_TYPE.fullmatch(media_type.strip()) or media_type.strip().lower() != "application/json":
        return None
    charset = ""
    for parameter in parameters:
        match = _PARAMETER.fullmatch(parameter)
        if match is None:
            return None
        name, value = match.group(1).lower(), match.group(2)
        if name == "charset":
            charset = (value[1:-1] if value.startswith('"') else value).lower()
    return charset


def parse_json_body(raw: bytes) -> object:
    """body-parser's json parse (strict mode). Raises BodyError for anything JSON.parse refuses."""
    if not raw:
        return {}
    text = raw.decode("utf-8", errors="replace").removeprefix(_BYTE_ORDER_MARK)
    stripped = text.lstrip(_JSON_WHITESPACE)
    valid = stripped[:1] in ("{", "[")
    value: object = None
    if valid:
        try:
            value = json.loads(text, parse_constant=_refuse_constant)
        except ValueError, RecursionError:
            valid = False
    if not valid:
        # Raised outside the except block: the parser's own error quotes the body.
        raise BodyError(400, INVALID_JSON_MESSAGE)
    return value


def _refuse_constant(name: str) -> object:
    raise ValueError(f"{name} is not JSON")


async def read_body(scope: Scope, receive: Receive) -> bytes:
    """Reads the whole body, refusing it as soon as it passes the limit."""
    content_length = node_header(scope, "content-length")
    declared = content_length.strip() if content_length is not None else ""
    if _DIGITS.fullmatch(declared) and int(declared) > JSON_BODY_LIMIT_BYTES:
        raise BodyError(413, TOO_LARGE_MESSAGE)
    chunks: list[bytes] = []
    received = 0
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            raise _ClientDisconnectedError
        chunk = message.get("body", b"")
        received += len(chunk)
        if received > JSON_BODY_LIMIT_BYTES:
            raise BodyError(413, TOO_LARGE_MESSAGE)
        chunks.append(chunk)
        if not message.get("more_body", False):
            return b"".join(chunks)


def check_body_headers(scope: Scope, charset: str) -> None:
    if charset not in ("", "utf-8"):
        raise BodyError(415, f'unsupported charset "{charset.upper()}"')
    encoding = (node_header(scope, "content-encoding") or "identity").lower()
    if encoding != "identity":
        raise BodyError(415, f'unsupported content encoding "{encoding}"')


def _has_body(scope: Scope) -> bool:
    return node_header(scope, "transfer-encoding") is not None or node_header(scope, "content-length") is not None


def _replay(body: bytes, receive: Receive) -> Receive:
    sent = False

    async def replay() -> Message:
        nonlocal sent
        if sent:
            return await receive()
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return replay


class JsonBodyMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        charset = json_charset(node_header(scope, "content-type")) if scope["type"] == "http" else None
        if charset is None or not _has_body(scope):
            await self.app(scope, receive, send)
            return
        try:
            check_body_headers(scope, charset)
            raw = await read_body(scope, receive)
            value = parse_json_body(raw)
        except BodyError as error:
            await error_response(error.status_code, error.message)(scope, receive, send)
            return
        except _ClientDisconnectedError:
            return  # nobody is left to answer
        scope.setdefault("state", {})[JSON_BODY_KEY] = value
        await self.app(scope, _replay(raw, receive), send)
