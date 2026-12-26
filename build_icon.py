"""从 icon_raw.(png|jpg|jpeg) 生成带抗锯齿圆角透明背景的多尺寸 app.ico。"""

from __future__ import annotations

import io
import os
import struct
import sys

from PIL import Image, ImageChops, ImageDraw

RAW_CANDIDATES = ("icon_raw.png", "icon_raw.jpg", "icon_raw.jpeg")
TARGET_SIZE = (1024, 1024)
SUPERSAMPLE_SIZE = (2048, 2048)
CORNER_RADIUS_2X = 440
ICO_SIZES = [(256, 256), (64, 64), (48, 48), (32, 32), (16, 16)]


def find_source_image(script_dir: str) -> str:
    for filename in RAW_CANDIDATES:
        candidate = os.path.join(script_dir, filename)
        if os.path.isfile(candidate):
            return candidate
    raise FileNotFoundError(
        f"未在脚本目录找到源图标文件，候选：{', '.join(RAW_CANDIDATES)}"
    )


def center_crop_square(img: Image.Image) -> Image.Image:
    width, height = img.size
    side = min(width, height)
    left = (width - side) // 2
    top = (height - side) // 2
    return img.crop((left, top, left + side, top + side))


def build_rounded_icon(source_path: str) -> Image.Image:
    with Image.open(source_path) as raw:
        img = center_crop_square(raw).convert("RGBA")
        img = img.resize(TARGET_SIZE, Image.Resampling.LANCZOS)

    mask_2x = Image.new("L", SUPERSAMPLE_SIZE, 0)
    draw = ImageDraw.Draw(mask_2x)
    draw.rounded_rectangle(
        (0, 0, SUPERSAMPLE_SIZE[0] - 1, SUPERSAMPLE_SIZE[1] - 1),
        radius=CORNER_RADIUS_2X,
        fill=255,
    )
    mask = mask_2x.resize(TARGET_SIZE, Image.Resampling.LANCZOS)

    alpha = img.getchannel("A")
    img.putalpha(ImageChops.multiply(alpha, mask))
    return img


def verify_ico(ico_path: str) -> tuple[list[tuple[int, int]], dict[str, int]]:
    with open(ico_path, "rb") as f:
        data = f.read()

    if len(data) < 6:
        raise ValueError("ICO 文件过短，无法解析文件头")

    reserved, img_type, count = struct.unpack_from("<HHH", data, 0)
    if reserved != 0 or img_type != 1:
        raise ValueError(f"非法 ICO 文件头: reserved={reserved}, type={img_type}")

    entries: list[tuple[int, int, int, int]] = []
    for i in range(count):
        offset = 6 + i * 16
        if offset + 16 > len(data):
            raise ValueError(f"ICO 目录项 {i} 越界")
        b_width, b_height, _colors, _res, _planes, _bpp, bytes_in_res, image_offset = (
            struct.unpack_from("<BBBBHHII", data, offset)
        )
        width = 256 if b_width == 0 else b_width
        height = 256 if b_height == 0 else b_height
        entries.append((width, height, bytes_in_res, image_offset))

    found_sizes = [(w, h) for w, h, _, _ in entries]
    expected_set = set(ICO_SIZES)
    missing = expected_set - set(found_sizes)
    if missing:
        raise ValueError(f"ICO 缺少尺寸帧: {sorted(missing)}，实际帧: {found_sizes}")

    largest_w, largest_h, largest_len, largest_off = max(
        entries, key=lambda item: item[0] * item[1]
    )
    frame_bytes = data[largest_off : largest_off + largest_len]

    if frame_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        with Image.open(io.BytesIO(frame_bytes)) as frame_img:
            rgba = frame_img.convert("RGBA")
    else:
        with Image.open(ico_path) as ico_img:
            ico_img.size = (largest_w, largest_h)
            rgba = ico_img.convert("RGBA")

    w, h = rgba.size
    corners = {
        "top_left": rgba.getpixel((0, 0))[3],
        "top_right": rgba.getpixel((w - 1, 0))[3],
        "bottom_left": rgba.getpixel((0, h - 1))[3],
        "bottom_right": rgba.getpixel((w - 1, h - 1))[3],
    }
    if any(a != 0 for a in corners.values()):
        raise ValueError(f"最大帧 ({w}x{h}) 四角存在不透明像素: {corners}")

    return found_sizes, corners


def main() -> int:
    script_dir = os.path.dirname(os.path.abspath(__file__))
    source_path = find_source_image(script_dir)
    ico_path = os.path.join(script_dir, "app.ico")

    icon = build_rounded_icon(source_path)
    icon.save(ico_path, format="ICO", sizes=ICO_SIZES)

    found_sizes, corners = verify_ico(ico_path)
    print(f"source={os.path.basename(source_path)}")
    print(f"output={os.path.basename(ico_path)}")
    print(f"sizes={found_sizes}")
    print(f"largest_corner_alpha={corners}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
