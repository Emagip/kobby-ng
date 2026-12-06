"""Shared logic for the command line and the GUI: config, backups, diffs, safe writes."""

import datetime
import json
import os
import re

from . import rommap
from .link import PagerError, PagerLink

CONFIG = os.path.expanduser("~/.config/kobby-ng/config.json")
BACKUPS = os.path.expanduser("~/.local/share/kobby-ng/backups")


def load_config() -> dict:
    try:
        with open(CONFIG) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_config(cfg: dict):
    os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
    with open(CONFIG, "w") as f:
        json.dump(cfg, f, indent=1)


def find_rom(explicit: str = None) -> str:
    """The NEC .ROM map: --rom, $NEC_ROM, or the one remembered in the config."""
    for path in (explicit, os.environ.get("NEC_ROM"), load_config().get("rom")):
        if path and os.path.isfile(os.path.expanduser(path)):
            return os.path.expanduser(path)
    raise FileNotFoundError("no NEC .ROM map: pass --rom /path/to/ERM1BV3.ROM (remembered afterwards)")


def remember_rom(path: str):
    cfg = load_config()
    cfg["rom"] = os.path.abspath(path)
    save_config(cfg)


def backup(img: bytes, label: str = "read") -> str:
    os.makedirs(BACKUPS, exist_ok=True)
    path = os.path.join(BACKUPS, f"pager_{datetime.datetime.now():%Y%m%d_%H%M%S}_{label}.bin")
    with open(path, "wb") as f:
        f.write(bytes(img))
    return path


def load_image(path: str) -> bytearray:
    with open(path, "rb") as f:
        data = bytearray(f.read())
    if len(data) != rommap.IMAGE_SIZE:
        raise ValueError(f"{path}: expected {rommap.IMAGE_SIZE} bytes, got {len(data)}")
    return data


def save_image(path: str, img: bytes):
    with open(path, "wb") as f:
        f.write(bytes(img))


def image_from_relay_log(path: str) -> bytearray:
    """Rebuild the 240-byte image from a tools/ucp_proxy.py log of a UCP read."""
    text = bytearray()
    with open(path) as f:
        for line in f:
            m = re.match(r"\s*[\d.]+\s+<PGR\s+((?:[0-9a-f]{2} ?)+)", line)
            if m:
                text += bytes(int(x, 16) & 0x7F for x in m.group(1).split())
    from .link import parse_hex_lines
    mem = {}
    for chunk in bytes(text).split(b":00000001FF"):
        try:
            mem.update(parse_hex_lines(chunk))
        except PagerError:
            continue
    missing = [a for a in range(rommap.IMAGE_SIZE) if a not in mem]
    if missing:
        raise ValueError(f"log is missing {len(missing)} bytes (first 0x{missing[0]:02X}): not a full read")
    return bytearray(mem[a] for a in range(rommap.IMAGE_SIZE))


def changes(rm: rommap.RomMap, old: bytes, new: bytes) -> list:
    """[(field, old value label, new value label)] for settings that differ."""
    out = []
    for f in rm.fields:
        a, b = f.get(old), f.get(new)
        if a != b:
            out.append((f, f.label_of(a), f.label_of(b)))
    return out


def areas_to_write(old: bytes, new: bytes) -> list:
    out = []
    for area in (rommap.FUNCTION_AREA, rommap.PREFORM_AREA):
        _, _, first, last = area
        if old[first:last + 1] != new[first:last + 1]:
            out.append(area)
    return out


def check_writable(rm: rommap.RomMap, old: bytes, new: bytes):
    """Refuse edits outside the two areas the programmer writes, and out-of-range values."""
    for f, _, _ in changes(rm, old, new):
        if not f.writable:
            raise ValueError(f"{f.name} lives outside the writable areas (0x00-0x2A, 0x40-0xEF)")
        problem = f.validate(f.get(new))
        if problem:
            raise ValueError(f"{f.name}: {problem}")
    for lo, hi in ((0x2C, 0x3F),):
        if old[lo:hi + 1] != new[lo:hi + 1]:
            raise ValueError("bytes 0x2C-0x3F (remote area, password, model code) can't be written")


def write_pager(link: PagerLink, rm: rommap.RomMap, pager_now: bytes, new: bytes, progress=None) -> list:
    """Write only the areas that differ from what the pager holds now, with a fresh
    checksum, verifying each. Returns the areas written."""
    new = rommap.with_checksum(new)
    check_writable(rm, pager_now, new)
    areas = areas_to_write(pager_now, new)
    for area in areas:
        link.write_and_verify(area, new, progress)
    return areas
