from pathlib import Path
from PIL import Image, ImageStat

root = Path(__file__).resolve().parents[2]
src = (
    root
    / "projects"
    / "smoke-test-weimarer-republik-4436a0"
    / "source"
    / "page_0003.jpg"
)
work = (
    root / "projects" / "smoke-test-weimarer-republik-4436a0" / "work" / "page_0003.jpg"
)
for name, path in (("src", src), ("work", work)):
    img = Image.open(path).convert("L")
    print(
        name,
        img.size,
        "min/max/mean",
        img.getextrema(),
        round(ImageStat.Stat(img).mean[0], 1),
    )
    w, h = img.size
    img.crop((0, 0, w, int(h * 0.28))).save(
        root / "data" / f"{name}_top.jpg", quality=95
    )
    # a small text area
    img.crop((int(w * 0.04), int(h * 0.08), int(w * 0.45), int(h * 0.20))).save(
        root / "data" / f"{name}_text.jpg", quality=95
    )
print("written")
