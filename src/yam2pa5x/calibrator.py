"""Pa5X SMF Calibrator: inspect a user's Pa5X-exported SMF to lock OS-exact settings."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from yam2pa5x.codecs.smf_codec import read_smf


def calibrate_from_pa5x_smf(
    smf_path: str | Path,
    *,
    out_yaml: str | Path | None = None,
) -> dict[str, Any]:
    """Inspect a user's Pa5X-exported SMF and extract PPQN, markers, and Chords Track format."""
    p = Path(smf_path)
    smf = read_smf(p.read_bytes())

    markers: list[str] = []
    chord_texts: list[str] = []
    for ev in smf.events:
        if ev.kind == "meta":
            if ev.meta_type == 0x06:
                txt = ev.text.strip().lower()
                if txt and txt not in markers:
                    markers.append(txt)
            elif ev.meta_type == 0x01:
                txt = ev.text.strip()
                if txt:
                    chord_texts.append(txt)

    # Detect whether Pa5X export uses 'ci' (Count In) or 'i3' (Intro 3)
    section_to_element: dict[str, str] = {}
    if any(m.startswith("ci") for m in markers):
        section_to_element["Intro C"] = "ci"
    elif any(m.startswith("i3") for m in markers):
        section_to_element["Intro C"] = "i3"

    # Detect optional prefix on chord track text events (e.g., "Chord:" or "")
    chord_prefix = ""
    if chord_texts and all(":" in t for t in chord_texts):
        candidate = chord_texts[0].split(":", 1)[0] + ":"
        if all(t.startswith(candidate) for t in chord_texts):
            chord_prefix = candidate

    calibration: dict[str, Any] = {
        "source_smf": p.name,
        "ppqn": smf.ppqn,
        "allowed_markers": markers,
        "section_to_element": section_to_element,
        "chord_track_prefix": chord_prefix,
        "detected_chord_examples": chord_texts[:8],
    }

    if out_yaml is not None:
        out_p = Path(out_yaml)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(yaml.safe_dump(calibration, sort_keys=False), encoding="utf-8")

    return calibration
