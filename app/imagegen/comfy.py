"""Talking to ComfyUI on this Mac (the ComfyUI Desktop app, or ComfyUI started by hand).

ComfyUI Desktop listens on 127.0.0.1:8000, ComfyUI started by hand on 127.0.0.1:8188: both are tried, the first that
answers is used (or the address set on the page, or COMFYUI_URL). Only this Mac is ever asked.

status()  is it there, which model files and nodes it has (for the setup guide on the page)
upload()  put a picture in its input folder, for a LoadImage node
run()     queue a workflow and wait for its picture
free()    ask it to let go of the models, so the rest of the app has the memory back
"""

import json
import os
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from . import store, workflows

CANDIDATES = ("http://127.0.0.1:8000", "http://127.0.0.1:8188")
TIMEOUT = 8.0
RUN_TIMEOUT = 20 * 60  # the first picture after start loads ~16 GB of models from disk


class ComfyError(RuntimeError):
    pass


class Unreachable(ComfyError):
    pass


def _local(url: str) -> bool:
    return url.startswith(("http://127.0.0.1:", "http://localhost:", "http://[::1]:"))


def configured() -> str | None:
    url = (os.environ.get("COMFYUI_URL") or store.get_setting("comfy_url") or "").strip().rstrip("/")
    return url if url and _local(url) else None


_found: dict = {"url": None, "at": 0.0}


def base_url(refresh: bool = False) -> str:
    """The address of the ComfyUI that answers. Raises Unreachable when none does."""
    url = configured()
    tries = [url] if url else list(CANDIDATES)
    if not refresh and _found["url"] in tries and time.time() - _found["at"] < 30:
        return _found["url"]
    for u in tries:
        try:
            r = httpx.get(f"{u}/system_stats", timeout=2.5)
            if r.status_code == 200 and "system" in r.json():
                _found.update(url=u, at=time.time())
                return u
        except (httpx.HTTPError, ValueError):
            continue
    raise Unreachable("ComfyUI isn't running. Open the ComfyUI app (or start ComfyUI), then try again."
                      + (f" Looked at {', '.join(tries)}." if tries else ""))


def _get(path: str, **kw) -> httpx.Response:
    try:
        r = httpx.get(f"{base_url()}{path}", timeout=kw.pop("timeout", TIMEOUT), **kw)
    except httpx.HTTPError as e:
        raise Unreachable(f"ComfyUI stopped answering ({e}).") from e
    if r.status_code != 200:
        raise ComfyError(f"ComfyUI answered {r.status_code} to {path}: {r.text[:200]}")
    return r


def _options(info: dict, node: str, field: str) -> list[str]:
    """The choices a node's input offers (for a loader: the model files ComfyUI found)."""
    spec = ((info.get(node) or {}).get("input") or {})
    for part in ("required", "optional"):
        value = (spec.get(part) or {}).get(field)
        if value and isinstance(value[0], list):
            return [str(x) for x in value[0]]
        if value and isinstance(value[1] if len(value) > 1 else None, dict) and "options" in value[1]:
            return [str(x) for x in value[1]["options"]]
    return []


def check(info: dict) -> dict:
    """What the running ComfyUI lacks for our workflows: model files (with where to get them) and nodes."""
    nodes = []
    for node, fields in workflows.NODES.items():
        spec = (info.get(node) or {}).get("input")
        if spec is None:
            nodes.append(node)
            continue
        have = set((spec.get("required") or {}).keys()) | set((spec.get("optional") or {}).keys())
        nodes += [f"{node}.{f}" for f in fields if f not in have]  # an input it doesn't know (an older ComfyUI)
    files = [f for f in workflows.MODEL["files"] if f["file"] not in _options(info, f["node"], f["input"])]
    return {"missing_files": files, "missing_nodes": nodes}


def status() -> dict:
    """For the page: is ComfyUI there, its version and memory, and what it still needs."""
    try:
        url = base_url(refresh=True)
        stats = _get("/system_stats").json()
        info = _get("/object_info", timeout=30).json()
    except ComfyError as e:
        return {"running": False, "error": str(e), "url": configured(), "candidates": list(CANDIDATES),
                "model": _model_public()}
    system = stats.get("system") or {}
    devices = stats.get("devices") or []
    return {"running": True, "url": url, "version": system.get("comfyui_version"),
            "device": (devices[0].get("type") if devices else None), **check(info), "model": _model_public()}


def _model_public() -> dict:
    return {k: workflows.MODEL[k] for k in ("name", "licence", "files")}


def upload(path: Path, name: str) -> str:
    """Put a picture in ComfyUI's input folder (under imagegen/). Returns the name a LoadImage node takes."""
    try:
        with path.open("rb") as fh:
            r = httpx.post(f"{base_url()}/upload/image", timeout=60,
                           files={"image": (name, fh, "image/png")}, data={"subfolder": "imagegen", "overwrite": "true"})
    except httpx.HTTPError as e:
        raise Unreachable(f"ComfyUI stopped answering ({e}).") from e
    if r.status_code != 200:
        raise ComfyError(f"ComfyUI didn't take the picture: {r.text[:200]}")
    data = r.json()
    sub = data.get("subfolder") or ""
    return f"{sub}/{data['name']}" if sub else data["name"]


def run(graph: dict, on_progress: Callable[[str], None] | None = None,
        should_stop: Callable[[], bool] | None = None) -> bytes:
    """Queue the workflow, wait for it, and return the picture it saved (PNG bytes)."""
    try:
        r = httpx.post(f"{base_url()}/prompt", json={"prompt": graph, "client_id": "footage-analyzer"}, timeout=30)
    except httpx.HTTPError as e:
        raise Unreachable(f"ComfyUI stopped answering ({e}).") from e
    if r.status_code != 200:
        raise ComfyError(_prompt_error(r))
    pid = r.json().get("prompt_id")
    started = time.time()
    while True:
        if should_stop and should_stop():
            cancel(pid)
            raise ComfyError("Stopped")
        hist = _get(f"/history/{pid}").json().get(pid)
        if hist:
            st = hist.get("status") or {}
            if st.get("status_str") == "error":
                raise ComfyError("ComfyUI couldn't make the picture: " + _history_error(st))
            images = ((hist.get("outputs") or {}).get(workflows.OUTPUT_NODE) or {}).get("images") or []
            if images:
                im = images[0]
                return _get("/view", params={"filename": im["filename"], "subfolder": im.get("subfolder", ""),
                                             "type": im.get("type", "output")}, timeout=60).content
            if st.get("completed"):
                raise ComfyError("ComfyUI finished without a picture.")
        if time.time() - started > RUN_TIMEOUT:
            cancel(pid)
            raise ComfyError("ComfyUI took over 20 minutes for one picture: stopped.")
        if on_progress:
            on_progress(_queue_state(pid))
        time.sleep(1.0)


def _queue_state(pid: str) -> str:
    try:
        q = _get("/queue").json()
    except ComfyError:
        return "Waiting for ComfyUI"
    if any(item[1] == pid for item in q.get("queue_running") or [] if len(item) > 1):
        return "Making the picture"
    return "Waiting in ComfyUI's queue"


def _prompt_error(r: httpx.Response) -> str:
    try:
        data = r.json()
    except ValueError:
        return f"ComfyUI refused the workflow ({r.status_code}): {r.text[:200]}"
    err = data.get("error") or {}
    msg = err.get("message") or "the workflow was refused"
    details = []
    for node in (data.get("node_errors") or {}).values():
        for e in node.get("errors") or []:
            details.append(f"{node.get('class_type')}: {e.get('message')} {e.get('details') or ''}".strip())
    return f"ComfyUI: {msg}" + (f" ({'; '.join(details[:3])})" if details else "")


def _history_error(st: dict) -> str:
    for kind, payload in st.get("messages") or []:
        if kind == "execution_error":
            return f"{payload.get('node_type')}: {payload.get('exception_message', '').strip()[:300]}"
    return json.dumps(st)[:200]


def cancel(pid: str | None) -> None:
    try:
        url = base_url()
        if pid:
            httpx.post(f"{url}/queue", json={"delete": [pid]}, timeout=5)
        httpx.post(f"{url}/interrupt", json={"prompt_id": pid} if pid else {}, timeout=5)
    except (ComfyError, httpx.HTTPError):
        pass


def free() -> None:
    """Unload ComfyUI's models: on 24 GB the app's own models (transcription, footage analysis) need the room."""
    try:
        httpx.post(f"{base_url()}/free", json={"unload_models": True, "free_memory": True}, timeout=10)
    except (ComfyError, httpx.HTTPError):
        pass
