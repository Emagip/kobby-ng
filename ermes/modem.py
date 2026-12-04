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


def lowpass_taps(rate: float, cutoff: float, transition: float, multiple: int = 1) -> np.ndarray:
    """Blackman-windowed sinc low-pass, unity DC gain, length a multiple of `multiple`."""
    n = int(np.ceil(5.5 * rate / transition))
    n += (-n) % multiple
    t = np.arange(n) - (n - 1) / 2
    h = np.sinc(2 * cutoff / rate * t) * np.blackman(n)
    return h / h.sum()


class MultiModulator:
    """Several ERMES channels summed into one complex baseband stream.

    Each channel is modulated at a 500 kHz composite rate at its offset from the
    group centre, the sum is interpolated to the output rate with a polyphase
    FIR, then shifted up by if_offset. 16 channels at 2 Msps run several times
    faster than real time.
    """

    COMPOSITE_RATE = 500e3

    def __init__(self, offsets, sample_rate: float = 2e6, if_offset: float = 0.0, amplitude: float = 0.9):
        offsets = list(offsets)
        span = max(abs(o) for o in offsets) + 10e3
        if span >= self.COMPOSITE_RATE * 0.42:
            raise ValueError("channels span too wide for the composite rate")
        up = sample_rate / self.COMPOSITE_RATE
        if abs(up - round(up)) > 1e-9 or up < 1:
            raise ValueError(f"sample rate must be a multiple of {self.COMPOSITE_RATE:.0f} Hz for several channels")
        if abs(if_offset) + span > sample_rate / 2:
            raise ValueError("IF offset puts the channels outside the sample bandwidth")
        self.up = int(round(up))
        self.sample_rate = float(sample_rate)
        self.if_offset = float(if_offset)
        self.mods = [Modulator(self.COMPOSITE_RATE, off, amplitude=1.0) for off in offsets]
        # The channels sit on a regular 25 kHz grid and carry near-identical data, so
        # equal start phases would add up coherently into tall peaks. Schroeder
        # phases (pi k^2 / N) keep the composite's crest factor low.
        for k, m in enumerate(self.mods):
            m.phase = float(np.pi * k * k / len(self.mods))
        # Sum of N unit phasors: rms sqrt(N); 3x rms headroom clips about 1e-4 of samples.
        self.scale = amplitude / (3 * np.sqrt(len(offsets))) if len(offsets) > 1 else amplitude
        if self.up > 1:
            stop = self.COMPOSITE_RATE - span
            h = lowpass_taps(self.sample_rate, (span + stop) / 2, stop - span, self.up) * self.up
            self.phases = [h[p :: self.up] for p in range(self.up)]
            self.history = np.zeros(len(self.phases[0]) - 1, dtype=np.complex64)
        self.mix_phase = 0.0

    def modulate(self, bits_per_channel) -> np.ndarray:
        parts = [m.modulate(b) for m, b in zip(self.mods, bits_per_channel)]
        comp = np.sum(parts, axis=0) * self.scale
        if self.up > 1:
            x = np.concatenate((self.history, comp))
            self.history = x[len(x) - len(self.history) :]
            y = np.empty(comp.size * self.up, dtype=np.complex64)
            for p, taps in enumerate(self.phases):
                y[p :: self.up] = np.convolve(x, taps, mode="valid")
        else:
            y = comp.astype(np.complex64)
        if self.if_offset:
            n = np.arange(y.size)
            phase = self.mix_phase + 2 * np.pi * self.if_offset * n / self.sample_rate
            self.mix_phase = float(np.mod(phase[-1] + 2 * np.pi * self.if_offset / self.sample_rate, 2 * np.pi))
            y = y * np.exp(1j * phase).astype(np.complex64)
        return y

    def modulate_chunks(self, bits_per_channel, chunk_symbols: int = SYMBOL_RATE):
        arrays = [np.asarray(b, dtype=np.int8) for b in bits_per_channel]
        step = 2 * chunk_symbols
        for start in range(0, arrays[0].size, step):
            yield self.modulate([a[start : start + step] for a in arrays])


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
    """FM-demodulate to instantaneous frequency (Hz) at the 50 kHz intermediate rate.

    Selects one 25 kHz channel: mix it to 0 Hz, boxcar-decimate to 200/100/50 kHz,
    then a sharp FIR (11 kHz cutoff) rejects the neighbouring channels.
    """
    ratio = sample_rate / INTERMEDIATE_RATE
    if abs(ratio - round(ratio)) > 1e-9 or ratio < 1:
        raise ValueError(f"sample rate must be a multiple of {INTERMEDIATE_RATE:.0f} Hz")
    x = np.asarray(iq, dtype=np.complex64)
    if if_offset:
        n = np.arange(x.size)
        x = x * np.exp(-2j * np.pi * if_offset * n / sample_rate).astype(np.complex64)
    stage = next(r for r in (200e3, 100e3, 50e3) if abs(sample_rate / r - round(sample_rate / r)) < 1e-9)
    first = int(round(sample_rate / stage))
    usable = x.size // first * first
    x = x[:usable].reshape(-1, first).mean(axis=1)
    x = np.convolve(x, lowpass_taps(stage, 11e3, 8e3).astype(np.complex64), mode="same")
    x = x[:: int(round(stage / INTERMEDIATE_RATE))]
    d = np.angle(x[1:] * np.conj(x[:-1])) * INTERMEDIATE_RATE / (2 * np.pi)
    return np.concatenate(([d[0] if d.size else 0.0], d))
