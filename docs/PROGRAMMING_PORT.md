# NEC pager programming port

How to talk to an NEC ERMES pager's memory: the PA3E6-1B "Kobby" here; NEC's Skyper uses the same connector. The
original tools were NEC's DOS *Universal Code Programmer* (UCP v6.71) and the **EZ2870** interface box. This page
replaces the box with an Arduino and documents the protocol, worked out from the UCPV671.EXE disassembly and logged
sessions with a real pager.

What is stored where: [NEC_PA3E6-1B_CODEPLUG.md](NEC_PA3E6-1B_CODEPLUG.md); every setting:
[PA3E6-1B_SETTINGS.md](PA3E6-1B_SETTINGS.md).

## 1. Electrical

The port is in the battery compartment. It carries:

| Signal | Notes |
|---|---|
| GND | |
| Pager TX | **inverted** TTL serial, about 3 V high. **Open drain: it needs a pull-up.** Without one the line sits at 0 V and looks dead |
| Pager RX | inverted TTL serial, 3.3 V logic. Don't drive it with 5 V |
| Presence | tie to **3.3 V**. Switched on with this high, the pager enters programming mode and beeps **three times** |

"Inverted" means idle low: a normal USB-serial adapter idles high and won't work unless it can invert its lines. The
FT232 clone tried here can't: its EEPROM ignores writes. An Arduino with a software serial port can.

### Wiring with an Arduino Uno (`tools/arduino/kobby_bridge`)
```
Uno D11 (to pager) ── 1 kΩ ──┬── pager RX          divider: about 3.4 V high
                             2.2 kΩ
                             │
                            GND
Uno D10 (from pager) ─────────── pager TX          internal pull-up enabled by the sketch
Uno 3.3V ─────────────────────── pager presence
Uno GND ──────────────────────── pager GND
```
- **Board voltage:** for a 3.3 V board (Pro Mini 3.3 V), connect D11 straight to pager RX.
- **Power:** never connect the Uno's 5 V to the pager.
- **Battery:** the pager runs on its own battery.

The sketch bridges USB serial and an inverted `SoftwareSerial` at 1200 bit/s on D10/D11, with `INPUT_PULLUP` on D10.
It passes whole frames: a 7E1 frame and an 8N1 frame are the same length, so a 7E1 byte arrives with its parity bit
as bit 7. The PC side can run 8N1 (and handle parity itself, as `necpager/link.py` does) or 7E1.

### Order matters
Opening the Uno's serial port resets it, and the reset glitch on D11 knocks the pager out of programming mode. So:
1. Open the serial port (the tools do this and wait 2 s).
2. **Then** switch the pager on with the cable attached: three beeps.
3. Talk.

## 2. Line format

**1200 bit/s, 7 data bits, even parity, 1 stop bit** (from the ROM map's `[PROTOCOL]`), inverted levels.

## 3. Protocol

### Connect
| PC sends | Pager answers | |
|---|---|---|
| `02` (STX) | `06` (ACK) | a garbled STX gets `15` (NAK) |
| `41` `A` | entry code | one character per model: `p` (0x70) for the PA3E6-1B. UCP checks it against the `.ROM` file (`[MODEL_NAME]`) |
| the entry code | `06` | now in command mode |

Entry codes found in the UCP v6.71 ROM files: 10AD `b`, 11AD/NEC `a`, 12AD `c`, 20BD `m`, 21A `w`, 22BD `x`, 24B `l`,
26B-*1 `0`, 26BDV1/2 and 14850 `1`, 28BD `:`, 3A `r`, 4x `t`, ERM26EUR `9`, ERM1B `p`.

### Commands
UCP's command table is `F D H E N G`:

| Cmd | Direction | Area | |
|---|---|---|---|
| `D` | read | 0x00-0x3F | function area + remote area + system area |
| `H` | read | 0x40-0xEF | preformed messages |
| `F` | read | 0x00-0x2B | function area; UCP uses it to verify after `E` |
| `E` | write | 0x00-0x2B | function area; byte 0x2B must make the area sum to 0 mod 256 |
| `G` | write | 0x40-0xEF | preformed messages |
| `N` | write | user/system area | the PA3E6-1B's map comments these ranges out; never used here |

### Reading
The PC sends the command letter; the pager answers `06`, then Intel HEX records, then `:00000001FF`:
```
:10000000C96C6AC7636D92AA57ABAAA7C2C2FBB1FB      16 bytes at 0x0000 (each byte XOR 0xAA), checksum
...
:00000001FF
```
**Every data byte is stored and sent XOR 0xAA**: zone 2 reads as `A8`, an empty message byte (0xFF) as `55`. The
record checksum is the usual Intel one, over the bytes as sent.

### Writing (from the UCPV671.EXE disassembly; only tested against the simulated pager)
1. Send the command letter (`E` or `G`), wait for `06`, wait 200 ms.
2. For `E`, set byte 0x2B so that 0x00-0x2B sums to 0 mod 256.
3. Send the area as Intel HEX records of 16 bytes (`:LLAAAA00` + data XOR 0xAA + checksum), each followed by CR LF and
   a **50 ms** pause.
4. Send `:00000001FF` CR LF, wait about 1 s, expect `06`.
5. Read the area back (`F` after `E`, `H` after `G`) and compare.

UCP's "write all" does E/F, N/D and G/H, retrying up to 100 times. `kobby_prog.py` writes only E and/or G, only when
they changed, and always reads the pager first and keeps a backup.

### Checksums
| Range | Rule |
|---|---|
| 0x00-0x2B | sum ≡ 0 (mod 256); 0x2B is `CKS` |
| 0x2C-0x37 | sum ≡ 0 (mod 256); 0x37 is `RCKS` (the remote area, not written by the programmer) |

## 4. Software

| | |
|---|---|
| `tools/kobby_prog.py` / `necpager` | read, edit, write and verify directly, CLI or GUI ([TOOLS.md](TOOLS.md#kobby_progpy-pager-programmer)) |
| `tools/run_ucp.sh` + `tools/ucp_proxy.py` | NEC's own UCP in DOSBox-X through the Arduino, with every byte logged; writes blocked by default |
| `tools/pager_serial.py`, `tools/port_scope.py` | low-level listening and timing |

## 5. How it was found

Each step and what it showed:

1. **The Arduino bridge in inverted mode gave "AUX Time Out" in UCP.** The pager's TX had no pull-up and sat at 0 V.
2. **Normal polarity answered `0x35`.** That was an inverted NAK, read the wrong way up.
3. **Inverted polarity with a pull-up gave `06`.** The handshake works.
4. **Reading it gave a clean dump on the first try.** The programmed address was not the one on the label: the
   operator had reprogrammed it, with operator code 3. With that address and code, the first pages arrived.
