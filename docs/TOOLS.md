# Tools reference

Every program is in `tools/` and runs from the repository root. All have `--help`.

| Tool | Purpose |
|---|---|
| [`kobby_tx.py`](#kobby_txpy-the-transmitter) | ERMES transmitter: pages, group calls, long messages, live network, remote programming |
| [`kobby_web.py`](#kobby_webpy-web-console) | a live network with background traffic, run from a web page or a JSON API |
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
| `info --address A` | how the address is paged: the address in hex, decimal and NEC's TOKYO HEX, the 35-bit RIC, initial address, batch, slot and timing on each channel, the minutes every battery-saving setting watches, how much text fits in one batch. `A` everywhere: `0x318E40`, `3247680` or `nec-C63900` (TOKYO HEX, the local address × 4; see [ERMES.md](ERMES.md#writing-an-address-down)) |
| `page --address A --text T` | send one call. After `--lead` seconds of network-only signal, the call is sent every subsequence (12 s) until `--duration` ends. A message longer than one batch is sent once (`--repeat` overrides) |
| `sweep --address A --operators 0-7 [--pas 0-63]` | try network codes one after another; each page's text names the code it used (`OP3 PA0`) |
| `serve` | transmit continuously and take pages from stdin and/or a TCP port while on air; optionally background traffic (`--traffic`) and random pages to your receivers (`--random`) |
| `remote ITEM --address A …` | over-the-air programming (ETS 300 133-4 §10.7); needs `--confirm` |
| `latest-number --address A` | send the receiver its latest message number |

### Network options (all commands)
| Option | Default | |
|---|---|---|
| `--zone`, `--country`, `--operator` | 2, 8, 3 | the operator identity; France = zone 2 country 08; Kobby used operator 3 |
| `--pa` | 0 | paging area 0-63 |
| `--fsi` | 30 | frequency subset indicator; 30 reaches every pager |
| `--channel` | 1 | `1`-`16`, a list `1,8`, or `all` (all 16 at once, each 12 dB weaker) |
| `--network-version MAIN.SUB` | none | (ed.2) run an edition 2 network with this I1 version, e.g. `2.1`; allows the options marked (ed.2). Without it the network is edition 1 ([ERMES.md](ERMES.md#two-editions)) |
| `--ssi` | time | `time` alternates time/date, one type per subsequence; (ed.2) `spec` rotates SSIT 0-12 batch by batch |
| `--eti`, `--bai` | off | set these SI flags in every batch |
| `--group-same-batch` | off | group calls: each member's pointer in the batch of its initial address (ETS 300 133-5 Fig.16); by default in a later batch (§10.3) |
| `-v` | | print every scheduling event (which batch carried what) |

### Message options (`page`, `sweep`)
| Option | |
|---|---|
| `--text` | the message |
| `--numeric`, `--tone`, `--data` | category; the default is alphanumeric; `--data` takes a string of 0/1 |
| `--urgent`, `--alert 0-7` | urgent flag, alert type |
| `--number N`, `--no-number` | force a message number; or (ed.2) send 0 (numbering off). Otherwise numbers count 1-31 per address in `.kobby_state.json` (`KOBBY_STATE` overrides the path) |
| `--long [--part-chars 300]` | use the long-message procedure: parts with a link counter, one per subsequence; AIT 001 in every part, (ed.2) the first part AIT 000 |
| `--group A2,A3…` | group call: `--address` and these addresses get the text once through a common temporary address |
| `--home Z,CC,OP` | the receiver is roaming; its home network (sets the external bit and adds the OPID) |
| `--charset N` | (ed.2) alphanumeric text in an additional character set, with its indicator: `5` Cyrillic (table B.13), `0` the basic set |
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
- **Repeats:** `--repeats` (default 1) sends each page in that many subsequences, with the same number, so the pager
  shows it once. Raise it if pages get lost.
- **Listening:** the TCP port listens on 127.0.0.1 only.

**Simulated traffic.** `serve` can also do what the web console's Traffic tab does, without a browser:

```sh
tools/kobby_tx.py serve --traffic 6 --hackrf                          # a busy network: 6 background pages a minute
tools/kobby_tx.py serve --random 0x123456:10 --hackrf                 # random pages to your pager, ~10 an hour
tools/kobby_tx.py serve --traffic 6 --random 0x123456 --random 0x0ABCD6:2 --mine 0x2468AC --listen 2147 --hackrf
```

| Option | Default | |
|---|---|---|
| `--traffic PER_MINUTE` | 0 | background pages to made-up receivers (up to 120 a minute), so the channel looks like a busy network. Off by default in `serve` |
| `--random ADDRESS[:RATE]` | rate 6 | send random pages to this receiver, RATE per hour (up to 600), as if people were paging it. Repeat for several receivers. They are numbered like your own pages, so the pager files each one as a new message, and they are printed as they are queued (`random page: queued 123456 #4: Rappelle-moi au 06 12 34 56 78`). Mix: 1 numeric to 3 alphanumeric |
| `--mine A,B` | | your receivers: background pages never use one of their initial addresses, so they are never woken by them. The `--random` receivers and every address you page are added on their own |
| `--templates FILE` | `~/.config/kobby-ng/templates.txt` | what random pages say: the file the web console saves, or the defaults in `ermes/templates.txt` while it doesn't exist. See [message templates](#message-templates) |

Background pages are sent once each, and random pages use `--repeats`. The rates and mixes are fixed for the run;
to change them while on air, use the web console.

### `remote`
```sh
tools/kobby_tx.py remote address     --address A --ia 0x2AAAA --confirm --hackrf     # add an initial address
tools/kobby_tx.py remote paging_area --address A --function default --confirm --hackrf   # accept every PA
tools/kobby_tx.py remote home_ss     --address A --sm 0b11111 --nl 0 --confirm --hackrf  # wake every minute
```
- **Items:** `address`, `paging_area` (`--set-pa`), `operator`, `home_ss` / `away_ss` (`--sm`, `--nl`).
- **Functions:** `--function add|remove|default`.
- **Send it to the pager's own address.** What each item does, how the message is built, and a step-by-step test:
  [REMOTE_PROGRAMMING.md](REMOTE_PROGRAMMING.md).
- **Only some receivers support this**, and it changes what they store. On the NEC PA3E6-1B it would touch the
  remote-programming area (0x2C-0x37), which `kobby_prog.py` cannot write back. Untested on hardware.

---

## `kobby_web.py`: web console

A network that stays on air, like a real one, controlled from a browser. Background traffic is a stream of random
pages to made-up receivers. Everything else can be changed while it transmits.

```sh
tools/kobby_web.py --mine 0x123456                 # simulation: no radio, to try the console
tools/kobby_web.py --mine 0x123456 --hackrf        # on air
tools/kobby_web.py --random 0x123456:6 --hackrf    # and page 0x123456 at random, about 6 times an hour
# then open http://127.0.0.1:8073/
```

| Tab | |
|---|---|
| **Messages** | pages of every category, group calls, long messages, roaming, character sets, urgent/alert, number; buttons for the NEC preformed-message codes `--01` … `--10`; **Repeats**: how many subsequences each page is sent in by default (1-50; also used by programming and random pages); a list of what was sent and its status |
| **Over-the-air programming** | remote programming (§10.7), behind a confirmation box. It shows the address an "extra initial address" gives the pager, with a button to page it, and warns when the address isn't one of your receivers. Also the latest message number (§10.6) |
| **Help** | how the console works, and a guide to over-the-air programming with a test procedure |
| **Network & SSI** | zone, country, operator, paging area, FSI, ETI, BAI; which SSI types are sent (spec, time, or a custom rotation); a fixed 14-bit field for any SSIT 0-15; the I1 version; the date and hour given to pagers |
| **Traffic** | background pages per minute (0-120), the mix of tone/numeric/alphanumeric, the urgent share, the receivers to leave alone; **random pages to your receivers**: per receiver a rate (pages per hour), a mix and an urgent share, switched on or off. The mix is three weights (tone, numeric, alphanumeric): each page is of one kind, chosen in proportion to them, and the share each gives is shown under it |
| **Message templates** | edit what random pages say, check and preview the result, use it now or save it; load the defaults; the list of placeholders |

A transmitter log runs alongside every tab. Changes apply from the next subsequence prepared, up to
`--buffer-seconds` plus 12 s later.

| Option | Default | |
|---|---|---|
| `--mine A,B` | | your receivers. Background traffic never uses one of their initial addresses, so they are never woken by it. Every address you page joins the list |
| `--traffic` | 6 | background pages per minute; 0 for none |
| `--random ADDRESS[:RATE]` | rate 6 | send random pages to this receiver, RATE per hour (up to 600), as if people were paging it. Repeat for several receivers. They are numbered like your own pages, so the pager files each as a new message. Default mix: 1 numeric to 3 alphanumeric |
| `--templates FILE` | `~/.config/kobby-ng/templates.txt` | the message templates: read at start (the defaults in `ermes/templates.txt` while the file doesn't exist), written when you save from the console |
| `--repeats` | 1 | subsequences each request is sent in, 1-50; changeable in the Messages tab or with `POST /api/repeats`. Raise it to 2 or 3 if pages get lost |
| `--port`, `--host` | 8073, 127.0.0.1 | where it listens |
| `--token` | | require a token. Listening on anything but loopback always does; one is generated and printed if not given |
| `--open` | | open the page in a browser |
| `--duration` | | stop after this long (needed with `--out`) |

It also takes the network and radio options of `kobby_tx.py`. Without `--hackrf` or `--out` it runs as a
simulation: it modulates at the radio's pace and throws the samples away. Message numbers are only saved in
`.kobby_state.json` when it is on air.

**The date and hour:** the SSI carries hour, day, month and year. The minutes come from the cycle number, which
follows the real clock, so the console moves the pagers' clock by whole hours only.

### Message templates
What random pages say, background traffic and random pages alike. The format is plain text: one template per line,
under `[alpha]` or `[numeric]`, with `#` comments. A page picks a line of its kind at random and fills in the
placeholders:

```
[alpha]
Rappelle-moi au {phone}
RDV {time} {pick:gare de Lyon|Chatelet|au cafe}
Code porte : {digits:4}{letter}

[numeric]
{phone}
{time:.}
```

| Placeholder | Gives |
|---|---|
| `{phone}`, `{mobile}`, `{landline}` | a French number: `01 45 67 89 12`, `06 …`, `01`-`05 …` |
| `{time}`, `{time:.}` | a random time: `18h30`, `18.30` (the text after the colon is the separator) |
| `{now}`, `{now:.}` | the time the pagers are given now |
| `{date}`, `{date:.}` | a date in the next two weeks: `12/03`, `12.03` |
| `{day}`, `{name}` | a day of the week, a first name |
| `{num:10-99}`, `{digits:4}`, `{letter}` | a number in a range, random digits, a capital letter |
| `{pick:a\|b\|c}` | one of the choices |
| `{{`, `}}` | literal braces |

Templates are checked when loaded. Each is expanded several times, and numeric ones must fit the numeric character
set (0-9, space, `/`, `U`, `-`, `.`, `%`), so use `{time:.}` there. A file with a bad line is refused, with the line
at fault.

### API
JSON in, JSON out. Errors come back as `{"error": "..."}` with status 400.

| Request | Body | |
|---|---|---|
| `GET /api/status` | | mode, channels, cycle/SSN now, network and SSI (with the field each sent type carries), traffic, your receivers, calls on air, message numbers, the default repeats |
| `GET /api/log?since=ID` | | transmitter log lines after ID |
| `GET /api/history` | | what was sent from the console |
| `POST /api/page` | the same fields as `serve`, plus `repeats` | a page, group call (`group`) or long message (`long`) |
| `POST /api/remote` | `address`, `what`, `function`, `ia`, `set_pa`, `set_operator`, `zone`, `country`, `sm`, `nl`, `home`, `number`, `repeats`, **`"confirm": true`** | remote programming |
| `POST /api/latest` | `address`, `number` (default: the last sent) | latest message number |
| `POST /api/network` | any of `zone`, `country`, `operator`, `pa`, `fsi`, `eti`, `bai`, `ssi_mode` (`spec`/`time`/`custom`), `ssi_types` (`"0,1,2"`), `ssi_fields` (`{"3": "0x1234"}`), `ivr1` (`"2.1"` for edition 2, `""` for edition 1), `clock_set` (`"2005-06-30T23:00"`), `clock_hours`, `clock_reset` | change the network from the next subsequence |
| `POST /api/repeats` | `{"repeats": 1}` | the default repeats, for requests that don't give `repeats` and for random pages |
| `POST /api/traffic` | any of `rate`, `mix` (`{"tone": 1, "numeric": 3, "alpha": 4}`), `urgent_share`, `exclude` | change the background traffic |
| `POST /api/random` | `{"targets": [{"address": "0x123456", "rate": 6, "mix": {"numeric": 1, "alpha": 3}, "urgent_share": 0, "enabled": true}]}` | replace the list of receivers that get random pages (an empty list stops them) |
| `GET /api/templates` | | the templates in use (text, counts, file, placeholders) |
| `GET /api/templates/default` | | the text of the default templates |
| `POST /api/templates` | `text`, `save` (true to write the file) | use these templates; refused with the line at fault if one doesn't work |
| `POST /api/templates/preview` | `text` (default: those in use), `count` | sample messages, without changing anything |

Numbers can be JSON numbers or strings (`"0x123456"`, `"0b10101"`).

```sh
curl -s -H 'Content-Type: application/json' -d '{"address": "0x123456", "text": "Bonjour"}' http://127.0.0.1:8073/api/page
curl -s -H 'Content-Type: application/json' -d '{"operator": 3, "clock_set": "2005-06-30T23:00"}' http://127.0.0.1:8073/api/network
```

**Safety:**
- **Browser protections:** a POST must have `Content-Type: application/json` and, if it has an `Origin`, come from
  the console's own page. Requests with another `Host` header are refused. Together these stop another web site open
  in the same browser from making it transmit.
- **Remote programming** needs `"confirm": true`.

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
