"""Optional Linux FluidSynth WAV preview renderer (gracefully handles missing fluidsynth)."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from yam2pa5x.codecs.smf_codec import SmfEvent, read_smf, write_smf0


class PreviewUnavailableError(RuntimeError):
    """Raised when fluidsynth or a SoundFont is unavailable."""


def is_fluidsynth_available() -> bool:
    return shutil.which("fluidsynth") is not None


def extract_section_smf(smf_bytes: bytes, section_marker: str) -> bytes:
    """Extract a single CV section (by lowercase marker name) into a standalone SMF0."""
    smf = read_smf(smf_bytes)
    events = smf.events
    target = section_marker.strip().lower()

    marker_positions: list[tuple[int, str]] = [
        (ev.tick, ev.text.strip().lower())
        for ev in events
        if ev.kind == "meta" and ev.meta_type == 0x06
    ]
    if not marker_positions:
        return smf_bytes

    start_tick: int | None = None
    end_tick: int | None = None
    for idx, (t, name) in enumerate(marker_positions):
        if name == target:
            start_tick = t
            end_tick = marker_positions[idx + 1][0] if idx + 1 < len(marker_positions) else None
            break

    if start_tick is None:
        raise ValueError(
            f"Section marker '{section_marker}' not found. Available: {[m for _, m in marker_positions]}"
        )

    # Grab initial tempo from tick 0
    tempo_evs = [
        SmfEvent(tick=0, kind="meta", meta_type=0x51, payload=ev.payload)
        for ev in events
        if ev.kind == "meta" and ev.meta_type == 0x51
    ][:1]

    section_evs: list[SmfEvent] = list(tempo_evs)
    for ev in events:
        if ev.tick < start_tick:
            continue
        if end_tick is not None and ev.tick >= end_tick:
            break
        if ev.kind == "meta" and ev.meta_type == 0x2F:
            continue
        section_evs.append(
            SmfEvent(
                tick=ev.tick - start_tick,
                kind=ev.kind,
                channel=ev.channel,
                data1=ev.data1,
                data2=ev.data2,
                meta_type=ev.meta_type,
                payload=ev.payload,
            )
        )

    return write_smf0(section_evs, ppqn=smf.ppqn)


def render_preview_wav(
    smf_path: str | Path,
    *,
    section: str = "v1cv1",
    soundfont_path: str | Path,
    out_wav: str | Path,
    sample_rate: int = 44100,
) -> Path:
    """Render a WAV audio preview of a single section via `fluidsynth`."""
    fs_bin = shutil.which("fluidsynth")
    if fs_bin is None:
        raise PreviewUnavailableError(
            "fluidsynth is not installed on $PATH. Install it via your Linux package manager "
            "(e.g., 'sudo apt install fluidsynth') to enable WAV previews."
        )

    sf2 = Path(soundfont_path)
    if not sf2.is_file():
        raise PreviewUnavailableError(f"SoundFont file not found: {sf2}")

    smf_bytes = Path(smf_path).read_bytes()
    section_bytes = extract_section_smf(smf_bytes, section)

    out_p = Path(out_wav)
    out_p.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile(suffix=".mid", delete=False) as tmp:
        tmp.write(section_bytes)
        tmp_mid = Path(tmp.name)

    try:
        cmd = [
            fs_bin,
            "-ni",
            "-F",
            str(out_p),
            "-T",
            "wav",
            "-r",
            str(sample_rate),
            str(sf2),
            str(tmp_mid),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0 or not out_p.is_file():
            raise RuntimeError(f"fluidsynth failed (rc={proc.returncode}): {proc.stderr.strip()}")
    finally:
        tmp_mid.unlink(missing_ok=True)

    return out_p
