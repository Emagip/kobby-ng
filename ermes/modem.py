"""4-PAM/FM (4-level FSK) modem for ERMES (ETS 300 133-4 clause 8).

    symbol  frequency offset
      10      +4687.5 Hz
      11      +1562.5 Hz
      01      -1562.5 Hz
      00      -4687.5 Hz

3125 symbols/s, Gray-coded, continuous phase. The premodulation filter is a
Gaussian low-pass with a 3.9 kHz 3 dB bandwidth, a close linear-phase
stand-in for the 10th-order Bessel filter the spec's mask is drawn around.
"""

import numpy as np

from .protocol import SYMBOL_RATE

DEVIATION_UNIT = 1562.5  # Hz per level step; levels are -3, -1, +1, +3
INTERMEDIATE_SPS = 16
INTERMEDIATE_RATE = SYMBOL_RATE * INTERMEDIATE_SPS  # 50 kHz
PREMOD_3DB_HZ = 3900.0

# index = 2*b1 + b0  ->  level
_LEVELS = np.array([-3, -1, 3, 1], dtype=np.float64)  # 00, 01, 10, 11


def bits_to_levels(bits) -> np.ndarray:
    b = np.asarray(bits, dtype=np.int8)
    if b.size % 2:
        raise ValueError("bit count must be even")
    pairs = b.reshape(-1, 2)
    return _LEVELS[pairs[:, 0] * 2 + pairs[:, 1]]


def levels_to_bits(levels) -> np.ndarray:
    """Inverse of bits_to_levels for integer levels -3, -1, 1, 3."""
    lv = np.asarray(levels)
    out = np.empty((lv.size, 2), dtype=np.uint8)
    out[:, 0] = lv > 0
    out[:, 1] = np.abs(lv) == 1
    return out.reshape(-1)


def gaussian_kernel(rate: float, bandwidth_3db: float = PREMOD_3DB_HZ) -> np.ndarray:
    sigma = np.sqrt(np.log(2)) / (2 * np.pi * bandwidth_3db) * rate
    half = int(np.ceil(4 * sigma))
    t = np.arange(-half, half + 1)
    k = np.exp(-0.5 * (t / sigma) ** 2)
    return k / k.sum()


class Modulator:
    """Streaming modulator: feed bits, get complex baseband with continuous phase."""

    def __init__(self, sample_rate: float = 2e6, if_offset: float = 0.0, amplitude: float = 0.9):
        ratio = sample_rate / INTERMEDIATE_RATE
        if abs(ratio - round(ratio)) > 1e-9 or ratio < 1:
            raise ValueError(f"sample rate must be a multiple of {INTERMEDIATE_RATE:.0f} Hz")
        if abs(if_offset) + 8e3 > sample_rate / 2:
            raise ValueError("IF offset puts the signal outside the sample bandwidth")
        self.sample_rate = float(sample_rate)
        self.ratio = int(round(ratio))
        self.if_offset = float(if_offset)
        self.amplitude = amplitude
        self.kernel = gaussian_kernel(INTERMEDIATE_RATE)
        self.half = len(self.kernel) // 2
        self.history = None
        self.phase = 0.0

    def _filtered_frequency(self, levels: np.ndarray) -> np.ndarray:
        freq = np.repeat(levels * DEVIATION_UNIT, INTERMEDIATE_SPS)
        if self.history is None:
            self.history = np.full(2 * self.half, freq[0] if freq.size else 0.0)
        x = np.concatenate((self.history, freq))
        self.history = x[-2 * self.half :]
        return np.convolve(x, self.kernel, mode="valid")

    def modulate(self, bits) -> np.ndarray:
        """Modulate bits (even count) and return complex64 samples."""
        levels = bits_to_levels(bits)
        if levels.size == 0:
            return np.zeros(0, dtype=np.complex64)
        freq = self._filtered_frequency(levels)
        freq = np.repeat(freq, self.ratio) + self.if_offset
        phase = self.phase + 2 * np.pi * np.cumsum(freq) / self.sample_rate
        self.phase = float(np.mod(phase[-1], 2 * np.pi))
        return (self.amplitude * np.exp(1j * phase)).astype(np.complex64)

    def modulate_chunks(self, bits, chunk_symbols: int = SYMBOL_RATE):
        """Yield the modulated signal one chunk (default one second) at a time."""
        bits = np.asarray(bits, dtype=np.int8)
        step = 2 * chunk_symbols
        for start in range(0, bits.size, step):
            yield self.modulate(bits[start : start + step])


def to_cs8(iq: np.ndarray) -> bytes:
    """Interleaved signed 8-bit I/Q, the format hackrf_transfer reads."""
    out = np.empty(iq.size * 2, dtype=np.int8)
    out[0::2] = np.clip(np.round(iq.real * 127), -127, 127)
    out[1::2] = np.clip(np.round(iq.imag * 127), -127, 127)
    return out.tobytes()


def to_cs16(iq: np.ndarray) -> bytes:
    """Interleaved signed 16-bit I/Q (PortaPack Mayhem .C16)."""
    out = np.empty(iq.size * 2, dtype="<i2")
    out[0::2] = np.clip(np.round(iq.real * 32767), -32767, 32767)
    out[1::2] = np.clip(np.round(iq.imag * 32767), -32767, 32767)
    return out.tobytes()


def to_cf32(iq: np.ndarray) -> bytes:
    return iq.astype(np.complex64).tobytes()


FORMATS = {"cs8": to_cs8, "cs16": to_cs16, "cf32": to_cf32}


def load_iq(data: bytes, fmt: str) -> np.ndarray:
    """Read a raw capture: cu8 (rtl_sdr), cs8 (hackrf), cs16, cf32."""
    if fmt == "cu8":
        raw = np.frombuffer(data, dtype=np.uint8).astype(np.float32) - 127.5
        scale = 127.5
    elif fmt == "cs8":
        raw = np.frombuffer(data, dtype=np.int8).astype(np.float32)
        scale = 127.0
    elif fmt == "cs16":
        raw = np.frombuffer(data, dtype="<i2").astype(np.float32)
        scale = 32767.0
    elif fmt == "cf32":
        return np.frombuffer(data, dtype=np.complex64).copy()
    else:
        raise ValueError(f"unknown format {fmt}")
    raw = raw[: raw.size // 2 * 2]
    return (raw[0::2] + 1j * raw[1::2]) / scale


def discriminate(iq: np.ndarray, sample_rate: float, if_offset: float = 0.0) -> np.ndarray:
    """FM-demodulate to instantaneous frequency (Hz) at the 50 kHz intermediate rate."""
    ratio = sample_rate / INTERMEDIATE_RATE
    if abs(ratio - round(ratio)) > 1e-9 or ratio < 1:
        raise ValueError(f"sample rate must be a multiple of {INTERMEDIATE_RATE:.0f} Hz")
    ratio = int(round(ratio))
    x = np.asarray(iq, dtype=np.complex64)
    if if_offset:
        n = np.arange(x.size)
        x = x * np.exp(-2j * np.pi * if_offset * n / sample_rate).astype(np.complex64)
    usable = x.size // ratio * ratio
    x = x[:usable].reshape(-1, ratio).mean(axis=1)  # boxcar low-pass + decimate
    # mild channel filter at the intermediate rate (about +-10 kHz)
    k = gaussian_kernel(INTERMEDIATE_RATE, 10e3)
    x = np.convolve(x, k, mode="same")
    d = np.angle(x[1:] * np.conj(x[:-1])) * INTERMEDIATE_RATE / (2 * np.pi)
    return np.concatenate(([d[0] if d.size else 0.0], d))
