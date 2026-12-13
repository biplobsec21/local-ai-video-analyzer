"""Login secrets for the platforms (an OAuth client, refresh tokens), kept in the macOS Keychain.

Values are written through `security -i` reading its command from stdin, so a secret never shows in the process
list, and they are never logged, stored in a database or sent to the page. Each entry's account name ends with the
data folder, so a second copy of the app (another data folder) never reads or replaces this one's logins.

Where there is no Keychain (not macOS), a file readable only by this user in the data folder is used instead.
"""

import base64
import json
import logging
import os
import subprocess
from pathlib import Path

from .. import config

log = logging.getLogger("platforms.keychain")

SERVICE = "Footage Analyzer platforms"
SECURITY = "/usr/bin/security"


def _account(name: str) -> str:
    return f"{name} @ {config.DATA_DIR}"


def _quote(s: str) -> str:
    """A double-quoted word for `security -i` (names only, never a secret)."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _use_keychain() -> bool:
    return os.environ.get("PLATFORMS_SECRET_STORE", "keychain") == "keychain" and Path(SECURITY).exists()


def _file(name: str) -> Path:
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in name)
    return config.DATA_DIR / "secrets" / f"{safe}.json"


def put(name: str, value: dict) -> None:
    """Save (or replace) a secret."""
    data = base64.b64encode(json.dumps(value).encode()).decode()
    if not _use_keychain():
        path = _file(name)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(data)
        return
    cmd = f"add-generic-password -U -s {_quote(SERVICE)} -a {_quote(_account(name))} -X {data.encode().hex()}\n"
    res = subprocess.run([SECURITY, "-i"], input=cmd, capture_output=True, text=True, timeout=30, check=False)
    # `security -i` reports problems on stderr but exits 0; read back to be sure it was saved
    if get(name) != value:
        log.error("Keychain did not save %s (security said: %s)", name, (res.stderr or "").strip()[:200])
        raise OSError("The Keychain did not accept the login. Unlock your login keychain and try again.")


def get(name: str) -> dict | None:
    """The secret, or None if there isn't one."""
    if not _use_keychain():
        try:
            data = _file(name).read_text()
        except OSError:
            return None
    else:
        res = subprocess.run([SECURITY, "find-generic-password", "-s", SERVICE, "-a", _account(name), "-w"],
                             capture_output=True, text=True, timeout=30, check=False)
        if res.returncode != 0:
            return None
        data = res.stdout.strip()
    try:
        return json.loads(base64.b64decode(data))
    except (ValueError, TypeError):
        log.warning("Keychain entry %s could not be read; ignoring it", name)
        return None


def delete(name: str) -> None:
    if not _use_keychain():
        _file(name).unlink(missing_ok=True)
        return
    subprocess.run([SECURITY, "delete-generic-password", "-s", SERVICE, "-a", _account(name)],
                   capture_output=True, timeout=30, check=False)
