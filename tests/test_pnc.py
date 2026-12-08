"""Network controller (ermes/pnc.py) and the matching receiver features: messages
continued across batches, long messages, group calls, roaming receivers, character
sets, remote programming. Bits go through ideal 4-FSK symbols, no radio."""

import datetime
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from ermes import bch, pnc, protocol as P, rx  # noqa: E402
from ermes.modem import bits_to_levels  # noqa: E402

WHEN = datetime.datetime(2026, 12, 7, 10, 0)
A1 = 0x12345E  # batch O
A2 = 0x0ABCD4  # batch E
A3 = 0x0ABCE4  # batch E too
TEXT = "".join(chr(65 + i % 26) for i in range(2000))


def on_air(ctrl, subsequences, cycle=10):
    bits = []
    for n in range(subsequences):
        c, ssn = divmod(cycle * 5 + n, 5)
        bits += ctrl.build_subsequence(c % 60, ssn, WHEN)
    freq = np.repeat(bits_to_levels(np.array(bits)).astype(float), rx.SPS)
    return rx.decode(freq, ctrl.channel)


class TestController(unittest.TestCase):
    def setUp(self):
        self.net = P.Network(operator=3)

    def test_short_page_same_as_stateless_builder(self):
        page = P.Page(A1, "hello", number=4)
        for channel in (1, 8):
            ctrl = pnc.Controller(self.net, channel)
            ctrl.submit(pnc.individual(page))
            self.assertEqual(ctrl.build_subsequence(7, 2, WHEN), P.build_subsequence(self.net, 7, 2, channel, [page], WHEN))
            self.assertTrue(ctrl.idle)

    def test_message_continues_across_batches(self):
        ctrl = pnc.Controller(self.net)
        ctrl.submit(pnc.individual(P.Page(A1, TEXT, number=5)))
        msgs = rx.messages(on_air(ctrl, 2))
        self.assertEqual([(m.address, m.text) for m in msgs], [(A1, TEXT)])

    def test_message_continues_into_next_subsequence(self):
        ctrl = pnc.Controller(self.net, 3)
        ctrl.submit(pnc.individual(P.Page(A1, TEXT * 3, number=5)))  # 6000 chars: about 3 subsequences
        msgs = rx.messages(on_air(ctrl, 4))
        self.assertEqual(msgs[0].text, TEXT * 3)

    def test_too_long(self):
        with self.assertRaises(P.MessageTooLong):
            P.Page(A1, "x" * 9001).validate()

    def test_several_calls_share_batches(self):
        ctrl = pnc.Controller(self.net)
        for i, a in enumerate((A1, A2, A3, A2)):
            ctrl.submit(pnc.individual(P.Page(a, f"msg {i}", number=i + 1)))
        b = on_air(ctrl, 1)
        batch_e = [x for x in b if x.letter == "E"][0]
        self.assertEqual(batch_e.initial_addresses, sorted([A2 >> 4, A3 >> 4, A2 >> 4], reverse=True))
        self.assertEqual(sorted(m.text for m in rx.messages(b)), ["msg 0", "msg 1", "msg 2", "msg 3"])

    def test_long_message_procedure(self):
        # edition 2: the first part AIT 000; edition 1: AIT 001 in every part (-4 ed.1 6.5.1.2.1)
        for edition, first_ait in ((2, P.AIT_LONG_FIRST), (1, P.AIT_LONG_NEXT)):
            page = P.Page(A1, TEXT[:800], number=6, urgent=True, alert=4, edition=edition)
            ctrl = pnc.Controller(self.net)
            ctrl.submit(pnc.long_message(page, 300))
            parts = rx.messages(on_air(ctrl, 4))
            self.assertEqual([p.ait for p in parts], [first_ait, P.AIT_LONG_NEXT, P.AIT_LONG_NEXT])
            self.assertEqual([p.link_counter for p in parts], [5600, 3500, 1400])  # bits still to come
            whole = rx.assemble_long(parts, edition)
            self.assertEqual(len(whole), 1)
            self.assertEqual(whole[0].text, TEXT[:800])
            self.assertEqual(whole[0].ain, 0)  # complete
            self.assertTrue(whole[0].urgent)
            self.assertEqual(whole[0].alert, 4)

    def test_long_message_missing_parts(self):
        page = P.Page(A1, TEXT[:800], number=6)
        parts = rx.messages(on_air(self._started(pnc.long_message(page, 300)), 4))
        # edition 2: without its AIT 000 part the rest is incomplete
        page2 = P.Page(A1, TEXT[:800], number=6, edition=2)
        parts2 = rx.messages(on_air(self._started(pnc.long_message(page2, 300)), 4))
        self.assertIsNone(rx.assemble_long(parts2[1:], 2)[0].ain)
        # a part lost in the middle: its link counter does not continue, both pieces incomplete
        whole = rx.assemble_long([parts[0], parts[2]], 1)
        self.assertEqual([w.ain for w in whole], [None, None])

    def _started(self, call):
        ctrl = pnc.Controller(self.net)
        ctrl.submit(call)
        return ctrl

    def test_long_numeric_and_data(self):
        for category, text in (("numeric", "0123456789" * 40), ("data", "1011" * 100)):
            ctrl = pnc.Controller(self.net)
            ctrl.submit(pnc.long_message(P.Page(A2, text, category, 7), 100))
            whole = rx.assemble_long(rx.messages(on_air(ctrl, 6)))
            self.assertEqual(whole[0].text, text, category)
            self.assertEqual(whole[0].ain, 0, category)

    def test_link_counter_matches_spec_example(self):
        # 10.4 example: alphanumeric, urgent, alert 4, 10 000 bits -> AIF 10 0010011100010000
        page = P.Page(A1, "x" * (10000 // 7), number=1, urgent=True, alert=4, edition=2)
        call = pnc.long_message(page, 2000 // 7)
        words = call.parts[0].words
        info = bch.decode(words[2])[0]
        self.assertEqual(info >> 16, 0b10)
        self.assertEqual(info & 0xFFFF, 10000 // 7 * 7)
        head = bch.decode(words[0])[0] << 18 | bch.decode(words[1])[0]
        self.assertEqual(head & 0xFF, 1 << 7 | P.AIT_LONG_FIRST << 4 | 0b1100)

    def test_group_call(self):
        ctrl = pnc.Controller(self.net)
        ctrl.submit(pnc.group_call([(A1, 8, None), (A2, 9, None), (A3, 2, None)], P.Page(0, "group hello"), ctap=3))
        calls = rx.resolve_group_calls(rx.messages(on_air(ctrl, 2)))
        self.assertEqual(len(calls), 1)
        members, numbers, message = calls[0]
        self.assertEqual(sorted(zip(members, numbers)), sorted([(A1, 8), (A2, 9), (A3, 2)]))
        self.assertEqual((message.address, message.number, message.text), (0x3FFFF3, 0, "group hello"))
        # the group message starts within 12 s of the first member's initial address (10.8.2)
        times = [e.time for e in ctrl.events if "->" in e.text or "CTA" in e.text]
        self.assertLess(times[-1] - times[0], 12)
        self.assertFalse([e for e in ctrl.events if e.text.startswith("warning")])

    def test_external_receiver(self):
        ctrl = pnc.Controller(self.net)
        ctrl.submit(pnc.individual(P.Page(A1, "roaming", number=2, home=(2, 8, 1))))
        b = on_air(ctrl, 1)
        m = rx.messages(b)[0]
        self.assertEqual((m.external, m.opid, m.text), (1, P.opid(2, 8, 1), "roaming"))
        self.assertEqual({x.letter for x in b if x.eti}, {"O"})  # ETI only where the external IA is

    def test_charset_retransmit_and_remote(self):
        ctrl = pnc.Controller(self.net)
        ctrl.submit(pnc.individual(P.Page(A2, "Ґанок ЄЇІ", number=3, charset=5, urgent=True, alert=2, edition=2)))
        ctrl.submit(pnc.retransmit_number(A1, 9))
        ctrl.submit(pnc.remote_programming(A2, 4, "address", "add", zone=2, country=8, operator=3,
                                           initial_address=0x2AAAA))
        ctrl.submit(pnc.remote_programming(A2, 5, "home_ss", "default", sm=0b10101, nl=2))
        msgs = {m.number: m for m in rx.messages(on_air(ctrl, 1))}
        self.assertEqual((msgs[3].charset, msgs[3].text, msgs[3].urgent, msgs[3].alert), (5, "Ґанок ЄЇІ", True, 2))
        self.assertEqual((msgs[9].ait, msgs[9].ain), (P.AIT_MISC, P.MISC_RETRANSMIT_NUMBER))
        self.assertEqual(msgs[4].remote, {"what": "address", "function": "add", "opid": P.opid(2, 8, 3),
                                          "initial_address": 0x2AAAA})
        self.assertEqual(msgs[5].remote, {"what": "home_ss", "function": "default", "sm": 0b10101, "nl": 2})

    def test_backlog_delays_new_calls(self):
        ctrl = pnc.Controller(self.net)
        ctrl.submit(pnc.individual(P.Page(A1, TEXT * 4, number=1)))  # about 4 subsequences of stream
        ctrl.submit(pnc.individual(P.Page(0x00002F, "after", number=2)))  # batch P, right after O
        b = on_air(ctrl, 6)
        msgs = rx.messages(b)
        self.assertEqual([m.text for m in msgs], [TEXT * 4, "after"])
        # its initial address waited until the stream ahead of it was short enough (10.8.1)
        first_p = [x for x in b if x.letter == "P"][0]
        self.assertEqual(first_p.initial_addresses, [])
        self.assertFalse([e for e in ctrl.events if e.text.startswith("warning")])


if __name__ == "__main__":
    unittest.main()
