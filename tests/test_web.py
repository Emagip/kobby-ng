"""Web console: the Station API, live network changes, background traffic, and the HTTP guards."""

import datetime
import http.client
import json
import os
import random
import sys
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
os.environ["KOBBY_STATE"] = os.path.join(tempfile.mkdtemp(), "state.json")  # never touch the real numbers

import kobby_tx as TX  # noqa: E402
import kobby_web as W  # noqa: E402
from ermes import modem, protocol as P, rx, traffic as T  # noqa: E402

MINE = 0x123456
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


def station(*extra):
    args = W.parse_args(["--mine", f"0x{MINE:06X}", "--sample-rate", "200e3", "--if-offset", "0",
                         "--duration", "36", *extra])
    s = W.Station(args)
    s.traffic.rng = random.Random(1)
    s.echo = False
    return s


def on_air(s):
    sink = CaptureSink()
    TX.render(s.plan(START), s.args, sink, START, clock=s.local_time, log=lambda text: None)
    freq = modem.discriminate(np.concatenate(sink.chunks), s.args.sample_rate, 0)
    return rx.decode(freq, 1)


class TestStation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        s = station("--traffic", "20")
        s.page({"address": f"0x{MINE:06X}", "text": "Bonjour"})
        s.remote({"address": MINE, "what": "home_ss", "sm": "0b10101", "nl": 2, "confirm": True})
        s.set_network({"operator": 5, "pa": 7, "ssi_mode": "custom", "ssi_types": "0,3",
                       "ssi_fields": {"3": "0x1234"}, "clock_set": "2005-06-30T23:00"})
        cls.station = s
        cls.batches = on_air(s)
        cls.msgs = rx.messages(cls.batches)

    def test_whole_subsequences_decoded(self):
        self.assertEqual(len(self.batches), 3 * P.BATCHES)
        self.assertEqual(sum(b.errors for b in self.batches), 0)

    def test_network_change_on_air(self):
        self.assertEqual({(b.operator, b.paging_area) for b in self.batches}, {(5, 7)})

    def test_custom_ssi_and_clock(self):
        self.assertEqual({b.ssit for b in self.batches}, {0, 3})
        self.assertEqual({b.ssif for b in self.batches if b.ssit == 3}, {0x1234})
        hour_day = {(b.ssif >> 6 & 0x1F, b.ssif >> 1 & 0x1F) for b in self.batches if b.ssit == 0}
        self.assertEqual(hour_day, {(23, 30)})

    def test_page_and_remote_sent(self):
        mine = [m for m in self.msgs if m.address == MINE]
        self.assertIn("Bonjour", [m.text for m in mine])
        remote = [m for m in mine if m.remote]
        self.assertTrue(remote)
        self.assertEqual(remote[0].remote.get("sm"), 0b10101)

    def test_background_traffic_leaves_mine_alone(self):
        others = [m for m in self.msgs if m.address != MINE]
        self.assertGreater(len(others), 3)
        self.assertTrue(all(m.address >> 4 != MINE >> 4 for m in others))
        for b in self.batches:  # never woken by someone else's initial address
            if MINE >> 4 in b.initial_addresses:
                self.assertTrue(any(m.address == MINE and m.batch == b.batch for m in self.msgs))
        texts = {m.text for m in others if m.category == "alpha"}
        self.assertTrue(texts <= set(T.ALPHA_TEXTS))

    def test_history(self):
        self.assertEqual([h["status"] for h in self.station.history], ["sent", "sent"])


class TestRequests(unittest.TestCase):
    def test_remote_needs_confirm(self):
        with self.assertRaisesRegex(ValueError, "confirm"):
            station().remote({"address": MINE, "what": "paging_area", "set_pa": 3})

    def test_bad_values(self):
        s = station()
        for bad in ({"address": "0x400000", "text": "x"}, {"address": "zz", "text": "x"},
                    {"address": MINE, "text": "x", "repeats": 0},
                    {"address": MINE, "text": "x", "group": ["0x1"], "long": True},
                    {"address": MINE, "text": "x", "category": "fax"}):
            with self.assertRaises(ValueError, msg=bad):
                s.page(bad)
        for bad in ({"operator": 8}, {"pa": 64}, {"ssi_fields": {"3": "0x4000"}}, {"ssi_mode": "custom"},
                    {"ivr1": "2.200"}):
            with self.assertRaises(ValueError, msg=bad):
                s.set_network(bad)
        with self.assertRaises(ValueError):
            s.remote({"address": MINE, "what": "address", "ia": "0x40000", "confirm": True})
        with self.assertRaises(ValueError):
            s.set_traffic({"rate": 500})

    def test_paged_addresses_join_the_exclusions(self):
        s = station()
        s.page({"address": MINE, "group": ["0x0ABCD6"], "text": "both"})
        self.assertTrue({MINE, 0x0ABCD6} <= s.traffic.exclude)

    def test_clock_moves_whole_hours(self):
        s = station()
        s.set_network({"clock_hours": -3})
        t = datetime.datetime(2026, 12, 7, 18, 0).timestamp()
        self.assertEqual(s.local_time(t).hour, 15)
        s.set_network({"clock_reset": True})
        self.assertEqual(s.clock_hours, 0)


class TestTraffic(unittest.TestCase):
    def test_rate_and_exclusions(self):
        t = T.Traffic(rate=30, exclude={MINE}, seed=3)
        pages = [p for _ in range(500) for p in t.pages()]
        self.assertAlmostEqual(len(pages) / 500, 6, delta=0.5)  # 30 per minute = 6 per 12 s
        self.assertFalse([p for p in pages if p.initial_address in (MINE >> 4, 0, P.GROUP_INITIAL_ADDRESS)])
        self.assertEqual({p.category for p in pages}, {"tone", "numeric", "alpha"})

    def test_off(self):
        self.assertEqual(T.Traffic(rate=0).pages(), [])


class TestHTTP(unittest.TestCase):
    def request(self, server, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
        hdrs = {"Content-Type": "application/json"} if body is not None else {}
        hdrs.update(headers or {})
        conn.request(method, path, json.dumps(body) if body is not None else None, hdrs)
        res = conn.getresponse()
        data = res.read()
        conn.close()
        return res.status, data

    def test_guards(self):
        server, _ = W.serve_http(station(), "127.0.0.1", 0, None)
        try:
            self.assertEqual(self.request(server, "GET", "/")[0], 200)
            self.assertEqual(self.request(server, "GET", "/api/status")[0], 200)
            ok = self.request(server, "POST", "/api/page", {"address": "0x123456", "text": "hi"})
            self.assertEqual(ok[0], 200, ok[1])
            self.assertEqual(self.request(server, "POST", "/api/page", {"address": "nope"})[0], 400)
            plain = self.request(server, "POST", "/api/page", {"address": "0x123456", "text": "hi"},
                                 {"Content-Type": "text/plain"})
            self.assertEqual(plain[0], 415)
            self.assertEqual(self.request(server, "GET", "/api/status", headers={"Host": "evil.example"})[0], 403)
            cross = self.request(server, "POST", "/api/page", {"address": "0x123456", "text": "hi"},
                                 {"Origin": "http://evil.example"})
            self.assertEqual(cross[0], 403)
        finally:
            server.shutdown()
            server.server_close()

    def test_token(self):
        server, url = W.serve_http(station(), "127.0.0.1", 0, "secret")
        try:
            self.assertIn("token=secret", url)
            self.assertEqual(self.request(server, "GET", "/api/status")[0], 403)
            self.assertEqual(self.request(server, "GET", "/api/status", headers={"X-Kobby-Token": "secret"})[0], 200)
        finally:
            server.shutdown()
            server.server_close()


class TestCustomSSI(unittest.TestCase):
    def test_rotation_and_overrides(self):
        net = P.Network(ssi_types=(2, 5), ssi_fields={5: 0x0ABC})
        self.assertEqual([P.ssit_at(net, 0, 0, s) for s in range(4)], [2, 5, 2, 5])
        self.assertEqual(P.supplementary_information(net, 5, datetime.datetime(2026, 1, 1)), 5 << 14 | 0x0ABC)
        self.assertEqual(P.ssit_at(P.Network(), 3, 2, 7), P.ssit_for(3, 2, 7))
        self.assertEqual(P.ssit_at(P.Network(ssi_mode="time"), 0, 1, 7), 1)


if __name__ == "__main__":
    unittest.main()
