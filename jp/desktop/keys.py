"""The person's Anthropic API key, sealed with Windows DPAPI: only this Windows account on this PC can open the file."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

from jp import SECRETS

FILE = SECRETS / "anthropic_api_key.dpapi"


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(fn: str, raw: bytes) -> bytes:
    buf = ctypes.create_string_buffer(raw, len(raw))
    src, dst = _Blob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), _Blob()
    # 1 = CRYPTPROTECT_UI_FORBIDDEN
    if not getattr(ctypes.windll.crypt32, fn)(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):
        raise OSError(f"Windows could not {'seal' if fn == 'CryptProtectData' else 'open'} the saved key")
    try:
        return ctypes.string_at(dst.data, dst.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(dst.data, ctypes.c_void_p))


def save(key: str) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_bytes(_dpapi("CryptProtectData", key.strip().encode("utf-8")))


def load() -> str | None:
    if not FILE.exists():
        return None
    try:
        return _dpapi("CryptUnprotectData", FILE.read_bytes()).decode("utf-8")
    except OSError:  # copied from another PC or account: ask for the key again
        return None


def forget() -> None:
    FILE.unlink(missing_ok=True)


def check(key: str) -> str | None:
    """None when Anthropic accepts the key, else what to tell the person. Listing models costs nothing."""
    import anthropic

    try:
        anthropic.Anthropic(api_key=key.strip(), max_retries=1, timeout=20).models.list(limit=1)
    except anthropic.AuthenticationError:
        return "Anthropic did not accept this key. Copy it again from the Console, including the start (sk-ant-)."
    except anthropic.PermissionDeniedError:
        return "This key is not allowed to use the models. Create a normal API key in the Console."
    except anthropic.APIConnectionError:
        return "Could not reach Anthropic. Check your internet connection and try again."
    except anthropic.APIStatusError as e:
        return f"Anthropic answered with an error ({e.status_code}). Try again in a minute."
    except (UnicodeError, ValueError):
        return "That does not look like an API key."
    return None
