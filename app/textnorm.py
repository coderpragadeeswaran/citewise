"""Text normalization shared by the eval (must_include matching), the lexical-overlap check and verification.

normalize() makes surface variants compare equal:
  case, unicode dashes/quotes, punctuation          "Form MC-17." == "form mc-17"
  thousand separators                                "1,200" == "1200"
  currencies  ($, USD, dollars, Rs, Rs., INR, ₹, rupees) are dropped so "$29" == "29 dollars" == "Rs 29"
  number words                                       "five" == "5", "eleven" == "11", "twenty one" == "21"
  unit synonyms                                      d/day/days, hr/hrs/hours/h, min/mins/minutes, s/sec/seconds,
                                                     %/percent/per cent, km/kilometres, cm/centimeters, kg, mL...
  "+/-5 d" -> "5 day", "5 days" -> "5 day"
"""
from __future__ import annotations

import re
import unicodedata

_NUM_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
}
_TENS = {"twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"}

# unit synonyms -> canonical (applied to whole tokens after punctuation is split off)
_UNITS = {
    "d": "day", "day": "day", "days": "day", "dy": "day",
    "h": "hour", "hr": "hour", "hrs": "hour", "hour": "hour", "hours": "hour",
    "min": "minute", "mins": "minute", "minute": "minute", "minutes": "minute",
    "s": "second", "sec": "second", "secs": "second", "second": "second", "seconds": "second",
    "wk": "week", "wks": "week", "week": "week", "weeks": "week",
    "mo": "month", "mos": "month", "month": "month", "months": "month",
    "yr": "year", "yrs": "year", "year": "year", "years": "year",
    "percent": "%", "pct": "%", "percentage": "%",
    "km": "km", "kms": "km", "kilometer": "km", "kilometers": "km", "kilometre": "km", "kilometres": "km",
    "cm": "cm", "centimeter": "cm", "centimeters": "cm", "centimetre": "cm", "centimetres": "cm",
    "mm": "mm", "millimeter": "mm", "millimeters": "mm", "millimetre": "mm", "millimetres": "mm",
    "m": "m", "meter": "m", "meters": "m", "metre": "m", "metres": "m",
    "kg": "kg", "kgs": "kg", "kilogram": "kg", "kilograms": "kg",
    "mg": "mg", "milligram": "mg", "milligrams": "mg",
    "ml": "ml", "milliliter": "ml", "milliliters": "ml", "millilitre": "ml", "millilitres": "ml",
    "l": "liter", "liter": "liter", "liters": "liter", "litre": "liter", "litres": "liter",
    "kpa": "kpa", "kilopascal": "kpa", "kilopascals": "kpa",
    "kw": "kw", "kilowatt": "kw", "kilowatts": "kw",
}
_CURRENCY = {"$", "usd", "dollar", "dollars", "rs", "inr", "₹", "rupee", "rupees", "€", "eur", "euro", "euros",
             "£", "gbp"}


def _ascii_fold(s: str) -> str:
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = re.sub(r"[‐-―−]", "-", s)            # unicode dashes / minus
    s = s.replace("±", " ").replace("+/-", " ")
    return s


def _words_to_numbers(tokens: list[str]) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t in _NUM_WORDS:
            val = _NUM_WORDS[t]
            # "twenty one" / "twenty-one" (hyphen already split)
            if t in _TENS and i + 1 < len(tokens) and tokens[i + 1] in _NUM_WORDS and _NUM_WORDS[tokens[i + 1]] < 10:
                val += _NUM_WORDS[tokens[i + 1]]
                i += 1
            out.append(str(val))
        else:
            out.append(t)
        i += 1
    return out


def normalize(text: str) -> str:
    """Canonical lowercase token string for robust answer matching (see module doc)."""
    s = _ascii_fold(text or "").lower()
    s = re.sub(r"(?<=\d),(?=\d{3}\b)", "", s)                 # 1,200 -> 1200
    s = re.sub(r"(\d)\s*%", r"\1 %", s)                       # 26.5% -> 26.5 %
    s = s.replace("per cent", "percent")
    s = re.sub(r"(\d)([a-z]+)\b", r"\1 \2", s)               # 5d -> 5 d, 24hrs -> 24 hrs, 8km -> 8 km
    s = s.replace("₹", " ₹ ").replace("$", " $ ").replace("€", " € ").replace("£", " £ ")
    s = re.sub(r"\brs\.", "rs ", s)
    # split on punctuation, but keep decimals (70.3) and in-word hyphens of codes (ls-204) intact
    tokens = re.findall(r"[a-z0-9]+(?:[.-][a-z0-9]+)*|%|[₹$€£]|[^\x00-\x7f]+", s)
    tokens = [t for t in tokens if t not in _CURRENCY]
    # split hyphenated number words ("twenty-one") and plain words with hyphens stay joined otherwise
    expanded: list[str] = []
    for t in tokens:
        parts = t.split("-")
        if len(parts) > 1 and all(p in _NUM_WORDS for p in parts):
            expanded.extend(parts)
        else:
            expanded.append(t)
    expanded = _words_to_numbers(expanded)
    out = []
    for i, t in enumerate(expanded):
        prev_is_num = i > 0 and re.fullmatch(r"\d+(?:\.\d+)?", expanded[i - 1]) is not None
        if t in _UNITS and (prev_is_num or len(t) > 2):
            # single-letter units (d, h, s, m, l) only count right after a number
            if len(t) <= 2 and t not in ("km", "cm", "mm", "kg", "mg", "ml", "kw") and not prev_is_num:
                out.append(t)
            else:
                out.append(_UNITS[t])
        else:
            out.append(t)
    return " ".join(out)


def contains(haystack_norm: str, phrase: str) -> bool:
    """True if the normalized phrase occurs in an already-normalized text at token boundaries.
    A phrase ending in a letter may continue (unblind -> unblinding); numbers must match exactly (5 != 50)."""
    p = normalize(phrase)
    if not p:
        return True
    tail = r"[a-z]*" if p[-1].isalpha() else ""
    return re.search(r"(?<![\w.])" + re.escape(p) + tail + r"(?![\w])", haystack_norm) is not None


def must_include_coverage(text: str, must: list[str]) -> float:
    if not must:
        return 1.0
    n = normalize(text)
    return sum(contains(n, m) for m in must) / len(must)


_NUM_RE = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?![\w])")


def numbers(text: str) -> set[str]:
    """Numbers in a text after normalization ('five' -> '5', '1,200' -> '1200'); trailing '.0' dropped."""
    out = set()
    for m in _NUM_RE.findall(normalize(text)):
        out.add(m[:-2] if m.endswith(".0") else m)
    return out


# ============================================================================ content words (lexical overlap)

STOP = set("""a an the and or but if of to in on at by for with from as is are was were be been being this that these
those it its into than then there their them they he she we you your our i me my do does did done not no so such can
could would should will shall may might must have has had having what which who whom whose when where why how all any
each other about over under up down out also only per via im i'm whats what's dont don't its it's there's theres get
got gets let lets let's ok okay just like any some much many very really here please tell know want need us one
""".split())


def _stem(t: str) -> str:
    if t.isalpha() and len(t) > 4:
        for suf in ("ing", "ies", "ed", "es", "s"):
            if t.endswith(suf) and len(t) - len(suf) >= 3:
                return t[: -len(suf)] + ("y" if suf == "ies" else "")
    return t


def content_words(text: str) -> set[str]:
    """Lowercased, stemmed content words; codes like LS-204 stay one word."""
    s = _ascii_fold(text).lower()
    s = re.sub(r"(?<=\d),(?=\d{3}\b)", "", s)
    toks = re.findall(r"[a-z0-9]+(?:[-.'][a-z0-9]+)*", s)
    out = set()
    for t in toks:
        t = re.sub(r"'s$", "", t)
        if t in STOP or len(t) < 2 and not t.isdigit():
            continue
        out.add(_stem(t))
    return out


def lexical_overlap(question: str, evidence: str) -> float:
    """Share of the question's content words that also occur in the evidence passage."""
    q = content_words(question)
    if not q:
        return 0.0
    return len(q & content_words(evidence)) / len(q)


def script_of(text: str) -> str:
    """Dominant script of the letters in text: 'latin' | 'tamil' | 'devanagari' | 'other'."""
    counts = {"latin": 0, "tamil": 0, "devanagari": 0, "other": 0}
    for ch in text:
        if not ch.isalpha():
            continue
        o = ord(ch)
        if o < 0x250:
            counts["latin"] += 1
        elif 0x0B80 <= o <= 0x0BFF:
            counts["tamil"] += 1
        elif 0x0900 <= o <= 0x097F:
            counts["devanagari"] += 1
        else:
            counts["other"] += 1
    best = max(counts, key=counts.get)
    return best if counts[best] else "latin"
