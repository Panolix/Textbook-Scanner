"""Ground-truth search coverage and edit-distance metrics, not accuracy by text length."""

import re
import unicodedata
from statistics import median


_WRAPPED_HYPHEN = re.compile(r"(?<=[^\W\d_])[-\u00ad][ \t]*\r?\n[ \t]*(?=[^\W\d_])")
_SOFT_DEHYPHEN = re.compile(r"(?<=[^\W\d_])[-\u00ad][ \t]*\r?\n[ \t]*(?=[a-zäöüß])")
_BETWEEN_LETTERS = re.compile(r"(?<=[^\W\d_])(?=[^\W\d_])")


def dehyphenate_text(text: str) -> str:
    """Join wrapped word-break hyphens when the next line continues lowercase."""
    return _SOFT_DEHYPHEN.sub("", text)


def normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def phrase_check(text: str, phrases: list[str]) -> dict:
    # A printed wrap can stand for a real hyphen or an unbroken word. Mark it
    # without changing the text layer or losing the match's position in the page.
    normalized = normalize(_WRAPPED_HYPHEN.sub("\x00", text.replace("\x00", " ")))
    phrases = [phrase for phrase in phrases if normalize(phrase)]
    matches = []
    for phrase in phrases:
        pattern = re.escape(normalize(phrase))
        pattern = _BETWEEN_LETTERS.sub("\x00?", pattern).replace(r"\-", "[-\x00]")
        matches.append(
            re.search(r"(?<![\w\x00])" + pattern + r"(?![\w\x00])", normalized)
        )
    positions = [match.start() if match else -1 for match in matches]
    missing = [phrase for phrase, position in zip(phrases, positions) if position < 0]
    return {
        "expected_phrases": len(phrases),
        "missing_phrases": missing,
        "phrase_recall": (len(phrases) - len(missing)) / len(phrases)
        if phrases
        else None,
        "expected_order_retained": positions == sorted(positions)
        if not missing and phrases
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
