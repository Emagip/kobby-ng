#!/usr/bin/env python3
"""ERMES paging transmitter for a HackRF (or a PortaPack via IQ files).

Examples:
    # what will be sent, no RF
    tools/kobby_tx.py info --address 0x00275D

    # one page, streamed live to hackrf_transfer (minimum power, amp off)
    tools/kobby_tx.py page --address 0x00275D --operator 3 --text "Bonjour" --hackrf

    # find the operator code: 1 minute on each of 0..7, message text says which one it was
    tools/kobby_tx.py sweep --address 0x00275D --operators 0-7 --dwell 60 --hackrf

    # thorough: all 16 channels at once, each code held through a minute the pager
    # must listen to whatever its battery-saving setting (about 30 min per code)
    tools/kobby_tx.py sweep --address 0x00275D --operators 0-7 --channel all --hnl-safe --hackrf

    # IQ file for PortaPack Mayhem's Replay app (.C16 + .TXT)
    tools/kobby_tx.py page --address 0x00275D --operator 3 --text "Hi" --out kobby.C16 --sample-rate 500e3

Keep it conducted or at minimum power: 169.4-169.8125 MHz is no longer a
paging allocation (SRD: metering, social alarms, hearing aids).
"""

import argparse
import datetime
import json
import math
import os
import queue
import shutil
import subprocess
import sys
import threading
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from ermes import modem, protocol as P  # noqa: E402

STATE_FILE = os.path.join(ROOT, ".kobby_state.json")


# --- helpers --------------------------------------------------------------------------

def int_auto(text: str) -> int:
    return int(text, 0)


def int_list(text: str) -> list:
    """'0-7' or '0,3,5' or '2' -> list of ints."""
    out = []
    for part in text.split(","):
        if "-" in part:
            lo, hi = part.split("-", 1)
            out += range(int(lo, 0), int(hi, 0) + 1)
        elif part:
            out.append(int(part, 0))
    return out


def load_state() -> dict:
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state: dict):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=1, sort_keys=True)


class Numbering:
    """ERMES message numbers run 1..31 per receiver; a pager may drop a repeated number."""

    def __init__(self, explicit=None):
        self.explicit = explicit
        self.state = load_state()

    def next(self, address: int) -> int:
        if self.explicit is not None:
            return self.explicit
        key = f"{address:06X}"
        number = self.state.get(key, 0) % 31 + 1
        self.state[key] = number
        return number

    def commit(self):
        if self.explicit is None:
            save_state(self.state)


def network_from(args, operator=None, paging_area=None) -> P.Network:
    net = P.Network(
        zone=args.zone,
        country=args.country,
        operator=args.operator if operator is None else operator,
        paging_area=args.pa if paging_area is None else paging_area,
        fsi=args.fsi,
        ssi_mode=args.ssi,
    )
    net.validate()
    return net


def page_from(args, address, text, number) -> P.Page:
    category = "numeric" if args.numeric else "tone" if args.tone else "alpha"
    page = P.Page(
        address=address,
        text=text,
        category=category,
        number=number,
        urgent=args.urgent,
        alert=args.alert,
        lsb_first_chars=args.lsb_chars,
    )
    page.validate()
    return page


def subsequences(seconds: float) -> int:
    return max(1, math.ceil(seconds / P.SUBSEQUENCE_SECONDS))


# --- plans: one (network, pages, label) per 12-second subsequence ------------------

def plan_page(args) -> list:
    numbering = Numbering(args.number)
    net = network_from(args)
    page = page_from(args, args.address, args.text, numbering.next(args.address))
    lead = subsequences(args.lead) if args.lead > 0 else 0
    total = max(subsequences(args.duration), lead + 1)
    plan = [(net, [], "idle") for _ in range(lead)]
    plan += [(net, [page], f"page #{page.number}") for _ in range(total - lead)]
    return plan, numbering


def guaranteed_cycles(address: int) -> list:
    """Cycles (minutes) in which a receiver is active whatever its HNL/ENL (0..5).

    Active cycles are those whose LSBs match the initial address's LSBs (11.4); at
    most 5 bits are compared, so cycle == IA (mod 32) is active for every setting.
    """
    ia = address >> 4
    return [c for c in range(60) if c % 32 == ia % 32]


def plan_sweep(args) -> list:
    numbering = Numbering(args.number)
    plan = []
    targets = guaranteed_cycles(args.address)
    t = args.start_epoch
    for op in int_list(args.operators):
        for pa in int_list(args.pas):
            net = network_from(args, operator=op, paging_area=pa)
            text = args.text.format(op=op, pa=pa, zone=args.zone, country=args.country)
            page = page_from(args, args.address, text, numbering.next(args.address))
            label = f"op {op} pa {pa} #{page.number}"
            if not args.hnl_safe:
                plan += [(net, [page], label) for _ in range(subsequences(args.dwell))]
                continue
            count, minimum = 0, subsequences(args.min_dwell)
            while True:  # hold this combination until the end of the next guaranteed cycle
                cycle, ssn, _ = P.subsequence_at(t)
                plan.append((net, [page], label))
                count += 1
                t += P.SUBSEQUENCE_SECONDS
                if cycle in targets and ssn == P.SUBSEQUENCES_PER_CYCLE - 1 and count >= minimum:
                    break
    return plan, numbering


# --- output -------------------------------------------------------------------------

def parse_channels(text: str) -> list:
    channels = list(range(1, 17)) if text == "all" else int_list(text)
    for ch in channels:
        P.channel_frequency(ch)  # validates
    return sorted(set(channels))


def group_centre(channels) -> float:
    freqs = [P.channel_frequency(c) for c in channels]
    return (min(freqs) + max(freqs)) / 2


def centre_frequency(args) -> int:
    wanted = group_centre(args.channels) - args.if_offset
    return int(round(wanted / (1 + args.ppm * 1e-6)))


class FileSink:
    def __init__(self, path, fmt, args):
        self.f = open(path, "wb")
        self.fmt = modem.FORMATS[fmt]
        if fmt == "cs16":  # PortaPack Mayhem capture/replay metadata
            meta = os.path.splitext(path)[0] + ".TXT"
            with open(meta, "w") as m:
                m.write(f"center_frequency={centre_frequency(args)}\nsample_rate={int(args.sample_rate)}\n")
            print(f"wrote metadata {meta}")

    def zeros(self, count):
        pass

    def write(self, iq):
        self.f.write(self.fmt(iq))

    def close(self):
        self.f.close()


class HackRFSink:
    def __init__(self, args):
        exe = shutil.which(args.hackrf_transfer)
        if exe is None:
            raise SystemExit(f"{args.hackrf_transfer} not found: install hackrf tools (e.g. apt install hackrf) "
                             "or pass --hackrf-transfer /path/to/hackrf_transfer")
        cmd = [
            exe, "-t", "/dev/stdin",
            "-f", str(centre_frequency(args)),
            "-s", str(int(args.sample_rate)),
            "-x", str(args.tx_gain),
            "-a", "1" if args.amp else "0",
        ]
        print("running:", " ".join(cmd))
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        # hackrf_transfer itself buffers only about 0.25 s, less than it takes to
        # compute a second of 16-channel signal. A writer thread feeds it from a
        # queue of up to `buffer_seconds` of samples computed ahead, so the radio
        # never waits (a wait is a gap on air that breaks the pager's batch timing).
        self.rate = args.sample_rate
        self.queue = queue.Queue(maxsize=max(2, int(args.buffer_seconds)))
        self.error = None
        self.started = False
        self.low_warned = 0.0
        self.thread = threading.Thread(target=self._feed, daemon=True)
        self.thread.start()

    def _feed(self):
        try:
            while True:
                if self.started and self.queue.empty() and time.monotonic() - self.low_warned > 60:
                    self.low_warned = time.monotonic()
                    print("warning: sample buffer ran empty, the computer is not keeping up "
                          "(close other programs, or use fewer channels)", file=sys.stderr, flush=True)
                data = self.queue.get()
                if data is None:
                    break
                self.proc.stdin.write(data)
                if self.queue.full():
                    self.started = True
        except (OSError, ValueError) as e:  # broken pipe, or stdin closed by close()
            self.error = e

    def _put(self, data: bytes):
        while True:
            if self.error is not None or not self.thread.is_alive():
                raise BrokenPipeError(f"hackrf_transfer stopped ({self.error or 'exited'})")
            try:
                self.queue.put(data, timeout=0.5)
                return
            except queue.Full:
                continue

    def zeros(self, count):
        second = int(self.rate)
        while count > 0:
            n = min(count, second)
            self._put(bytes(2 * n))
            count -= n

    def write(self, iq):
        self._put(modem.to_cs8(iq))

    def close(self, drain=True):
        if drain and self.error is None and self.thread.is_alive():
            self.queue.put(None)
            self.thread.join()
        if not drain:
            self.proc.terminate()
        try:
            self.proc.stdin.close()
        except (OSError, ValueError):
            pass
        self.proc.wait()


def make_modulator(args):
    if len(args.channels) == 1:
        return modem.Modulator(args.sample_rate, args.if_offset, args.amplitude)
    centre = group_centre(args.channels)
    offsets = [P.channel_frequency(c) - centre for c in args.channels]
    return modem.MultiModulator(offsets, args.sample_rate, args.if_offset, args.amplitude)


def render(plan, args, sink, start_epoch):
    mod = make_modulator(args)
    for index, (net, pages, label) in enumerate(plan):
        t = start_epoch + index * P.SUBSEQUENCE_SECONDS
        cycle, ssn, _ = P.subsequence_at(t)
        local = datetime.datetime.fromtimestamp(t)
        bits = [P.build_subsequence(net, cycle, ssn, ch, pages, local) for ch in args.channels]
        stamp = datetime.datetime.fromtimestamp(t).strftime("%H:%M:%S")
        print(f"[{stamp}] cycle {cycle:2d} ssn {ssn}  op {net.operator} pa {net.paging_area:2d}  {label}", flush=True)
        chunks = mod.modulate_chunks(bits[0]) if len(bits) == 1 else mod.modulate_chunks(bits)
        for chunk in chunks:
            sink.write(chunk)


def run(planned, args):
    plan, numbering = planned
    if not args.hackrf and not args.out:
        print(f"dry run: {len(plan)} subsequences ({len(plan) * 12 / 60:.1f} min) on channel(s) "
              f"{channel_text(args.channels)}; add --hackrf or --out FILE to produce RF")
        for i, (net, pages, label) in enumerate(plan):
            if i == 0 or label != plan[i - 1][2]:
                at = datetime.datetime.fromtimestamp(args.start_epoch + i * 12).strftime("%H:%M:%S")
                print(f"  {at} (+{i * 12 / 60:5.1f} min): op {net.operator} pa {net.paging_area:2d}  {label}"
                      + (f"  {pages[0].text!r}" if pages else ""))
        end = datetime.datetime.fromtimestamp(args.start_epoch + len(plan) * 12).strftime("%H:%M:%S")
        print(f"  {end} end")
        return
    numbering.commit()  # numbers are used once something is produced
    start = args.start_epoch
    if args.out:
        sink = FileSink(args.out, args.format, args)
        try:
            render(plan, args, sink, start)
        finally:
            sink.close()
        print(f"wrote {args.out}: {len(plan) * 12} s at {args.sample_rate / 1e6:g} Msps, "
              f"tune to {centre_frequency(args) / 1e6:.6f} MHz")
        return
    print(f"TX channel(s) {channel_text(args.channels)} around {group_centre(args.channels) / 1e6:.4f} MHz, "
          f"HackRF centre {centre_frequency(args) / 1e6:.6f} MHz, gain {args.tx_gain} dB, amp {'ON' if args.amp else 'off'}")
    sink = HackRFSink(args)
    drain = False
    try:
        sink.zeros(int((start - time.time()) * args.sample_rate))  # rough UTC alignment
        render(plan, args, sink, start)
        drain = True
    except (BrokenPipeError, KeyboardInterrupt) as e:
        print(f"stopped: {e}" if str(e) else "stopped")
    finally:
        sink.close(drain)


# --- commands -----------------------------------------------------------------------

def channel_text(channels) -> str:
    return "1-16 (all)" if channels == list(range(1, 17)) else ",".join(map(str, channels))


def cmd_info(args):
    a = args.address
    ia, batch = a >> 4, a & 0xF
    print(f"local address   0x{a:06X} ({a:022b})")
    print(f"initial address {ia} (0x{ia:05X})")
    print(f"batch           {P.BATCH_LETTERS[batch]} ({batch})")
    for ch in args.channels:
        slot = P.slot_of_batch(ch, batch)
        print(f"channel {ch:2d}      {P.channel_frequency(ch) / 1e6:.4f} MHz, batch {P.BATCH_LETTERS[batch]} "
              f"in slot {slot:2d}, {P.slot_offset_seconds(slot):7.4f} s into each 12 s subsequence")
    print(f"always awake in minutes {guaranteed_cycles(a)} of each hour (any HNL/ENL battery saving)")
    room = P.max_message_codewords(P.slot_of_batch(args.channels[0], batch)) - 2
    print(f"max message     {room * 18 // 7 - 1} alphanumeric characters in one batch")
    print(f"network         zone {args.zone}, country {args.country:02d}, operator {args.operator}, PA {args.pa}, FSI {args.fsi}")


def add_common(p):
    p.add_argument("--address", type=int_auto, required=True, help="22-bit local address, e.g. 0x00275D")
    g = p.add_argument_group("network")
    g.add_argument("--zone", type=int, default=2, help="E.212 zone digit (France: 2)")
    g.add_argument("--country", type=int, default=8, help="E.212 country digits (France: 08)")
    g.add_argument("--operator", type=int, default=0, help="3-bit operator code (Infomobile: unknown, try 0-7)")
    g.add_argument("--pa", type=int, default=0, help="paging area code 0-63")
    g.add_argument("--fsi", type=int, default=30, help="frequency subset indicator (30: every FSN)")
    g.add_argument("--channel", default="1",
                   help="ERMES channel(s): 1-16 (1 = 169.425 MHz), a list like 1,8 or 'all' for the 16 at once")
    g.add_argument("--ssi", choices=("spec", "time"), default="spec",
                   help="supplementary info: 'spec' cycles all 13 types; 'time' sends zone/clock every other subsequence")


def add_message(p, default_text):
    g = p.add_argument_group("message")
    g.add_argument("--text", default=default_text)
    g.add_argument("--numeric", action="store_true", help="numeric message (0-9 / space U - . %%)")
    g.add_argument("--tone", action="store_true", help="tone-only call")
    g.add_argument("--urgent", action="store_true")
    g.add_argument("--alert", type=int, default=0, help="alert type 0-7")
    g.add_argument("--number", type=int, help="force the message number (default: auto 1..31 per address)")
    g.add_argument("--lsb-chars", action="store_true", help="send each 7-bit character LSB first")


def add_radio(p):
    g = p.add_argument_group("radio")
    g.add_argument("--hackrf", action="store_true", help="stream live to hackrf_transfer")
    g.add_argument("--hackrf-transfer", default="hackrf_transfer", help="path to hackrf_transfer")
    g.add_argument("--out", help="write IQ to this file instead")
    g.add_argument("--format", choices=sorted(modem.FORMATS), help="IQ file format (default from extension, else cs8)")
    g.add_argument("--sample-rate", type=float, default=2e6, help="multiple of 50 kHz (default 2e6)")
    g.add_argument("--if-offset", type=float,
                   help="generate the signal this far above the tuned centre, keeping LO leakage off-channel "
                        "(default 250 kHz, a quarter of the sample rate below 1 Msps, 300 kHz for all channels)")
    g.add_argument("--ppm", type=float, default=0.0, help="HackRF clock error correction")
    g.add_argument("--tx-gain", type=int, default=0, help="hackrf_transfer -x (0-47, default 0)")
    g.add_argument("--amp", action="store_true", help="enable the HackRF RF amplifier (not recommended)")
    g.add_argument("--buffer-seconds", type=float, default=8,
                   help="seconds of samples computed ahead for --hackrf (default 8)")
    g.add_argument("--amplitude", type=float, default=0.9, help="digital amplitude 0-1")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("info", help="show how an address is paged")
    add_common(p)
    p.set_defaults(func=cmd_info)

    p = sub.add_parser("page", help="send one message")
    add_common(p)
    add_message(p, "KOBBY-NG")
    add_radio(p)
    p.add_argument("--duration", type=float, default=72, help="seconds on air (default 72)")
    p.add_argument("--lead", type=float, default=24, help="seconds of network-only signal before paging")
    p.set_defaults(func=lambda a: run(plan_page(a), a))

    p = sub.add_parser("sweep", help="try operator / paging-area codes, one message each")
    add_common(p)
    add_message(p, "OP{op} PA{pa}")
    add_radio(p)
    p.add_argument("--operators", default="0-7")
    p.add_argument("--pas", default="0", help="paging areas, e.g. 0 or 0-63")
    p.add_argument("--dwell", type=float, default=60, help="seconds per combination")
    p.add_argument("--hnl-safe", action="store_true",
                   help="hold each combination until the end of the next minute the pager must be awake in "
                        "(see 'info'); about 30 min per combination")
    p.add_argument("--min-dwell", type=float, default=300, help="with --hnl-safe: at least this long per combination")
    p.set_defaults(func=lambda a: run(plan_sweep(a), a))

    args = ap.parse_args()
    try:
        args.channels = parse_channels(args.channel)
    except ValueError as e:
        ap.error(f"--channel: {e}")
    args.start_epoch = P.next_subsequence_start(time.time() + 2.0)
    if hasattr(args, "sample_rate") and args.if_offset is None:
        if len(args.channels) > 1:
            half_span = (P.channel_frequency(args.channels[-1]) - P.channel_frequency(args.channels[0])) / 2
            args.if_offset = max(250e3, half_span + 112.5e3)
        else:
            args.if_offset = 250e3 if args.sample_rate >= 1e6 else args.sample_rate / 4
    if getattr(args, "out", None) and not args.format:
        ext = os.path.splitext(args.out)[1].lower().lstrip(".")
        args.format = {"c16": "cs16", "cs16": "cs16", "cf32": "cf32", "cfile": "cf32"}.get(ext, "cs8")
    if hasattr(args, "tx_gain") and not 0 <= args.tx_gain <= 47:
        ap.error("--tx-gain must be 0..47")
    if getattr(args, "hackrf", False) and args.out:
        ap.error("choose --hackrf or --out, not both")
    if getattr(args, "numeric", False) and getattr(args, "tone", False):
        ap.error("choose --numeric or --tone")
    args.func(args)


if __name__ == "__main__":
    main()
