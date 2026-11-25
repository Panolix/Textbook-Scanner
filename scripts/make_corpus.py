"""Create redistributable OCR layout fixtures from the committed ground truth."""

import argparse
import json
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont


def create_corpus(destination: Path) -> list[dict]:
    corpus = json.loads(
        (Path(__file__).resolve().parents[1] / "tests/corpus.json").read_text(
            encoding="utf-8"
        )
    )
    destination.mkdir(parents=True, exist_ok=True)
    font = ImageFont.load_default(size=32)
    for page in corpus["pages"]:
        image = Image.new("RGB", (1200, 1600), "white")
        draw = ImageDraw.Draw(image)
        for x, y, text in page["blocks"]:
            draw.text((x, y), text, fill="black", font=font)
        image.save(destination / (page["name"] + ".png"))
    return corpus["pages"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path)
    create_corpus(parser.parse_args().destination)
