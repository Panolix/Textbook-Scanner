"""Download a few CC-licensed German OER worksheets and render test pages."""

from __future__ import annotations

from pathlib import Path

import pypdfium2 as pdfium
import requests
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "test_pages"
OUT.mkdir(exist_ok=True)

URLS = {
    "LebensaderNil.pdf": "https://segu-geschichte.de/wp-content/uploads/2018/02/LebensaderNil.pdf",
    "QuellenHeimatfront.pdf": "https://segu-geschichte.de/wp-content/uploads/2018/02/QuellenHeimatfront.pdf",
    "ZeittafelGeschichte.pdf": "https://segu-geschichte.de/wp-content/uploads/2021/10/ZeittafelGeschichte.pdf",
}
# OER: segu Geschichte, CC BY-SA 4.0. These files are local test inputs only.


def download() -> None:
    for name, url in URLS.items():
        target = OUT / name
        if target.exists():
            continue
        response = requests.get(url, timeout=60)
        response.raise_for_status()
        target.write_bytes(response.content)
        print("downloaded", target, len(response.content))


def render_pages() -> None:
    for pdf_path in sorted(OUT.glob("*.pdf")):
        pdf = pdfium.PdfDocument(str(pdf_path))
        for index in range(min(2, len(pdf))):
            page = pdf[index]
            bitmap = page.render(scale=300 / 72)
            image = bitmap.to_pil().convert("RGB")
            name = f"{pdf_path.stem}_p{index + 1}.jpg"
            image.save(OUT / name, "JPEG", quality=95, subsampling=0)
            print("rendered", name, image.size)


def make_photo_composites() -> None:
    background = (38, 40, 43)
    for source in sorted(OUT.glob("*_p1.jpg"))[:3]:
        page = Image.open(source).convert("RGB")
        # fit on a dark stand, like a camera capture
        page.thumbnail((2800, 3800), Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", (3200, 4200), background)
        rotated = page.rotate(
            1.2, expand=True, resample=Image.Resampling.BICUBIC, fillcolor="white"
        )
        x = (canvas.width - rotated.width) // 2
        y = (canvas.height - rotated.height) // 2
        canvas.paste(rotated, (x, y))
        target = OUT / f"photo_{source.stem}.jpg"
        canvas.save(target, "JPEG", quality=95, subsampling=0)
        print("composite", target, canvas.size)


if __name__ == "__main__":
    download()
    render_pages()
    make_photo_composites()
