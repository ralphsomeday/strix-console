"""RFC 6238 time-based one-time codes (HMAC-SHA1), so agents can pass a persona's second factor."""
import base64
import hashlib
import hmac
import re
import struct
import time


def totp(secret_b32: str, *, at: float | None = None, digits: int = 6, period: int = 30) -> str:
    text = re.sub(r"[\s-]", "", secret_b32).upper().rstrip("=")
    key = base64.b32decode(text + "=" * (-len(text) % 8))
    counter = int((time.time() if at is None else at) // period)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(code % 10 ** digits).zfill(digits)
