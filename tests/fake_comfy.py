"""A stand-in for ComfyUI, for tests and for trying the Image Generation page without ComfyUI installed.

It answers the calls the app makes (system_stats, object_info, upload/image, prompt, history, view, queue, free,
interrupt), checks each workflow the way ComfyUI does (known nodes, all inputs given, links to nodes that exist), and
"makes" a picture: a coloured PNG of the asked size (ffmpeg). It never loads a model.

    uv run python tests/fake_comfy.py 8199            # then point the app at http://127.0.0.1:8199
    FAKE_COMFY_MISSING=flux2-vae.safetensors ...      # pretend a model file isn't there
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.imagegen import workflows

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
LINKS = {"clip", "vae", "model", "positive", "negative", "noise", "guider", "sampler", "sigmas", "latent_image",
         "samples", "pixels", "latent", "conditioning", "images"}


def object_info(missing: set[str]) -> dict:
    files = {f["node"]: f["file"] for f in workflows.MODEL["files"]}
    info = {}
    for node, fields in workflows.NODES.items():
        req = {}
        for f in fields:
            if f in ("unet_name", "clip_name", "vae_name"):
                have = [files[node]] if files[node] not in missing else []
                req[f] = [[*have, "other-model.safetensors"]]
            elif f in LINKS:
                req[f] = ["LINK"]
            else:
                req[f] = ["STRING" if f in ("text", "filename_prefix", "image") else "INT", {}]
        info[node] = {"input": {"required": req, "optional": {"device": [["default", "cpu"]]} if node == "CLIPLoader" else {}}}
    return info


class Fake:
    def __init__(self, missing: set[str] | None = None, seconds: float = 0.3):
        self.missing = set(missing or [])
        self.seconds = seconds
        self.dir = Path(tempfile.mkdtemp(prefix="fake-comfy-"))
        self.prompts: dict[str, dict] = {}     # prompt id -> graph
        self.history: dict[str, dict] = {}
        self.uploads: list[str] = []
        self.freed = 0
        self.fail_next = None                  # a message: the next workflow fails while running
        self.lock = threading.Lock()

    def validate(self, graph: dict) -> dict:
        errors = {}
        known = object_info(self.missing)
        for nid, node in graph.items():
            ct = node.get("class_type")
            if ct not in known:
                errors[nid] = {"class_type": ct, "errors": [{"message": "unknown node"}]}
                continue
            for f in known[ct]["input"]["required"]:
                v = node["inputs"].get(f)
                if v is None:
                    errors[nid] = {"class_type": ct, "errors": [{"message": "Required input is missing", "details": f}]}
                elif isinstance(v, list) and len(v) == 2 and isinstance(v[0], str) and v[0] not in graph:
                    errors[nid] = {"class_type": ct, "errors": [{"message": "link to a node that isn't there", "details": f}]}
                elif f in ("unet_name", "clip_name", "vae_name") and v not in known[ct]["input"]["required"][f][0]:
                    errors[nid] = {"class_type": ct, "errors": [{"message": "Value not in list", "details": f"{f}: '{v}'"}]}
            if ct == "LoadImage" and node["inputs"].get("image") not in self.uploads:
                errors[nid] = {"class_type": ct, "errors": [{"message": "Invalid image file", "details": node["inputs"].get("image")}]}
        return errors

    def run(self, pid: str, graph: dict) -> None:
        time.sleep(self.seconds)
        lat = next(n for n in graph.values() if n["class_type"] == "EmptyFlux2LatentImage")["inputs"]
        if self.fail_next:
            msg, self.fail_next = self.fail_next, None
            self.history[pid] = {"status": {"status_str": "error", "completed": False, "messages": [
                ["execution_error", {"node_type": "SamplerCustomAdvanced", "exception_message": msg}]]}, "outputs": {}}
            return
        name = f"{pid}.png"
        seed = next(n for n in graph.values() if n["class_type"] == "RandomNoise")["inputs"]["noise_seed"]
        colour = f"0x{seed % 0xFFFFFF:06x}"
        subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
                        f"color=c={colour}:s={lat['width']}x{lat['height']}", "-frames:v", "1", str(self.dir / name)],
                       check=True, timeout=60)
        out_node = workflows.OUTPUT_NODE
        self.history[pid] = {"status": {"status_str": "success", "completed": True, "messages": []},
                             "outputs": {out_node: {"images": [{"filename": name, "subfolder": "", "type": "output"}]}}}

    def handler(self):
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def send(self, code, body, ctype="application/json"):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                u = urlparse(self.path)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                if u.path == "/system_stats":
                    return self.send(200, {"system": {"comfyui_version": "0.9.9-fake", "os": "darwin"},
                                           "devices": [{"type": "mps", "name": "mps"}]})
                if u.path == "/object_info":
                    return self.send(200, object_info(fake.missing))
                if u.path.startswith("/history/"):
                    pid = u.path.rsplit("/", 1)[1]
                    return self.send(200, {pid: fake.history[pid]} if pid in fake.history else {})
                if u.path == "/queue":
                    running = [[0, p] for p in fake.prompts if p not in fake.history]
                    return self.send(200, {"queue_running": running[:1], "queue_pending": running[1:]})
                if u.path == "/view":
                    p = fake.dir / Path(q.get("filename", "")).name
                    return self.send(200, p.read_bytes(), "image/png") if p.is_file() else self.send(404, {"error": "no"})
                return self.send(404, {"error": "not found"})

            def do_POST(self):
                u = urlparse(self.path)
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n)
                if u.path == "/prompt":
                    graph = json.loads(raw)["prompt"]
                    errors = fake.validate(graph)
                    if errors:
                        return self.send(400, {"error": {"message": "Prompt outputs failed validation"}, "node_errors": errors})
                    pid = uuid.uuid4().hex
                    with fake.lock:
                        fake.prompts[pid] = graph
                    threading.Thread(target=fake.run, args=(pid, graph), daemon=True).start()
                    return self.send(200, {"prompt_id": pid, "number": len(fake.prompts), "node_errors": {}})
                if u.path == "/upload/image":
                    ctype = self.headers.get("Content-Type", "")
                    boundary = ctype.split("boundary=")[-1].encode()
                    name, sub = "upload.png", ""
                    for part in raw.split(b"--" + boundary):
                        head, _, body = part.partition(b"\r\n\r\n")
                        if b'name="image"' in head:
                            name = head.split(b'filename="')[1].split(b'"')[0].decode()
                            (fake.dir / name).write_bytes(body.rstrip(b"\r\n"))
                        elif b'name="subfolder"' in head:
                            sub = body.strip().decode()
                    fake.uploads.append(f"{sub}/{name}" if sub else name)
                    return self.send(200, {"name": name, "subfolder": sub, "type": "input"})
                if u.path == "/free":
                    fake.freed += 1
                    return self.send(200, {})
                if u.path in ("/interrupt", "/queue"):
                    return self.send(200, {})
                return self.send(404, {"error": "not found"})

        return H

    def serve(self, port: int = 0) -> ThreadingHTTPServer:
        srv = ThreadingHTTPServer(("127.0.0.1", port), self.handler())
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8199
    missing = {m for m in os.environ.get("FAKE_COMFY_MISSING", "").split(",") if m}
    fake = Fake(missing, seconds=float(os.environ.get("FAKE_COMFY_SECONDS", "3")))
    srv = fake.serve(port)
    print(f"fake ComfyUI on http://127.0.0.1:{port}", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        srv.shutdown()
