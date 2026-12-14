"""The ComfyUI workflows the Image Generation library sends, in ComfyUI's API format (node id -> class_type and
inputs), and the model files they need.

One model does everything: FLUX.2 [klein] 4B, the distilled 4-step version (Apache 2.0: free for commercial use,
which a monetised channel needs). It makes pictures from a prompt, and with reference pictures it edits them, keeps
a subject, or carries a style over: each reference is encoded and attached to the prompt (ReferenceLatent), as in
ComfyUI's own "FLUX.2 Klein 4B Distilled" templates. The bf16 file is used: Apple's GPU (MPS) can't run fp8.

Node names and settings follow the official templates (Comfy-Org/workflow_templates, image_flux2_klein_*):
UNETLoader, CLIPLoader type "flux2", VAELoader, CLIPTextEncode, ConditioningZeroOut, EmptyFlux2LatentImage,
RandomNoise, KSamplerSelect "euler", Flux2Scheduler (4 steps), CFGGuider cfg 1, SamplerCustomAdvanced, VAEDecode.
"""

MODEL = {
    "name": "FLUX.2 [klein] 4B",
    "licence": "Apache 2.0",
    "steps": 4,
    "files": [
        {"kind": "diffusion model", "node": "UNETLoader", "input": "unet_name", "folder": "diffusion_models",
         "file": "flux-2-klein-4b.safetensors", "size": "7.75 GB",
         "url": "https://huggingface.co/Comfy-Org/flux2-klein/resolve/main/split_files/diffusion_models/flux-2-klein-4b.safetensors"},
        {"kind": "text encoder", "node": "CLIPLoader", "input": "clip_name", "folder": "text_encoders",
         "file": "qwen_3_4b.safetensors", "size": "7.49 GB",
         "url": "https://huggingface.co/Comfy-Org/flux2-klein/resolve/main/split_files/text_encoders/qwen_3_4b.safetensors"},
        {"kind": "VAE", "node": "VAELoader", "input": "vae_name", "folder": "vae",
         "file": "flux2-vae.safetensors", "size": "321 MB",
         "url": "https://huggingface.co/Comfy-Org/flux2-dev/resolve/main/split_files/vae/flux2-vae.safetensors"},
    ],
}
# Each node this file uses, and the inputs it gives it: checked against the running ComfyUI (/object_info), so an
# older ComfyUI says plainly what it lacks instead of failing in the middle of a picture.
NODES = {
    "UNETLoader": ["unet_name", "weight_dtype"],
    "CLIPLoader": ["clip_name", "type"],
    "VAELoader": ["vae_name"],
    "CLIPTextEncode": ["text", "clip"],
    "ConditioningZeroOut": ["conditioning"],
    "LoadImage": ["image"],
    "VAEEncode": ["pixels", "vae"],
    "ReferenceLatent": ["conditioning", "latent"],
    "EmptyFlux2LatentImage": ["width", "height", "batch_size"],
    "RandomNoise": ["noise_seed"],
    "KSamplerSelect": ["sampler_name"],
    "Flux2Scheduler": ["steps", "width", "height"],
    "CFGGuider": ["model", "positive", "negative", "cfg"],
    "SamplerCustomAdvanced": ["noise", "guider", "sampler", "sigmas", "latent_image"],
    "VAEDecode": ["samples", "vae"],
    "SaveImage": ["images", "filename_prefix"],
}
MAX_REFERENCES = 4
OUTPUT_NODE = "save"

# Picture sizes: about one megapixel, sides in steps of 16 (what the model works in). A YouTube thumbnail is made
# at 1280 x 720 exactly, the size YouTube asks for.
SHAPES = {
    "square": (1024, 1024),
    "vertical": (720, 1280),
    "wide": (1280, 720),
    "portrait": (896, 1120),
}


def klein(prompt: str, width: int, height: int, seed: int, references: list[str], prefix: str) -> dict:
    """The text-to-image or edit graph. `references`: image names already uploaded to ComfyUI (input folder)."""
    m = {f["node"]: f["file"] for f in MODEL["files"]}
    g: dict = {
        "unet": {"class_type": "UNETLoader", "inputs": {"unet_name": m["UNETLoader"], "weight_dtype": "default"}},
        "clip": {"class_type": "CLIPLoader", "inputs": {"clip_name": m["CLIPLoader"], "type": "flux2", "device": "default"}},
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": m["VAELoader"]}},
        "pos": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["clip", 0]}},
        "neg": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["pos", 0]}},
    }
    pos, neg = ["pos", 0], ["neg", 0]
    for k, name in enumerate(references[:MAX_REFERENCES]):  # each reference rides on the conditioning, chained
        g[f"ref{k}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
        g[f"enc{k}"] = {"class_type": "VAEEncode", "inputs": {"pixels": [f"ref{k}", 0], "vae": ["vae", 0]}}
        g[f"rpos{k}"] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": pos, "latent": [f"enc{k}", 0]}}
        g[f"rneg{k}"] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": neg, "latent": [f"enc{k}", 0]}}
        pos, neg = [f"rpos{k}", 0], [f"rneg{k}", 0]
    g.update({
        "latent": {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "noise": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
        "sampler": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "sigmas": {"class_type": "Flux2Scheduler", "inputs": {"steps": MODEL["steps"], "width": width, "height": height}},
        "guider": {"class_type": "CFGGuider", "inputs": {"model": ["unet", 0], "positive": pos, "negative": neg, "cfg": 1.0}},
        "sample": {"class_type": "SamplerCustomAdvanced", "inputs": {
            "noise": ["noise", 0], "guider": ["guider", 0], "sampler": ["sampler", 0], "sigmas": ["sigmas", 0],
            "latent_image": ["latent", 0]}},
        "decode": {"class_type": "VAEDecode", "inputs": {"samples": ["sample", 0], "vae": ["vae", 0]}},
        OUTPUT_NODE: {"class_type": "SaveImage", "inputs": {"images": ["decode", 0], "filename_prefix": prefix}},
    })
    return g
