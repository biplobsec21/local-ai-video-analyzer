"""What the image model is told, for each way of making a picture.

FLUX.2 [klein] follows plain descriptive sentences, and with reference pictures plain instructions ("Change the bag
colour to blue"). So the page's fields become a few clear sentences; nothing is hidden from the creator: the full
prompt is kept with each picture and shown in the library.

Tones are the Reel Generator's moods (calm, hopeful, heavy…), so a thumbnail can take a reel's own tone; each one
here says how that feeling looks in a picture.
"""

TONES = {
    "calm": "calm and peaceful: soft natural light, gentle colours, open uncluttered space",
    "hopeful": "hopeful: warm golden light breaking through, bright sky, uplifting colours",
    "heavy": "heavy and serious: dark moody tones, overcast or night, deep shadows, rain or mist",
    "awe": "awe-inspiring: vast epic scale, dramatic sky, majestic landscape or architecture",
    "devotional": "devotional and spiritual: serene sacred atmosphere, soft glowing light, quiet reverence",
    "urgent": "urgent and dramatic: strong contrast, stormy sky, intense light, a sense of tension",
    "joyful": "joyful: bright vivid colours, sunshine, lively and fresh",
    "reflective": "reflective and mysterious: dusk or moonlight, fog, still water, a quiet question",
    "tender": "tender and warm: soft warm light, cosy and gentle, kindness and comfort",
}
SIDES = {
    "left": "the left third",
    "right": "the right third",
    "top": "the top third",
    "bottom": "the bottom third",
}
NO_TEXT = "No text, no letters, no words, no numbers, no logos and no watermark anywhere in the picture."
THUMB_LOOK = ("It must read at a glance at a small size: one clear focal point, bold contrast, rich colours, "
              "clean edges, cinematic lighting, sharp detail.")


def clean(text: str | None, limit: int = 1500) -> str:
    return " ".join(str(text or "").split())[:limit]


def bare(text: str | None, limit: int = 1500) -> str:
    """Cleaned, without the full stop at the end (it goes inside a sentence)."""
    return clean(text, limit).rstrip(" .;,")


def design_text(design: dict | None) -> str:
    """The picture's design (as the vision model read it) as one sentence about its look."""
    if not design:
        return ""
    palette = ", ".join(bare(c, 40) for c in (design.get("palette") or [])[:6])
    bits = [(k, bare(design.get(k), 300)) for k in ("style", "lighting", "mood", "composition", "background")]
    bits.insert(1, ("colours", palette))
    return "; ".join(f"{k}: {v}" for k, v in bits if v)


def build(mode: str, req: dict, designs: dict[int, dict]) -> tuple[str, list[int]]:
    """(the prompt, the reference picture ids in the order the model gets them) for a request from the page."""
    text = clean(req.get("prompt"))
    refs = [int(r) for r in req.get("refs") or []]
    if mode == "create":
        return text, []
    if mode == "reference":
        # an instruction about the pictures: "put this person in a mosque at sunset", "make it night"
        return text or "Make a new high-quality picture from the reference pictures.", refs
    if mode == "style":
        style_id = req.get("style_ref")
        style = design_text(designs.get(int(style_id))) if style_id else ""
        content = [r for r in refs if r != style_id][:1]
        if content:
            prompt = ("Redraw the first reference picture in the visual style of the second reference picture"
                      + (f" ({style})" if style else "") + ". Keep the first picture's subject and layout."
                      + (f" {text}" if text else ""))
            return prompt, [*content, int(style_id)]
        prompt = ((text or "A new picture") + ". Make it in the visual style of the reference picture"
                  + (f" ({style})" if style else "")
                  + ". It is a new picture: do not copy the reference's subject, people or text.")
        return prompt, [int(style_id)] if style_id else []
    if mode == "thumbnail":
        topic = bare(text) or "an inspiring reminder"
        tone = TONES.get(req.get("tone") or "", "")
        vibe = bare(req.get("vibe"), 300)
        side = SIDES.get(req.get("text_space") or "")
        base = req.get("base")
        parts = []
        if base:
            look = design_text(designs.get(int(base)))
            parts.append("Make a new, different YouTube thumbnail inspired by the reference thumbnail"
                         + (f" ({look})" if look else "") + ": keep what works about its layout, but it is a new picture.")
        else:
            parts.append("A YouTube thumbnail, wide 16:9.")
        parts.append(f"It is for a video about: {topic}.")
        if tone:
            parts.append(f"The feeling is {tone}.")
        if vibe:
            parts.append(f"Also: {vibe}.")
        parts.append(THUMB_LOOK)
        if side:
            parts.append(f"Leave clean, empty, uncluttered space in {side} of the picture for a title added later.")
        parts.append(NO_TEXT + (" Remove any text the reference has." if base else ""))
        return " ".join(parts), [int(base)] if base else []
    raise ValueError(f"unknown mode {mode}")
