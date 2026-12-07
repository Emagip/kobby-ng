# Tools reference

Every program is in `tools/` and runs from the repository root. All have `--help`.

| Tool | Purpose |
|---|---|
| [`kobby_tx.py`](#kobby_txpy-the-transmitter) | ERMES transmitter: pages, group calls, long messages, live network, remote programming |
| [`ermes_rx.py`](#ermes_rxpy-capture-decoder) | decode an IQ capture (check what goes on air) |
| [`kobby_prog.py`](#kobby_progpy-pager-programmer) | read, edit and write the pager's settings, CLI or GUI |
| [`necrom.py`](#necrompy) | decode NEC UCP `.ROM` maps and saved files |
| [Arduino sketches](#arduino-sketches) | USB to programming-port bridge, timing probe |
| [Diagnostics](#programming-port-diagnostics) | `pager_serial.py`, `port_scope.py`, `run_ucp.sh`, `ucp_proxy.py` |

Addresses are 22-bit local addresses in hex (`0x123456`). Examples use made-up addresses.

---

## `kobby_tx.py`: the transmitter

```
kobby_tx.py info | page | sweep | serve | remote | latest-number  [options]
```

Without `--hackrf` or `--out`, every command is a **dry run** that prints what it would send. Nothing is transmitted.

### Commands
| Command | What it does |
|---|---|
| `info --address A` | how the address is paged: initial address, batch, slot and timing on each channel, the minutes every battery-saving setting watches, how much text fits in one batch |
| `page --address A --text T` | send one call. After `--lead` seconds of network-only signal, the call is sent every subsequence (12 s) until `--duration` ends. A message longer than one batch is sent once (`--repeat` overrides) |
| `sweep --address A --operators 0-7 [--pas 0-63]` | try network codes one after another; each page's text names the code it used (`OP3 PA0`) |
| `serve` | transmit continuously and take pages from stdin and/or a TCP port while on air |
| `remote ITEM --address A …` | over-the-air programming (ETS 300 133-4 §10.7); needs `--confirm` |
| `latest-number --address A` | send the receiver its latest message number |

### Network options (all commands)
| Option | Default | |
|---|---|---|
| `--zone`, `--country`, `--operator` | 2, 8, 3 | the operator identity; France = zone 2 country 08; Kobby used operator 3 |
| `--pa` | 0 | paging area 0-63 |
| `--fsi` | 30 | frequency subset indicator; 30 reaches every pager |
| `--channel` | 1 | `1`-`16`, a list `1,8`, or `all` (all 16 at once, each 12 dB weaker) |
| `--ssi` | spec | `spec` rotates SSIT 0-12 batch by batch; `time` alternates time/date only |
| `--eti`, `--bai` | off | set these SI flags in every batch |
| `-v` | | print every scheduling event (which batch carried what) |

### Message options (`page`, `sweep`)
| Option | |
|---|---|
| `--text` | the message |
| `--numeric`, `--tone`, `--data` | category; the default is alphanumeric; `--data` takes a string of 0/1 |
| `--urgent`, `--alert 0-7` | urgent flag, alert type |
| `--number N`, `--no-number` | force a message number; or send 0 (numbering off). Otherwise numbers count 1-31 per address in `.kobby_state.json` (`KOBBY_STATE` overrides the path) |
| `--long [--part-chars 300]` | use the long-message procedure: parts with a link counter, one per subsequence |
| `--group A2,A3…` | group call: `--address` and these addresses get the text once through a common temporary address |
| `--home Z,CC,OP` | the receiver is roaming; its home network (sets the external bit and adds the OPID) |
| `--charset N` | additional character set 0-31 |
| `--once` / `--repeat` | send once / force repeats every subsequence |
| `--lsb-chars` | send characters LSB first (a test option; the spec and the Kobby use MSB first) |

On an NEC pager with preformed messages turned on, `--text "--01"` makes it show its stored message 1, up to `--10` (the
shift code `--` and two digits).

### Timing options
| Option | Default | |
|---|---|---|
| `--lead` | 24 s | network-only signal first, so a pager can scan and lock |
| `--duration` | 72 s | time on air for `page` (36 s for `latest-number`) |
| `sweep --dwell` | 60 s | per combination |
| `sweep --hnl-safe` | | hold each combination through the next minute that every battery-saving setting watches |

### Radio options
| Option | Default | |
|---|---|---|
| `--hackrf` | | stream live to `hackrf_transfer` |
| `--out FILE` | | write IQ instead; the format follows the extension (`.cs8`, `.C16` with a `.TXT` for PortaPack, `.cf32`) or `--format` |
| `--sample-rate` | 2e6 | a multiple of 50 kHz (500 kHz for several channels) |
| `--if-offset` | 250 kHz | the signal sits this far above the tuned centre, away from the LO leakage |
| `--ppm` | 0 | HackRF clock correction |
| `--tx-gain` | 0 | `hackrf_transfer -x`, 0-47 |
| `--amp` | off | HackRF RF amplifier (don't) |
| `--buffer-seconds` | 8 | samples computed ahead of the radio |

Transmission starts on the next 12-second boundary of UTC, so the batches land where pagers expect them. Keep the
computer's clock synchronised (NTP).

### `serve`
```sh
tools/kobby_tx.py serve --listen 2147 --hackrf
0x123456 Bonjour                                            # typed on stdin
echo '0x123456 Bonjour' | nc 127.0.0.1 2147                 # from another program
echo '{"address": "0x123456", "text": "12345", "category": "numeric", "urgent": true}' | nc 127.0.0.1 2147
echo '{"address": "0x123456", "group": ["0x0ABCD6"], "text": "to both"}' | nc 127.0.0.1 2147
```
- **Request fields:** a line is `ADDRESS text` or a JSON object with `address`, `text`, `category`, `urgent`, `alert`,
  `group`, `long`, `home`, `charset`, `number`, `no_number`, `part_chars`, `lsb_chars`.
- **Replies:** each request is answered with `queued 123456 #4`, or an error.
- **Repeats:** `--repeats` (default 2) sends each page in that many subsequences, with the same number, so the pager
  shows it once.
- **Listening:** the TCP port listens on 127.0.0.1 only.

### `remote`
```sh
tools/kobby_tx.py remote address     --address A --ia 0x2AAAA --confirm --hackrf     # add an initial address
tools/kobby_tx.py remote paging_area --address A --function default --confirm --hackrf   # accept every PA
tools/kobby_tx.py remote home_ss     --address A --sm 0b11111 --nl 0 --confirm --hackrf  # wake every minute
```
- **Items:** `address`, `paging_area` (`--set-pa`), `operator`, `home_ss` / `away_ss` (`--sm`, `--nl`).
- **Functions:** `--function add|remove|default`.
- **Only some receivers support this**, and it changes what they store. On the NEC PA3E6-1B it would touch the
  remote-programming area (0x2C-0x37), which `kobby_prog.py` cannot write back. Untested on hardware.

---

## `ermes_rx.py`: capture decoder

```sh
rtl_sdr -f 169425000 -s 1000000 -n 30000000 cap.cu8
tools/ermes_rx.py cap.cu8 --sample-rate 1e6

tools/kobby_tx.py page --address 0x123456 --text hi --out test.cs8 --duration 24     # no radio at all
tools/ermes_rx.py test.cs8 --sample-rate 2e6 --if-offset 250e3
```

| Option | |
|---|---|
| `--format` | `cu8` (rtl_sdr), `cs8` (HackRF), `cs16`, `cf32`; default from the extension |
| `--if-offset` / `--tuned` | where the channel is relative to the capture centre / give the capture's centre frequency and `--channel` instead |
| `--channel` | the ERMES channel in the capture (sets the batch order) |
| `--threshold` | sync correlation threshold (0.6) |
| `-v` | list every batch, not only those with traffic |

It prints:
- every batch with traffic: time, batch, cycle, SSN, SI fields, SSI, initial addresses, corrected and bad codewords;
- every message: address, number, flags, category and text, or what kind of additional information it carries;
- an "assembled" section with joined long messages and resolved group calls.

It also prints the mean frequency offset: a large value means a tuning or ppm error.

---

## `kobby_prog.py`: pager programmer

Needs the Arduino bridge ([PROGRAMMING_PORT.md](PROGRAMMING_PORT.md)) and NEC's ROM map for the model
(`ERM1BV3.ROM` for a PA3E6-1B, from NEC's UCP v6.71; not included). Pass `--rom` once and it is remembered in
`~/.config/kobby-ng/config.json`.

```sh
tools/kobby_prog.py --rom ~/nec671/ERM1BV3.ROM settings     # every setting, its values and NEC's default
tools/kobby_prog.py gui [-p /dev/ttyACM0]                   # the editor window
tools/kobby_prog.py read  [-p /dev/ttyACM0] -o pager.bin    # open the port, THEN switch the pager on
tools/kobby_prog.py show  pager.bin
tools/kobby_prog.py set   pager.bin TMDSP=Provided "PREFORM00=  BONJOUR" FRQ=3.1kHz -o new.bin
tools/kobby_prog.py write [-p /dev/ttyACM0] new.bin [-y]    # reads, backs up, lists changes, asks, writes, verifies
tools/kobby_prog.py from-log ucp_session.log -o pager.bin   # rebuild an image from a ucp_proxy.py log
tools/kobby_prog.py settings --markdown                     # the table in PA3E6-1B_SETTINGS.md
```

- **Images:** 240-byte plain images of the pager memory (the pager's XOR 0xAA removed).
- **`set`:** takes NEC's labels (`Provided`, `3.1kHz`), numbers, hex addresses or text, and refuses values the map
  doesn't allow.
- **Backups:** every read and every pre-write state is saved in `~/.local/share/kobby-ng/backups/`.
- **What gets written:** only the function area (0x00-0x2B, checksum recomputed) and the messages (0x40-0xEF), and
  only the areas that changed.
- **Status:** reading and writing both work on a real PA3E6-1B (written from the GUI: power-on message,
  preformed messages, settings).

The GUI:
- one tab per settings group;
- changed values turn orange with their old value next to them, and invalid ones are flagged and block writing;
- **Read pager** and **Write to pager** ask you to switch the pager on at the right moment.

---

## `necrom.py`

```sh
tools/necrom.py ERM1BV3.ROM > erm1bv3.txt      # NEC's ROM map as text
tools/necrom.py GOODREAD                        # a file saved by UCP (F8) uses the same scrambling
```

---

## Arduino sketches

| Sketch | |
|---|---|
| `tools/arduino/kobby_bridge` | USB serial ↔ the pager's inverted 1200 bit/s TTL serial. Inverted by default (`-DINVERT_LOGIC=0` for normal); the LED blinks once (inverted) or twice (normal) at start-up |
| `tools/arduino/kobby_scope` | timing probe at 115200 baud: sends STX in either polarity and records every edge on the pager's TX for 300 ms (`port_scope.py` drives it) |

```sh
arduino-cli compile --fqbn arduino:avr:uno tools/arduino/kobby_bridge
arduino-cli upload  --fqbn arduino:avr:uno -p /dev/ttyACM0 tools/arduino/kobby_bridge
```

Wiring is in [PROGRAMMING_PORT.md](PROGRAMMING_PORT.md).

---

## Programming-port diagnostics

These were used to work out the port. They are not needed to use the programmer.

| Tool | |
|---|---|
| `pager_serial.py PORT [--send "02"] [--log FILE]` | listen to the port. Shows each byte as 8N1 and as 7E1 with a parity check |
| `port_scope.py PORT [--wait 30] [--polarity normal\|inverted\|both]` | with `kobby_scope` on the Uno: pulse widths, fitted bit rate, decoded bytes. `--wait` opens the port first and gives you time to switch the pager on |
| `run_ucp.sh NEC_DIR [ttyACM0\|proxy]` | run NEC's UCP v6.71 in DOSBox-X, on the serial port or on a TCP nullmodem |
| `ucp_proxy.py PORT [--log FILE]` | relay between DOSBox-X's nullmodem and the bridge: raises CTS/DSR, converts parity, logs every byte. **Blocks writes** unless `--allow-write` |
