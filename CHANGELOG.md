# Changelog

## v0.1.0 (2026-12-04)
- ERMES encoder from ETS 300 133-4: BCH(30,18), batch/subsequence framing, depth-9 interleaving,
  SI/SSI (with clock and date), alphanumeric/numeric/tone messages, 16-channel timing shifts.
- 4-FSK modulator with a Gaussian premod filter, continuous phase across chunks, IF offset, ppm correction.
- `tools/kobby_tx.py`: `info`, `page` and `sweep` (operator/PA search); live HackRF output or cs8/.C16/cf32 files.
- Reference receiver and `tools/ermes_rx.py` capture decoder; loopback tests with noise.
- `tools/necrom.py`: decoder for NEC UCP v6.71 .ROM files; PA3E6-1B codeplug map documented.
