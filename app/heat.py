"""How hot the Mac is, from macOS's thermal pressure level. No admin rights needed.

macOS publishes the level as a system notification state (the same value `notifyutil -g
com.apple.system.thermalpressurelevel` prints): 0 normal, 1 moderate, 2 heavy, 3 trapping, 4 sleeping.
At "heavy" the Mac is already slowing itself down to cool off.
"""

import ctypes
import sys
import threading

NORMAL, WARM, HOT = 0, 1, 2
LABELS = {0: "normal", 1: "warm", 2: "hot", 3: "very hot", 4: "very hot"}

_NAME = b"com.apple.system.thermalpressurelevel"
_lock = threading.Lock()
_lib = None
_token: int | None = None


def level() -> int | None:
    """The current thermal pressure level, or None where it can't be read (not macOS)."""
    global _lib, _token
    if sys.platform != "darwin":
        return None
    try:
        with _lock:
            if _token is None:
                _lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
                token = ctypes.c_int()
                if _lib.notify_register_check(_NAME, ctypes.byref(token)) != 0:
                    return None
                _token = token.value
            state = ctypes.c_uint64()
            if _lib.notify_get_state(_token, ctypes.byref(state)) != 0:
                return None
            return int(state.value)
    except (OSError, AttributeError):
        return None


def label(value: int | None) -> str | None:
    return None if value is None else LABELS.get(value, "very hot")
