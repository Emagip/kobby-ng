# Changelog

## Unreleased
- **Edition 1 by default.** The network is an edition 1 (1992) one unless `--network-version MAIN.SUB` is given
  (web console: the I1 version field). What only edition 2 (1997) has is refused without it, with the reason, and
  marked (ed.2) in the help:
  - `--ssi spec` (the 13-type cycle, with SSIT 0010); the default SSI is now `time`;
  - the long-message first part AIT 000: edition 1 sends AIT 001 in every part;
  - `--charset` (the 11-bit AIF), now for alphanumeric messages only and only for sets with a table;
  - `--no-number` / number 0 on an individual call.
- **Cyrillic character set** (ETS 300 133-2 table B.13, indicator 00101) with the Ukrainian letters: `--charset 5`
  encodes and the receiver decodes it.
- **Receiver:** long messages in the edition 1 form are assembled; a part whose link counter does not continue the
  one before marks the message incomplete. The edition is taken from the SSI (type 0010 seen = edition 2).
- Docs: the two editions in [docs/ERMES.md](docs/ERMES.md#two-editions); RESEARCH.md: what the NEC PA3E6-1A did.
- **The controller fills each batch** instead of pouring a stream of codewords through the batches:
  - the rest of a message running on first, then the group calls under way, then the other calls in order; a call
    that does not fit steps aside for the ones behind it;
  - messages in ascending order of local address; a message runs on only as the highest of its batch (a NEC
    PA3E6-1A missed its message behind a higher one);
  - group calls: the pointers in later batches than the initial addresses (§10.3; `--group-same-batch` for the
    former way), the text after the last pointer and by the 15th batch after the first initial address (§10.8.2),
    the members get no other message meanwhile; the controller chooses a free CTAP and frees it 16 batches after the
    last initial address; a call whose members are spread too far apart is dropped with a log line;
  - a PAD (eighteen ones) in a batch with message words but no initial address.
- A numeric page with no digits: a note, then sent as before (the header only).
- **Addresses:** NEC's TOKYO HEX (the local address × 4) is accepted as `nec-C63900` wherever an address is given;
  `info` shows hex, decimal, TOKYO HEX and the 35-bit RIC; an initial address of eighteen ones (the group initial
  address) is refused as a receiver's. Docs: "Writing an address down" in docs/ERMES.md.

## v0.6.0 (2026-12-07)
- **Confirmed on the pager:** the web console on air, and random pages from both the console and `serve`.
- **Web console** (`tools/kobby_web.py`): a live network controlled from a browser or a JSON API.
  - Background traffic: random pages to made-up receivers, never waking yours (`ermes/traffic.py`).
  - Tabs:
    - Messages: every call type, plus the NEC preformed-message codes.
    - Over-the-air programming, behind a confirmation.
    - Network & SSI: SI fields, the SSI rotation, fixed fields for any SSIT, the I1 version, the pagers' date and hour.
    - Traffic.
  - Changes go on air from the next subsequence.
  - Runs as a simulation without a radio.
  - Listens on 127.0.0.1, with guards against cross-site requests, or behind a token.
- **Random pages to your receivers:** `--random ADDRESS[:RATE]`, or the Traffic tab. Pages arrive at random, so
  many per hour, numbered like your own pages.
- **Repeats** can be changed while the console runs (Messages tab, `POST /api/repeats`): the default for pages,
  programming and random pages. The Traffic tab shows the share each mix weight gives.
- `--repeats` now defaults to 1 (was 2) in `kobby_web.py` and `kobby_tx.py serve`: one copy proved reliable with
  the Kobby. Raise it if pages get lost.
- **Message templates:** what random pages say, in `ermes/templates.txt`.
  - Placeholders: phone numbers, times, dates, names, numbers, digits, choices.
  - Edit, check, preview and save them in the "Message templates" tab; saved to `~/.config/kobby-ng/templates.txt`
    or `--templates FILE`.
- **Help:** a Help tab in the console, and [docs/REMOTE_PROGRAMMING.md](docs/REMOTE_PROGRAMMING.md): what each
  over-the-air programming item does, how the message is built, and how to test it. The programming tab shows the
  address an extra initial address gives the pager, with a button to page it, and warns when the target isn't one of
  your receivers.
- **`kobby_tx.py serve` simulated traffic:** `--traffic PER_MINUTE` (background pages), `--random ADDRESS[:RATE]`
  (random pages to your receivers), `--mine` and `--templates`, the same options as the web console. Off by default.
- `protocol.Network`: `ssi_types` (custom SSIT rotation) and `ssi_fields` (fixed fields); `ssit_at()`.
- `kobby_tx.py`:
  - `render()` takes a clock and a log function;
  - `remote_job()`, `latest_number_job()` and `finish_args()` are shared with the console.

## v0.5.2 (2026-12-07)
- Writing to the pager is confirmed on real hardware: power-on message, preformed messages and settings written
  from the GUI. Docs updated, including what the "user programmable" / "edit by user" options do.
- Documented calling up a preformed message: a page with the text `--01` … `--10` shows preformed message 1-10.

## v0.5.1 (2026-12-07)
- **Documentation rewritten.**
  - New README.
  - [docs/ERMES.md](docs/ERMES.md): the protocol explained, with a worked example.
  - [docs/TOOLS.md](docs/TOOLS.md): every command and option.
  - [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): the code.
  - [docs/PROGRAMMING_PORT.md](docs/PROGRAMMING_PORT.md): wiring and the read/write protocol.
  - RESEARCH.md is now a findings log.
- `kobby_tx.py --operator` defaults to 3, the code read from a Kobby pager.
- Examples use a made-up address (`0x123456`) instead of a real pager's.
- The remote-programming tables moved to `ermes/protocol.py`, which removes a lazy import in the receiver.
- `.gitignore`: pager images (`/*.bin`) and the downloaded ETSI PDFs (`/spec/`).

## v0.5.0 (2026-12-07)
- **Network controller** (`ermes/pnc.py`), following ETS 300 133-4 clause 10. It keeps one stream of message codewords
  flowing through consecutive batches and subsequences:
  - **Long text:** a message no longer has to fit in one batch (up to 9000 alphanumeric characters, 16 000 digits,
    65 535 data bits). `MessageTooLong` now only means "over the system maximum".
  - **Several calls at once:** they share batches. A new initial address waits while the stream ahead is too long for
    its message to start within 12 s.
  - **Long-message procedure** (`--long`): sub-messages with a link counter, one per subsequence.
  - **Group calls** (`--group`): common temporary address pointers, rotated between calls.
  - **Roaming receivers** (`--home Z,CC,OP`): external bit and home OPID. ETI is set in the batches that carry them.
  - **Additional character sets** (`--charset`), transparent data (`--data`), message number 0 (`--no-number`).
  - **Over-the-air programming** (`remote`, needs `--confirm`): initial addresses, paging area, operator, subsequence
    mask and HNL/ENL.
  - **`latest-number`:** sends a receiver its latest message number.
- **`serve`:** transmits continuously and takes pages typed on stdin or sent to a TCP port, as `ADDRESS text` or JSON
  lines.
- **Receiver:** follows messages across batches, decodes every additional-information type, assembles long messages
  and group calls. `ermes_rx.py` prints them.
- `KOBBY_STATE` overrides where message numbers are kept (used by tests).
- Found while reading the spec again: only three supplementary-information types exist (zone/time, date, version), and
  all three were already sent.

## v0.4.0 (2026-12-06)
- **Pager programmer** (`necpager/`, `tools/kobby_prog.py`): reads the pager through the Uno bridge without NEC's
  software, shows and edits all 88 settings from NEC's ROM map (one tab per group in the Tkinter GUI, or
  `show`/`set` on the command line), and writes them back. Writing follows the protocol recovered from UCPV671.EXE
  (`E` function area with checksum, `G` messages, 16-byte Intel HEX records XOR 0xAA, 50 ms apart) and verifies by
  reading back. Only changed areas are written; the remote area, password and model code never are. Automatic
  backups before every write. Tested against a simulated pager (`necpager/fakepager.py`); not yet on the real one.
- `docs/PA3E6-1B_SETTINGS.md`: every setting, its values and NEC's default.
- `necrom.py`: decodes the apostrophe (entry codes now read `'p'`); the cipher moved to `necpager/cipher.py`, with an
  encoder.
- `kobby_prog.py from-log`: rebuild a pager image from a `ucp_proxy.py` log.

## v0.3.0 (2026-12-06)
- **First pages received by a real Kobby pager**, on its personal address (shown as `01:text<`) and on its
  information-service address (`INF:text<`). The pager draws `<` as its end-of-message mark.
- Programming port: `tools/arduino/kobby_bridge` (inverted 1200 7E1 bridge with a pull-up), `kobby_scope` +
  `port_scope.py` (timing probe), `pager_serial.py` (listener), `run_ucp.sh` + `ucp_proxy.py` (NEC UCP in DOSBox-X,
  logged, read-only guard).
- Read-out findings: the programmed address differs from the label sticker; operator code 3; data stored XOR 0xAA;
  UCP handshake STX/ACK, `A` -> entry code `p`, `D`/`H` dump Intel HEX.

## v0.2.1 (2026-12-04)
- Fix: with `--channel all`, live HackRF output had gaps (about 3-7 % of the time). hackrf_transfer
  buffers only about 0.25 s, less than the time to compute a second of 16-channel signal, so the radio
  waited between chunks (3.4-3.9 MB/s instead of 4.0). Samples are now computed up to `--buffer-seconds`
  (default 8) ahead and fed by a writer thread; a warning prints if the buffer ever runs empty.
  Sweeps run on v0.2.0 with `--channel all` are not conclusive.
- `tests/fake_hackrf_transfer.py`: stand-in that consumes at the real rate and counts gaps.

## v0.2.0 (2026-12-04)
- `--channel all` (or a list): all 16 ERMES channels in one HackRF stream, each with its own batch shift.
  The channels are summed at 500 kHz with Schroeder phases (no clipping) and interpolated to 2 Msps,
  about 3x faster than real time.
- `sweep --hnl-safe`: holds each combination through a minute the pager must listen to whatever its
  HNL/ENL battery saving (cycle = initial address mod 32).
- `--ssi time`: zone/clock SSI every other subsequence.
- Receiver: proper channel filter (rejects neighbouring channels); `ermes_rx.py --tuned`.
- Field notes: the pager syncs its antenna icon, minutes and weekday from any operator code, and ignores
  the SSIT 0 hour.

## v0.1.0 (2026-12-04)
- ERMES encoder from ETS 300 133-4: BCH(30,18), batch/subsequence framing, depth-9 interleaving,
  SI/SSI (with clock and date), alphanumeric/numeric/tone messages, 16-channel timing shifts.
- 4-FSK modulator with a Gaussian premod filter, continuous phase across chunks, IF offset, ppm correction.
- `tools/kobby_tx.py`: `info`, `page` and `sweep` (operator/PA search); live HackRF output or cs8/.C16/cf32 files.
- Reference receiver and `tools/ermes_rx.py` capture decoder; loopback tests with noise.
- `tools/necrom.py`: decoder for NEC UCP v6.71 .ROM files; PA3E6-1B codeplug map documented.
