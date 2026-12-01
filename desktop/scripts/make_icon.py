"""Draw the 1024 px app icon: a green rounded square with a white play triangle and a scan line.
Run: uv run --with pillow python scripts/make_icon.py  (then: npx tauri icon src-tauri/icons/app-icon.png)"""
from pathlib import Path
from PIL import Image, ImageDraw

S = 1024
SS = 4  # draw big, then shrink, for smooth edges
img = Image.new("RGBA", (S * SS, S * SS), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
pad = 100 * SS  # macOS icon grid: artwork inside ~824 px
box = (pad, pad, S * SS - pad, S * SS - pad)
# vertical gradient green
top, bottom = (52, 199, 128), (24, 128, 82)
h = box[3] - box[1]
grad = Image.new("RGBA", img.size, (0, 0, 0, 0))
gd = ImageDraw.Draw(grad)
for y in range(box[1], box[3]):
    t = (y - box[1]) / h
    gd.line([(box[0], y), (box[2], y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)) + (255,))
mask = Image.new("L", img.size, 0)
ImageDraw.Draw(mask).rounded_rectangle(box, radius=185 * SS, fill=255)
img.paste(grad, (0, 0), mask)
# film frame corners
w = 26 * SS
inset = 215 * SS
L = 120 * SS
def rect(x0, y0, x1, y1):
    d.rectangle((min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)), fill=(255, 255, 255, 235))


for cx, cy, sx, sy in [(inset, inset, 1, 1), (S * SS - inset, inset, -1, 1), (inset, S * SS - inset, 1, -1), (S * SS - inset, S * SS - inset, -1, -1)]:
    rect(cx, cy, cx + sx * L, cy + sy * w)
    rect(cx, cy, cx + sx * w, cy + sy * L)
# play triangle
c = S * SS / 2
r = 200 * SS
d.polygon([(c - r * 0.62, c - r), (c - r * 0.62, c + r), (c + r * 1.05, c)], fill=(255, 255, 255, 255))
out = Path(__file__).resolve().parent.parent / "src-tauri" / "icons" / "app-icon.png"
out.parent.mkdir(parents=True, exist_ok=True)
img.resize((S, S), Image.LANCZOS).save(out)
print(out)
