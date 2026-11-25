"""Ground-truth search coverage and edit-distance metrics, not accuracy by text length."""

import re
import unicodedata


def normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def phrase_check(text: str, phrases: list[str]) -> dict:
    normalized = normalize(text)
    matches = [
        re.search(r"(?<!\w)" + re.escape(normalize(phrase)) + r"(?!\w)", normalized)
        for phrase in phrases
    ]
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
