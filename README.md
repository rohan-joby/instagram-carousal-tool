# Instagram Carousel Creator

Stitch images of any aspect ratio into a uniform-height panorama, then split
into seamless Instagram carousel slides — **without quality loss**.

## Quick Start

```bash
# 1. Install dependencies (one time)
pip install -r requirements.txt

# 2. Launch the web UI
python app.py

# Opens at http://127.0.0.1:5000
```

## Web UI workflow

1. **Upload** your photos (drag & drop or click to browse).
2. **Drag** thumbnails to reorder them.
3. **Configure** aspect ratio, quality, output format, etc.
4. Click **Create Carousel**.
5. **Download** the ZIP or right-click individual slides.

## CLI usage

```bash
python app.py cli ./my-photos -o ./slides

# Common options
python app.py cli ./photos -r 4:5 -q 95 -W 1080            # portrait (default)
python app.py cli ./photos -r 1:1 -q 95                      # square
python app.py cli ./photos -r 4:5 -f png --save-stitched     # lossless PNG + panorama
python app.py cli ./photos -r 4:5 -g 20 -b "#000000"         # 20 px gap, black bg
python app.py cli ./photos -r 4:5 -n 5                        # force exactly 5 slides
```

Run `python app.py cli --help` for the full option list.

## How quality is preserved

| What the apps do wrong | What this tool does instead |
|---|---|
| Resize + re-compress multiple times | Single resize (LANCZOS) → one save |
| Force low JPEG quality (60-80%) | Default 95 %; PNG option for lossless |
| Down-sample chroma channels | `subsampling=0` (4:4:4 full chroma) |
| Ignore EXIF rotation | EXIF auto-rotation before processing |

## Instagram specs reference

| Format | Aspect Ratio | Recommended size |
|---|---|---|
| Portrait | 4:5 | 1080 × 1350 |
| Square | 1:1 | 1080 × 1080 |
| Landscape | 1.91:1 | 1080 × 566 |

Carousels support up to **20 slides**.

## HEIC / iPhone support

Install `pillow-heif` (included in requirements.txt) to open `.heic` / `.heif`
files from iPhones directly — no manual conversion needed.

## Mac-native alternatives (no extra software)

- **ImageMagick** (free, via Homebrew):
  ```bash
  brew install imagemagick
  # Stitch to same height (1350 px) and split into 1080-wide tiles
  magick mogrify -resize x1350 *.jpg
  magick montage -mode concatenate -tile x1 *.jpg stitched.jpg
  magick stitched.jpg -crop 1080x1350 +repage slide_%02d.jpg
  ```
- **sips** (built-in): can resize individual images but cannot stitch.
- **Preview.app**: manual crop/resize, no batch stitching.
- **Shortcuts.app**: can chain resize actions but limited layout control.
