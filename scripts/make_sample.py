"""Create a few synthetic German textbook pages for a smoke test."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "sample_pages"
OUT.mkdir(exist_ok=True)

PAGE_W, PAGE_H = 2480, 3508
BG = (38, 40, 43)
WHITE = (255, 255, 255)
INK = (28, 32, 38)
MUTED = (90, 96, 104)
BLUE = (37, 99, 235)
RED = (180, 45, 45)
GREEN = (34, 120, 80)

FONT_DIR = Path(r"C:\Windows\Fonts")
REG = FONT_DIR / "arial.ttf"
BOLD = FONT_DIR / "arialbd.ttf"


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(BOLD if bold else REG), size)


def page() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("RGB", (PAGE_W, PAGE_H), WHITE)
    return img, ImageDraw.Draw(img)


def wrap(draw: ImageDraw.ImageDraw, text: str, fnt, width: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        test = (current + " " + word).strip()
        if draw.textlength(test, font=fnt) <= width:
            current = test
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def paragraph(draw, xy, text, size=42, width=2050, leading=58, fill=INK):
    fnt = font(size)
    x, y = xy
    for line in wrap(draw, text, fnt, width):
        draw.text((x, y), line, font=fnt, fill=fill)
        y += leading
    return y


def header(draw, title: str, subtitle: str = ""):
    draw.rectangle((0, 0, PAGE_W, 300), fill=(242, 245, 249))
    draw.text((150, 90), title, font=font(74, True), fill=INK)
    if subtitle:
        draw.text((150, 190), subtitle, font=font(40), fill=MUTED)
    draw.line((150, 300, PAGE_W - 150, 300), fill=(200, 205, 212), width=3)


def content_page_1() -> Image.Image:
    img, draw = page()
    header(draw, "Geschichte 9", "Die Weimarer Republik")
    y = 390
    y = paragraph(
        draw,
        (150, y),
        "Nach dem Ende des Ersten Weltkriegs entstand 1919 die Weimarer Republik. "
        "Die junge Demokratie stand vor großen Aufgaben: Die Wirtschaft lag darnieder, "
        "und viele Bürgerinnen und Bürger misstrauten der neuen Staatsform.",
        size=44,
        width=2100,
        leading=62,
    )
    y += 30
    draw.rectangle(
        (150, y, 2290, y + 330), fill=(232, 240, 254), outline=(147, 177, 232), width=3
    )
    draw.text(
        (190, y + 30),
        "Quelle: Verfassung des Deutschen Reiches, 1919",
        font=font(34, True),
        fill=BLUE,
    )
    paragraph(
        draw,
        (190, y + 95),
        "„Das Deutsche Reich ist eine Republik. Die Staatsgewalt geht vom Volke aus.“",
        size=40,
        width=1980,
        leading=54,
        fill=(30, 55, 110),
    )
    y += 390
    draw.text(
        (150, y), "Die Parteien der Nationalversammlung", font=font(40, True), fill=INK
    )
    y += 70
    rows = [
        ("Partei", "Ausrichtung", "Sitze"),
        ("SPD", "sozialdemokratisch", "165"),
        ("Zentrum", "christlich", "91"),
        ("DDP", "liberal", "75"),
        ("DNVP", "konservativ", "44"),
    ]
    col_x = [150, 900, 1750]
    row_h = 62
    for r, row in enumerate(rows):
        fill = (242, 245, 249) if r == 0 else (255, 255, 255)
        draw.rectangle(
            (150, y + r * row_h, 2290, y + (r + 1) * row_h),
            fill=fill,
            outline=(205, 210, 218),
        )
        for c, value in enumerate(row):
            draw.text(
                (col_x[c] + 18, y + r * row_h + 12),
                value,
                font=font(34, r == 0),
                fill=INK,
            )
    y += row_h * len(rows) + 50
    paragraph(
        draw,
        (150, y),
        "Aufgabe: Vergleiche die Ziele der Parteien. Welche Gruppen fühlten sich von der "
        "Weimarer Verfassung besonders angesprochen? Begründe deine Antwort mit zwei Beispielen.",
        size=38,
        width=2100,
        leading=54,
        fill=(55, 60, 68),
    )
    draw.text((150, PAGE_H - 110), "Seite 12", font=font(30), fill=MUTED)
    return img


def content_page_2() -> Image.Image:
    img, draw = page()
    header(draw, "Krise und Alltag", " Inflation und Arbeitslosigkeit")
    y = 390
    left = (
        "Die Hyperinflation erreichte 1923 ihren Höhepunkt. Eine Billion Mark war "
        "kaum noch genug, um ein Brot zu kaufen. Sparguthaben verloren ihren Wert, "
        "und der Mittelstand geriet in große Not."
    )
    right = (
        "Die Weltwirtschaftskrise ab 1929 traf Deutschland besonders hart. "
        "Die Arbeitslosigkeit stieg auf über sechs Millionen. Viele Menschen "
        "zweifelten daran, dass die Demokratie die Krise lösen konnte."
    )
    for x, text in ((150, left), (1270, right)):
        fnt = font(40)
        yy = y
        for line in wrap(draw, text, fnt, 1040):
            draw.text((x, yy), line, font=fnt, fill=INK)
            yy += 56
    draw.rectangle(
        (150, 1180, 2290, 1450), fill=(255, 244, 226), outline=(230, 190, 120), width=3
    )
    draw.text(
        (185, 1210), "Begriff: Inflation", font=font(38, True), fill=(150, 90, 20)
    )
    draw.text(
        (185, 1270),
        "Inflation bedeutet, dass das Geld an Kaufkraft verliert.",
        font=font(36),
        fill=INK,
    )
    draw.text(
        (185, 1330),
        "Die Preise steigen, Löhne und Ersparnisse verlieren an Wert.",
        font=font(36),
        fill=INK,
    )
    y = 1530
    draw.text((150, y), "Wichtige Ereignisse", font=font(40, True), fill=INK)
    events = [
        ("1919", "Nationalversammlung in Weimar"),
        ("1923", "Hyperinflation und Putschversuche"),
        ("1924", "Dawes-Plan und relative Stabilisierung"),
        ("1929", "Beginn der Weltwirtschaftskrise"),
        ("1933", "Ende der Weimarer Republik"),
    ]
    for i, (year, text) in enumerate(events):
        yy = y + 70 + i * 62
        draw.text((150, yy), year, font=font(34, True), fill=BLUE)
        draw.text((330, yy), text, font=font(34), fill=INK)
    draw.rectangle(
        (150, 1960, 660, 2280), fill=(219, 234, 254), outline=(147, 177, 232), width=3
    )
    draw.text((185, 1990), "Karte", font=font(34, True), fill=BLUE)
    draw.text((185, 2050), "Deutschland", font=font(34), fill=INK)
    draw.text((185, 2110), "1920", font=font(34), fill=INK)
    draw.text((760, 1990), "Arbeite mit der Karte:", font=font(36, True), fill=INK)
    for i, line in enumerate(
        [
            "Welche Gebiete gingen nach dem Versailler Vertrag verloren?",
            "Wo lagen die besetzten Gebiete?",
            "Vergleiche die Karte mit der heutigen Karte Europas.",
        ]
    ):
        draw.text((760, 2060 + i * 54), "• " + line, font=font(34), fill=(55, 60, 68))
    draw.text((150, PAGE_H - 110), "Seite 13", font=font(30), fill=MUTED)
    return img


def content_page_3() -> Image.Image:
    img, draw = page()
    header(draw, "Weimarer Republik", "Karte und Quellen")
    draw.rectangle(
        (150, 380, 2290, 1550), fill=(232, 241, 235), outline=(120, 160, 140), width=3
    )
    draw.text(
        (190, 420), "Deutsches Reich 1920", font=font(44, True), fill=(30, 90, 60)
    )
    draw.rectangle(
        (420, 560, 1950, 1400), fill=(198, 219, 207), outline=(70, 120, 95), width=4
    )
    draw.ellipse(
        (900, 780, 1450, 1180), fill=(160, 196, 176), outline=(60, 110, 85), width=4
    )
    draw.text((1120, 930), "Berlin", font=font(40, True), fill=(20, 60, 40))
    draw.text((520, 620), "Nordsee", font=font(30), fill=(40, 80, 110))
    draw.text((620, 1320), "Süddeutschland", font=font(30), fill=(40, 80, 110))
    draw.text((150, 1620), "Fragen zur Karte", font=font(42, True), fill=INK)
    for i, line in enumerate(
        [
            "Welche Staaten grenzten 1920 an das Deutsche Reich?",
            "Wo lag das Ruhrgebiet, und warum war es wichtig?",
            "Erkläre den Unterschied zwischen Republik und Monarchie.",
        ]
    ):
        draw.text(
            (150, 1700 + i * 64), f"{i + 1}. {line}", font=font(36), fill=(55, 60, 68)
        )
    draw.rectangle(
        (150, 2050, 2290, 2520), fill=(250, 235, 235), outline=(200, 140, 140), width=3
    )
    draw.text((185, 2090), "Quelle", font=font(36, True), fill=RED)
    paragraph(
        draw,
        (185, 2150),
        "„Die Republik ist nicht das Werk einer Partei, sondern das Ergebnis einer "
        "Revolution, die das ganze Volk erfasst hat.“",
        size=36,
        width=2000,
        leading=50,
        fill=(110, 35, 35),
    )
    draw.text((185, 2390), "— Zeitgenössische Zeitung, 1919", font=font(32), fill=MUTED)
    draw.text((150, PAGE_H - 110), "Seite 14", font=font(30), fill=MUTED)
    return img


def flatfield_reference() -> Image.Image:
    img = Image.new("RGB", (PAGE_W, PAGE_H), WHITE)
    draw = ImageDraw.Draw(img)
    # A soft vignette to give the flat-field step something to correct.
    for i in range(0, 500, 5):
        shade = 255 - int(12 * (1 - i / 500))
        draw.rectangle(
            (i, i, PAGE_W - i, PAGE_H - i), outline=(shade, shade, shade), width=5
        )
    draw.text((150, 150), "FLAT FIELD REFERENCE", font=font(36), fill=(210, 210, 210))
    return img


def place_on_stand(page_img: Image.Image, angle: float = 0.0) -> Image.Image:
    bg = Image.new("RGB", (3200, 4200), BG)
    page_img = page_img.rotate(
        angle, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=WHITE
    )
    x = (bg.width - page_img.width) // 2
    y = (bg.height - page_img.height) // 2
    bg.paste(page_img, (x, y))
    return bg


def main() -> None:
    images = [
        ("flatfield.jpg", flatfield_reference(), 0.0),
        ("page_001.jpg", content_page_1(), 0.0),
        ("page_002.jpg", content_page_2(), 0.7),
        ("page_003.jpg", content_page_3(), 0.0),
    ]
    for name, img, angle in images:
        place_on_stand(img, angle).save(OUT / name, "JPEG", quality=95, subsampling=0)
        print(OUT / name)


if __name__ == "__main__":
    main()
