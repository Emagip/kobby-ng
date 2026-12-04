# Changelog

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
