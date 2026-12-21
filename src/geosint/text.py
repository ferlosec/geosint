"""Text normalisation for sign text read from images.

Models transcribe the same sign as "<WordWord>", "<Word Word>" or "<WORD WORD>".
`fold` makes those one key. `name_regex` makes one OpenStreetMap name pattern that matches all three.
"""

from __future__ import annotations

import re
import unicodedata

SEP = "[ .'’-]?"  # optional separator between words in a name pattern
_META = re.compile(r"([\\^$|?*+()\[\]{}])")


def clean(s: str) -> str:
    """NFC, no control characters, single spaces."""
    s = unicodedata.normalize("NFC", str(s or ""))
    s = "".join(ch if unicodedata.category(ch)[0] != "C" else " " for ch in s)
    return re.sub(r"\s+", " ", s).strip()


def words(s: str) -> list[str]:
    """Letters and digits, split at punctuation, spaces and lower-to-upper case changes."""
    out: list[str] = []
    for run in re.findall(r"[^\W_]+", clean(s)):
        cur = run[0]
        for prev, ch in zip(run, run[1:], strict=False):
            if prev.islower() and ch.isupper():
                out.append(cur)
                cur = ch
            else:
                cur += ch
        out.append(cur)
    return out


def spaced(s: str) -> str:
    """Restore the space a model dropped between words: "Abcdef" + "Ghijk" written together gets its space back.

    Splits only after three or more lower-case letters, so names with a short lower-case prefix or one inner
    capital ("Mc" + name, "i" + name, two joined words of 3 to 4 letters) stay whole.
    """
    s = clean(s)
    out, low = [], 0
    for ch in s:
        if ch.isupper() and low >= 3:
            out.append(" ")
        out.append(ch)
        low = low + 1 if ch.islower() else 0
    return "".join(out)


def fold(s: str) -> str:
    """Comparison key: case-folded words, no separators."""
    return "".join(w.casefold() for w in words(s))


def plain(s: str) -> str:
    """Comparison key without accents: case-folded words, diacritics removed, no separators."""
    s = unicodedata.normalize("NFKD", " ".join(words(s)))
    return "".join(ch for ch in s if not unicodedata.combining(ch)).casefold().replace(" ", "")


def plain_words(s: str) -> list[str]:
    s = unicodedata.normalize("NFKD", clean(s))
    return [w for w in words("".join(ch for ch in s if not unicodedata.combining(ch)).casefold()) if w]


def distinctive(s: str, generic: set[str]) -> str:
    """The name without its generic words (the type words of the place, in any language), as a plain key.

    Generic words are also cut from the start or end of a compound word when 3 or more letters remain.
    Empty when the name has nothing but generic words.
    """
    keep = []
    for w in plain_words(s):
        if w in generic:
            continue
        for g in generic:
            if len(g) >= 4 and len(w) - len(g) >= 3:
                if w.endswith(g):
                    w = w[: -len(g)]
                elif w.startswith(g):
                    w = w[len(g):]
        keep.append(w)
    return "".join(keep)


def similar(a: str, b: str, generic: set[str] = frozenset()) -> float:
    """0 to 1: how alike two names are on their distinctive part, ignoring case, accents and punctuation.

    0 when either name is only generic words: a type word alone names nothing.
    """
    from difflib import SequenceMatcher

    x, y = distinctive(a, set(generic)), distinctive(b, set(generic))
    if not x or not y:
        return 0.0
    if x == y:
        return 1.0
    short, long_ = sorted((x, y), key=len)
    if len(short) >= 4 and short in long_ and len(short) / len(long_) >= 0.6:
        return 0.9
    return SequenceMatcher(None, x, y).ratio()


def name_regex(s: str) -> str:
    """Case-insensitive Overpass value regex tolerant of spacing and punctuation between words.

    Returned already escaped for a double-quoted Overpass QL string.
    """
    parts = [_META.sub(r"\\\\\1", w) for w in words(s)]
    return SEP.join(parts).replace('"', '\\"')
