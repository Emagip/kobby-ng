"""kobby_tx.py serve: pages from stdin/TCP, with background traffic and random pages around them."""

import datetime
import os
import random
import shutil
import sys
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
os.environ["KOBBY_STATE"] = os.path.join(tempfile.mkdtemp(), "state.json")  # never touch the real numbers

import kobby_tx as TX  # noqa: E402
from ermes import modem, protocol as P, rx, traffic as T  # noqa: E402

MINE = 0x123456
OTHER = 0x0ABCD6
START = P.next_subsequence_start(datetime.datetime(2026, 12, 7, 18, 10, 0).timestamp())


class CaptureSink:
    def __init__(self):
        self.chunks = []

    def zeros(self, count):
        pass

    def write(self, iq):
        self.chunks.append(iq)

    def close(self, drain=True):
        pass


def setUpModule():
    # its own message numbers, so the web console tests (same process) start from #1 too
    global _state
    _state, TX.STATE_FILE = TX.STATE_FILE, os.path.join(tempfile.mkdtemp(), "serve_state.json")


def tearDownModule():
    TX.STATE_FILE = _state


def serve_args(*extra):
    templates = os.path.join(tempfile.mkdtemp(), "templates.txt")  # never the user's saved templates
    shutil.copy(T.DEFAULT_TEMPLATES, templates)
    ap = TX.parser()
    args = ap.parse_args(["serve", "--out", "unused.cs8", "--no-stdin", "--sample-rate", "200e3", "--if-offset", "0",
                          "--duration", "36", "--lead", "0", "--templates", templates, *extra])
    TX.finish_args(ap, args)
    return args


def on_air(requests):
    sink = CaptureSink()
    TX.render(requests.plan(), requests.args, sink, START, log=lambda text: None)
    freq = modem.discriminate(np.concatenate(sink.chunks), requests.args.sample_rate, 0)
    return rx.decode(freq, 1)


class TestServeTraffic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        args = serve_args("--traffic", "20", "--random", f"0x{MINE:06X}:600", "--mine", f"0x{OTHER:06X}")
        cls.requests = TX.Requests(args)
        cls.requests.rng = random.Random(2)
        cls.requests.traffic.rng = random.Random(1)
        cls.requests.log = lambda text: None
        cls.requests.add("0x2468AC Bonjour")
        cls.batches = on_air(cls.requests)
        cls.msgs = rx.messages(cls.batches)

    def test_random_pages_arrive_numbered(self):
        mine = [m for m in self.msgs if m.address == MINE]
        self.assertGreaterEqual(len(mine), 2)
        self.assertEqual(sorted({m.number for m in mine}), list(range(1, len(mine) + 1)))
        self.assertTrue(all(m.category in ("alpha", "numeric") and m.text for m in mine))

    def test_typed_page_sent(self):
        self.assertIn("Bonjour", [m.text for m in self.msgs if m.address == 0x2468AC])

    def test_background_leaves_receivers_alone(self):
        receivers = {MINE, OTHER, 0x2468AC}
        others = [m for m in self.msgs if m.address not in receivers]
        self.assertGreater(len(others), 3)
        self.assertTrue(all(m.address >> 4 not in {r >> 4 for r in receivers} for m in others))
        self.assertTrue(receivers <= self.requests.traffic.exclude)

    def test_clean(self):
        self.assertEqual(len(self.batches), 3 * P.BATCHES)
        self.assertEqual(sum(b.errors for b in self.batches), 0)


class TestServeOptions(unittest.TestCase):
    def test_default_is_quiet(self):
        requests = TX.Requests(serve_args())
        self.assertEqual(requests.traffic.rate, 0)
        self.assertEqual(requests.targets, [])
        self.assertEqual(requests.describe(), "")
        self.assertEqual(requests.background_jobs(), [])

    def test_bad_values(self):
        for bad in (["--random", "0x400000"], ["--random", f"0x{MINE:06X}:1000"], ["--random", "zz"]):
            with self.assertRaises(SystemExit, msg=bad), open(os.devnull, "w") as null:
                stderr, sys.stderr = sys.stderr, null
                try:
                    serve_args(*bad)
                finally:
                    sys.stderr = stderr
        with self.assertRaises(ValueError):
            TX.Requests(serve_args("--traffic", "500"))


if __name__ == "__main__":
    unittest.main()
