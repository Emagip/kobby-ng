#!/usr/bin/env python3
"""ERMES paging transmitter for a HackRF (or a PortaPack via IQ files).

Examples:
    # what will be sent, no RF
    tools/kobby_tx.py info --address 0x123456

    # one page, streamed live to hackrf_transfer (minimum power, amp off)
    tools/kobby_tx.py page --address 0x123456 --operator 3 --text "Bonjour" --hackrf

    # find the operator code: 1 minute on each of 0..7, message text says which one it was
    tools/kobby_tx.py sweep --address 0x123456 --operators 0-7 --dwell 60 --hackrf

    # thorough: all 16 channels at once, each code held through a minute the pager
    # must listen to whatever its battery-saving setting (about 30 min per code)
    tools/kobby_tx.py sweep --address 0x123456 --operators 0-7 --channel all --hnl-safe --hackrf

    # group call (one text to several addresses), long-message procedure, live network
    tools/kobby_tx.py page --address 0x123456 --group 0x0ABCD6 --text "to both" --hackrf
    tools/kobby_tx.py page --address 0x123456 --long --text "..." --hackrf
    tools/kobby_tx.py serve --listen 2147 --hackrf        # then: echo "0x123456 hi" | nc 127.0.0.1 2147
    # the same with a busy network around it, and random pages to your pager 10 times an hour
    tools/kobby_tx.py serve --traffic 6 --random 0x123456:10 --hackrf

    # IQ file for PortaPack Mayhem's Replay app (.C16 + .TXT)
    tools/kobby_tx.py page --address 0x123456 --operator 3 --text "Hi" --out kobby.C16 --sample-rate 500e3

Keep it conducted or at minimum power: 169.4-169.8125 MHz is no longer a
paging allocation (SRD: metering, social alarms, hearing aids).
"""

import argparse
import datetime
import socketserver
import json
import math
import os
import queue
import random
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from ermes import modem, pnc, protocol as P, traffic as T  # noqa: E402

STATE_FILE = os.environ.get("KOBBY_STATE", os.path.join(ROOT, ".kobby_state.json"))
# the templates the web console saves; the defaults (ermes/templates.txt) are used until it exists
USER_TEMPLATES = os.path.expanduser("~/.config/kobby-ng/templates.txt")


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

    def next_ctap(self) -> int:
        """Rotate the 16 group pointers so one is not reused within 12 s (10.8.2)."""
        ctap = self.state.get("_ctap", -1) % 16 + 1 if "_ctap" in self.state else 0
        self.state["_ctap"] = ctap % 16
        return ctap % 16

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
        eti=int(args.eti),
        bai=int(args.bai),
        ssi_mode=args.ssi,
        ivr1=getattr(args, "network_version", None),
    )
    net.validate()
    return net


def edition_of(args) -> int:
    return 2 if getattr(args, "network_version", None) else 1


def category_of(args) -> str:
    return "numeric" if args.numeric else "tone" if args.tone else "data" if args.data else "alpha"


def page_from(args, address, text, number) -> P.Page:
    page = P.Page(
        address=address,
        text=text,
        category=category_of(args),
        number=0 if getattr(args, "no_number", False) else number,
        urgent=args.urgent,
        alert=args.alert,
        lsb_first_chars=args.lsb_chars,
        home=getattr(args, "home", None),
        charset=getattr(args, "charset", None),
        edition=edition_of(args),
    )
    page.validate()
    return page


@dataclass
class Job:
    """A call to (re)submit to every channel's controller; build(channel) -> pnc.Call."""

    key: str
    build: object
    text: str = ""
    repeat: bool = True  # submit again each subsequence once the previous copy is out
    addresses: tuple = ()  # the receivers it pages


def call_job(args, numbering, text=None, address=None) -> Job:
    """The call the message options describe: individual, long-message procedure or group."""
    address = args.address if address is None else address
    text = args.text if text is None else text
    page = page_from(args, address, text, numbering.next(address))
    if page.category == "numeric" and not page.text:
        # sent all the same: the header with no data words (the standard has no empty numeric message)
        print(f"note: numeric page to {address:06X} with no digits: sent as the header only")
    if getattr(args, "group", None):
        members = [(page.address, page.number, page.home)]
        members += [(a, numbering.next(a), page.home) for a in args.group]
        # the controller chooses a free CTAP when the call starts (10.8.2)
        key = f"group {'+'.join(f'{m[0]:06X}' for m in members)} #{page.number}"
        return Job(key, lambda ch: pnc.group_call(members, page), text, not args.once,
                   tuple(m[0] for m in members))
    if getattr(args, "long", False):
        # sent once unless --repeat: a repeated long message only fills the pager's memory
        return Job(f"{address:06X} #{page.number} long", lambda ch: pnc.long_message(page, args.part_chars),
                   text, getattr(args, "repeat", False) and not args.once, (address,))
    once = args.once
    if not once and not getattr(args, "repeat", False):
        # Repeating gives a short page several chances, but a message longer than one
        # batch repeated every 12 s fills the pager's memory with copies.
        room = P.max_message_codewords(P.slot_of_batch(args.channels[0], page.batch))
        if len(P.page_codewords(page)) > room:
            once = True
            print(f"note: {len(text)} characters is more than one batch holds; sending it once (--repeat to override)")
    return Job(f"{address:06X} #{page.number}", lambda ch: pnc.individual(page), text, not once, (address,))


def subsequences(seconds: float) -> int:
    return max(1, math.ceil(seconds / P.SUBSEQUENCE_SECONDS))


# --- plans: one (network, pages, label) per 12-second subsequence ------------------

def plan_jobs(args, jobs, numbering) -> tuple:
    net = network_from(args)
    lead = subsequences(args.lead) if args.lead > 0 else 0
    total = max(subsequences(args.duration), lead + 1)
    plan = [(net, [], "idle") for _ in range(lead)]
    plan += [(net, jobs, ", ".join(j.key for j in jobs)) for _ in range(total - lead)]
    return plan, numbering


def plan_page(args) -> tuple:
    numbering = Numbering(args.number)
    return plan_jobs(args, [call_job(args, numbering)], numbering)


def remote_job(address, number, what, function="add", home=None, zone=2, country=8, set_operator=0, ia=0,
               set_pa=0, sm=0b11111, nl=0, once=False) -> Job:
    """A remote-programming call (10.7), with its values checked."""
    if what not in pnc.REMOTE_AIN:
        raise ValueError(f"item must be one of {sorted(pnc.REMOTE_AIN)}")
    if function not in pnc.REMOTE_F:
        raise ValueError(f"function must be one of {sorted(pnc.REMOTE_F)}")
    checks = (("address", address, 0x3FFFFF), ("ia", ia, 0x3FFFF), ("set_pa", set_pa, 63),
              ("set_operator", set_operator, 7), ("sm", sm, 31), ("nl", nl, 5))
    for name, value, top in checks:
        if not 0 <= value <= top:
            raise ValueError(f"{name}={value} out of range 0..{top}")
    values = {}
    if what in ("address", "paging_area", "operator"):
        values.update(zone=zone, country=country, operator=set_operator)
    if what == "address":
        values["initial_address"] = ia
    if what == "paging_area":
        values["paging_area"] = set_pa
    if what in ("home_ss", "away_ss"):
        values.update(sm=sm, nl=nl)
    call = pnc.remote_programming(address, number, what, function, home, **values)  # raises on bad values
    return Job(call.label, lambda ch: pnc.remote_programming(address, number, what, function, home, **values),
               f"remote {function} {what} {values}", not once)


def latest_number_job(address, number, home=None, once=False) -> Job:
    return Job(f"{address:06X} latest #{number}", lambda ch: pnc.retransmit_number(address, number, home),
               f"latest number {number}", not once)


def plan_remote(args) -> tuple:
    numbering = Numbering(args.number)
    number = numbering.next(args.address)
    job = remote_job(args.address, number, args.what, args.function, getattr(args, "home", None), args.zone,
                     args.country, args.set_operator, args.ia, args.set_pa, args.sm, args.nl, args.once)
    return plan_jobs(args, [job], numbering)


def plan_latest_number(args) -> tuple:
    numbering = Numbering(args.number)
    number = args.number if args.number is not None else numbering.state.get(f"{args.address:06X}", 1)
    job = latest_number_job(args.address, number, getattr(args, "home", None), args.once)
    return plan_jobs(args, [job], numbering)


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
            job = call_job(args, numbering, text=text)
            label = f"op {op} pa {pa} {job.key}"
            if not args.hnl_safe:
                plan += [(net, [job], label) for _ in range(subsequences(args.dwell))]
                continue
            count, minimum = 0, subsequences(args.min_dwell)
            while True:  # hold this combination until the end of the next guaranteed cycle
                cycle, ssn, _ = P.subsequence_at(t)
                plan.append((net, [job], label))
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


def render(plan, args, sink, start_epoch, max_drain=100, clock=None, log=None):
    """Modulate a plan (any iterable of (network, jobs, label)) from start_epoch on.

    One pnc.Controller per channel keeps the message stream; when the plan ends with
    calls still going out (long messages), idle subsequences follow until they are done.
    clock(epoch) gives the local time the SSI carries (default: the computer's);
    log(text) receives the progress lines (default: print)."""
    clock = clock or datetime.datetime.fromtimestamp
    log = log or (lambda text: print(text, flush=True))
    mod = make_modulator(args)
    ctrls = {ch: pnc.Controller(P.Network(), ch, group_same_batch=getattr(args, "group_same_batch", False))
             for ch in args.channels}
    sent = {ch: set() for ch in args.channels}
    shown = 0
    index, net = 0, None

    def steps():
        nonlocal net
        for item in plan:
            net = item[0]
            yield item
        for _ in range(max_drain):
            if all(c.idle for c in ctrls.values()):
                return
            yield net, [], "finishing"

    for net_now, jobs, label in steps():
        t = start_epoch + index * P.SUBSEQUENCE_SECONDS
        cycle, ssn, _ = P.subsequence_at(t)
        local = clock(t)
        bits = []
        for ch, ctrl in ctrls.items():
            ctrl.net = net_now
            for job in jobs:
                if ctrl.pending(job.key) or (not job.repeat and job.key in sent[ch]):
                    continue
                call = job.build(ch)
                call.label = job.key
                ctrl.submit(call)
                sent[ch].add(job.key)
            bits.append(ctrl.build_subsequence(cycle, ssn, local))
            sent[ch] &= {job.key for job in jobs}  # forget calls that left the plan
        stamp = datetime.datetime.fromtimestamp(t).strftime("%H:%M:%S")
        log(f"[{stamp}] cycle {cycle:2d} ssn {ssn}  op {net_now.operator} pa {net_now.paging_area:2d}  {label}")
        first = ctrls[args.channels[0]]
        for event in first.events[shown:]:
            if event.text.startswith("warning") or args.verbose:
                log(f"           {event.text}")
        shown = len(first.events)
        chunks = mod.modulate_chunks(bits[0]) if len(bits) == 1 else mod.modulate_chunks(bits)
        for chunk in chunks:
            sink.write(chunk)
        index += 1
    return index


def run(planned, args):
    plan, numbering = planned
    if not args.hackrf and not args.out:
        print(f"dry run: {len(plan)} subsequences ({len(plan) * 12 / 60:.1f} min) on channel(s) "
              f"{channel_text(args.channels)}; add --hackrf or --out FILE to produce RF")
        for i, (net, pages, label) in enumerate(plan):
            if i == 0 or label != plan[i - 1][2]:
                at = datetime.datetime.fromtimestamp(args.start_epoch + i * 12).strftime("%H:%M:%S")
                print(f"  {at} (+{i * 12 / 60:5.1f} min): op {net.operator} pa {net.paging_area:2d}  {label}"
                      + (f"  {pages[0].text[:60]!r}" if pages else ""))
        end = datetime.datetime.fromtimestamp(args.start_epoch + len(plan) * 12).strftime("%H:%M:%S")
        print(f"  {end} end")
        return
    numbering.commit()  # numbers are used once something is produced
    start = args.start_epoch
    if args.out:
        sink = FileSink(args.out, args.format, args)
        try:
            count = render(plan, args, sink, start)
        finally:
            sink.close()
        print(f"wrote {args.out}: {count * 12} s at {args.sample_rate / 1e6:g} Msps, "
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


# --- serve: a live network that takes pages while it transmits -------------------------

def parse_request(line: str, args, numbering) -> Job:
    """'ADDRESS text' or a JSON object: {"address": "0x123456", "text": "hi", "category":
    "alpha|numeric|tone|data", "urgent": true, "alert": 3, "group": ["0x0ABCD6"],
    "long": false, "home": [2, 8, 3], "charset": 5, "number": 7, "no_number": false}"""
    line = line.strip()
    req = argparse.Namespace(**vars(args))
    req.numeric = req.tone = req.data = req.long = req.urgent = req.no_number = False
    req.group, req.home, req.charset, req.alert, req.once = None, None, None, 0, False
    req.lsb_chars, req.part_chars, req.repeat = False, 300, False
    if line.startswith("{"):
        data = json.loads(line)
        address = P.parse_address(data["address"])
        text = data.get("text", "")
        category = data.get("category", "alpha")
        if category not in P.CATEGORIES:
            raise ValueError(f"category must be one of {sorted(P.CATEGORIES)}")
        req.numeric, req.tone, req.data = category == "numeric", category == "tone", category == "data"
        req.urgent = bool(data.get("urgent", False))
        req.alert = int(data.get("alert", 0))
        req.long = bool(data.get("long", False))
        req.no_number = bool(data.get("no_number", False))
        req.group = [P.parse_address(a) for a in data.get("group", [])] or None
        req.home = tuple(data["home"]) if data.get("home") else None
        req.charset = data.get("charset")
        req.lsb_chars = bool(data.get("lsb_chars", False))
        req.part_chars = int(data.get("part_chars", 300))
        if "number" in data:
            numbering = Numbering(int(data["number"]))
    else:
        head, _, text = line.partition(" ")
        address = P.parse_address(head)
    return call_job(req, numbering, text=text, address=address)


def load_templates(path: str = None) -> T.Templates:
    """The message templates in path (default: the ones the web console saves), or the defaults if it doesn't exist."""
    path = path or USER_TEMPLATES
    return T.Templates.load(path if os.path.isfile(path) else T.DEFAULT_TEMPLATES)


def random_target(text: str) -> T.Target:
    """ADDRESS[:RATE] for --random, RATE in pages per hour."""
    address, _, rate = text.partition(":")
    try:
        target = T.Target(P.parse_address(address), float(rate) if rate else 6.0)
        target.validate()
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e))
    return target


def background_jobs(traffic: T.Traffic, first: int, now=None) -> list:
    """One subsequence of background pages as Jobs, each sent once; first numbers their keys."""
    return [Job(f"bg{first + i} {page.address:06X}", lambda ch, page=page: pnc.individual(page), page.text, False,
                (page.address,))
            for i, page in enumerate(traffic.pages(now=now))]


class Requests:
    """Pages arriving on stdin and/or a TCP port, parsed into Jobs; with --traffic and --random, simulated traffic
    around them."""

    def __init__(self, args):
        self.args = args
        self.queue = queue.Queue()
        self.lock = threading.Lock()
        self.numbering = Numbering()
        self.targets = list(getattr(args, "random", None) or [])
        self.mine = set(getattr(args, "mine", None) or []) | {t.address for t in self.targets}
        rate = getattr(args, "traffic", 0) or 0
        self.templates = load_templates(getattr(args, "templates", None)) if rate or self.targets else None
        self.traffic = T.Traffic(rate=rate, exclude=set(self.mine), templates=self.templates or T.Templates())
        self.traffic.validate()
        self.rng = random.Random()
        self.background = 0
        self.log = lambda text: print(text, flush=True)

    def add(self, line: str) -> str:
        if not line.strip() or line.lstrip().startswith("#"):
            return ""
        try:
            with self.lock:
                job = parse_request(line, self.args, self.numbering)
                self.numbering.commit()
                self.mine.update(job.addresses)
                self.traffic.exclude.update(job.addresses)  # background pages never wake a paged receiver
        except Exception as e:  # noqa: BLE001  (a bad request must not stop the server)
            return f"error: {e!r}" if not isinstance(e, ValueError) else f"error: {e}"
        self.queue.put(job)
        return f"queued {job.key}"

    def random_pages(self, now=None):
        """Queue this subsequence's random pages to the --random receivers, numbered like any other page."""
        for target in self.targets:
            for _ in range(target.due(self.rng)):
                try:
                    category, text, urgent = target.message(self.rng, self.templates, now)
                except ValueError as e:  # a template problem must not stop the transmitter
                    self.log(f"           random page to {target.address:06X} failed: {e}")
                    continue
                reply = self.add(json.dumps({"address": target.address, "text": text, "category": category,
                                             "urgent": urgent}))
                self.log(f"           random page: {reply}" + (f": {text}" if text else ""))

    def background_jobs(self, now=None) -> list:
        with self.lock:
            jobs = background_jobs(self.traffic, self.background + 1, now) if self.traffic.rate else []
            self.background += len(jobs)
        return jobs

    def describe(self) -> str:
        parts = []
        if self.traffic.rate:
            parts.append(f"background traffic {self.traffic.rate:g} pages/min")
        if self.targets:
            parts.append("random pages to " + ", ".join(f"{t.address:06X} ({t.rate:g}/h)" for t in self.targets))
        return "; ".join(parts)

    def read_stdin(self):
        for line in sys.stdin:
            reply = self.add(line)
            if reply:
                print(f"           {reply}", flush=True)

    def listen(self, port: int):
        requests = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                for raw in self.rfile:
                    reply = requests.add(raw.decode("utf-8", "replace"))
                    if reply:
                        self.wfile.write((reply + "\n").encode())

        server = socketserver.ThreadingTCPServer(("127.0.0.1", port), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(f"listening on 127.0.0.1:{port} (one page per line: 'ADDRESS text' or JSON)")

    def plan(self):
        net = network_from(self.args)
        for _ in range(subsequences(self.args.lead) if self.args.lead > 0 else 0):
            background = self.background_jobs()
            yield net, background, "idle" + (f"  + {len(background)} background" if background else "")
        active = []  # [job, subsequences left]
        limit = subsequences(self.args.duration) if self.args.duration else None
        count = 0
        while limit is None or count < limit:
            count += 1
            self.random_pages(datetime.datetime.now())
            while not self.queue.empty():
                active.append([self.queue.get(), max(1, self.args.repeats)])
            jobs = [j for j, _ in active]
            background = self.background_jobs(datetime.datetime.now())
            label = ", ".join(j.key for j in jobs) or "idle"
            yield net, jobs + background, label + (f"  + {len(background)} background" if background else "")
            for item in active:
                item[1] -= 1
            active = [item for item in active if item[1] > 0]


def cmd_serve(args):
    if not args.hackrf and not args.out:
        raise SystemExit("serve needs --hackrf (or --out FILE with --duration, for testing)")
    if args.out and not args.duration:
        raise SystemExit("with --out, give --duration")
    try:
        requests = Requests(args)
    except (OSError, ValueError) as e:  # --traffic out of range, a bad templates file
        raise SystemExit(f"serve: {e}")
    if requests.describe():
        print(requests.describe())
    if args.listen:
        requests.listen(args.listen)
    if not args.no_stdin:
        threading.Thread(target=requests.read_stdin, daemon=True).start()
        print("type pages as 'ADDRESS text' (or JSON), one per line")
    start = args.start_epoch
    if args.out:
        sink = FileSink(args.out, args.format, args)
        try:
            count = render(requests.plan(), args, sink, start)
        finally:
            sink.close()
        print(f"wrote {args.out}: {count * 12} s")
        return
    print(f"TX channel(s) {channel_text(args.channels)}, HackRF centre {centre_frequency(args) / 1e6:.6f} MHz, "
          f"gain {args.tx_gain} dB, amp {'ON' if args.amp else 'off'}; Ctrl-C to stop")
    sink = HackRFSink(args)
    try:
        sink.zeros(int((start - time.time()) * args.sample_rate))
        render(requests.plan(), args, sink, start)
    except (BrokenPipeError, KeyboardInterrupt) as e:
        print(f"stopped: {e}" if str(e) else "stopped")
    finally:
        sink.close(False)


# --- commands -----------------------------------------------------------------------

def channel_text(channels) -> str:
    return "1-16 (all)" if channels == list(range(1, 17)) else ",".join(map(str, channels))


def cmd_info(args):
    a = args.address
    ia, batch = a >> 4, a & 0xF
    print(f"local address   0x{a:06X} = {a} ({a:022b})")
    print(f"NEC TOKYO HEX   {a << 2:06X} (the local address x 4, as NEC's programming software can show it)")
    print(f"initial address {ia} (0x{ia:05X})")
    print(f"batch           {P.BATCH_LETTERS[batch]} ({batch})")
    print(f"RIC (35 bits)   {P.ric_bits(args.zone, args.country, args.operator, a)}  (zone, country, operator, "
          "initial address, batch)")
    for ch in args.channels:
        slot = P.slot_of_batch(ch, batch)
        print(f"channel {ch:2d}      {P.channel_frequency(ch) / 1e6:.4f} MHz, batch {P.BATCH_LETTERS[batch]} "
              f"in slot {slot:2d}, {P.slot_offset_seconds(slot):7.4f} s into each 12 s subsequence")
    print(f"always awake in minutes {guaranteed_cycles(a)} of each hour (any HNL/ENL battery saving)")
    room = P.max_message_codewords(P.slot_of_batch(args.channels[0], batch)) - 2
    print(f"one batch holds {room * 18 // 7 - 1} alphanumeric characters; longer messages continue into the "
          f"next batches (up to {P.MAX_CHARS['alpha']})")
    print(f"network         zone {args.zone}, country {args.country:02d}, operator {args.operator}, PA {args.pa}, FSI {args.fsi}")


def address_arg(text: str) -> int:
    """--address: a local address (0x318E40, 3247680) or NEC's TOKYO HEX (nec-C63900)."""
    try:
        return P.parse_address(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e))


def address_list(text: str) -> list:
    return [address_arg(a) for a in text.split(",") if a]


def home_network(text: str) -> tuple:
    parts = tuple(int(x, 0) for x in text.split(","))
    if len(parts) != 3:
        raise argparse.ArgumentTypeError("give ZONE,COUNTRY,OPERATOR, e.g. 2,8,3")
    P.opid(*parts)
    return parts


def network_version(text: str) -> tuple:
    """'2.1' or '02.01' -> (2, 1): the I1 version an edition 2 network sends in SSIT 0010."""
    main, dot, sub = text.partition(".")
    try:
        version = (int(main), int(sub)) if dot else None
    except ValueError:
        version = None
    if version is None or not all(0 <= v < 128 for v in version):
        raise argparse.ArgumentTypeError("MAIN.SUB, each 0-127, e.g. 2.1")
    return version


def add_common(p, address=True):
    if address:
        p.add_argument("--address", type=address_arg, required=True,
                       help="22-bit local address, e.g. 0x123456 or 1193046, or NEC's TOKYO HEX (x 4): nec-48D158")
    p.add_argument("-v", "--verbose", action="store_true", help="print every scheduling event")
    g = p.add_argument_group("network")
    g.add_argument("--zone", type=int, default=2, help="E.212 zone digit (France: 2)")
    g.add_argument("--country", type=int, default=8, help="E.212 country digits (France: 08)")
    g.add_argument("--operator", type=int, default=3,
                   help="3-bit operator code (default 3: what Kobby/Infomobile programmed into a read-out pager)")
    g.add_argument("--pa", type=int, default=0, help="paging area code 0-63")
    g.add_argument("--fsi", type=int, default=30, help="frequency subset indicator (30: every FSN)")
    g.add_argument("--channel", default="1",
                   help="ERMES channel(s): 1-16 (1 = 169.425 MHz), a list like 1,8 or 'all' for the 16 at once")
    g.add_argument("--network-version", type=network_version, metavar="MAIN.SUB",
                   help="(ed.2) run an edition 2 network (ETS 300 133-4, 1997) with this I1 version, e.g. 2.1: "
                        "allows the options marked (ed.2). Default: an edition 1 network (1992), which older "
                        "pagers were built to")
    g.add_argument("--ssi", choices=("spec", "time"), default="time",
                   help="supplementary info: 'time' (default) sends zone/clock and date by turns, one type per "
                        "subsequence, as real networks did; (ed.2) 'spec' cycles all 13 types, the network "
                        "version among them")
    g.add_argument("--eti", action="store_true", help="set the external traffic indicator in every batch "
                   "(it is set automatically in batches that address a roaming receiver)")
    g.add_argument("--bai", action="store_true", help="set the border area indicator")
    g.add_argument("--group-same-batch", action="store_true",
                   help="group calls: each member's pointer in the batch of its initial address (ETS 300 133-5 "
                        "Fig.16). Default: in a later batch, as ETS 300 133-4 10.3 has the member search "
                        "\"in subsequent batches\"")


def add_message(p, default_text):
    g = p.add_argument_group("message")
    g.add_argument("--text", default=default_text)
    g.add_argument("--numeric", action="store_true", help="numeric message (0-9 / space U - . %%)")
    g.add_argument("--tone", action="store_true", help="tone-only call")
    g.add_argument("--urgent", action="store_true")
    g.add_argument("--alert", type=int, default=0, help="alert type 0-7")
    g.add_argument("--number", type=int, help="force the message number (default: auto 1..31 per address)")
    g.add_argument("--lsb-chars", action="store_true", help="send each 7-bit character LSB first")
    g.add_argument("--data", action="store_true", help="transparent data: --text is a string of 0/1 bits")
    g.add_argument("--no-number", action="store_true", help="(ed.2) message number 0 (numbering deactivated)")
    g.add_argument("--long", action="store_true",
                   help="use the long-message procedure: parts with a link counter, one per subsequence "
                        "(default: one message that continues across batches). Edition 1: AIT 001 in every "
                        "part; (ed.2) the first part AIT 000")
    g.add_argument("--part-chars", type=int, default=300, help="with --long: characters per part")
    g.add_argument("--group", type=address_list,
                   help="group call: --address plus these addresses (comma separated) get the text once, "
                        "through a common temporary address")
    g.add_argument("--home", type=home_network,
                   help="the receiver is roaming: its home network ZONE,COUNTRY,OPERATOR (sets the external bit)")
    g.add_argument("--charset", type=int,
                   help="(ed.2) alphanumeric text in an additional character set, sent with its indicator in "
                        "the AIF: 5 = Cyrillic (ETS 300 133-2 table B.13, Ukrainian letters included), "
                        "0 = the basic set with the indication")
    g.add_argument("--once", action="store_true", help="send the call once instead of every subsequence")
    g.add_argument("--repeat", action="store_true",
                   help="repeat the call every subsequence even when it is longer than one batch")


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


def add_traffic(p, traffic=0, saved=False):
    """Simulated traffic options, shared by serve and kobby_web.py. saved: the console also writes --templates."""
    g = p.add_argument_group("simulated traffic")
    g.add_argument("--traffic", type=float, default=traffic, metavar="PER_MINUTE",
                   help=f"background pages to made-up receivers, per minute (default {traffic:g}, up to "
                        f"{T.Traffic.MAX_RATE:g}), so the channel looks like a busy network")
    g.add_argument("--random", type=random_target, action="append", metavar="ADDRESS[:RATE]",
                   help="send random pages to this receiver, RATE per hour (default 6, up to "
                        f"{T.Target.MAX_RATE:g}), as if people were paging it; repeat for several receivers")
    g.add_argument("--mine", type=address_list, default=[], metavar="ADDRESSES",
                   help="your receivers, comma separated: background pages never wake them (the --random "
                        "receivers and every address you page are added)")
    g.add_argument("--templates", metavar="FILE",
                   help="what random pages say (default ~/.config/kobby-ng/templates.txt, which the web console "
                        "saves, else ermes/templates.txt)" + (
                            "; read at start, written when you save from the console" if saved else ""))


def parser() -> argparse.ArgumentParser:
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

    p = sub.add_parser("serve", help="keep transmitting and send pages typed on stdin or sent to a TCP port")
    add_common(p, address=False)
    add_radio(p)
    p.add_argument("--listen", type=int, help="also take pages on this TCP port (127.0.0.1)")
    p.add_argument("--no-stdin", action="store_true")
    p.add_argument("--repeats", type=int, default=1, help="send each page in this many subsequences (default 1; "
                   "copies carry the same number, so the pager shows the page once; raise it if pages get lost)")
    p.add_argument("--lead", type=float, default=24, help="seconds of network-only signal before taking pages")
    p.add_argument("--duration", type=float, help="stop after this many seconds (needed with --out)")
    add_traffic(p, traffic=0)
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("remote", help="over-the-air programming of receiver parameters (ETS 300 133-4 10.7)")
    add_common(p)
    add_radio(p)
    p.add_argument("what", choices=sorted(pnc.REMOTE_AIN), help="address: an extra initial address; paging_area; "
                   "operator (associated OPID); home_ss/away_ss: subsequence mask + HNL/ENL")
    p.add_argument("--function", choices=sorted(pnc.REMOTE_F), default="add",
                   help="add (replace for home_ss/away_ss), remove, or default (restore)")
    p.add_argument("--ia", type=int_auto, default=0, help="for 'address': the 18-bit initial address")
    p.add_argument("--set-pa", type=int, default=0, help="for 'paging_area': 0-63")
    p.add_argument("--set-operator", type=int, default=0, help="operator code sent with address/paging_area/operator")
    p.add_argument("--sm", type=lambda t: int(t, 0), default=0b11111, help="subsequence mask, e.g. 0b11111")
    p.add_argument("--nl", type=int, default=0, help="HNL or ENL 0-5")
    p.add_argument("--home", type=home_network)
    p.add_argument("--number", type=int)
    p.add_argument("--once", action="store_true")
    p.add_argument("--duration", type=float, default=72)
    p.add_argument("--lead", type=float, default=24)
    p.add_argument("--confirm", action="store_true", help="required to transmit: this changes the pager's memory")
    p.set_defaults(func=lambda a: run(plan_remote(a), a))

    p = sub.add_parser("latest-number", help="send the latest message number, so the pager can report a missed call")
    add_common(p)
    add_radio(p)
    p.add_argument("--number", type=int, help="default: the last number this tool sent to the address")
    p.add_argument("--home", type=home_network)
    p.add_argument("--once", action="store_true")
    p.add_argument("--duration", type=float, default=36)
    p.add_argument("--lead", type=float, default=24)
    p.set_defaults(func=lambda a: run(plan_latest_number(a), a))
    return ap


def main():
    ap = parser()
    args = ap.parse_args()
    if args.cmd == "remote" and (args.hackrf or args.out) and not args.confirm:
        ap.error("remote programming changes what the pager stores; add --confirm to transmit")
    finish_args(ap, args)
    args.func(args)


def finish_args(ap, args):
    """Checks and derived values shared by every command (and kobby_web.py)."""
    if getattr(args, "group", None) and getattr(args, "long", False):
        ap.error("choose --group or --long")
    try:
        args.channels = parse_channels(args.channel)
    except ValueError as e:
        ap.error(f"--channel: {e}")
    if hasattr(args, "zone"):
        try:
            net = network_from(args)
        except ValueError as e:
            ap.error(str(e))
        if net.edition == 2:
            print(f"edition 2 network (ETS 300 133-4, 1997), I1 version {net.ivr1[0]:02d}.{net.ivr1[1]:02d}: "
                  "edition 1 receivers may not understand the options marked (ed.2)")
    if hasattr(args, "text") and getattr(args, "address", None) is not None:
        try:  # the message options, checked before anything goes on air
            page_from(args, args.address, args.text, 1 if args.number is None else args.number)
        except ValueError as e:
            ap.error(str(e))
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
    if sum(bool(getattr(args, k, False)) for k in ("numeric", "tone", "data")) > 1:
        ap.error("choose one of --numeric, --tone, --data")


if __name__ == "__main__":
    main()
