"""ERMES character sets (ETS 300 133-2 annex B).

Alphanumeric messages use 7 bits per character, table B.3, which is the
same as what later became the GSM 03.38 default alphabet. DC1 (0x11) is
reserved as the End Of Message character. Numeric messages use 4 bits per
character, table B.1.
"""

import unicodedata

EOM = 0x11
NUMERIC_SPACE = 0xB

# Table B.3, index = 7-bit code. None marks codes that are not printable text.
ALPHA_TABLE = (
    "@£$¥èéùìòç\nØø\rÅå"
    "Δ\x00ΦΓΛΩΠψΣθΞ\x00ÆæßÉ"
    " !\"#¤%&'()*+,-./"
    "0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNO"
    "PQRSTUVWXYZÄÖÑÜ§"
    "¿abcdefghijklmno"
    "pqrstuvwxyzäöñüà"
)
assert len(ALPHA_TABLE) == 128

_ALPHA_ENCODE = {ch: code for code, ch in enumerate(ALPHA_TABLE) if code not in (EOM, 0x1B)}

# Table B.13 p.62-63 (grid B.14 p.64), character set indicator 00101: the optional Cyrillic set, with the
# Ukrainian letters Є І Ї Ґ. An edition 2 feature: sent with the 11-bit AIF of ETS 300 133-4 (1997) Fig.13.
# 0x11 is EOM and 0x1B ESCAPE, as in B.3. No Latin letters and no $ & @ _ in this set.
CYRILLIC_TABLE = (
    "ЂЃѓЉЊЌЋЏђљ\nњќ\rћџ"
    "Ў\x00ўЈҐЁЄЇІіґ\x00ёєјЅ"
    " !\"#ѕ%ї'()*+,-./"
    "0123456789:;<=>?"
    "АБВГДЕЖЗИЙКЛМНОП"
    "РСТУФХЦЧШЩЪЫЬЭЮЯ"
    "абвгдежзийклмноп"
    "рстуфхцчшщъыьэюя"
)
assert len(CYRILLIC_TABLE) == 128

# Additional character sets with a table here (ETS 300 133-2 annex B): indicator -> table.
# 00000 is the basic set, B.3, the one sent with no indication at all.
TABLES = {0: ALPHA_TABLE, 5: CYRILLIC_TABLE}
_ENCODE = {cs: {ch: code for code, ch in enumerate(t) if code not in (EOM, 0x1B)} for cs, t in TABLES.items()}

NUMERIC_TABLE = "0123456789/ U-.%"
_NUMERIC_ENCODE = {ch: code for code, ch in enumerate(NUMERIC_TABLE)}


def _fold(ch: str) -> str:
    """Strip accents the pager cannot show (ê -> e) and map look-alikes."""
    extra = {"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", "€": "E", "…": "..."}
    if ch in extra:
        return extra[ch]
    base = unicodedata.normalize("NFKD", ch)
    return "".join(c for c in base if not unicodedata.combining(c)) or "?"


def encode_alpha(text: str, charset: int = None) -> list:
    """Return the list of 7-bit codes for text in the basic set (charset None or 0) or an
    additional set of TABLES, folding unsupported characters."""
    enc = _ENCODE[charset or 0]
    codes = []
    for ch in text:
        if ch == "\n":
            codes.extend((enc["\r"], enc["\n"]))
            continue
        if ch in enc:
            codes.append(enc[ch])
            continue
        for sub in _fold(ch):
            codes.append(enc.get(sub, enc["?"]))
    return codes


def decode_alpha(codes, charset: int = None) -> str:
    """Text of 7-bit codes; a set without a table here is shown in the basic set."""
    table = TABLES.get(charset or 0, ALPHA_TABLE)
    out = []
    for code in codes:
        if code == EOM:
            break
        out.append(table[code] if code != 0x1B else "<ESC>")
    return "".join(out)


def encode_numeric(text: str) -> list:
    codes = []
    for ch in text.upper():
        if ch not in _NUMERIC_ENCODE:
            raise ValueError(f"character {ch!r} is not in the ERMES numeric set {NUMERIC_TABLE!r}")
        codes.append(_NUMERIC_ENCODE[ch])
    return codes


def decode_numeric(codes) -> str:
    return "".join(NUMERIC_TABLE[c] for c in codes)
