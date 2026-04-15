#!/usr/bin/env python3
"""
Instagram Carousel Creator

Stitch images of varying aspect ratios to a uniform height,
then split into seamless carousel slides — without quality loss.

Usage:
    Web UI:  python app.py [web] [--port 5000]
    CLI:     python app.py cli ./my-photos -r 4:5 -q 95
"""

import math
import sys
import uuid
import shutil
import zipfile
import argparse
from io import BytesIO
from pathlib import Path
from datetime import datetime

from flask import (
    Flask, render_template, request, jsonify, send_file, send_from_directory,
)
from PIL import Image, ImageOps
from werkzeug.utils import secure_filename

try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024

WORK_DIR = Path(__file__).parent / ".work"
ALLOWED_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".tif", ".heic", ".heif",
}
ASPECT_RATIOS = {
    "4:5": (4, 5),
    "1:1": (1, 1),
    "1.91:1": (191, 100),
}
INSTAGRAM_MAX_SLIDES = 20
DEFAULT_SLIDE_WIDTH = 1080


# ---------------------------------------------------------------------------
# Image helpers
# ---------------------------------------------------------------------------

def _allowed(filename: str) -> bool:
    return Path(filename).suffix.lower() in ALLOWED_EXTENSIONS


def _session_dir(session_id: str) -> Path:
    d = WORK_DIR / session_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_image(path: str) -> Image.Image:
    """Open an image, apply EXIF rotation, and convert to RGB."""
    img = Image.open(path)
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "P", "LA"):
        background = Image.new("RGB", img.size, (255, 255, 255))
        alpha = img.convert("RGBA")
        background.paste(alpha, mask=alpha.split()[3])
        return background
    if img.mode != "RGB":
        return img.convert("RGB")
    return img


# ---------------------------------------------------------------------------
# Core pipeline
# ---------------------------------------------------------------------------

def stitch_images(
    image_paths: list[str],
    target_height: int,
    gap: int = 0,
    bg_color: tuple = (255, 255, 255),
) -> Image.Image:
    """Resize every image to *target_height* and join them horizontally."""
    resized: list[Image.Image] = []
    for p in image_paths:
        img = load_image(p)
        ratio = target_height / img.height
        new_w = round(img.width * ratio)
        resized.append(img.resize((new_w, target_height), Image.LANCZOS))

    total_w = sum(i.width for i in resized) + gap * max(0, len(resized) - 1)
    canvas = Image.new("RGB", (total_w, target_height), bg_color)

    x = 0
    for img in resized:
        canvas.paste(img, (x, 0))
        x += img.width + gap
    return canvas


def split_into_slides(
    stitched: Image.Image,
    slide_w: int,
    slide_h: int,
    num_slides: int | None = None,
    bg_color: tuple = (255, 255, 255),
) -> list[Image.Image]:
    """Slice a stitched panorama into fixed-size carousel slides."""
    if num_slides is None:
        num_slides = math.ceil(stitched.width / slide_w)
    num_slides = max(1, min(num_slides, INSTAGRAM_MAX_SLIDES))

    required_w = num_slides * slide_w

    if stitched.width < required_w:
        padded = Image.new("RGB", (required_w, slide_h), bg_color)
        padded.paste(stitched, (0, 0))
        stitched = padded
    elif stitched.width > required_w:
        stitched = stitched.resize((required_w, slide_h), Image.LANCZOS)

    slides = []
    for i in range(num_slides):
        left = i * slide_w
        slides.append(stitched.crop((left, 0, left + slide_w, slide_h)))
    return slides


def process_carousel(
    image_paths: list[str],
    aspect_ratio: str = "4:5",
    slide_width: int = DEFAULT_SLIDE_WIDTH,
    gap: int = 0,
    bg_color_hex: str = "#ffffff",
    quality: int = 95,
    num_slides: int | None = None,
    output_format: str = "jpeg",
):
    bg_hex = bg_color_hex.lstrip("#")
    bg_color = tuple(int(bg_hex[i : i + 2], 16) for i in (0, 2, 4))

    if aspect_ratio in ASPECT_RATIOS:
        rw, rh = ASPECT_RATIOS[aspect_ratio]
    else:
        parts = aspect_ratio.split(":")
        rw, rh = float(parts[0]), float(parts[1])

    slide_h = round(slide_width * rh / rw)

    stitched = stitch_images(image_paths, slide_h, gap, bg_color)
    slides = split_into_slides(stitched, slide_width, slide_h, num_slides, bg_color)
    return slides, stitched


# ---------------------------------------------------------------------------
# Flask routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/upload", methods=["POST"])
def upload():
    session_id = request.form.get("session_id", str(uuid.uuid4()))
    originals = _session_dir(session_id) / "originals"
    originals.mkdir(exist_ok=True)
    thumbs = _session_dir(session_id) / "thumbnails"
    thumbs.mkdir(exist_ok=True)

    uploaded = []
    for f in request.files.getlist("images"):
        if not (f and _allowed(f.filename)):
            continue
        image_id = str(uuid.uuid4())
        ext = Path(f.filename).suffix.lower()
        filepath = originals / f"{image_id}{ext}"
        f.save(str(filepath))

        img = load_image(str(filepath))
        th = 200
        thumb = img.resize((round(img.width * th / img.height), th), Image.LANCZOS)
        thumb.save(str(thumbs / f"{image_id}.jpg"), "JPEG", quality=85)

        uploaded.append(
            {"id": image_id, "filename": f.filename, "width": img.width, "height": img.height}
        )

    return jsonify({"session_id": session_id, "images": uploaded})


@app.route("/api/thumbnail/<session_id>/<image_id>")
def get_thumbnail(session_id, image_id):
    return send_from_directory(str(_session_dir(session_id) / "thumbnails"), f"{image_id}.jpg")


@app.route("/api/process", methods=["POST"])
def process():
    data = request.json
    session_id = data["session_id"]
    image_order = data["image_order"]
    settings = data.get("settings", {})

    originals = _session_dir(session_id) / "originals"
    image_paths = []
    for img_id in image_order:
        matches = list(originals.glob(f"{img_id}.*"))
        if matches:
            image_paths.append(str(matches[0]))
    if not image_paths:
        return jsonify({"error": "No images found"}), 400

    aspect_ratio = settings.get("aspect_ratio", "4:5")
    slide_width = int(settings.get("slide_width", DEFAULT_SLIDE_WIDTH))
    gap = int(settings.get("gap", 0))
    bg_color = settings.get("bg_color", "#ffffff")
    quality = int(settings.get("quality", 95))
    num_slides = settings.get("num_slides")
    if num_slides is not None and num_slides != "":
        num_slides = int(num_slides)
    else:
        num_slides = None
    output_format = settings.get("output_format", "jpeg")

    slides, stitched = process_carousel(
        image_paths, aspect_ratio, slide_width, gap, bg_color, quality, num_slides, output_format,
    )

    output_dir = _session_dir(session_id) / "output"
    if output_dir.exists():
        shutil.rmtree(str(output_dir))
    output_dir.mkdir()

    ext = "png" if output_format == "png" else "jpg"
    fmt = "PNG" if output_format == "png" else "JPEG"
    slide_info = []
    for i, slide in enumerate(slides):
        fname = f"slide_{i + 1:02d}.{ext}"
        save_kw = {"format": fmt}
        if fmt == "JPEG":
            save_kw["quality"] = quality
            save_kw["subsampling"] = 0
        slide.save(str(output_dir / fname), **save_kw)
        slide_info.append({"index": i, "filename": fname, "width": slide.width, "height": slide.height})

    preview_h = 300
    preview = stitched.resize(
        (round(stitched.width * preview_h / stitched.height), preview_h), Image.LANCZOS,
    )
    preview.save(str(_session_dir(session_id) / "stitched_preview.jpg"), "JPEG", quality=85)

    return jsonify({
        "num_slides": len(slides),
        "slides": slide_info,
        "stitched_width": stitched.width,
        "stitched_height": stitched.height,
    })


@app.route("/api/slide/<session_id>/<int:idx>")
def get_slide(session_id, idx):
    out = _session_dir(session_id) / "output"
    for ext in ("jpg", "png"):
        fp = out / f"slide_{idx + 1:02d}.{ext}"
        if fp.exists():
            return send_file(str(fp))
    return jsonify({"error": "Not found"}), 404


@app.route("/api/stitched-preview/<session_id>")
def get_stitched_preview(session_id):
    fp = _session_dir(session_id) / "stitched_preview.jpg"
    return send_file(str(fp)) if fp.exists() else (jsonify({"error": "Not found"}), 404)


@app.route("/api/download/<session_id>")
def download(session_id):
    out = _session_dir(session_id) / "output"
    if not out.exists():
        return jsonify({"error": "Nothing processed yet"}), 404
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        for fp in sorted(out.iterdir()):
            if fp.suffix.lower() in {".jpg", ".png"}:
                zf.write(str(fp), fp.name)
    buf.seek(0)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    return send_file(buf, mimetype="application/zip", as_attachment=True, download_name=f"carousel_{ts}.zip")


@app.route("/api/cleanup/<session_id>", methods=["DELETE"])
def cleanup(session_id):
    d = WORK_DIR / session_id
    if d.exists():
        shutil.rmtree(str(d))
    return jsonify({"status": "ok"})


# ---------------------------------------------------------------------------
# CLI mode
# ---------------------------------------------------------------------------

def cli_mode(args):
    input_dir = Path(args.input)
    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    image_paths = sorted(
        str(f) for f in input_dir.iterdir() if f.suffix.lower() in ALLOWED_EXTENSIONS
    )
    if not image_paths:
        print(f"No images found in {input_dir}")
        sys.exit(1)
    print(f"Found {len(image_paths)} image(s)")

    slides, stitched = process_carousel(
        image_paths,
        aspect_ratio=args.ratio,
        slide_width=args.width,
        gap=args.gap,
        bg_color_hex=args.bg_color,
        quality=args.quality,
        num_slides=args.slides,
        output_format=args.format,
    )

    ext = "png" if args.format == "png" else "jpg"
    fmt = "PNG" if args.format == "png" else "JPEG"
    for i, slide in enumerate(slides):
        fname = f"slide_{i + 1:02d}.{ext}"
        kw = {"format": fmt}
        if fmt == "JPEG":
            kw["quality"] = args.quality
            kw["subsampling"] = 0
        slide.save(str(output_dir / fname), **kw)
        print(f"  Saved {fname} ({slide.width}x{slide.height})")

    if args.save_stitched:
        st = output_dir / f"stitched.{ext}"
        kw = {"format": fmt}
        if fmt == "JPEG":
            kw["quality"] = args.quality
            kw["subsampling"] = 0
        stitched.save(str(st), **kw)
        print(f"  Saved stitched.{ext} ({stitched.width}x{stitched.height})")

    print(f"\nDone! {len(slides)} slide(s) saved to {output_dir}")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Instagram Carousel Creator")
    sub = parser.add_subparsers(dest="command")

    wp = sub.add_parser("web", help="Launch browser-based UI")
    wp.add_argument("--port", type=int, default=5000)
    wp.add_argument("--host", default="127.0.0.1")

    cp = sub.add_parser("cli", help="Process images from the command line")
    cp.add_argument("input", help="Folder containing source images")
    cp.add_argument("-o", "--output", default="output", help="Output folder (default: ./output)")
    cp.add_argument("-r", "--ratio", default="4:5", help="Slide aspect ratio (default: 4:5)")
    cp.add_argument("-W", "--width", type=int, default=1080, help="Slide width in px (default: 1080)")
    cp.add_argument("-g", "--gap", type=int, default=0, help="Horizontal gap between images in px")
    cp.add_argument("-q", "--quality", type=int, default=95, help="JPEG quality 1-100 (default: 95)")
    cp.add_argument("-n", "--slides", type=int, default=None, help="Force number of slides (auto if omitted)")
    cp.add_argument("-f", "--format", choices=["jpeg", "png"], default="jpeg")
    cp.add_argument("-b", "--bg-color", default="#ffffff", help="Background/padding colour hex")
    cp.add_argument("--save-stitched", action="store_true", help="Also save the full stitched panorama")

    args = parser.parse_args()

    if args.command == "cli":
        cli_mode(args)
    else:
        host = getattr(args, "host", "127.0.0.1")
        port = getattr(args, "port", 5000)
        print(f"\n  Carousel Creator running at  http://{host}:{port}\n")
        app.run(host=host, port=port, debug=True)
