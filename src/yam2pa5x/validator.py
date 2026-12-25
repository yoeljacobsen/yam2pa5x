"""Strict Korg Pa5X OS v1.5+ Import SMF compliance validator."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from yam2pa5x.codecs.smf_codec import SmfEvent, read_smf
from yam2pa5x.data_loader import load_yaml


@dataclass
class ValidationReport:
    """Result of validating a converted Pa5X SMF file."""

    valid: bool
    ppqn: int
    format_type: int
    markers: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "ppqn": self.ppqn,
            "format_type": self.format_type,
            "markers": self.markers,
            "errors": self.errors,
            "warnings": self.warnings,
        }


def load_calibration_file(calibration_path: str | Path | None) -> dict[str, Any]:
    if calibration_path is None:
        return {}
    p = Path(calibration_path)
    raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    return raw if isinstance(raw, dict) else {}


def validate_pa5x_smf(
    smf_input: str | Path | bytes,
    *,
    calibration: dict[str, Any] | None = None,
) -> ValidationReport:
    """Validate an emitted Pa5X Import SMF against all strict compliance rules."""
    data = smf_input if isinstance(smf_input, bytes) else Path(smf_input).read_bytes()
    smf = read_smf(data)

    markers_cfg = load_yaml("korg_markers.yaml")
    expected_ppqn = int(markers_cfg.get("ppqn", 384))
    allowed_markers: set[str] = set(markers_cfg.get("allowed_markers", []))

    if calibration:
        if "ppqn" in calibration:
            expected_ppqn = int(calibration["ppqn"])
        if "allowed_markers" in calibration and isinstance(calibration["allowed_markers"], list):
            allowed_markers.update(str(m).lower() for m in calibration["allowed_markers"])

    errors: list[str] = []
    warnings: list[str] = list(smf.warnings)

    if smf.format_type != 0:
        errors.append(f"Expected SMF Format 0, got Format {smf.format_type}.")
    if smf.ppqn != expected_ppqn:
        errors.append(f"Expected PPQN {expected_ppqn}, got {smf.ppqn}.")
    if len(smf.tracks) != 1:
        errors.append(f"Expected exactly 1 MTrk, got {len(smf.tracks)}.")

    events = smf.events
    marker_events: list[tuple[int, str]] = []

    # 1. Check SysEx, channels, and markers
    for ev in events:
        if ev.kind == "sysex":
            if len(ev.payload) >= 2 and ev.payload[0] == 0xF0 and ev.payload[1] == 0x43:
                errors.append(f"Forbidden Yamaha XG SysEx (F0 43 ...) detected at tick {ev.tick}.")
            else:
                warnings.append(f"Unexpected SysEx at tick {ev.tick}.")
        elif ev.kind in ("note_on", "note_off", "control_change", "program_change", "pitch_bend"):
            ch1 = ev.channel + 1
            if not (9 <= ch1 <= 16):
                errors.append(f"Event on non-Pa5X style channel {ch1} at tick {ev.tick} (must be 9..16).")
        elif ev.kind == "meta" and ev.meta_type == 0x06:
            txt = ev.text
            marker_events.append((ev.tick, txt))
            if txt != txt.lower() or txt != txt.strip():
                errors.append(f"Marker '{txt}' at tick {ev.tick} is not strict lowercase without whitespace.")
            elif txt not in allowed_markers:
                errors.append(f"Marker '{txt}' at tick {ev.tick} is not in the Pa5X marker allowlist.")

    if not marker_events:
        errors.append("No CV markers found in SMF.")

    # 2. Per-CV validation: Tick-0 TimeSig, Tick-0 CC00/32/PC/CC11 on active channels, zero hanging notes
    max_tick = max((e.tick for e in events), default=0)
    for idx, (cv_start, marker_name) in enumerate(marker_events):
        cv_end = marker_events[idx + 1][0] if idx + 1 < len(marker_events) else (max_tick + 1)
        cv_evs: list[SmfEvent] = [e for e in events if cv_start <= e.tick < cv_end]

        has_time_sig = any(
            e.kind == "meta" and e.meta_type == 0x58 and e.tick == cv_start for e in cv_evs
        )
        if not has_time_sig:
            errors.append(f"CV '{marker_name}' at tick {cv_start} is missing Tick-0 Time Signature Meta Event.")

        # Active channels in this CV
        active_chs: set[int] = set()
        tick0_ccs: dict[int, set[int]] = {}
        tick0_pcs: set[int] = set()
        open_notes: dict[tuple[int, int], int] = {}

        for e in cv_evs:
            if e.kind == "note_on":
                active_chs.add(e.channel)
                key = (e.channel, e.data1)
                open_notes[key] = open_notes.get(key, 0) + 1
            elif e.kind == "note_off":
                key = (e.channel, e.data1)
                if open_notes.get(key, 0) > 0:
                    open_notes[key] -= 1
                    if open_notes[key] == 0:
                        del open_notes[key]
            elif e.kind == "control_change" and e.tick == cv_start:
                tick0_ccs.setdefault(e.channel, set()).add(e.data1)
            elif e.kind == "program_change" and e.tick == cv_start:
                tick0_pcs.add(e.channel)

        for ch0 in sorted(active_chs):
            ccs = tick0_ccs.get(ch0, set())
            missing = [cc for cc in (0, 32, 11) if cc not in ccs]
            if missing:
                errors.append(
                    f"CV '{marker_name}' Korg Ch {ch0 + 1} missing Tick-0 CC(s) {missing}."
                )
            if ch0 not in tick0_pcs:
                errors.append(
                    f"CV '{marker_name}' Korg Ch {ch0 + 1} missing Tick-0 Program Change."
                )

        if open_notes:
            hanging = [(ch0 + 1, pitch, cnt) for (ch0, pitch), cnt in open_notes.items()]
            errors.append(
                f"CV '{marker_name}' has {len(hanging)} hanging note(s) at boundary tick {cv_end}: {hanging}."
            )

    return ValidationReport(
        valid=len(errors) == 0,
        ppqn=smf.ppqn,
        format_type=smf.format_type,
        markers=[m for _, m in marker_events],
        errors=errors,
        warnings=warnings,
    )
