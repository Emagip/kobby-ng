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

NUMERIC_TABLE = "0123456789/ U-.%"
_NUMERIC_ENCODE = {ch: code for code, ch in enumerate(NUMERIC_TABLE)}


def _fold(ch: str) -> str:
    """Strip accents the pager cannot show (ê -> e) and map look-alikes."""
    extra = {"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", "€": "E", "…": "..."}
    if ch in extra:
        return extra[ch]
    base = unicodedata.normalize("NFKD", ch)
    return "".join(c for c in base if not unicodedata.combining(c)) or "?"


def encode_alpha(text: str) -> list:
    """Return the list of 7-bit codes for text, folding unsupported characters."""
    codes = []
    for ch in text:
        if ch == "\n":
            codes.extend((_ALPHA_ENCODE["\r"], _ALPHA_ENCODE["\n"]))
            continue
        if ch in _ALPHA_ENCODE:
            codes.append(_ALPHA_ENCODE[ch])
            continue
        for sub in _fold(ch):
            codes.append(_ALPHA_ENCODE.get(sub, _ALPHA_ENCODE["?"]))
    return codes


def decode_alpha(codes) -> str:
    out = []
    for code in codes:
        if code == EOM:
            break
        out.append(ALPHA_TABLE[code] if code != 0x1B else "<ESC>")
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
