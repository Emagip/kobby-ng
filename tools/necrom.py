#!/usr/bin/env python3
"""Decode NEC Universal Code Programmer (UCPV671) .ROM definition files.

The .ROM files that ship with NEC's DOS pager programmer are text files
(codeplug maps, field definitions, defaults) hidden behind a byte
substitution. Every group of four byte values (c >> 2) is XORed with its own
constant; CR and LF are left alone. The table (necpager/cipher.py) was recovered with known
plaintext (hex digits, field names such as "bit_rate" and "parity"). Bytes
from groups that are not solved yet come out as '?'.

    python3 tools/necrom.py ERM1BV3.ROM            # PA3E6-1B ERMES (Kobby), post June 1995
"""

import argparse
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from necpager.cipher import decode  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rom", help="NEC UCP .ROM file")
    ap.add_argument("-o", "--output", help="write decoded text here instead of stdout")
    args = ap.parse_args()
    with open(args.rom, "rb") as f:
        text = decode(f.read())
    if args.output:
        with open(args.output, "w", encoding="utf-8", newline="") as f:
            f.write(text)
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
