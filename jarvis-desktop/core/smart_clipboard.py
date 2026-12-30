"""Smart clipboard hashing & pattern detection (OTP, URL, Python traceback)."""

from __future__ import annotations

import hashlib
import re
from typing import Any

_OTP_RE = re.compile(r"(?<!\d)(\d{4,8})(?!\d)")
_URL_RE = re.compile(r"^https?://[^\s]+$", re.IGNORECASE)
_TRACEBACK_RE = re.compile(
    r"(Traceback \(most recent call last\)|^\s*File \".+\", line \d+|"
    r"\b(?:SyntaxError|TypeError|ValueError|KeyError|IndexError|AttributeError|"
    r"ModuleNotFoundError|ImportError|NameError|RuntimeError|ZeroDivisionError):)",
    re.MULTILINE,
)


def content_hash(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8", errors="ignore")).hexdigest()[:24]


def detect_clipboard_suggestion(text: str) -> dict[str, Any] | None:
    """Return a smart suggestion dict for Dynamic Island, or None if plain text."""
    clean = (text or "").strip()
    if not clean or len(clean) > 8000:
        return None

    # 1. URL
    if _URL_RE.match(clean):
        return {
            "kind": "url",
            "label": "Open Link",
            "payload": clean,
        }

    # 2. Python error traceback
    if _TRACEBACK_RE.search(clean):
        return {
            "kind": "traceback",
            "label": "Explain Error",
            "payload": clean[:1800],
        }

    # 3. 4-8 digit OTP (standalone or clearly tagged with OTP/code/verification)
    if re.fullmatch(r"\d{4,8}", clean):
        return {
            "kind": "otp",
            "label": "Paste OTP",
            "payload": clean,
        }
    lower = clean.lower()
    if len(clean) <= 120 and any(w in lower for w in ("otp", "code", "verify", "pin", "passcode")):
        m = _OTP_RE.search(clean)
        if m:
            return {
                "kind": "otp",
                "label": "Paste OTP",
                "payload": m.group(1),
            }

    return None
