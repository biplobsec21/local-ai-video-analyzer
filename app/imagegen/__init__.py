"""Image Generation library: make pictures and YouTube thumbnails on this Mac with ComfyUI (its page is in
static/tools/image-generation/).

workflows.py  the ComfyUI workflow and the model files it needs (FLUX.2 [klein] 4B, Apache 2.0)
comfy.py      talking to ComfyUI
design.py     reading a picture's design with the vision model (Ollama)
prompts.py    what the model is told for each way of making a picture
worker.py     making the pictures one at a time
store.py      data/images.db and data/imagegen/
"""

from . import store
from .routes import router, worker

__all__ = ["router", "start", "stop"]


def start() -> None:
    store.init()
    worker.start()


def stop() -> None:
    worker.stop()
