"""Parse an NEC UCP .ROM definition file into a codeplug model.

The decoded file has a [ROM_MAP] (which bit of which byte is called what) and
definition sections ([ADDRESS], [SYSTEM_FUNCTION], [PREFORM_MESSAGE],
[PASSWORD]) where each setting names its bits, type, allowed values and NEC's
labels. Everything the editor shows comes from here, so another NEC model's
.ROM file gives its own editor.
"""

import re
from dataclasses import dataclass, field
from typing import Optional

from .cipher import decode

# Areas the programmer writes (command, verify command, first, last address).
# From the UCP disassembly: "E"/"F" function area with its checksum byte, "G"/"H"
# preformed messages. The remote area (0x2C-0x37) and the system area with the
# password (0x3A-0x3F) are never written.
FUNCTION_AREA = ("E", "F", 0x00, 0x2B)
PREFORM_AREA = ("G", "H", 0x40, 0xEF)
READ_COMMANDS = ("D", "H")  # 0x00-0x3F and 0x40-0xEF
IMAGE_SIZE = 0xF0
CHECKSUM_ADDR = 0x2B
EMPTY_BYTE = 0xFF  # unused message bytes

# Mistakes in NEC's own files: FRQ lists "3.1kHz" with 2.1 kHz's bits (LFRQ has 1,1).
ERRATA = {("FRQ", "3.1kHz"): (1, 1)}


@dataclass
class Option:
    label: str
    value: object  # int, or tuple of bits for gbit
    commented: bool = False


@dataclass
class Field:
    name: str
    title: str
    kind: str  # address, nbit, gbit, 1bit, 1byte, nbyte, nbyte-null
    group: str
    bits: list = field(default_factory=list)  # [(addr, bitpos)] most significant first
    span: Optional[tuple] = None  # (first, last) byte for byte kinds
    data_range: Optional[tuple] = None
    options: list = field(default_factory=list)
    default: object = None

    @property
    def addresses(self) -> set:
        if self.span:
            return set(range(self.span[0], self.span[1] + 1))
        return {a for a, _ in self.bits}

    @property
    def writable(self) -> bool:
        lo1, hi1 = FUNCTION_AREA[2], FUNCTION_AREA[3] - 1  # checksum is computed
        lo2, hi2 = PREFORM_AREA[2], PREFORM_AREA[3]
        return all(lo1 <= a <= hi1 or lo2 <= a <= hi2 for a in self.addresses)

    # --- values -------------------------------------------------------------------

    def get(self, img: bytes):
        if self.kind in ("nbit", "1bit"):
            v = 0
            for a, b in self.bits:
                v = v << 1 | (img[a] >> b & 1)
            return v
        if self.kind == "gbit":
            return tuple(img[a] >> b & 1 for a, b in self.bits)
        lo, hi = self.span
        raw = img[lo:hi + 1]
        if self.kind == "address":
            return int.from_bytes(raw, "big") & 0x3FFFFF
        if self.kind == "1byte":
            return raw[0]
        text = bytes(raw).split(bytes([EMPTY_BYTE]))[0] if self.kind == "nbyte-null" else bytes(raw)
        return text.decode("latin-1")

    def set(self, img: bytearray, value):
        if self.kind in ("nbit", "1bit"):
            n = len(self.bits)
            if not 0 <= value < 1 << n:
                raise ValueError(f"{self.name}: {value} does not fit in {n} bits")
            for i, (a, b) in enumerate(self.bits):
                bit = value >> (n - 1 - i) & 1
                img[a] = img[a] & ~(1 << b) | bit << b
            return
        if self.kind == "gbit":
            for (a, b), bit in zip(self.bits, value):
                img[a] = img[a] & ~(1 << b) | (bit & 1) << b
            return
        lo, hi = self.span
        size = hi - lo + 1
        if self.kind == "address":
            if not 0 <= value <= 0x3FFFFF:
                raise ValueError(f"{self.name}: address must be 000000-3FFFFF")
            img[lo:hi + 1] = value.to_bytes(size, "big")
        elif self.kind == "1byte":
            img[lo] = value & 0xFF
        else:
            data = value.encode("latin-1")
            if len(data) > size:
                raise ValueError(f"{self.name}: at most {size} characters")
            pad = EMPTY_BYTE if self.kind == "nbyte-null" else 0x20
            img[lo:hi + 1] = data + bytes([pad]) * (size - len(data))

    def validate(self, value) -> Optional[str]:
        """None if the value is allowed, else a message."""
        if self.kind == "gbit":
            return None if any(o.value == tuple(value) for o in self.options) else "not one of NEC's choices"
        if self.kind in ("nbit", "1byte"):
            if any(o.value == value for o in self.options):
                return None
            if self.data_range and not self.data_range[0] <= value <= self.data_range[1]:
                lo, hi = self.data_range
                return f"must be {lo}-{hi}" if self.kind == "nbit" else f"must be 0x{lo:02X}-0x{hi:02X}"
        if self.kind in ("nbyte", "nbyte-null") and self.data_range:
            lo, hi = self.data_range
            bad = [c for c in value if not lo <= ord(c) <= hi]
            if bad:
                return f"character {bad[0]!r} not allowed"
        return None

    def label_of(self, value) -> str:
        for o in self.options:
            if o.value == value:
                return o.label
        if self.kind == "address":
            return f"{value:06X}"
        if self.kind == "1byte":
            return f"0x{value:02X}"
        if self.kind == "gbit":
            return "bits " + ",".join(map(str, value))
        return str(value)

    def describe_values(self) -> str:
        parts = []
        if self.kind == "address":
            parts.append("000000-3FFFFF (hex)")
        elif self.data_range and self.kind in ("nbit",):
            parts.append(f"{self.data_range[0]}-{self.data_range[1]}")
        elif self.data_range and self.kind == "1byte":
            parts.append(f"0x{self.data_range[0]:02X}-0x{self.data_range[1]:02X}")
        elif self.kind in ("nbyte", "nbyte-null"):
            lo, hi = self.span
            parts.append(f"text, up to {hi - lo + 1} characters")
        parts += [o.label for o in self.options]
        return " / ".join(parts)


@dataclass
class RomMap:
    model: str
    entry_code: str
    fields: list
    by_name: dict
    groups: list  # titles in file order
    protocol: dict

    def defaults(self) -> bytearray:
        img = bytearray(IMAGE_SIZE)
        for f in self.fields:
            if f.default is not None:
                try:
                    f.set(img, f.default)
                except ValueError:
                    pass
        for a in range(PREFORM_AREA[2], PREFORM_AREA[3] + 1):
            img[a] = EMPTY_BYTE
        return img


def _num(tok: str):
    tok = tok.strip()
    return int(tok, 16) if tok.lower().startswith("0x") else int(tok)


def _strip_comment(line: str) -> str:
    return line.split(";", 1)[0].rstrip()


def load(path: str) -> RomMap:
    with open(path, "rb") as f:
        return parse(decode(f.read()))


def parse(text: str) -> RomMap:
    lines = text.replace("\r", "").split("\n")
    section = None
    bits, spans = {}, {}
    model, entry = "?", None
    protocol = {}
    fields, groups = [], []
    group = "Addresses"
    cur = None

    def finish():
        nonlocal cur
        if cur is None:
            return
        if cur.kind == "1bit" and not cur.bits and cur.name in bits:
            cur.bits = [bits[cur.name]]
        live = [o for o in cur.options if not o.commented]
        if live:
            cur.options = live
        if cur.kind == "1bit" and not cur.options:
            cur.options = [Option("Off/No", 0), Option("On/Yes", 1)]
        for o in cur.options:
            fix = ERRATA.get((cur.name, o.label))
            if fix:
                o.value = fix
        fields.append(cur)
        cur = None

    for raw in lines:
        line = raw.strip()
        m = re.match(r"^\[(\w+)\]", line)
        if m:
            finish()
            section = m.group(1)
            if section == "ADDRESS":
                group = "Addresses"
                groups.append(group)
            continue
        if section == "MODEL_NAME":
            m = re.match(r"^(\S+)\s*,\s*'(.)'", _strip_comment(line))
            if m:
                model, entry = m.group(1), m.group(2)
            continue
        if section == "PROTOCOL":
            m = re.match(r"^(\w+)\s*:\s*([\w.]+)", _strip_comment(line))
            if m:
                protocol[m.group(1)] = m.group(2)
            continue
        if section == "ROM_MAP":
            body = _strip_comment(line)
            m = re.match(r"^(0x[0-9A-Fa-f]+)\s*:\s*(.*)$", body)
            if m and m.group(2).count(",") == 7:
                addr = int(m.group(1), 16)
                for pos, name in zip(range(7, -1, -1), m.group(2).split(",")):
                    if name.strip():
                        bits[name.strip()] = (addr, pos)
                continue
            m = re.match(r"^(0x[0-9A-Fa-f]+)\s*,\s*(0x[0-9A-Fa-f]+)?\s*:\s*(\S+)", body)
            if m:
                lo = int(m.group(1), 16)
                hi = int(m.group(2), 16) if m.group(2) else lo
                spans[m.group(3)] = (lo, hi)
            continue
        if section not in ("ADDRESS", "SYSTEM_FUNCTION", "PREFORM_MESSAGE", "PASSWORD"):
            continue
        m = re.match(r'^;@W\d+\s+"(.*)"', line)
        if m:
            finish()
            group = m.group(1).strip()
            groups.append(group)
            continue
        commented = line.startswith(";")
        body = line.lstrip(";").strip()
        m = re.match(r'^([\w()]+)\s*:\s*"([^"]*)"\s*,\s*([\w-]+)\s*(?:,(.*))?$', body)
        if m and not commented:
            finish()
            name, title, kind, args = m.group(1), m.group(2).strip(), m.group(3), m.group(4)
            cur = Field(name, title, kind, group)
            arglist = [a.strip() for a in (args or "").split(",") if a.strip()]
            if kind == "nbit":
                lo_bit, hi_bit = arglist
                a_lo, b_lo = bits[lo_bit]
                a_hi, b_hi = bits[hi_bit]
                cur.bits = [(a_hi, b) for b in range(b_hi, b_lo - 1, -1)] if a_lo == a_hi else []
            elif kind == "gbit":
                cur.bits = [bits[b] for b in arglist]
            elif kind in ("address", "nbyte", "nbyte-null", "1byte"):
                cur.span = spans.get(arglist[0] if arglist else name)
            continue
        if cur is None:
            continue
        if body.upper().startswith("END"):
            if not commented:
                finish()
            continue
        m = re.match(r"^DATA\s*:\s*([^;]*)", body)
        if m and not commented:
            vals = [v.strip() for v in m.group(1).split(",")]
            try:
                cur.data_range = (_num(vals[0]), _num(vals[1]))
            except ValueError:
                pass
            continue
        m = re.match(r"^DEFAULT\s*:\s*([^;]*)", body)
        if m and not commented:
            vals = [v.strip() for v in m.group(1).split(",")]
            try:
                if cur.kind == "gbit":
                    cur.default = tuple(_num(v) for v in vals)
                elif cur.kind in ("nbyte", "nbyte-null"):
                    cur.default = vals[0].strip('"')
                else:
                    cur.default = _num(vals[0])
            except ValueError:
                pass
            continue
        m = re.match(r'^"([^"]*)"\s*:\s*([^;]*)', body)
        if m:
            label, vals = m.group(1).strip(), [v.strip() for v in m.group(2).split(",")]
            if cur.kind in ("nbyte", "nbyte-null") or vals[0].startswith('"'):
                if cur.kind in ("nbyte", "nbyte-null") and not vals[0].startswith('"') and len(vals) == 2:
                    cur.data_range = (_num(vals[0]), _num(vals[1]))
                continue
            try:
                if cur.kind == "gbit":
                    value = tuple(_num(v) for v in vals)
                elif len(vals) == 2 and cur.kind == "nbit":  # labelled range such as "None(31)": 31, 31
                    value = _num(vals[0])
                else:
                    value = _num(vals[0])
            except ValueError:
                continue
            cur.options.append(Option(label, value, commented))
    finish()
    fields = [f for f in fields if f.bits or f.span]
    return RomMap(model, entry or "?", fields, {f.name: f for f in fields}, groups, protocol)


def checksum(img: bytes, first: int = FUNCTION_AREA[2], last: int = FUNCTION_AREA[3]) -> int:
    """The byte at `last` that makes first..last sum to 0 mod 256."""
    return -sum(img[first:last]) & 0xFF


def with_checksum(img: bytes) -> bytearray:
    out = bytearray(img)
    out[CHECKSUM_ADDR] = checksum(out)
    return out


def checksum_ok(img: bytes) -> bool:
    return sum(img[FUNCTION_AREA[2]:FUNCTION_AREA[3] + 1]) & 0xFF == 0
