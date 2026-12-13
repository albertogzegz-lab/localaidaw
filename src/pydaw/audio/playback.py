"""Lock-free real-time playback wrapper for pre-rendered stereo buffers."""

from __future__ import annotations

import threading
import numpy as np

try:
    import sounddevice as sd  # type: ignore

    HAS_SOUNDDEVICE = True
except ImportError:  # pragma: no cover - optional dependency
    sd = None  # type: ignore
    HAS_SOUNDDEVICE = False


class RealtimePlayer:
    """Streams pre-rendered float32 stereo buffers via PortAudio without Python DSP in callbacks."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stream = None
        self._buffer: np.ndarray = np.zeros((0, 2), dtype=np.float32)
        self._cursor: int = 0

    @staticmethod
    def is_available() -> bool:
        return HAS_SOUNDDEVICE and sd is not None

    def play(self, stereo: np.ndarray, sample_rate: int = 48000) -> None:
        if not self.is_available():
            raise RuntimeError("sounddevice is not installed")
        self.stop()

        buf = np.ascontiguousarray(stereo, dtype=np.float32)
        if buf.ndim != 2 or buf.shape[1] != 2:
            raise ValueError(f"Expected (N, 2) stereo buffer, got {buf.shape}")

        with self._lock:
            self._buffer = buf
            self._cursor = 0

        def _callback(outdata, frames, _time, _status):  # pragma: no cover - hardware callback
            end = self._cursor + frames
            chunk = self._buffer[self._cursor:end]
            n = len(chunk)
            if n > 0:
                outdata[:n] = chunk
            if n < frames:
                outdata[n:] = 0.0
                self._cursor = len(self._buffer)
                raise sd.CallbackStop()
            self._cursor = end

        self._stream = sd.OutputStream(
            samplerate=int(sample_rate),
            channels=2,
            dtype="float32",
            callback=_callback,
        )
        self._stream.start()

    def stop(self) -> None:
        with self._lock:
            if self._stream is not None:
                try:
                    self._stream.stop()
                    self._stream.close()
                finally:
                    self._stream = None
            self._cursor = 0
