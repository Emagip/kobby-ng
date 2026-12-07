# Over-the-air programming

ERMES lets a network change some of the settings stored in a pager by radio (ETS 300 133-4 §10.7, Tables 12-14).
This page explains what each item does, how the message is built, and how to test it on a real pager. Both
`kobby_tx.py remote` and the web console's "Over-the-air programming" tab send these messages.

Supporting it is **optional** for pagers. A pager that doesn't support it ignores the message, so nothing happens
and nothing breaks. Whether the NEC PA3E6-1B supports it is not known yet; see [section 5](#5-the-nec-pa3e6-1b).

## 1. The one rule: send it to the pager's own address

The programming message is addressed to the pager you want to change, at its own **basic address**: the address it
already answers to (the one in its memory, `ADDRESS1` on an NEC pager). The values to store travel inside the
message.

> A common mistake is to put the *new* initial address, or the address you'd like the pager to get, in the
> address field. The message then goes to an address no pager has, and nothing happens. The console warns you when
> the address isn't one of your receivers.

## 2. What can be changed

| Item | `kobby_tx.py remote …` | Add | Remove | Back to default |
|---|---|---|---|---|
| **Extra initial address** | `address --ia 0x2AAAA` | the pager also answers to a new address | forgets that one | forgets every extra address |
| **Paging area** | `paging_area --set-pa 5` | accept pages in that paging area | stop accepting it | accept all 64 paging areas |
| **Associated operator** | `operator --set-operator 4` | treat that network as home | stop | only its own network |
| **Home battery saving** | `home_ss --sm 0b11111 --nl 0` | *replaces* the subsequence mask (SM) and HNL | (ignored) | SM 11111, HNL 0 |
| **Away battery saving** | `away_ss --sm 0b11111 --nl 2` | *replaces* SM and ENL | (ignored) | SM 11111, ENL 2 |

The pager's basic address can never be erased (§10.7).

### Extra initial address: a second address for the same pager
A local address is 22 bits: an 18-bit **initial address** and a 4-bit **batch** (the batch the pager wakes up in,
A-P). The message carries only the 18-bit initial address. The pager keeps its own batch, because every address of a
pager must be in the same batch (§4.1). So:

```
new address = (extra initial address << 4) | the pager's batch

pager at 0x123456   ->  initial address 0x12345, batch 6 (G)
add initial address 0x2AAAA  ->  the pager now also answers to 0x2AAAA6
```

The console works this out for you as you type. Operators used this to give several pagers a **common address**:
one page to it reaches all of them, as an information service or a team. It is also a way to add a second
number to a pager without reprogramming it by cable. The zone, country and operator sent with it are ignored by the
pager (Table 14, note 1).

### Paging area
A pager can be told to accept pages only in some paging areas (`PA` in the system information). This only matters
when the pager checks the paging area; an NEC pager with `HOMPA` off accepts every area anyway, so you'd see no
change.

### Associated operator
Adds another network identity (zone, country, operator) that the pager treats as home, so it receives there without
the roaming procedure.

### Battery saving (SM, HNL, ENL)
- **SM:** a 5-bit mask of the subsequences of each minute the pager wakes in. The least significant bit is
  subsequence 0, the most significant subsequence 4 (§11.3).
- **HNL / ENL:** how many cycles (minutes) it skips: 0 = every minute, 1 = every 2nd, … 5 = every 32nd (§11.4).
  HNL applies at home, ENL elsewhere.

"Add" replaces both values; "back to default" sets SM 11111, HNL 0, ENL 2. A pager set to wake rarely will miss
pages sent at other times, so this is the item to be careful with.

## 3. How the message is built

An ordinary message header with the additional-information bit set, sent to the pager's address with a message
number, followed by the programming data:

```
header (36 bits)  : address (22) | number (5) | EB | AII=1 | AIT=010 | AIN (4)
AIF (data)        : F (2) | the values for that item
                    F: 00 add/replace, 01 remove, 10 back to default
```

| Item | AIN | AIF after F |
|---|---|---|
| extra initial address | 0001 | zone (3) + country (7) + operator (3) + initial address (18) |
| paging area | 0010 | zone + country + operator + paging area (6) |
| associated operator | 0100 | zone (3) + country (7) + operator (3) |
| home battery saving | 1000 | SM (5) + HNL (3) |
| away battery saving | 0111 | SM (5) + ENL (3) |

It goes out like any page: the pager's initial address in its batch, then the message, BCH-coded and interleaved.
`tools/ermes_rx.py` decodes it from a capture and shows the item and values. More on the format:
[ERMES.md §7.5](ERMES.md#75-remote-programming-107-tables-12-14).

## 4. How to test it on a real pager

The extra initial address is the easiest test: the result is visible (a page arrives or not) and it can be undone.

1. **Back up the pager.** Read it with the programmer and keep the image:
   ```sh
   tools/kobby_prog.py read -o before.bin
   ```
2. **Pick an extra initial address and work out the new address.** With the pager at `0x123456` (batch G) and the
   initial address `0x2AAAA`, the new address is `0x2AAAA6`. `tools/kobby_tx.py info --address 0x2AAAA6` shows its
   batch: it must be the pager's own.
3. **Check it doesn't receive the new address yet.** Page `0x2AAAA6`: nothing should arrive.
4. **Send the programming message to the pager's own address:**
   ```sh
   tools/kobby_tx.py remote address --address 0x123456 --ia 0x2AAAA --confirm --hackrf
   ```
   In the console: Over-the-air programming tab, address `0x123456`, item "extra initial address", function "add",
   initial address `0x2AAAA`, tick the confirmation, send.
   The pager may beep, show something, or nothing at all.
5. **Page the new address again.** If it arrives, the pager supports remote programming.
6. **Read the pager again** and compare, to see where it stored the change:
   ```sh
   tools/kobby_prog.py read -o after.bin
   cmp -l before.bin after.bin
   ```
7. **Undo:** send the same message with `--function remove` (or "remove" in the console), then check that the new
   address no longer arrives.

Prefer "remove" over "back to default" for the extra address: "back to default" removes *every* extra address, and
on a pager from a real network one of them may be a service the operator added.

## 5. The NEC PA3E6-1B

- **What we know:** NEC's memory map has a "REMOTE" area (0x2C-0x37) with its own checksum (`RCKS`).
- **The unit read here:** that area held a complete address block, with network codes and a local address in the
  same batch as address 1. That block was identical to the second ("INF") address.
- **What that suggests:** the pager supports remote programming, and the operator may have added the information
  address over the air. This is not confirmed.
- **The risk:** `kobby_prog.py` cannot write this area back (NEC's map doesn't open it to writing). If a test
  changes it, the backup records the old contents, but restoring them would need over-the-air programming again.

So for a Kobby:
- Use a new initial address that is not the INF one.
- Undo with "remove", not "back to default".
- Read the pager before and after.
- **Battery saving:** the spec defaults (SM 11111, HNL 0, ENL 2) are what Kobby programmed. "Back to default" on
  those items therefore changes nothing.
