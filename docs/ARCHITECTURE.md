# Code guide

How the code is organised, how data flows through it, and how to extend it. For the protocol itself see
[ERMES.md](ERMES.md); for the command-line tools see [TOOLS.md](TOOLS.md).

The only dependency is **numpy** (plus Tkinter for the programmer's window). Everything is plain Python 3.8+.

```
ermes/          the ERMES air interface: a library, no I/O
  bch.py          BCH(30,18) encoder and 2-error decoder
  charset.py      alphanumeric (table B.3) and numeric (B.1) character sets
  protocol.py     constants, timing, Network/Page, SI/SSI, message encoding, stateless batch builder
  pnc.py          network controller: fills each batch from the calls waiting, messages run on across batches
  modem.py        4-FSK modulator (1 or 16 channels), FM discriminator, IQ file formats
  rx.py           reference receiver: samples -> batches -> messages
  traffic.py      simulated traffic: message templates, background pages, random pages to chosen receivers
  templates.txt   the default message templates
necpager/       NEC pager programming (PA3E6-1B "Kobby")
  cipher.py       NEC UCP file scrambling (.ROM maps, saved data files)
  rommap.py       parses NEC's ROM map into Field objects (bit layout, values, labels)
  link.py         serial protocol of the programming port (read, write, verify)
  app.py          backups, diffs, safety checks shared by the CLI and the GUI
  gui.py          Tkinter editor
  fakepager.py    simulated pager on a pseudo-terminal (tests)
tools/          command-line programs (see TOOLS.md) and Arduino sketches
tests/          unittest suites; python3 -m unittest discover -s tests
```

---

## 1. From a page to radio samples

```
Page ──► pnc.individual() / long_message() / group_call() ──► Call (Parts: IA + codewords)
                                                                │
Network (OPID, PA, FSI…) ──► pnc.Controller(net, channel) ◄─────┘  submit()
                                │  build_subsequence(cycle, ssn, local_time)
                                ▼
                     75 000 bits (16 batches) per 12 s
                                │
                                ▼
          modem.Modulator / MultiModulator ──► complex samples ──► to_cs8() ──► hackrf_transfer / file
```

`tools/kobby_tx.py` drives this loop. For each 12-second subsequence it computes the UTC cycle and subsequence
number, submits any calls that are due, asks each channel's controller for the bits, modulates them and writes the
samples.

### `ermes/bch.py`
- `encode(info18) -> codeword30`: systematic, information bits first.
- `decode(codeword30) -> (info18, corrected)`: corrects up to two errors with a syndrome table (all 465 one- and
  two-bit patterns). Returns `(None, -1)` when it can't.

### `ermes/charset.py`
- `encode_alpha(text) -> [7-bit codes]` folds characters the table lacks (é stays é, ê becomes e, € becomes E) and
  turns `\n` into CR LF.
- `encode_numeric(text)` raises on characters outside `0-9 / space U - . %`.

### `ermes/protocol.py`
Pure functions and two dataclasses.

- **Timing:** `channel_frequency(n)`, `batch_in_slot(channel, slot)` / `slot_of_batch(channel, batch)` (the Figure 3
  shift), `slot_length(slot)`, `slot_offset_seconds(slot)`, `subsequence_at(epoch) -> (cycle, ssn, start)`.
- **`Network`:** what every batch's system information says (zone, country, operator, paging area, FSI, ETI, BAI),
  plus `ssi_mode` and `ivr1` (the I1 version: None = an edition 1 network, else edition 2; `edition`).
- **`Page`:** one message to one receiver: `address` (22-bit local), `text`, `category`
  (`tone|numeric|alpha|data`), `number`, `urgent`, `alert`, `home` (a roaming receiver's home OPID tuple), `charset`,
  `edition` (2 allows the edition 2 forms; `validate()` refuses them in edition 1).
  Its properties `initial_address` and `batch` split the address.
- **System information:** `system_information()` gives the two SI words; `supplementary_information()` the SSI word for
  a given SSIT; `ssit_for()` steps SSIT 0-12 batch by batch.
- **Messages:**
  - `header()` builds the 36-bit header.
  - `data_bits(category, codes, final=…)` packs characters and adds the terminator and filler (`final=False` for the
    middle parts of long messages).
  - `encode_message(head, prefix_bits, data_bits)` produces the BCH codewords: header, OPID/AIF zero-padded to a
    codeword, then data.
  - `page_codewords(page)` is the usual entry point. It adds the AIF for a character set and the OPID for roaming
    receivers.
- **SSI experiments:** `Network.ssi_types` (a custom SSIT rotation) and `Network.ssi_fields` (a fixed 14-bit field
  for any SSIT). `ssit_at()` gives the SSIT of a batch slot.
- **Stateless builder:** `build_batch()` / `build_subsequence(net, cycle, ssn, channel, pages, local_time)` place each
  page in its own batch and raise `MessageTooLong` if it doesn't fit. Kept as the simple reference; the controller
  produces identical bits for short pages (tested).
- Also here: `interleave()` (depth 9, column by column) and `words_to_bits()`.

### `ermes/pnc.py`: the network controller
A **`Call`** is a list of **`Part`**s. Each part is an initial address to send in a given batch (or none, for the text
of a group call) plus the codewords of one addressed message. Builders:

| Builder | Parts |
|---|---|
| `individual(page)` | one part, any length |
| `long_message(page, part_chars)` | one part per piece; each waits for a later batch than the previous (`new_batch`) |
| `group_call(members, page, ctap=None)` | no parts yet: a `Group` (members, text, the CTAP asked for); the controller builds the pointers and the text when the call starts |
| `remote_programming(address, number, what, function, …)` | one part, header + AIF |
| `retransmit_number(address, number)` | one part, header only |

**`Controller(net, channel, group_same_batch=False)`** fills every batch from the calls waiting (`build_batch`):
1. **The rest** of a message that runs on from the batch before goes first, with no delimiter before it (§10.5).
   Meanwhile its receiver gets nothing else.
2. **Group calls under way**, the older first. A call starts in the batch of its first member (the member after the
   widest gap between their batches, so they span the fewest), when a CTAP is free and no member is in another
   call; a call whose members span so many batches that the text could not begin within 15 batches of the first
   initial address is dropped with a log line (§10.8.2). Then, member by member: the initial address alone in its
   own batch; the pointer (AIT 111) in a later batch (§10.3: the member searches "in subsequent batches"; with
   `group_same_batch` in the same batch, -5 Fig.16); after the last pointer, in a later batch, the text to the CTA
   with number 0. Until the text is out the members get no other message. The CTAP is free again from the 16th
   batch after the last member's initial address (§10.8.2).
3. **The other calls**, in the order they came: the next part of a call whose receiver's batch this is (a long
   message's next part only in a later batch than its last). One that does not fit whole steps aside.
4. **One run-on:** a message that did not fit may run on into the next batches if it has the highest local address
   of the batch, so that it is the batch's last message, and its header fits. Not while a group call has entries to
   come (its rest could push them past their deadlines), except the call's own text.
5. The messages go in **ascending order of local address** (a receiver searching stops at a higher address: a NEC
   PA3E6-1A missed its message behind a higher one); the initial addresses highest first (§5.4). A batch with
   message words but no initial address gets a **PAD**, eighteen ones (-5 §7.1.2, Fig.4). ETI is set when a
   roaming receiver's initial address is in the batch.

`events` records what was done when (seconds since the controller started). `tools/kobby_tx.py -v` prints it.
`pending(label)` tells whether a call is still waiting or under way. **Use one controller per channel**: channels
have different batch orders.

### `ermes/traffic.py`
- **`Templates`:** `parse(text)` or `load(path)` reads the template format. `check()` expands every line several
  times and refuses lines that don't fit their category. `message(category, rng, now)` gives one text, and
  `expand()` fills the placeholders.
- **`Traffic(rate, mix, exclude, urgent_share, seed, templates)`:** `.pages(seconds, now)` returns a
  Poisson-distributed number of random `Page`s to made-up receivers. It never uses initial address 0, the
  group-call address, or the initial address of an excluded receiver, so a pager on the list is never woken by it.
- **`Target(address, rate, mix, urgent_share, enabled)`:** random pages to one receiver, at `rate` per hour.
  `due(rng)` says how many to send in a subsequence and `message()` what they say. The caller numbers them like any
  other page: the console passes them to `Station.page()`, `serve` to `Requests.add()`.
- **Shared by `serve` and the console** (`tools/kobby_tx.py`): `add_traffic()` (the `--traffic`, `--random`,
  `--mine` and `--templates` options), `random_target()`, `load_templates()`, and `background_jobs()`, which turns
  one subsequence of background pages into jobs sent once. `Requests.plan()` adds them to `serve`'s plan.

### `tools/kobby_web.py`
- **`Station`:** everything the console can change (network, clock offset, traffic, queued calls, log, history).
  Its `plan()` generator feeds `kobby_tx.render()` one subsequence at a time. It reads the current settings under a
  lock each time, which is how changes reach the air while it transmits.
- **`render(clock=…, log=…)`:** gives the SSI a shifted clock and sends progress lines to the web log.
- **The HTTP server:** `http.server` in a thread, with the JSON API over the `Station` methods. The page is a single
  file, `tools/web/index.html`, with no external resources.
- **Shared with `kobby_tx.py`:** `parse_request()`, `remote_job()` and `latest_number_job()`, so requests are checked
  the same way in both tools.

### `ermes/modem.py`
- **`Modulator(sample_rate, if_offset, amplitude)`:**
  - Bits become levels −3/−1/+1/+3 at 16 samples per symbol (50 kHz).
  - A Gaussian filter (3.9 kHz at −3 dB) shapes them; they are repeated up to the output rate, offset by
    `if_offset` and integrated into phase.
  - It is streaming: `modulate_chunks()` keeps the filter history and phase, so 1-second chunks join seamlessly.
- **`MultiModulator(offsets, …)`:**
  - Several channels, each modulated at a 500 kHz composite rate at its offset from the group centre, then summed.
  - Schroeder start phases keep the peak power down, since the channels carry near-identical data.
  - The sum is interpolated to the output rate with a polyphase FIR. All 16 channels at 2 Msps run several times
    faster than real time.
- **`discriminate(iq, rate, if_offset)`:** mixes one channel to 0 Hz, decimates in boxcar stages to 200/100/50 kHz,
  rejects neighbours with an 11 kHz FIR, and returns instantaneous frequency in Hz at 50 kHz.
- **Formats:** `to_cs8` (hackrf_transfer), `to_cs16` (PortaPack `.C16`), `to_cf32`; `load_iq` also reads `cu8`
  (rtl_sdr).

The signal is generated `if_offset` (default 250 kHz) above the HackRF's tuned frequency, so the HackRF's LO leakage
and DC spike fall outside the ERMES channels.

---

## 2. From samples back to messages: `ermes/rx.py`

```
frequency samples ─► find_sync() ─► decode_batch() per sync ─► link_batches() ─► Batch.messages
                                                                                 │
                                              assemble_long(), resolve_group_calls()
```

1. **`find_sync`:** correlates the frequency signal with the preamble + sync-word template, normalised by local
   energy. Peaks at least one batch apart are batch starts.
2. **`decode_batch`:**
   - Scales the level slicer from the preamble (whose symbols are only ±3), slices symbols and turns them into
     30-bit words.
   - Checks the sync word and decodes SI and SSI.
   - Reads initial addresses until an APT (raw-word match within 2 bits).
   - Recomputes J and K as the transmitter did, de-interleaves the message partition, and keeps those words in
     `message_words`.
3. **`link_batches`:**
   - Treats the message partitions of consecutive batches as one stream. Consecutive means each batch starts where
     the previous one should end, so a gap resets the stream.
   - Splits it at delimiters, joins a message cut at a batch boundary with the next partition's leading words, and
     files each message under the batch where it started.
4. **`parse_message`:** decodes the header. Depending on the external bit and AII it then reads:
   - the home OPID;
   - the AIF: link counter, character set, CTAP pointer, remote-programming content;
   - the text.
5. **`assemble_long(messages, edition)`:** joins long-message parts by (address, number). It marks the result
   complete when the link counters run on from part to part and the last one equals the bits it carried. In
   edition 1 (AIT 001 in every part) a part that opens a message counts as its first; `network_edition(batches)`
   gives 2 when the network sent SSIT 0010.

   **`resolve_group_calls(messages)`:** pairs CTAP pointer messages with the CTA message that follows.

`Message.data_bits` counts message bits without EOM and filler, the same way the link counter does.

---

## 3. The pager programmer: `necpager/`

```
NEC .ROM file ─► cipher.decode() ─► rommap.parse() ─► RomMap (Fields)
                                                        │  get()/set() on a 240-byte image
pager ◄─► link.PagerLink (serial, 1200 7E1 via the Arduino bridge) ◄─► app (backup, diff, checks) ◄─► gui / kobby_prog.py
```

- **`cipher.py`:** NEC's UCP scrambles its text files byte by byte. Each group of four byte values (c >> 2) is XORed
  with one key, with a few exceptions. `decode()` and `encode()`.
- **`rommap.py`:** the decoded ROM map has a `[ROM_MAP]` (which bit of which byte has which name) and definition
  sections (name, title, kind, values, default).
  - `parse()` turns them into `Field`s.
  - Kinds: `nbit` (a number over several bits), `gbit` (a named bit pattern), `1bit`, `1byte`, `address` (22 bits in
    4 bytes), `nbyte` / `nbyte-null` (text).
  - Each `Field` can `get`/`set`/`validate` against a 240-byte plain image and knows whether it lies in a writable
    area.
  - `checksum()` / `with_checksum()` handle the function-area checksum: bytes 0x00-0x2B sum to 0 mod 256.
- **`link.py`:** the programming-port protocol (documented in [PROGRAMMING_PORT.md](PROGRAMMING_PORT.md)).
  - `connect()`: STX/ACK and the entry code.
  - `read_all()`: `D` + `H` Intel HEX dumps; every data byte is XOR 0xAA.
  - `write()` / `write_and_verify()`: `E` or `G` with 16-byte records 50 ms apart, then read back.
  - The Arduino bridge passes 8N1, so this module adds even parity in bit 7 when sending and checks and strips it
    when receiving.
- **`app.py`:**
  - `write_pager()` writes only the areas that differ from what the pager holds now, and recomputes the checksum.
  - `check_writable()` refuses edits outside 0x00-0x2A and 0x40-0xEF (the over-the-air area, the password and the
    model code are never written) and values NEC's map doesn't allow.
  - `backup()` saves every image read.
- **`gui.py`:**
  - One tab per group of the ROM map; widgets are generated from the fields; changed values turn orange.
  - Serial work runs in a thread, and results come back to Tk through a queue. Tk is only touched from the main
    thread.
- **`fakepager.py`:** a pseudo-terminal that behaves like the logged pager, including NAK on a bad checksum. Used by
  the tests and handy for trying the GUI without hardware.

---

## 4. Tests

```sh
python3 -m unittest discover -s tests                      # about 20 s
NEC_ROM=/path/to/ERM1BV3.ROM python3 -m unittest discover -s tests   # also checks NEC's real map
```

| Suite | Covers |
|---|---|
| `test_ermes.py` | BCH spec vectors and error correction, character sets, framing (lengths, APT counts, SI, SSI, channel shifts), timing, loopback through the modulator and receiver with noise and frequency offset, 16-channel output, phase continuity |
| `test_pnc.py` | the controller: equivalence with the stateless builder, continuation across batches and subsequences, shared batches, long messages (alpha, numeric, data, the spec's link-counter example), group calls and their 12 s limit, roaming and ETI, character sets, remote programming, a long run-on ahead of others; batch filling: ascending order, run-on only as the highest, group stages in later batches, the text last, CTAP reuse, a group too spread out, the PAD |
| `test_web.py` | the web console: API requests driven through the modem and the receiver (network and SSI changes, the shifted clock, remote programming, background traffic never waking your receivers, random pages arriving with fresh numbers), request validation, the HTTP guards and token, the traffic generator, the templates (placeholders, checks, preview, saving) |
| `test_serve.py` | `kobby_tx.py serve` with simulated traffic, through the modem and the receiver: random pages arriving with fresh numbers, a typed page, background pages never waking your receivers; quiet by default; option checks |
| `test_necpager.py` | ROM-map parsing from a sample in NEC's format, field encoding, write-area checks, checksum, the cipher, and the serial protocol against `FakePager` (read, edit, write, verify, wrong model, pager off) |

`tests/fake_hackrf_transfer.py` stands in for `hackrf_transfer` and counts late buffer refills. It was used to find
and fix sample-rate underruns with 16 channels.

Loopback tests prove that the transmitter and the receiver agree, not that both read the spec correctly. The real
pager, PDW, or another implementation is the only independent check.

---

## 5. Extending

- **A new call type:** write a builder in `pnc.py` that returns a `Call` of `Part`s, and parse it in
  `rx.parse_message`. Add a loopback test to `test_pnc.py`.
- **Another output device:** anything that accepts complex samples. Write a sink with `write(iq)` like `FileSink` or
  `HackRFSink` in `kobby_tx.py`.
- **Another NEC pager:** `necpager` is driven by the ROM map, so a different `.ROM` file gives a different editor. The
  entry code is read from the map's `[MODEL_NAME]`. Check the write areas (`FUNCTION_AREA`, `PREFORM_AREA` in
  `rommap.py`) against the model's map before writing.
- **A firmware port (PortaPack):**
  - `bch.py`, `protocol.py` and `pnc.py` map to plain C++ without much change.
  - The modulator needs a 4-level FSK baseband processor.
  - Generate the signal in chunks: a subsequence is 75 000 bits, and the pager needs a continuous signal.
