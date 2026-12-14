"""Image Generation library (app/imagegen), against a stand-in ComfyUI (tests/fake_comfy.py) and a temporary data
folder: no ComfyUI, no model, never the real library. The vision model is replaced by a canned design.

    uv run python -m unittest tests.test_imagegen -v
"""

import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ["ANALYZER_DATA_DIR"] = tempfile.mkdtemp(prefix="imagegen-tests-")  # never the real library

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import imagegen
from app.imagegen import comfy, design, prompts, store, workflows
from tests.fake_comfy import Fake

FFMPEG = shutil.which("ffmpeg")
DESIGN = {"summary": "A gold-lit desert at night", "subject": "a traveller", "style": "cinematic photo",
          "palette": ["deep blue", "gold"], "lighting": "moonlight", "mood": "quiet awe", "composition": "subject left",
          "background": "dunes and stars", "text": "none", "text_space": "right"}


def png(path: Path, w: int, h: int, colour: str = "red") -> bytes:
    subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={colour}:s={w}x{h}",
                    "-frames:v", "1", str(path)], check=True, timeout=60)
    return path.read_bytes()


def wait(pred, seconds: float = 20.0):
    end = time.time() + seconds
    while time.time() < end:
        v = pred()
        if v:
            return v
        time.sleep(0.1)
    raise AssertionError("timed out")


@unittest.skipUnless(FFMPEG, "needs ffmpeg")
class ImageGen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake = Fake(seconds=0.2)
        cls.srv = cls.fake.serve()
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        os.environ["COMFYUI_URL"] = cls.url
        cls.tmp = Path(tempfile.mkdtemp(prefix="imagegen-files-"))
        app = FastAPI()
        app.include_router(imagegen.router)
        cls.client = TestClient(app)
        imagegen.start()
        cls.design = mock.patch.object(design, "read", return_value=DESIGN)
        cls.design.start()
        mock.patch.object(design, "free_vision_model").start()

    @classmethod
    def tearDownClass(cls):
        mock.patch.stopall()
        imagegen.stop()
        cls.srv.shutdown()

    def setUp(self):
        os.environ["COMFYUI_URL"] = self.url
        self.fake.missing = set()

    def add(self, name: str, w: int, h: int, colour: str = "red") -> dict:
        data = png(self.tmp / name, w, h, colour)
        r = self.client.post("/api/image-generation/images", files=[("files", (name, data, "image/png"))])
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["added"][0]

    def made(self, ids: list[int]) -> list[dict]:
        return wait(lambda: (all(store.get(i)["status"] in ("done", "failed") for i in ids)
                             and [store.get(i) for i in ids]))

    # ---------- the workflow ----------

    def test_workflow_nodes_and_reference_chain(self):
        g = workflows.klein("a lantern", 1024, 1024, 7, [], "x")
        self.assertTrue(all(n["class_type"] in workflows.NODES for n in g.values()))
        self.assertEqual(g["guider"]["inputs"]["positive"], ["pos", 0])
        self.assertEqual(g["sigmas"]["inputs"]["steps"], 4)
        self.assertEqual(g["clip"]["inputs"]["type"], "flux2")
        g = workflows.klein("combine", 1280, 720, 7, ["a.png", "b.png"], "x")
        # each reference is encoded and chained onto both the prompt and the empty (negative) prompt
        self.assertEqual(g["rpos1"]["inputs"]["conditioning"], ["rpos0", 0])
        self.assertEqual(g["rneg1"]["inputs"]["conditioning"], ["rneg0", 0])
        self.assertEqual(g["guider"]["inputs"]["positive"], ["rpos1", 0])
        self.assertEqual(g["guider"]["inputs"]["negative"], ["rneg1", 0])
        self.assertEqual(g["enc1"]["inputs"]["pixels"], ["ref1", 0])
        self.assertEqual((g["latent"]["inputs"]["width"], g["latent"]["inputs"]["height"]), (1280, 720))

    # ---------- what the model is told ----------

    def test_prompts(self):
        p, refs = prompts.build("thumbnail", {"prompt": "Patience in hard times", "tone": "hopeful", "vibe": "sunrise",
                                              "text_space": "left"}, {})
        self.assertEqual(refs, [])
        for part in ("Patience in hard times", "golden light", "sunrise", "the left third", "No text"):
            self.assertIn(part, p)
        p, refs = prompts.build("thumbnail", {"prompt": "x", "base": 9, "text_space": ""}, {9: DESIGN})
        self.assertEqual(refs, [9])
        self.assertIn("moonlight", p)
        self.assertIn("Remove any text", p)
        self.assertNotIn("empty", p)  # no room asked for the title
        p, refs = prompts.build("style", {"prompt": "", "style_ref": 3, "refs": [5]}, {3: DESIGN})
        self.assertEqual(refs, [5, 3])  # the picture to redraw first, the style second
        self.assertIn("cinematic photo", p)
        p, refs = prompts.build("style", {"prompt": "An old man reading", "style_ref": 3, "refs": []}, {3: DESIGN})
        self.assertEqual(refs, [3])
        self.assertIn("do not copy", p)

    # ---------- ComfyUI ----------

    def test_status_lists_what_is_missing(self):
        s = comfy.status()
        self.assertTrue(s["running"])
        self.assertEqual(s["version"], "0.9.9-fake")
        self.assertEqual((s["missing_files"], s["missing_nodes"]), ([], []))
        self.fake.missing = {"flux2-vae.safetensors"}
        s = comfy.status()
        self.assertEqual([f["file"] for f in s["missing_files"]], ["flux2-vae.safetensors"])
        self.assertEqual(s["missing_files"][0]["folder"], "vae")
        self.assertTrue(s["missing_files"][0]["url"].startswith("https://huggingface.co/Comfy-Org/"))
        os.environ["COMFYUI_URL"] = "http://127.0.0.1:9"
        s = comfy.status()
        self.assertFalse(s["running"])
        self.assertIn("isn't running", s["error"])

    def test_only_this_mac(self):
        r = self.client.put("/api/image-generation/settings", json={"comfy_url": "http://example.com:8188"})
        self.assertEqual(r.status_code, 400)
        os.environ.pop("COMFYUI_URL")
        try:
            self.client.put("/api/image-generation/settings", json={"comfy_url": "http://evil.com"})
            store.set_setting("comfy_url", "http://evil.com")  # even if it got in, it isn't used
            self.assertIsNone(comfy.configured())
        finally:
            store.set_setting("comfy_url", None)

    # ---------- making pictures ----------

    def test_create_two_pictures(self):
        r = self.client.post("/api/image-generation/generate",
                             json={"mode": "create", "prompt": "a lantern in a dark mosque", "shape": "vertical", "count": 2, "seed": 41})
        self.assertEqual(r.status_code, 200, r.text)
        ims = self.made(r.json()["ids"])
        self.assertEqual([im["status"] for im in ims], ["done", "done"], [im["error"] for im in ims])
        self.assertEqual([im["seed"] for im in ims], [41, 42])
        for im in ims:
            self.assertEqual((im["width"], im["height"]), (720, 1280))
            self.assertTrue(store.path_of(im).read_bytes().startswith(b"\x89PNG"))
            self.assertEqual(im["prompt"], "a lantern in a dark mosque")
        r = self.client.get(f"/api/image-generation/images/{ims[0]['id']}/small.jpg")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b"\xff\xd8"))
        wait(lambda: self.fake.freed > 0)  # nothing left to make: ComfyUI lets go of the models

    def test_from_references_are_uploaded_small(self):
        a = self.add("big.png", 3000, 2000)
        b = self.add("place.png", 800, 800, "blue")
        n = len(self.fake.uploads)
        r = self.client.post("/api/image-generation/generate",
                             json={"mode": "reference", "prompt": "put the man in the place", "refs": [a["id"], b["id"]], "shape": "wide"})
        (im,) = self.made(r.json()["ids"])
        self.assertEqual(im["status"], "done", im["error"])
        self.assertEqual(im["refs"], [a["id"], b["id"]])
        self.assertEqual(len(self.fake.uploads), n + 2)
        graph = list(self.fake.prompts.values())[-1]
        self.assertEqual(graph["ref0"]["inputs"]["image"], self.fake.uploads[n])
        # the 3000 x 2000 reference went in at about a megapixel, sides in steps of 16
        sent = Path(self.fake.dir / Path(self.fake.uploads[n]).name)
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0", str(sent)],
                             capture_output=True, text=True, check=True).stdout.strip()
        w, h = map(int, out.split(","))
        self.assertEqual((w % 16, h % 16), (0, 0))
        self.assertLess(abs(w * h - 1024 * 1024), 60000)

    def test_style_reads_the_design_once(self):
        s = self.add("style.png", 600, 400, "gold")
        design.read.reset_mock()
        r = self.client.post("/api/image-generation/generate",
                             json={"mode": "style", "prompt": "an old man reading", "style_ref": s["id"], "count": 2})
        ims = self.made(r.json()["ids"])
        self.assertEqual([im["status"] for im in ims], ["done", "done"])
        self.assertEqual(design.read.call_count, 1)  # kept with the picture after the first read
        self.assertIn("moonlight", ims[0]["prompt"])
        self.assertEqual(store.get(s["id"])["design"]["mood"], "quiet awe")

    def test_thumbnail_is_wide_and_wordless(self):
        r = self.client.post("/api/image-generation/generate",
                             json={"mode": "thumbnail", "prompt": "Patience", "tone": "heavy", "text_space": "right", "shape": "square"})
        (im,) = self.made(r.json()["ids"])
        self.assertEqual((im["shape"], im["width"], im["height"]), ("wide", 1280, 720))
        self.assertIn("No text", im["prompt"])
        r = self.client.post("/api/image-generation/generate", json={"mode": "thumbnail", "tone": "angry"})
        self.assertEqual(r.status_code, 400)

    def test_requests_that_cant_work(self):
        g = "/api/image-generation/generate"
        self.assertEqual(self.client.post(g, json={"mode": "create", "prompt": " "}).status_code, 400)
        self.assertEqual(self.client.post(g, json={"mode": "reference", "prompt": "x"}).status_code, 400)
        self.assertEqual(self.client.post(g, json={"mode": "reference", "prompt": "x", "refs": [99999]}).status_code, 400)
        self.assertEqual(self.client.post(g, json={"mode": "style", "prompt": "x"}).status_code, 400)
        self.assertEqual(self.client.post(g, json={"mode": "create", "prompt": "x", "count": 9}).status_code, 422)
        r = self.client.post("/api/image-generation/images", files=[("files", ("x.png", b"not a picture", "image/png"))])
        self.assertEqual((r.json()["added"], len(r.json()["skipped"])), ([], 1))

    def test_comfy_error_is_shown(self):
        self.fake.fail_next = "MPS backend out of memory"
        r = self.client.post("/api/image-generation/generate", json={"mode": "create", "prompt": "x"})
        (im,) = self.made(r.json()["ids"])
        self.assertEqual(im["status"], "failed")
        self.assertIn("MPS backend out of memory", im["error"])
        self.fake.missing = {"qwen_3_4b.safetensors"}
        r = self.client.post("/api/image-generation/generate", json={"mode": "create", "prompt": "x"})
        (im,) = self.made(r.json()["ids"])
        self.assertEqual(im["status"], "failed")
        self.assertIn("Value not in list", im["error"])

    def test_waits_while_comfy_is_closed(self):
        os.environ["COMFYUI_URL"] = "http://127.0.0.1:9"
        r = self.client.post("/api/image-generation/generate", json={"mode": "create", "prompt": "later"})
        (iid,) = r.json()["ids"]
        im = wait(lambda: (store.get(iid)["step"] or "").startswith("Waiting for ComfyUI") and store.get(iid))
        self.assertEqual(im["status"], "queued")
        os.environ["COMFYUI_URL"] = self.url
        imagegen.worker.wake()
        (im,) = self.made([iid])
        self.assertEqual(im["status"], "done")

    def test_cancel_and_delete(self):
        os.environ["COMFYUI_URL"] = "http://127.0.0.1:9"  # nothing runs: they stay queued
        r = self.client.post("/api/image-generation/generate", json={"mode": "create", "prompt": "x", "count": 3})
        ids = r.json()["ids"]
        self.assertEqual(self.client.post("/api/image-generation/cancel").status_code, 200)
        self.assertTrue(all(store.get(i)["status"] == "canceled" for i in ids))
        listed = {im["id"] for im in self.client.get("/api/image-generation/images").json()["images"]}
        self.assertFalse(listed & set(ids))
        os.environ["COMFYUI_URL"] = self.url
        a = self.add("gone.png", 64, 64)
        path = store.path_of(store.get(a["id"]))
        self.client.get(f"/api/image-generation/images/{a['id']}/small.jpg")
        self.assertEqual(self.client.delete(f"/api/image-generation/images/{a['id']}").status_code, 200)
        self.assertFalse(path.exists())
        self.assertFalse((store.FILES / f"{a['id']}-small.jpg").exists())
        self.assertEqual(self.client.get(f"/api/image-generation/images/{a['id']}").status_code, 404)


if __name__ == "__main__":
    unittest.main()
