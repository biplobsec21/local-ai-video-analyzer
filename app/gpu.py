"""One AI model at a time: the analyzer queue and the Reel Generator take turns with whisper and Ollama.

On a Mac, loading two models at once slows both down and can run out of memory, so every piece of work
that runs a model holds this lock while it does.
"""

import threading

model_lock = threading.Lock()
