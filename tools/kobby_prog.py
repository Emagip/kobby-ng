#!/usr/bin/env python3
"""Read, edit and write an NEC PA3E6-1B (Kobby) through the programming port.

Needs the Arduino bridge (tools/arduino/kobby_bridge, inverted, pull-up) and
NEC's .ROM map for the model (ERM1BV3.ROM; give it once with --rom, it is
remembered). Every read is also saved to ~/.local/share/kobby-ng/backups.

    tools/kobby_prog.py --rom .../ERM1BV3.ROM settings          # every setting and its values
    tools/kobby_prog.py read  -p /dev/ttyACM0 -o pager.bin       # open port, switch pager on, read
    tools/kobby_prog.py show  pager.bin                          # print the settings in a file
    tools/kobby_prog.py set   pager.bin TMDSP=1 "PREFORM00=  BONJOUR" -o new.bin
    tools/kobby_prog.py write -p /dev/ttyACM0 new.bin            # reads first, shows changes, asks
    tools/kobby_prog.py from-log ucp_session.log -o pager.bin    # image from a ucp_proxy.py log
    tools/kobby_prog.py gui
"""

import argparse
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from necpager import app, rommap  # noqa: E402
from necpager.link import PagerError, PagerLink  # noqa: E402


def get_map(args) -> rommap.RomMap:
    path = app.find_rom(args.rom)
    if args.rom:
        app.remember_rom(path)
    return rommap.load(path)


def parse_value(f: rommap.Field, text: str):
    for o in f.options:
        if o.label.lower() == text.lower():
            return o.value
    if f.kind == "gbit":
        return tuple(int(x) for x in text.split(","))
    if f.kind == "address":
        return int(text, 16)
    if f.kind in ("nbit", "1bit", "1byte"):
        return int(text, 0)
    return text


def print_settings(rm, img=None, markdown=False):
    group = None
    for f in rm.fields:
        if f.group != group:
            group = f.group
            print(f"\n## {group}\n" if markdown else f"\n[{group}]")
            if markdown:
                print("| Setting | Meaning | Values | NEC default |" + (" Pager |" if img else ""))
                print("|---|---|---|---|" + ("---|" if img else ""))
        default = f.label_of(f.default) if f.default is not None else ""
        cur = f.label_of(f.get(img)) if img is not None else None
        ro = "" if f.writable else " (read-only)"
        if markdown:
            print(f"| `{f.name}` | {f.title}{ro} | {f.describe_values()} | {default} |" + (f" {cur} |" if img else ""))
        else:
            line = f"  {f.name:10} {f.title + ro:42} "
            line += f"= {cur!r:24}" if img is not None else ""
            print(line + f" [{f.describe_values()}; default {default}]")


def open_link(args) -> PagerLink:
    link = PagerLink(args.port, log=lambda m: print("  " + m))
    print(f"{args.port} open (the Uno restarts)...")
    link.settle()
    input("Switch the pager ON now with the cable attached, wait for the three beeps, then press Enter: ")
    return link


def cmd_settings(args):
    rm = get_map(args)
    img = app.load_image(args.image) if args.image else None
    print(f"{rm.model}: {len(rm.fields)} settings (entry code {rm.entry_code!r})")
    print_settings(rm, img, args.markdown)


def cmd_read(args):
    rm = get_map(args)
    link = open_link(args)
    try:
        link.connect(rm.entry_code)
        img = link.read_all()
    finally:
        link.close()
    print(f"backup: {app.backup(img)}")
    if not rommap.checksum_ok(img):
        print("warning: function area checksum is wrong")
    if args.out:
        app.save_image(args.out, img)
        print(f"saved {args.out}")
    print_settings(rm, img)


def cmd_show(args):
    rm = get_map(args)
    img = app.load_image(args.image)
    print(f"checksum {'OK' if rommap.checksum_ok(img) else 'WRONG'}")
    print_settings(rm, img)


def cmd_set(args):
    rm = get_map(args)
    old = app.load_image(args.image)
    new = bytearray(old)
    for assignment in args.assignments:
        name, _, text = assignment.partition("=")
        f = rm.by_name.get(name)
        if f is None:
            sys.exit(f"unknown setting {name!r} (see 'settings')")
        value = parse_value(f, text)
        problem = f.validate(value) if f.kind != "address" else None
        if problem:
            sys.exit(f"{name}: {problem}")
        f.set(new, value)
    new = rommap.with_checksum(new)
    app.check_writable(rm, old, new)
    for f, a, b in app.changes(rm, old, new):
        print(f"  {f.name}: {a!r} -> {b!r}")
    app.save_image(args.out or args.image, new)
    print(f"saved {args.out or args.image}")


def cmd_write(args):
    rm = get_map(args)
    new = rommap.with_checksum(app.load_image(args.image))
    link = open_link(args)
    try:
        link.connect(rm.entry_code)
        now = link.read_all()
        print(f"backup of the pager before writing: {app.backup(now, 'before-write')}")
        diff = app.changes(rm, now, new)
        if not diff:
            print("the pager already holds these settings: nothing to write")
            return
        app.check_writable(rm, now, new)
        for f, a, b in diff:
            print(f"  {f.name:10} {f.title:40} {a!r} -> {b!r}")
        if not args.yes and input(f"write {len(diff)} change(s)? [y/N] ").strip().lower() != "y":
            print("nothing written")
            return
        areas = app.write_pager(link, rm, now, new)
        print(f"done: wrote and verified {', '.join(a[0] for a in areas)}. Switch the pager off and on to use it.")
    finally:
        link.close()


def cmd_from_log(args):
    img = app.image_from_relay_log(args.log)
    app.save_image(args.out, img)
    print(f"saved {args.out} (checksum {'OK' if rommap.checksum_ok(img) else 'WRONG'})")


def cmd_gui(args):
    from necpager import gui
    gui.main(args.rom, args.port)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rom", help="NEC .ROM map (ERM1BV3.ROM for a PA3E6-1B); remembered")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("settings", help="list every setting")
    p.add_argument("image", nargs="?")
    p.add_argument("--markdown", action="store_true")
    for name in ("read", "write"):
        p = sub.add_parser(name)
        p.add_argument("-p", "--port", default="/dev/ttyACM0")
        if name == "read":
            p.add_argument("-o", "--out")
        else:
            p.add_argument("image")
            p.add_argument("-y", "--yes", action="store_true")
    p = sub.add_parser("show")
    p.add_argument("image")
    p = sub.add_parser("set", help="edit a saved image: NAME=VALUE (labels, numbers, hex addresses or text)")
    p.add_argument("image")
    p.add_argument("assignments", nargs="+")
    p.add_argument("-o", "--out")
    p = sub.add_parser("from-log")
    p.add_argument("log")
    p.add_argument("-o", "--out", required=True)
    p = sub.add_parser("gui")
    p.add_argument("-p", "--port")
    args = ap.parse_args()
    try:
        {"settings": cmd_settings, "read": cmd_read, "show": cmd_show, "set": cmd_set, "write": cmd_write,
         "from-log": cmd_from_log, "gui": cmd_gui}[args.cmd](args)
    except (PagerError, ValueError, FileNotFoundError) as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()
