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
        # its initial address waited while the long message ran on (10.5: the rest first); the
        # batch with the rest alone carries a PAD (eighteen ones) in its address partition
        first_p = [x for x in b if x.letter == "P"][0]
        self.assertEqual(first_p.initial_addresses, [pnc.PAD])
        self.assertFalse([e for e in ctrl.events if e.text.startswith("warning")])


class TestBatchFilling(unittest.TestCase):
    """The order in a batch, run-on, group call stages and CTAPs (pnc module docstring)."""

    def setUp(self):
        self.net = P.Network(operator=3)

    def test_ascending_order_and_runon_last(self):
        ctrl = pnc.Controller(self.net)
        high, low, mid = 0x20000E, 0x00000E, 0x10000E  # all batch O
        ctrl.submit(pnc.individual(P.Page(high, "higher, first in", number=1)))
        ctrl.submit(pnc.individual(P.Page(mid, TEXT[:1000], number=1)))  # too long for the batch
        ctrl.submit(pnc.individual(P.Page(low, "lower, last in", number=1)))
        b = on_air(ctrl, 3)
        batch_o = [x for x in b if x.letter == "O"][0]
        # the long one may not run on behind a higher address: it steps aside, the others go
        self.assertEqual([m.address for m in batch_o.messages], [low, high])
        msgs = rx.messages(b)
        self.assertEqual(sorted((m.address, m.text) for m in msgs),
                         sorted([(low, "lower, last in"), (high, "higher, first in"), (mid, TEXT[:1000])]))
        # in its next O batch it is alone and runs on
        o2 = [x for x in b if x.letter == "O"][1]
        self.assertEqual([m.address for m in o2.messages], [mid])

    def test_runon_when_highest(self):
        ctrl = pnc.Controller(self.net)
        ctrl.submit(pnc.individual(P.Page(0x00000E, "low", number=1)))
        ctrl.submit(pnc.individual(P.Page(0x30000E, TEXT[:1000], number=1)))
        b = on_air(ctrl, 2)
        batch_o = [x for x in b if x.letter == "O"][0]
        self.assertEqual(batch_o.initial_addresses, [0x30000, 0x00000])
        self.assertEqual(sorted(m.text for m in rx.messages(b)), sorted(["low", TEXT[:1000]]))

    def test_group_stages(self):
        ctrl = pnc.Controller(self.net)
        ctrl.submit(pnc.group_call([(A1, 8, None), (A2, 9, None)], P.Page(0, "group hello")))
        b = on_air(ctrl, 3)
        ia_batch = {a: next(k for k, x in enumerate(b) if a >> 4 in x.initial_addresses) for a in (A1, A2)}
        ptr_batch = {m.address: k for k, x in enumerate(b) for m in x.messages if m.ctap is not None}
        text_batch = next(k for k, x in enumerate(b) for m in x.messages if m.address >> 4 == P.GROUP_INITIAL_ADDRESS)
        for a in (A1, A2):
            self.assertGreater(ptr_batch[a], ia_batch[a])  # 10.3: in subsequent batches
        self.assertGreater(text_batch, max(ptr_batch.values()))
        self.assertLess(text_batch - min(ia_batch.values()), pnc.SEARCH_BATCHES)  # 10.8.2
        calls = rx.resolve_group_calls(rx.messages(b))
        self.assertEqual(sorted(zip(*calls[0][:2])), sorted([(A1, 8), (A2, 9)]))

    def test_numbers_in_order_per_receiver(self):
        # a page, a group call and a long message to one receiver, numbered 1, 2, 3 as they
        # came: they go on air in that order, whatever fits first
        ctrl = pnc.Controller(self.net)
        ctrl.submit(pnc.individual(P.Page(A1, TEXT[:1000], number=1)))
        ctrl.submit(pnc.group_call([(A1, 2, None), (A2, 5, None)], P.Page(0, "group")))
        ctrl.submit(pnc.individual(P.Page(A1, "short", number=3)))
        msgs = [m for m in rx.messages(on_air(ctrl, 5)) if m.address == A1]
        self.assertEqual([m.number for m in msgs], [1, 2, 3])

    def test_group_same_batch_option(self):
        ctrl = pnc.Controller(self.net, group_same_batch=True)
        ctrl.submit(pnc.group_call([(A1, 8, None)], P.Page(0, "fig16")))
        b = on_air(ctrl, 2)
        k = next(k for k, x in enumerate(b) if A1 >> 4 in x.initial_addresses)
        self.assertEqual([m.ctap for m in b[k].messages if m.address == A1], [0])

    def test_text_last_in_its_batch(self):
        ctrl = pnc.Controller(self.net)
        ctrl.submit(pnc.group_call([(A2, 1, None)], P.Page(0, "to the group")))
        for n in range(8):  # pages in every batch, to receivers of all batches
            ctrl.submit(pnc.individual(P.Page(0x100000 + n * 16 + 4 + n % 3, f"page {n}", number=1)))
        for x in on_air(ctrl, 2):
            addresses = [m.address for m in x.messages]
            self.assertEqual(addresses, sorted(addresses))

    def test_ctap_reuse(self):
        # 17 calls at once: 16 CTAPs; the 17th waits until one is free again (10.8.2)
        ctrl = pnc.Controller(self.net)
        for n in range(17):
            ctrl.submit(pnc.group_call([(0x010004 + (n << 8), 1, None)], P.Page(0, f"call {n}")))
        on_air(ctrl, 4)
        starts = [e for e in ctrl.events if e.text.startswith("start:")]
        frees = [e for e in ctrl.events if e.text.startswith("done:") and "CTAP" in e.text]
        self.assertEqual(len(starts), 17)
        self.assertGreaterEqual(starts[16].time, frees[0].time)

    def test_group_too_spread(self):
        ctrl = pnc.Controller(self.net)
        # one member in every batch: 16 batches whatever the start, the text can't be by +15
        members = [(0x000010 + b, 1, None) for b in range(16)]
        ctrl.submit(pnc.group_call(members, P.Page(0, "everyone")))
        on_air(ctrl, 1)
        self.assertTrue([e for e in ctrl.events if e.text.startswith("dropped:")])
        self.assertTrue(ctrl.idle)


if __name__ == "__main__":
    unittest.main()
