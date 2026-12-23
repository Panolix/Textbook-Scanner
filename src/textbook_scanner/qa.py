"""Ground-truth search coverage and edit-distance metrics, not accuracy by text length."""

import re
import unicodedata
from statistics import median


_WRAPPED_HYPHEN = re.compile(r"(?<=[^\W\d_])[-\u00ad][ \t]*\r?\n[ \t]*(?=[^\W\d_])")
_SOFT_WRAP = re.compile(r"(?<=\w)\u00ad[ \t]*\r?\n[ \t]*(?=\w)")
_NEWLINE_HYPHEN = re.compile(
    r"([A-Za-zÄÖÜäöüß0-9]+)-[ \t]*\r?\n[ \t]*([A-Za-zÄÖÜäöüß0-9]+)"
)
_SPACE_HYPHEN = re.compile(r"([A-Za-zÄÖÜäöüß]{2,})- +([A-Za-zÄÖÜäöüß]{2,})")
_GERMAN_ORDINAL_DATE = re.compile(
    r"\b(\d{1,2})\.(Januar|Februar|März|Maerz|April|Mai|Juni|Juli|August|"
    r"September|Oktober|November|Dezember)\b"
)
_BETWEEN_LETTERS = re.compile(r"(?<=[^\W\d_])(?=[^\W\d_])")

# Shared German + English coordinating words that follow a real hyphen
# ("Staats- und", "pre- and") and must not be glued onto the preceding word.
# NOTE: Do NOT add prefixes like "deutsch" or "anti" to newline-hyphen blocking,
# because German wraps single words like "Deutsch-\nland" and "anti-\nfaschistisch".
COORDINATING_RIGHT = frozenset(
    {
        "und",
        "oder",
        "bis",
        "bzw",
        "sowie",
        "wie",
        "als",
        "vom",
        "zum",
        "zur",
        "and",
        "or",
        "to",
        "nor",
    }
)

# Only used for inline space-after-hyphen artifacts ("DDR- Bürgern", "self- control"),
# never to block legitimate newline wraps like "Deutsch-\nland".
INLINE_COMPOUND_PREFIXES = frozenset(
    {
        "self",
        "well",
        "non",
        "multi",
        "cross",
        "mid",
        "pre",
        "post",
        "ns",
        "us",
        "eu",
        "ddr",
        "brd",
        "spd",
        "cdu",
        "csu",
        "fdp",
        "sed",
    }
)


# A short fragment alone is ambiguous at a printed line break (Eu-ropa,
# well-ness). Only retain a hard hyphen for known pairs or abbreviations.
_WRAPPED_COMPOUNDS = frozenset({
    "well-known", "well-being", "well-established", "well-defined",
    "self-control", "self-esteem", "self-confidence", "self-aware",
    "cross-border", "cross-cultural", "post-war", "pre-war",
})


_COORDINATED_WRAP = re.compile(
    r"[-\u00ad][ \t]*\r?\n[ \t]*(?=(?:"
    + "|".join(sorted(COORDINATING_RIGHT, key=len, reverse=True))
    + r")\b)",
    re.IGNORECASE,
)
_NUMERIC_HYPHEN_WRAP = re.compile(r"(?<=\d)[-\u00ad][ \t]*\r?\n[ \t]*(?=\d)")


def _join_newline_break(match: re.Match[str]) -> str:
    left, right = match.group(1), match.group(2)
    # Keep real hyphens before uppercase, digits and German/English
    # coordinating conjunctions; coordinated hyphenation becomes "- word".
    if right[0].isupper() or right[0].isdigit() or left[-1].isdigit():
        return match.group(0)
    if right.lower() in COORDINATING_RIGHT:
        return f"{left}- {right}"
    # Genuine English compounds like "well-known" / "self-control" keep their
    # hyphen when the wrap happens at the hyphen; other wraps join the word.
    compound = f"{left}-{right}"
    if compound.lower() in _WRAPPED_COMPOUNDS or (
        left.isupper() and left.lower() in INLINE_COMPOUND_PREFIXES
    ):
        return compound
    return left + right


def _join_space_break(match: re.Match[str]) -> str:
    left, right = match.group(1), match.group(2)
    if right.lower() in COORDINATING_RIGHT:
        return f"{left}- {right}"
    if right[0].isupper() or left.lower() in INLINE_COMPOUND_PREFIXES:
        return f"{left}-{right}"
    return left + right


def dehyphenate_text(text: str) -> str:
    """Join wrapped/spaced soft-hyphens while preserving German/English compounds."""
    if not text:
        return text
    if "-" in text or "\u00ad" in text:
        text = _SOFT_WRAP.sub("", text)
        text = _NEWLINE_HYPHEN.sub(_join_newline_break, text)
        text = text.replace("\u00ad", "")
        text = _SPACE_HYPHEN.sub(_join_space_break, text)
    if "." in text:
        text = _GERMAN_ORDINAL_DATE.sub(r"\1. \2", text)
    return text


def normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def _validation_form(text: str) -> str:
    """Normalize a validation input without doing display cleanup."""
    value = unicodedata.normalize("NFC", text or "").replace("\x00", " ")
    value = _GERMAN_ORDINAL_DATE.sub(r"\1. \2", value)
    value = _COORDINATED_WRAP.sub("- ", value)
    value = _NUMERIC_HYPHEN_WRAP.sub("-", value)
    value = _WRAPPED_HYPHEN.sub("\x00", value)
    value = value.replace("\u00ad", "")
    return normalize(value)


def split_sidecar_pages(text: str) -> list[str]:
    """Split a published OCR sidecar on form feeds and trim page line breaks."""
    return [part.strip("\r\n") for part in (text or "").split("\f")]


def phrase_check(text: str, phrases: list[str]) -> dict:
    # A printed wrap can stand for a real hyphen or an unbroken word. Mark it
    # without changing the text layer or losing the match's position in the page.
    normalized = _validation_form(text)
    prepared = []
    for phrase in phrases:
        normalized_phrase = _validation_form(phrase)
        if normalized_phrase:
            prepared.append((phrase, normalized_phrase))
    matches = []
    for _, normalized_phrase in prepared:
        pattern = re.escape(normalized_phrase)
        pattern = _BETWEEN_LETTERS.sub("\x00?", pattern).replace(r"\-", "[-\x00]")
        matches.append(
            re.search(r"(?<![\w\x00])" + pattern + r"(?![\w\x00])", normalized)
        )
    positions = [match.start() if match else -1 for match in matches]
    missing = [
        original
        for (original, _), position in zip(prepared, positions, strict=True)
        if position < 0
    ]
    return {
        "expected_phrases": len(prepared),
        "missing_phrases": missing,
        "phrase_recall": (len(prepared) - len(missing)) / len(prepared)
        if prepared
        else None,
        "expected_order_retained": positions == sorted(positions)
        if not missing and prepared
        else None,
    }


def ocr_page_warnings(texts: list[str]) -> list[str | None]:
    counts = [sum(not char.isspace() for char in text) for text in texts]
    nonblank = [count for count in counts if count]
    low_threshold = median(nonblank) * 0.15 if len(nonblank) >= 4 else 0
    return [
        "no_text" if not count else "low_text" if count < low_threshold else None
        for count in counts
    ]


def edit_distance(a, b) -> int:
    previous = list(range(len(b) + 1))
    for i, item in enumerate(a, 1):
        current = [i]
        for j, other in enumerate(b, 1):
            current.append(
                min(current[-1] + 1, previous[j] + 1, previous[j - 1] + (item != other))
            )
        previous = current
    return previous[-1]


def error_rates(reference: str, recognized: str) -> dict:
    a, b = normalize(reference), normalize(recognized)
    return {
        "word_error_rate": edit_distance(a.split(), b.split()) / max(1, len(a.split())),
        "character_error_rate": edit_distance(a, b) / max(1, len(a)),
    }
