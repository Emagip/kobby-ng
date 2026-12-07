#!/usr/bin/env python3
"""Web console: a live ERMES network you control from a browser or a JSON API.

The network transmits continuously, like a real one:
- background traffic (random pages to made-up receivers);
- your pages, group calls and long messages;
- over-the-air programming;
- system information you can change while on air (operator, paging area, FSI, SSI types and fields, the date and
  hour the pagers are given).

    tools/kobby_web.py --mine 0x123456                  # simulation: no radio, try the console
    tools/kobby_web.py --mine 0x123456 --hackrf         # on air, at minimum power
    then open http://127.0.0.1:8073/

--mine lists your own receivers: background traffic never wakes them. Every address you page is added too.
--random ADDRESS[:RATE] sends random pages to one of them, RATE per hour, like people paging it.
What random pages say comes from message templates (ermes/templates.txt, editable in the console).

The API takes and returns JSON (see docs/TOOLS.md):
    GET  /api/status   /api/log?since=ID   /api/history   /api/templates   /api/templates/default
    POST /api/page     /api/remote   /api/latest   /api/network   /api/traffic   /api/random
         /api/templates   /api/templates/preview
    curl -s -H 'Content-Type: application/json' -d '{"address": "0x123456", "text": "hi"}' \\
         http://127.0.0.1:8073/api/page

It listens on 127.0.0.1 only, unless --host says otherwise; then every request needs the token it prints.
"""

import argparse
import collections
import dataclasses
import datetime
import http.server
import ipaddress
import json
import os
import queue
import random
import secrets
import sys
import threading
import time
import urllib.parse
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import kobby_tx as TX  # noqa: E402
from ermes import pnc, protocol as P, traffic as T  # noqa: E402

PAGE = os.path.join(HERE, "web", "index.html")
USER_TEMPLATES = os.path.expanduser("~/.config/kobby-ng/templates.txt")
SSIT_NAMES = {0: "zone / hour / day", 1: "weekday / month / year", 2: "I1 version"}


def number(value, name="value") -> int:
    """An integer from JSON: a number, or a string like '0x123456', '42' or '0b11111'."""
    if isinstance(value, bool):
        raise ValueError(f"{name}: expected a number")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip():
        return int(value.strip(), 0)
    raise ValueError(f"{name}: expected a number, got {value!r}")


def home_of(value):
    if not value:
        return None
    parts = [number(x, "home") for x in (value.split(",") if isinstance(value, str) else value)]
    if len(parts) != 3:
        raise ValueError("home: ZONE,COUNTRY,OPERATOR")
    P.opid(*parts)
    return tuple(parts)


def random_target(text: str) -> T.Target:
    """ADDRESS[:RATE] for --random, RATE in pages per hour."""
    address, _, rate = text.partition(":")
    target = T.Target(TX.int_auto(address), float(rate) if rate else 6.0)
    try:
        target.validate()
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e))
    return target


def target_of(data: dict) -> T.Target:
    target = T.Target(number(data.get("address"), "address"), float(data.get("rate", 6)),
                      {k: float(v) for k, v in (data.get("mix") or {"numeric": 1, "alpha": 3}).items()},
                      float(data.get("urgent_share", 0)), bool(data.get("enabled", True)))
    target.validate()
    return target


class NullSink:
    """No radio: throw the samples away, at the pace a radio would take them."""

    def __init__(self, args):
        self.rate = args.sample_rate
        self.ahead = args.buffer_seconds
        self.start = time.time()
        self.samples = 0

    def zeros(self, count):
        self.samples += max(0, count)

    def write(self, iq):
        self.samples += len(iq)
        wait = self.start + self.samples / self.rate - self.ahead - time.time()
        if wait > 0:
            time.sleep(wait)

    def close(self, drain=True):
        pass


class Station:
    """Everything the web console can change, and the plan the transmitter reads it from."""

    def __init__(self, args):
        self.args = args
        self.lock = threading.RLock()
        self.net = TX.network_from(args)
        self.clock_hours = 0
        self.templates_path = args.templates or USER_TEMPLATES
        # the file saved to if it exists yet, else the defaults (a new --templates file is created on saving)
        source = self.templates_path if os.path.isfile(self.templates_path) else T.DEFAULT_TEMPLATES
        self.templates = T.Templates.load(source)
        self.targets = list(args.random or [])
        self.target_rng = random.Random()
        self.mine = set(args.mine or []) | {t.address for t in self.targets}
        self.traffic = T.Traffic(rate=args.traffic, exclude=set(self.mine), templates=self.templates)
        self.traffic.validate()
        self.repeats = self._repeats(args.repeats)
        self.numbering = TX.Numbering()
        self.persist = bool(args.hackrf)  # message numbers are only saved when they go on air
        self.incoming = queue.Queue()
        self.active = []  # [job, subsequences left, history entry]
        self.logs = collections.deque(maxlen=2000)
        self.log_id = 0
        self.history = collections.deque(maxlen=200)
        self.background = 0
        self.prepared = None  # the last subsequence handed to the modulator
        self.stop = threading.Event()
        self.echo = True  # also print the log on the console

    # --- log and time -------------------------------------------------------------

    def log(self, text: str):
        with self.lock:
            self.log_id += 1
            self.logs.append({"id": self.log_id, "time": time.time(), "text": text})
        if self.echo:
            print(text, flush=True)

    def local_time(self, epoch: float) -> datetime.datetime:
        """What the SSI tells the pagers: the computer's local time, moved by whole hours.
        Minutes come from the cycle number, so they always follow the real clock."""
        return datetime.datetime.fromtimestamp(epoch) + datetime.timedelta(hours=self.clock_hours)

    # --- requests -------------------------------------------------------------------

    @staticmethod
    def _repeats(value) -> int:
        repeats = number(value, "repeats")
        if not 1 <= repeats <= 50:
            raise ValueError("repeats: 1..50")
        return repeats

    def set_repeats(self, data: dict) -> dict:
        """How many subsequences each page is sent in when a request doesn't say: pages and programming from the
        console or the API, and the random pages to your receivers. Background pages are always sent once."""
        repeats = self._repeats(data.get("repeats"))
        with self.lock:
            self.repeats = repeats
        self.log(f"           repeats: each page sent in {repeats} subsequence{'s' if repeats > 1 else ''}")
        return {"repeats": repeats}

    def _queue(self, job, kind, addresses, repeats, detail=""):
        repeats = self._repeats(repeats)
        entry = {"time": time.time(), "kind": kind, "key": job.key, "text": job.text[:200], "detail": detail,
                 "status": "queued"}
        with self.lock:
            if self.persist:
                self.numbering.commit()
            self.mine.update(addresses)
            self.traffic.exclude.update(addresses)
            self.history.appendleft(entry)
        self.incoming.put([job, repeats, entry])
        self.log(f"           queued {kind}: {job.key}")
        return {"queued": job.key, "repeats": repeats}

    def page(self, data: dict, kind: str = None) -> dict:
        data = dict(data)
        address = number(data.get("address"), "address")
        if not 0 <= address <= 0x3FFFFF:
            raise ValueError("address: 22 bits, 0..0x3FFFFF")
        data["address"] = address
        group = [number(a, "group") for a in data.get("group") or []]
        data["group"] = group
        if data.get("home"):
            data["home"] = list(home_of(data["home"]))
        if data.get("charset") in ("", None):
            data.pop("charset", None)
        else:
            data["charset"] = number(data["charset"], "charset")
        if data.get("number") in ("", None):
            data.pop("number", None)
        if group and data.get("long"):
            raise ValueError("choose a group call or the long-message procedure")
        with self.lock:
            job = TX.parse_request(json.dumps(data), self.args, self.numbering)
        kind = kind or ("group call" if group else "long message" if data.get("long") else "page")
        return self._queue(job, kind, [address] + group, data.get("repeats", self.repeats))

    def remote(self, data: dict) -> dict:
        if data.get("confirm") is not True:
            raise ValueError("remote programming changes what the pager stores: send \"confirm\": true")
        address = number(data.get("address"), "address")
        values = {k: number(data[k], k) for k in ("ia", "set_pa", "set_operator", "sm", "nl", "zone", "country")
                  if data.get(k) not in (None, "")}
        values.setdefault("zone", self.net.zone)
        values.setdefault("country", self.net.country)
        with self.lock:
            n = number(data["number"], "number") if data.get("number") not in (None, "") \
                else self.numbering.next(address)
            job = TX.remote_job(address, n, data.get("what", ""), data.get("function", "add"),
                                home_of(data.get("home")), **values)
        return self._queue(job, "remote", [address], data.get("repeats", self.repeats), job.text)

    def latest(self, data: dict) -> dict:
        address = number(data.get("address"), "address")
        with self.lock:
            n = number(data["number"], "number") if data.get("number") not in (None, "") \
                else self.numbering.state.get(f"{address:06X}", 1)
            job = TX.latest_number_job(address, n, home_of(data.get("home")))
        return self._queue(job, "latest number", [address], data.get("repeats", self.repeats))

    def set_network(self, data: dict) -> dict:
        changes = {}
        for key, attr in (("zone", "zone"), ("country", "country"), ("operator", "operator"),
                          ("pa", "paging_area"), ("fsi", "fsi"), ("eti", "eti"), ("bai", "bai")):
            if key in data:
                changes[attr] = int(number(data[key], key)) if not isinstance(data[key], bool) else int(data[key])
        if "ssi_mode" in data:
            mode = data["ssi_mode"]
            if mode == "custom":
                types = data.get("ssi_types") or []
                types = [number(t, "ssi_types") for t in (types.split(",") if isinstance(types, str) else types)]
                if not types:
                    raise ValueError("custom SSI: give the SSIT values to rotate through, e.g. 0,1,2")
                changes.update(ssi_mode="spec", ssi_types=tuple(types))
            else:
                changes.update(ssi_mode=mode, ssi_types=())
        if "ssi_fields" in data:
            changes["ssi_fields"] = {number(k, "SSIT"): number(v, "SSI field")
                                     for k, v in (data["ssi_fields"] or {}).items() if v not in (None, "")}
        if "ivr1" in data:
            main, sub = data["ivr1"] if not isinstance(data["ivr1"], str) else data["ivr1"].split(".")
            changes["ivr1"] = (number(main, "ivr1"), number(sub, "ivr1"))
        clock = None
        if data.get("clock_reset"):
            clock = 0
        elif data.get("clock_set"):
            # whole hours between the hour wanted and the hour now: the minutes stay real
            wanted = datetime.datetime.fromisoformat(data["clock_set"]).replace(minute=0, second=0, microsecond=0)
            hour_now = datetime.datetime.now().replace(minute=0, second=0, microsecond=0)
            clock = round((wanted - hour_now).total_seconds() / 3600)
        elif "clock_hours" in data:
            clock = number(data["clock_hours"], "clock_hours")
        if clock is not None and abs(clock) > 24 * 366 * 40:
            raise ValueError("clock: within 40 years of now")
        new = dataclasses.replace(self.net, **changes)
        new.validate()
        with self.lock:
            self.net = new
            if clock is not None:
                self.clock_hours = clock
        self.log(f"           network: {self.describe_network()}")
        return self.network_status()

    def set_traffic(self, data: dict) -> dict:
        with self.lock:
            old = self.traffic
            new = T.Traffic(rate=float(data.get("rate", old.rate)),
                            mix={k: float(v) for k, v in (data.get("mix") or old.mix).items()},
                            urgent_share=float(data.get("urgent_share", old.urgent_share)),
                            exclude=set(old.exclude), templates=self.templates)
            if "exclude" in data:
                new.exclude = {number(a, "exclude") for a in data["exclude"]} | self.mine
            new.validate()
            new.rng, new.numbers = old.rng, old.numbers
            self.traffic = new
        self.log(f"           traffic: {new.rate:g} pages/min, mix {new.mix}")
        return self.traffic_status()

    def set_random(self, data: dict) -> dict:
        targets = [target_of(t) for t in data.get("targets") or []]
        with self.lock:
            self.targets = targets
            addresses = {t.address for t in targets}
            self.mine |= addresses
            self.traffic.exclude |= addresses
        on = [f"{t.address:06X} {t.rate:g}/h" for t in targets if t.enabled and t.rate > 0]
        self.log(f"           random pages: {', '.join(on) or 'off'}")
        return {"targets": [t.as_dict() for t in targets]}

    def templates_info(self) -> dict:
        return {"text": self.templates.text, "path": self.templates_path, "default_path": T.DEFAULT_TEMPLATES,
                "counts": {c: len(v) for c, v in self.templates.lines.items()}, "placeholders": T.PLACEHOLDERS}

    def set_templates(self, data: dict) -> dict:
        templates = T.Templates.parse(str(data.get("text", "")))  # raises with the line at fault
        if data.get("save"):
            os.makedirs(os.path.dirname(self.templates_path), exist_ok=True)
            with open(self.templates_path, "w", encoding="utf-8") as f:
                f.write(templates.text if templates.text.endswith("\n") else templates.text + "\n")
        with self.lock:
            self.templates = templates
            self.traffic.templates = templates
        counts = ", ".join(f"{len(v)} {c}" for c, v in templates.lines.items())
        self.log(f"           templates: {counts}" + (f", saved to {self.templates_path}" if data.get("save") else ""))
        return self.templates_info()

    def preview_templates(self, data: dict) -> dict:
        templates = T.Templates.parse(data["text"]) if data.get("text") is not None else self.templates
        count = max(1, min(number(data.get("count", 12), "count"), 100))
        mix = {c: len(v) for c, v in templates.lines.items()}
        rng = random.Random()
        now = self.local_time(time.time())
        samples = []
        for _ in range(count):
            category = T._category(rng, mix, templates)
            samples.append({"category": category, "text": templates.message(category, rng, now)})
        return {"samples": samples, "counts": mix}

    # --- status ---------------------------------------------------------------------

    def describe_network(self) -> str:
        n = self.net
        ssi = f"custom {list(n.ssi_types)}" if n.ssi_types else n.ssi_mode
        extra = f", SSI fields {self._fields_hex()}" if n.ssi_fields else ""
        clock = f", clock {self.clock_hours:+d} h" if self.clock_hours else ""
        return (f"zone {n.zone} country {n.country:02d} op {n.operator} PA {n.paging_area} FSI {n.fsi} "
                f"ETI {n.eti} BAI {n.bai}, SSI {ssi}, I1 {n.ivr1[0]}.{n.ivr1[1]}{extra}{clock}")

    def _fields_hex(self) -> dict:
        return {str(k): f"0x{v:04X}" for k, v in sorted(self.net.ssi_fields.items())}

    def network_status(self) -> dict:
        n = self.net
        now = time.time()
        local = self.local_time(now)
        types = list(n.ssi_types) if n.ssi_types else ([0, 1] if n.ssi_mode == "time" else list(range(13)))
        preview = []
        for t in sorted(set(types)):
            word = P.supplementary_information(n, t, local)
            preview.append({"ssit": t, "field": f"0x{word & 0x3FFF:04X}",
                            "meaning": "fixed (override)" if t in n.ssi_fields else SSIT_NAMES.get(t, "reserved: zero")})
        return {"zone": n.zone, "country": n.country, "operator": n.operator, "pa": n.paging_area, "fsi": n.fsi,
                "eti": n.eti, "bai": n.bai, "ssi_mode": "custom" if n.ssi_types else n.ssi_mode,
                "ssi_types": list(n.ssi_types), "ssi_fields": self._fields_hex(), "ivr1": list(n.ivr1),
                "clock_hours": self.clock_hours, "pager_time": local.strftime("%Y-%m-%d %H:%M"),
                "ssi_preview": preview, "summary": self.describe_network()}

    def traffic_status(self) -> dict:
        t = self.traffic
        return {"rate": t.rate, "mix": t.mix, "urgent_share": t.urgent_share,
                "exclude": sorted(f"{a:06X}" for a in t.exclude), "sent": self.background}

    def status(self) -> dict:
        args = self.args
        now = time.time()
        cycle, ssn, _ = P.subsequence_at(now)
        with self.lock:
            return {
                "mode": "hackrf" if args.hackrf else "file" if args.out else "simulation",
                "channels": args.channels,
                "frequencies_mhz": [round(P.channel_frequency(c) / 1e6, 4) for c in args.channels],
                "tx_gain": args.tx_gain, "amp": args.amp,
                "time": now, "cycle": cycle, "ssn": ssn,
                "prepared": self.prepared,
                "network": self.network_status(),
                "traffic": self.traffic_status(),
                "mine": sorted(f"{a:06X}" for a in self.mine),
                "targets": [t.as_dict() for t in self.targets],
                "templates": {"path": self.templates_path,
                              "counts": {c: len(v) for c, v in self.templates.lines.items()}},
                "active": [{"key": j.key, "left": left} for j, left, _ in self.active],
                "numbers": {k: v for k, v in self.numbering.state.items() if not k.startswith("_")},
                "repeats": self.repeats,
                "remote_items": sorted(pnc.REMOTE_AIN), "remote_functions": sorted(pnc.REMOTE_F),
            }

    # --- the plan the transmitter reads ---------------------------------------------

    def _random_pages(self, now):
        """Queue this subsequence's random pages to the chosen receivers, numbered like any other page."""
        with self.lock:
            targets = list(self.targets)
        for target in targets:
            for _ in range(target.due(self.target_rng)):
                try:
                    category, text, urgent = target.message(self.target_rng, self.templates, now)
                    self.page({"address": target.address, "text": text, "category": category, "urgent": urgent},
                              kind="random page")
                except ValueError as e:  # a random page must never stop the transmitter
                    self.log(f"           random page to {target.address:06X} failed: {e}")

    def plan(self, start_epoch: float):
        limit = TX.subsequences(self.args.duration) if self.args.duration else None
        index = 0
        while not self.stop.is_set() and (limit is None or index < limit):
            when = start_epoch + index * P.SUBSEQUENCE_SECONDS
            self._random_pages(self.local_time(when))
            with self.lock:
                while not self.incoming.empty():
                    item = self.incoming.get()
                    item[2]["status"] = "on air"
                    self.active.append(item)
                jobs = [job for job, _, _ in self.active]
                background = []
                for page in self.traffic.pages(now=self.local_time(when)):
                    self.background += 1
                    background.append(TX.Job(f"bg{self.background} {page.address:06X}",
                                             lambda ch, page=page: pnc.individual(page), page.text, False))
                label = ", ".join(j.key for j in jobs) or "idle"
                if background:
                    label += f"  + {len(background)} background"
                net = self.net
                cycle, ssn, _ = P.subsequence_at(start_epoch + index * P.SUBSEQUENCE_SECONDS)
                self.prepared = {"time": start_epoch + index * P.SUBSEQUENCE_SECONDS, "cycle": cycle, "ssn": ssn,
                                 "label": label}
            yield net, jobs + background, label
            with self.lock:
                for item in self.active:
                    item[1] -= 1
                    if item[1] <= 0:
                        item[2]["status"] = "sent"
                self.active = [item for item in self.active if item[1] > 0]
            index += 1


# --- HTTP -----------------------------------------------------------------------------

def make_handler(station: Station, token: str, allowed_hosts: set):
    routes = {"/api/page": station.page, "/api/remote": station.remote, "/api/latest": station.latest,
              "/api/network": station.set_network, "/api/traffic": station.set_traffic,
              "/api/random": station.set_random, "/api/repeats": station.set_repeats,
              "/api/templates": station.set_templates,
              "/api/templates/preview": station.preview_templates}

    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = "kobby-web"

        def log_message(self, fmt, *a):  # keep the console for the transmitter
            pass

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _allowed(self, url) -> bool:
            if token:
                given = self.headers.get("X-Kobby-Token") or urllib.parse.parse_qs(url.query).get("token", [""])[0]
                if not secrets.compare_digest(given, token):
                    self._send(403, {"error": "missing or wrong token"})
                    return False
            elif self.headers.get("Host", "") not in allowed_hosts:  # DNS rebinding
                self._send(403, {"error": "unexpected Host header"})
                return False
            return True

        def do_GET(self):
            url = urllib.parse.urlparse(self.path)
            if url.path in ("/", "/index.html"):
                with open(PAGE, "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if not self._allowed(url):
                return
            if url.path == "/api/status":
                return self._send(200, station.status())
            if url.path == "/api/log":
                since = int(urllib.parse.parse_qs(url.query).get("since", ["0"])[0] or 0)
                with station.lock:
                    lines = [line for line in station.logs if line["id"] > since]
                return self._send(200, {"lines": lines[-500:]})
            if url.path == "/api/history":
                with station.lock:
                    return self._send(200, {"history": list(station.history)})
            if url.path == "/api/templates":
                return self._send(200, station.templates_info())
            if url.path == "/api/templates/default":
                with open(T.DEFAULT_TEMPLATES, encoding="utf-8") as f:
                    return self._send(200, {"text": f.read(), "path": T.DEFAULT_TEMPLATES})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            url = urllib.parse.urlparse(self.path)
            if not self._allowed(url):
                return
            # A JSON content type forces a CORS preflight, which this server never grants,
            # so another web site open in the browser can't make it transmit.
            if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                return self._send(415, {"error": "send Content-Type: application/json"})
            origin = self.headers.get("Origin")
            if origin and urllib.parse.urlparse(origin).netloc != self.headers.get("Host"):
                return self._send(403, {"error": "cross-origin request refused"})
            handler = routes.get(url.path)
            if not handler:
                return self._send(404, {"error": "not found"})
            try:
                length = int(self.headers.get("Content-Length", 0))
                data = json.loads(self.rfile.read(min(length, 1 << 20)) or b"{}")
                if not isinstance(data, dict):
                    raise ValueError("send a JSON object")
                self._send(200, handler(data))
            except (ValueError, KeyError, TypeError) as e:
                self._send(400, {"error": str(e)})
            except Exception as e:  # noqa: BLE001  (a bad request must not stop the transmitter)
                self._send(500, {"error": repr(e)})

    return Handler


def serve_http(station, host, port, token):
    """Start the HTTP server in a thread; port 0 picks a free one. Returns (server, url)."""
    try:
        loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:  # a host name
        loopback = False
    if not loopback and not token:
        token = secrets.token_urlsafe(12)
    allowed = set()
    server = http.server.ThreadingHTTPServer((host, port), make_handler(station, token, allowed))
    port = server.server_address[1]
    allowed.update({f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}", f"{host}:{port}"})
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://{'127.0.0.1' if loopback else host}:{port}/" + (f"?token={token}" if token else "")
    return server, url


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    TX.add_common(ap, address=False)
    TX.add_radio(ap)
    g = ap.add_argument_group("console")
    g.add_argument("--port", type=int, default=8073, help="HTTP port (default 8073)")
    g.add_argument("--host", default="127.0.0.1",
                   help="address to listen on (default 127.0.0.1; anything else needs the printed token)")
    g.add_argument("--token", help="require this token (X-Kobby-Token header or ?token=)")
    g.add_argument("--open", action="store_true", help="open the console in a web browser")
    g.add_argument("--mine", type=TX.address_list, default=[],
                   help="your receivers, comma separated: background traffic never wakes them")
    g.add_argument("--traffic", type=float, default=6,
                   help="background pages per minute (default 6, 0 for none, up to 120)")
    g.add_argument("--random", type=random_target, action="append", metavar="ADDRESS[:RATE]",
                   help="send random pages to this receiver, RATE per hour (default 6); repeat for several")
    g.add_argument("--templates", metavar="FILE",
                   help="message templates file, read at start (the defaults if it doesn't exist yet) and written "
                        "when you save from the console (default ~/.config/kobby-ng/templates.txt)")
    g.add_argument("--repeats", type=int, default=1,
                   help="send each page in this many subsequences, 1-50 (default 1; copies carry the same number, "
                        "so the pager shows it once: raise it if pages get lost). "
                        "Changeable in the console")
    g.add_argument("--duration", type=float, help="stop after this many seconds (needed with --out)")
    args = ap.parse_args(argv)
    TX.finish_args(ap, args)
    if args.out and not args.duration:
        ap.error("with --out, give --duration")
    return args


def main():
    args = parse_args()
    station = Station(args)
    server, url = serve_http(station, args.host, args.port, args.token)
    mode = "ON AIR" if args.hackrf else f"writing {args.out}" if args.out else "simulation (no radio)"
    print(f"web console {url}   [{mode}]")
    if args.open:
        webbrowser.open(url)

    start = args.start_epoch
    if args.hackrf:
        print(f"TX channel(s) {TX.channel_text(args.channels)}, HackRF centre "
              f"{TX.centre_frequency(args) / 1e6:.6f} MHz, gain {args.tx_gain} dB, amp {'ON' if args.amp else 'off'}")
        sink = TX.HackRFSink(args)
    elif args.out:
        sink = TX.FileSink(args.out, args.format, args)
    else:
        sink = NullSink(args)
    try:
        if not args.out:
            sink.zeros(int((start - time.time()) * args.sample_rate))
        TX.render(station.plan(start), args, sink, start, clock=station.local_time, log=station.log)
    except (BrokenPipeError, KeyboardInterrupt) as e:
        print(f"stopped: {e}" if str(e) else "stopped")
    finally:
        station.stop.set()
        sink.close(False) if args.hackrf else sink.close()
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
