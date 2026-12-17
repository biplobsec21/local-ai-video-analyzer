#!/usr/bin/env python3
"""Repairs the model of "search by meaning" for an Ollama installed with Homebrew.

Ollama's library names two layers of embeddinggemma in its own way. The app from ollama.com knows those names; the
Homebrew build stops with "wrong number of tensors". This writes the model again with the names every build knows, under
the same model name. Nothing is downloaded and the numbers in it stay the same. Running `ollama pull embeddinggemma`
again brings the old names back."""

import json
import shutil
import struct
import subprocess
import tempfile
import urllib.request
from pathlib import Path

MODEL = "embeddinggemma"
OLD, NEW = b"gemma3", b"gemma-embedding"
LAYERS = {b"dense.0.weight": b"dense_2.weight", b"dense.1.weight": b"dense_3.weight"}
SIZES = {"dense_2_feat_in": 768, "dense_2_feat_out": 3072, "dense_3_feat_in": 3072, "dense_3_feat_out": 768}
WIDTH = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}  # bytes of each GGUF number type
TEXT, LIST, NUMBER = 8, 9, 4


def text(b: bytes) -> bytes:
    return struct.pack("<Q", len(b)) + b


def repair(src: Path, dst: Path) -> bool:
    """Write src with the known names to dst. False: there is nothing to repair."""
    with src.open("rb") as f:
        def read(form: str):
            return struct.unpack(form, f.read(struct.calcsize(form)))

        def read_text() -> bytes:
            return f.read(read("<Q")[0])

        def value(kind: int) -> bytes:
            if kind == TEXT:
                return text(read_text())
            if kind == LIST:
                of, n = read("<IQ")
                return struct.pack("<IQ", of, n) + (f.read(WIDTH[of] * n) if of in WIDTH else b"".join(value(of) for _ in range(n)))
            return f.read(WIDTH[kind])

        if f.read(4) != b"GGUF":
            raise SystemExit("This is not a model file.")
        version, tensors, keys = read("<IQQ")
        settings, align = [], 32
        for _ in range(keys):
            key, kind = read_text(), read("<I")[0]
            v = value(kind)
            if key == b"general.architecture":
                if v != text(OLD):
                    return False
                v = text(NEW)
            elif key == b"general.alignment":
                align = struct.unpack("<I", v)[0]
            elif key.startswith(OLD + b"."):
                key = NEW + key[len(OLD):]
            settings.append(text(key) + struct.pack("<I", kind) + v)
        settings += [text(NEW + b"." + k.encode()) + struct.pack("<II", NUMBER, v) for k, v in SIZES.items()]
        layers = []
        for _ in range(tensors):
            name, dims = read_text(), read("<I")[0]
            layers.append(text(LAYERS.get(name, name)) + struct.pack("<I", dims) + f.read(8 * dims + 12))
        f.seek(-f.tell() % align, 1)
        with dst.open("wb") as o:
            o.write(b"GGUF" + struct.pack("<IQQ", version, tensors, len(settings)) + b"".join(settings + layers))
            o.write(b"\0" * (-o.tell() % align))
            shutil.copyfileobj(f, o, 1 << 24)
    return True


def main() -> None:
    req = urllib.request.Request("http://127.0.0.1:11434/api/show", json.dumps({"model": MODEL}).encode())
    with urllib.request.urlopen(req, timeout=30) as res:
        modelfile = json.load(res)["modelfile"]
    src = Path(next(line[5:].strip() for line in modelfile.splitlines() if line.startswith("FROM /")))
    with tempfile.TemporaryDirectory() as tmp:
        fixed = Path(tmp) / "model.gguf"
        if not repair(src, fixed):
            print("Nothing to repair.")
            return
        (Path(tmp) / "Modelfile").write_text(f"FROM {fixed}\n")
        subprocess.run(["ollama", "create", MODEL, "-f", str(Path(tmp) / "Modelfile")], check=True)
    print("Repaired.")


if __name__ == "__main__":
    main()
