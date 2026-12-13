"""Deterministic Tier-0 spectral, dynamics, and phase mix analyzer."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from pydaw.audio.engine import AudioEngine
from pydaw.core.project import Project

_EPS = 1e-12


def _lin_to_db(val: float) -> float:
    return float(20.0 * np.log10(max(_EPS, float(val))))


@dataclass
class SignalMetrics:
    """Objective audio signal measurements for a stereo buffer."""

    peak_dbfs: float
    rms_dbfs: float
    crest_factor_db: float
    clipped_samples: int
    stereo_correlation: float
    band_energy_db: dict[str, float]

    def to_dict(self) -> dict[str, Any]:
        return {
            "peak_dbfs": round(self.peak_dbfs, 2),
            "rms_dbfs": round(self.rms_dbfs, 2),
            "crest_factor_db": round(self.crest_factor_db, 2),
            "clipped_samples": int(self.clipped_samples),
            "stereo_correlation": round(self.stereo_correlation, 3),
            "band_energy_db": {k: round(v, 2) for k, v in self.band_energy_db.items()},
        }


@dataclass
class MixReport:
    """Master + per-track telemetry and deterministic diagnostic flags."""

    master: SignalMetrics
    tracks: dict[str, SignalMetrics]
    diagnostics: list[dict[str, str]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "master": self.master.to_dict(),
            "tracks": {tid: m.to_dict() for tid, m in self.tracks.items()},
            "diagnostics": list(self.diagnostics),
        }

    def to_compact_kv(self) -> str:
        m = self.master
        flags = ",".join(d["code"] for d in self.diagnostics) or "CLEAN"
        return (
            f"master_peak={m.peak_dbfs:.2f}dBFS master_rms={m.rms_dbfs:.2f}dBFS "
            f"crest={m.crest_factor_db:.2f}dB corr={m.stereo_correlation:.2f} "
            f"bands={m.band_energy_db} flags=[{flags}]"
        )


def analyze_stereo(stereo: np.ndarray, sample_rate: int) -> SignalMetrics:
    """Compute peak, RMS, crest factor, clipping, stereo correlation, and 4-band FFT energy."""
    if len(stereo) == 0:
        empty_bands = {
            "sub_20_80": -120.0,
            "low_mid_80_400": -120.0,
            "mid_400_3k": -120.0,
            "air_3k_16k": -120.0,
        }
        return SignalMetrics(-120.0, -120.0, 0.0, 0, 1.0, empty_bands)

    arr = np.asarray(stereo, dtype=np.float32)
    abs_arr = np.abs(arr)
    peak_lin = float(np.max(abs_arr))
    rms_lin = float(np.sqrt(np.mean(arr * arr)))
    peak_db = _lin_to_db(peak_lin)
    rms_db = _lin_to_db(rms_lin)
    crest_db = max(0.0, peak_db - rms_db)
    clipped = int(np.sum(abs_arr >= 0.999))

    left = arr[:, 0]
    right = arr[:, 1]
    denom = float(np.sqrt(np.sum(left * left) * np.sum(right * right)))
    corr = float(np.sum(left * right) / denom) if denom > _EPS else 1.0
    corr = max(-1.0, min(1.0, corr))

    mono = 0.5 * (left + right)
    # Limit FFT window to <= 262144 samples for fast O(N log N) Tier-0 telemetry
    fft_slice = mono[: min(len(mono), 262_144)]
    window = np.hanning(len(fft_slice)).astype(np.float32)
    spec = np.abs(np.fft.rfft(fft_slice * window)) / max(1.0, float(np.sum(window)) * 0.5)
    power = spec * spec
    freqs = np.fft.rfftfreq(len(fft_slice), d=1.0 / float(sample_rate))

    def _band_db(lo: float, hi: float) -> float:
        mask = (freqs >= lo) & (freqs < hi)
        if not np.any(mask):
            return -120.0
        band_rms = float(np.sqrt(np.sum(power[mask])))
        return _lin_to_db(band_rms)

    bands = {
        "sub_20_80": _band_db(20.0, 80.0),
        "low_mid_80_400": _band_db(80.0, 400.0),
        "mid_400_3k": _band_db(400.0, 3000.0),
        "air_3k_16k": _band_db(3000.0, 16000.0),
    }

    return SignalMetrics(
        peak_dbfs=peak_db,
        rms_dbfs=rms_db,
        crest_factor_db=crest_db,
        clipped_samples=clipped,
        stereo_correlation=corr,
        band_energy_db=bands,
    )


def analyze_project_mix(project: Project, engine: AudioEngine) -> MixReport:
    """Render project stems and emit deterministic MixReport diagnostics."""
    master_buf, stems = engine.render_project(project)
    master_metrics = analyze_stereo(master_buf, project.sample_rate)
    track_metrics = {
        tid: analyze_stereo(buf, project.sample_rate)
        for tid, buf in stems.items()
    }

    diagnostics: list[dict[str, str]] = []
    if master_metrics.clipped_samples > 0:
        diagnostics.append(
            {
                "code": "CLIPPING",
                "severity": "high",
                "target": "master",
                "message": f"Detected {master_metrics.clipped_samples} clipped samples on master bus.",
            }
        )
    elif master_metrics.peak_dbfs > -1.0:
        diagnostics.append(
            {
                "code": "HEADROOM_TIGHT",
                "severity": "medium",
                "target": "master",
                "message": f"Master peak at {master_metrics.peak_dbfs:.2f} dBFS leaves <1 dB headroom.",
            }
        )

    if master_metrics.rms_dbfs < -32.0 and any(t.clips for t in project.tracks):
        diagnostics.append(
            {
                "code": "TOO_QUIET",
                "severity": "low",
                "target": "master",
                "message": f"Master RMS is low ({master_metrics.rms_dbfs:.2f} dBFS).",
            }
        )

    if master_metrics.stereo_correlation < 0.15:
        diagnostics.append(
            {
                "code": "PHASE_RISK",
                "severity": "high",
                "target": "master",
                "message": f"Low stereo phase correlation ({master_metrics.stereo_correlation:.2f}).",
            }
        )

    low_mid = master_metrics.band_energy_db.get("low_mid_80_400", -120.0)
    mid = master_metrics.band_energy_db.get("mid_400_3k", -120.0)
    if low_mid > -60.0 and (low_mid - mid) > 6.5:
        diagnostics.append(
            {
                "code": "LOW_MID_MUD",
                "severity": "medium",
                "target": "non_bass_tracks",
                "message": f"80-400 Hz energy ({low_mid:.1f} dB) exceeds 400-3k Hz ({mid:.1f} dB) by >6.5 dB.",
            }
        )

    return MixReport(
        master=master_metrics,
        tracks=track_metrics,
        diagnostics=diagnostics,
    )
