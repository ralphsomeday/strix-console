"""Keep persona secrets out of everything the Worker stores or serves: logs, reports, progress, step maps."""
import re
from functools import lru_cache

from .personas import SECRET_FIELDS


def redaction_values(bundle: list[dict], helper_token: str) -> dict[str, str]:
    """secret value -> the label that replaces it."""
    values = {}
    for p in bundle:
        for field in SECRET_FIELDS:
            if (value := p.get(field)) and len(value) >= 4:
                values[value] = f"[persona {p['name']} secret]"
        if (inbox := p.get("inbox")) and len(inbox.get("password") or "") >= 4:
            values[inbox["password"]] = f"[persona {p['name']} inbox secret]"
    if helper_token:
        values[helper_token] = "[persona helper token]"
    return values


HTML = {"&": ("&amp;",), "<": ("&lt;",), ">": ("&gt;",), '"': ("&quot;", "&#34;"), "'": ("&#39;", "&#x27;")}
JSON_SHORT = {"\n": "n", "\r": "r", "\t": "t", "\b": "b", "\f": "f"}


def _hex(n: int, width: int) -> bytes:
    return b"".join(b"[%s%s]" % (c.upper().encode(), c.lower().encode()) if c.isalpha() else c.encode() for c in f"{n:0{width}x}")


def _char(c: str) -> bytes:
    """Every way one character of a secret shows up: raw, percent-encoded (any case, + for space), JSON-escaped
    (once or nested, as a u-escape or a short form) and as an HTML entity."""
    raw = c.encode()
    alts = [re.escape(raw)]
    alts.append(b"".join(b"%" + _hex(b, 2) for b in raw))
    if c == " ":
        alts.append(rb"\+")
    if ord(c) <= 0xFFFF:
        alts.append(rb"\\{1,7}u" + _hex(ord(c), 4))
    if c in '"\\/':
        alts.append(rb"\\{1,7}" + re.escape(raw))
    if c in JSON_SHORT:
        alts.append(rb"\\{1,7}" + JSON_SHORT[c].encode())
    alts += [re.escape(e.encode()) for e in HTML.get(c, ())]
    alts.append(alts.pop(0))  # escaped forms first, so a JSON-escaped backslash or quote is consumed whole
    return b"(?:" + b"|".join(alts) + b")"


@lru_cache(maxsize=256)
def _pattern(value: str) -> re.Pattern:
    return re.compile(b"".join(_char(c) for c in value))


def redact(data: bytes, values: dict[str, str]) -> bytes:
    if not values or not data:
        return data
    for value, label in sorted(values.items(), key=lambda kv: -len(kv[0])):
        if len(value) >= 4:
            data = _pattern(value).sub(lambda _: label.encode(), data)
    return data


def redact_json(data, values: dict[str, str]):
    """Redact string values (keys are the program's own) without ever re-parsing text, so a secret like "null" cannot break the document."""
    if not values:
        return data
    if isinstance(data, str):
        return redact(data.encode(), values).decode(errors="replace")
    if isinstance(data, list):
        return [redact_json(x, values) for x in data]
    if isinstance(data, dict):
        return {k: redact_json(v, values) for k, v in data.items()}
    return data
