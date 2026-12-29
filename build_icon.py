"""Generate rounded multi-size app.ico from icon_raw.(png|jpg|jpeg)."""
import io, os, struct, sys
from PIL import Image, ImageChops, ImageDraw
ICO_SIZES = [(256, 256), (64, 64), (48, 48), (32, 32), (16, 16)]
def find_source_image(d: str) -> str:
    hits = [os.path.join(d, n) for n in ("icon_raw.png", "icon_raw.jpg", "icon_raw.jpeg") if os.path.isfile(os.path.join(d, n))]
    if hits: return hits[0]
    raise FileNotFoundError("Missing icon_raw.(png|jpg|jpeg)")
def center_crop_square(im: Image.Image) -> Image.Image:
    s = min(im.size)
    return im.crop(((im.width - s) // 2, (im.height - s) // 2, (im.width + s) // 2, (im.height + s) // 2))
def build_rounded_icon(src: str) -> Image.Image:
    im = center_crop_square(Image.open(src)).convert("RGBA").resize((1024, 1024), Image.Resampling.LANCZOS)
    m = Image.new("L", (2048, 2048), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, 2047, 2047), 440, fill=255)
    im.putalpha(ImageChops.multiply(im.getchannel("A"), m.resize((1024, 1024), Image.Resampling.LANCZOS)))
    return im
def verify_ico(path: str) -> tuple[list[tuple[int, int]], dict[str, int]]:
    data = open(path, "rb").read()
    res, typ, cnt = struct.unpack_from("<HHH", data, 0)
    if (res, typ) != (0, 1): raise ValueError("Invalid ICO header")
    ents = [(e[0] or 256, e[1] or 256, e[6], e[7]) for i in range(cnt) for e in (struct.unpack_from("<BBBBHHII", data, 6 + i * 16),)]
    if set(ICO_SIZES) - set(found := [(w, h) for w, h, _, _ in ents]): raise ValueError(f"Missing: {found}")
    lw, lh, ln, off = max(ents, key=lambda x: x[0] * x[1])
    b = data[off:off + ln]
    im = Image.open(io.BytesIO(b) if b[:8] == b"\x89PNG\r\n\x1a\n" else path).convert("RGBA")
    cs = {k: im.getpixel(p)[3] for k, p in (("tl", (0, 0)), ("tr", (lw - 1, 0)), ("bl", (0, lh - 1)), ("br", (lw - 1, lh - 1)))}
    if any(cs.values()): raise ValueError(f"Opaque corners: {cs}")
    return found, cs
def main() -> int:
    d = os.path.dirname(os.path.abspath(__file__))
    src, out = find_source_image(d), os.path.join(d, "app.ico")
    build_rounded_icon(src).save(out, "ICO", sizes=ICO_SIZES)
    print(src, out, *verify_ico(out))
    return 0
if __name__ == "__main__": sys.exit(main())
