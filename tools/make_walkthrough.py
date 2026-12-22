"""Build the captioned walkthrough video (1080p MP4) and a small GIF preview from report screenshots.

This is a slideshow of screenshots of the published report with captions, not a screen recording.

    # 1. cut the report canvas out of a browser screenshot (finds the dark header band)
    python3 tools/make_walkthrough.py crop ~/Pictures/overview.png overview
    # 2. build docs/video/walkthrough.mp4 and docs/images/walkthrough.gif
    python3 tools/make_walkthrough.py build

Slides whose screenshot is missing from docs/images are skipped. Needs Pillow and ffmpeg.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
IMAGES = ROOT / "docs" / "images"
VIDEO = ROOT / "docs" / "video" / "walkthrough.mp4"
GIF = IMAGES / "walkthrough.gif"

W, H = 1920, 1080
BAND = 150                      # caption band at the bottom
NAVY = (11, 31, 51)
WHITE = (255, 255, 255)
MUTED = (169, 184, 204)
ACCENT = (31, 111, 235)
FPS = 30
FADE = 0.6

REPO = "github.com/matidesalegn/powerbi-divvy-mobility"
LIVE_SUMMARY = "Published to Power BI Service with a daily refresh\nAll 57 measures evaluate; 26 of 26 DAX tests pass against an independent DuckDB pipeline"


@dataclass
class Slide:
    image: str | None            # file in docs/images, None for a text card
    title: str
    caption: str = ""
    region: tuple[float, float, float, float] | None = None   # x0, y0, x1, y1 as fractions of the canvas
    seconds: float = 5.0


SLIDES = [
    Slide(None, "Chicago Bike Share",
          "A Power BI semantic model and report built as code (TMDL, PBIR, DAX) on 11.5 million Divvy trips",
          seconds=4.5),
    Slide("overview.png", "Overview",
          "Trips, ride hours and shares for Jan 2025 to Nov 2026. The KPI cards are SVG images returned by DAX measures"),
    Slide("overview.png", "Like-for-like year on year",
          "Only days that have a day one year earlier are compared, so 23 months are not set against 11",
          region=(0.01, 0.19, 0.40, 0.38)),
    Slide("overview-bike-type.png", "One switch for every split",
          "A field parameter changes the category charts from rider type to bike type"),
    Slide("when-people-ride.png", "When people ride",
          "Weekday by hour heatmap and the daily rhythm of members and casual riders"),
    Slide("when-people-ride.png", "Two fact tables, one Date table",
          "Trips and NOAA weather meet through the shared Date dimension: fewer trips on wet days, more on warm ones",
          region=(0.49, 0.54, 1.0, 0.99)),
    Slide("stations-and-flow.png", "Stations and flow",
          "A station map drawn with a scatter chart: size by departures, colour by net flow"),
    Slide("stations-and-flow.png", "Role-playing stations",
          "Arrivals use the inactive end-station relationship through USERELATIONSHIP; the bars are SVG measures",
          region=(0.32, 0.17, 0.99, 0.69)),
    Slide("stations-and-flow.png", "Row-level security and TREATAS",
          "Areas carries row-level security, so the end area is reached with TREATAS instead of USERELATIONSHIP",
          region=(0.32, 0.69, 0.99, 0.98)),
    Slide("about-the-model.png", "A galaxy schema",
          "Three fact tables share conformed dimensions, with junk, role-playing, factless and bridge tables"),
    Slide(None, "Built as code, published from Linux",
          LIVE_SUMMARY + "\n\n" + REPO, seconds=5.0),
]


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    names = (["Inter-SemiBold.otf", "DejaVuSans-Bold.ttf"] if bold else ["Inter-Regular.otf", "DejaVuSans.ttf"])
    for folder in (Path("/usr/share/fonts/opentype/inter"), Path("/usr/share/fonts/truetype/dejavu")):
        for name in names:
            if (folder / name).exists():
                return ImageFont.truetype(str(folder / name), size)
    return ImageFont.load_default(size)


def crop_canvas(src: Path) -> Image.Image:
    """Cut the 16:9 report canvas out of a Power BI browser screenshot, using the dark header band."""
    im = Image.open(src).convert("RGB")
    w, h = im.size
    probe_x = int(w * 0.4)
    y0 = next(y for y in range(h) if sum(im.getpixel((probe_x, y))) < 150)
    row = [sum(im.getpixel((x, y0 + 20))) for x in range(w)]
    x0 = next(x for x, v in enumerate(row) if v < 150)
    x1 = max(x for x, v in enumerate(row) if v < 200)
    y1 = y0 + round((x1 - x0) * 9 / 16)
    if y1 > h:
        sys.exit(f"{src}: canvas runs past the bottom of the screenshot; take it with the whole page visible")
    return im.crop((x0, y0, x1, y1)).resize((W, H), Image.LANCZOS)


def wrap(draw: ImageDraw.ImageDraw, text: str, fnt, width: int) -> list[str]:
    lines = []
    for para in text.split("\n"):
        words, line = para.split(), ""
        for word in words:
            test = f"{line} {word}".strip()
            if draw.textlength(test, font=fnt) <= width:
                line = test
            else:
                lines.append(line)
                line = word
        lines.append(line)
    return lines


def render(slide: Slide) -> Image.Image:
    frame = Image.new("RGB", (W, H), NAVY)
    draw = ImageDraw.Draw(frame)
    if slide.image is None:
        draw.rectangle((0, 0, 14, H), fill=ACCENT)
        draw.text((160, 360), slide.title, font=font(86, bold=True), fill=WHITE)
        y = 490
        for line in wrap(draw, slide.caption, font(38), W - 320):
            draw.text((160, y), line, font=font(38), fill=MUTED)
            y += 58
        draw.text((160, H - 120), "Walkthrough made from screenshots of the published report (Power BI Service, December 2026)",
                  font=font(26), fill=MUTED)
        return frame

    page = Image.open(IMAGES / slide.image).convert("RGB")
    if slide.region:
        x0, y0, x1, y1 = slide.region
        page = page.crop((round(x0 * page.width), round(y0 * page.height), round(x1 * page.width), round(y1 * page.height)))
    box_w, box_h = W - 80, H - BAND - 40
    scale = min(box_w / page.width, box_h / page.height)
    page = page.resize((round(page.width * scale), round(page.height * scale)), Image.LANCZOS)
    frame.paste(page, ((W - page.width) // 2, 20 + (box_h - page.height) // 2))

    top = H - BAND
    draw.rectangle((0, top, 10, H), fill=ACCENT)
    draw.text((60, top + 22), slide.title, font=font(40, bold=True), fill=WHITE)
    draw.text((60, top + 82), slide.caption, font=font(28), fill=MUTED)
    tag = "Screenshot of the published report"
    draw.text((W - 60 - draw.textlength(tag, font=font(22)), top + 34), tag, font=font(22), fill=MUTED)
    return frame


def build() -> None:
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg not found")
    slides = [s for s in SLIDES if s.image is None or (IMAGES / s.image).exists()]
    skipped = [s.title for s in SLIDES if s not in slides]
    if skipped:
        print("skipped (no screenshot yet):", ", ".join(skipped))
    VIDEO.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        frames = []
        for i, slide in enumerate(slides):
            path = Path(tmp) / f"slide{i:02d}.png"
            render(slide).save(path)
            frames.append((path, slide.seconds))

        cmd = ["ffmpeg", "-y", "-loglevel", "error"]
        for path, secs in frames:
            cmd += ["-loop", "1", "-framerate", str(FPS), "-t", f"{secs + FADE:.2f}", "-i", str(path)]
        chains, last, offset = [], "[0:v]", 0.0
        for i in range(1, len(frames)):
            offset += frames[i - 1][1]
            out = f"[x{i}]"
            chains.append(f"{last}[{i}:v]xfade=transition=fade:duration={FADE}:offset={offset:.2f}{out}")
            last = out
        chains.append(f"{last}format=yuv420p[v]")
        cmd += ["-filter_complex", ";".join(chains), "-map", "[v]", "-r", str(FPS),
                "-c:v", "libx264", "-preset", "slow", "-crf", "24", "-tune", "stillimage",
                "-movflags", "+faststart", str(VIDEO)]
        subprocess.run(cmd, check=True)

        gif_frames = [Image.open(p).resize((960, 540), Image.LANCZOS) for p, _ in frames]
        gif_frames = [f.convert("P", palette=Image.ADAPTIVE, colors=128) for f in gif_frames]
        gif_frames[0].save(GIF, save_all=True, append_images=gif_frames[1:],
                           duration=[int(s * 600) for _, s in frames], loop=0, optimize=True)
    total = sum(s for _, s in frames)
    print(f"{VIDEO.relative_to(ROOT)}: {len(frames)} slides, {total:.0f} s, {VIDEO.stat().st_size / 1e6:.1f} MB")
    print(f"{GIF.relative_to(ROOT)}: {GIF.stat().st_size / 1e6:.1f} MB")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("crop", help="cut the report canvas out of a browser screenshot")
    c.add_argument("screenshot", type=Path)
    c.add_argument("name", help="output name in docs/images, without .png")
    sub.add_parser("build", help="build the video and the GIF")
    args = parser.parse_args()
    if args.cmd == "crop":
        out = IMAGES / f"{args.name}.png"
        crop_canvas(args.screenshot).save(out, optimize=True)
        print(out.relative_to(ROOT))
    else:
        build()


if __name__ == "__main__":
    main()
