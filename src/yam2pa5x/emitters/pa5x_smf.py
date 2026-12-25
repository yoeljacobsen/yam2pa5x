"""Korg Pa5X OS v1.5+ Import SMF0 Emitter (384 PPQN, EnCVn markers, Chords Track, element splitter)."""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

from yam2pa5x.codecs.smf_codec import SmfEvent, write_smf0
from yam2pa5x.data_loader import load_yaml
from yam2pa5x.emitters.base import EmissionResult, TargetEmitter
from yam2pa5x.models.ir import ArrangerStyleIR, ChordVariation

ELEMENT_ORDER: dict[str, int] = {
    "i1": 10,
    "i2": 11,
    "i3": 12,
    "ci": 13,
    "v1": 20,
    "v2": 21,
    "v3": 22,
    "v4": 23,
    "f1": 30,
    "f2": 31,
    "f3": 32,
    "f4": 33,
    "br": 34,
    "e1": 40,
    "e2": 41,
    "e3": 42,
}


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name.strip()).strip("_")
    return cleaned or "converted_style"


def _time_sig_payload(numerator: int, denominator: int) -> bytes:
    den_exp = int(round(math.log2(max(1, denominator))))
    return bytes([numerator & 0xFF, den_exp & 0xFF, 24, 8])


def _tempo_payload(bpm: float) -> bytes:
    us = int(round(60_000_000.0 / max(20.0, bpm)))
    return bytes([(us >> 16) & 0xFF, (us >> 8) & 0xFF, us & 0xFF])


def _build_cv_events(
    cv: ChordVariation,
    base_tick: int,
    *,
    chord_prefix: str = "",
) -> list[SmfEvent]:
    """Build deterministic SMF0 events for a single ChordVariation starting at `base_tick`."""
    events: list[SmfEvent] = []

    # Mandatory Time Signature at tick 0 of every CV
    events.append(
        SmfEvent(
            tick=base_tick,
            kind="meta",
            meta_type=0x58,
            payload=_time_sig_payload(cv.time_signature.numerator, cv.time_signature.denominator),
        )
    )
    # Strict lowercase marker name
    events.append(
        SmfEvent(
            tick=base_tick,
            kind="meta",
            meta_type=0x06,
            payload=cv.marker_name.lower().encode("ascii"),
        )
    )
    # Pa5X OS v1.2+ Chords Track Text Meta Event(s)
    for rel_t, chord_text in cv.chord_track_events:
        txt = f"{chord_prefix}{chord_text}"
        events.append(
            SmfEvent(
                tick=base_tick + rel_t,
                kind="meta",
                meta_type=0x01,
                payload=txt.encode("ascii", errors="replace"),
            )
        )

    cv_end_rel = max(1, cv.length_ticks - 1)

    for korg_ch1 in sorted(cv.tracks.keys()):
        if not (9 <= korg_ch1 <= 16):
            continue
        track = cv.tracks[korg_ch1]
        if track.muted:
            continue
        ch0 = korg_ch1 - 1
        tv = track.target_voice

        # Tick-0 Setup per active Korg channel (9..16):
        # CC#00 (MSB), CC#32 (LSB), PC (0-indexed), CC#07 (Vol), CC#10 (Pan),
        # CC#11 (Expr), CC#91 (Reverb), CC#93 (Chorus)
        events.append(SmfEvent(tick=base_tick, kind="control_change", channel=ch0, data1=0, data2=tv.msb & 0x7F))
        events.append(SmfEvent(tick=base_tick, kind="control_change", channel=ch0, data1=32, data2=tv.lsb & 0x7F))
        events.append(SmfEvent(tick=base_tick, kind="program_change", channel=ch0, data1=tv.pc & 0x7F))
        events.append(SmfEvent(tick=base_tick, kind="control_change", channel=ch0, data1=7, data2=track.volume & 0x7F))
        events.append(SmfEvent(tick=base_tick, kind="control_change", channel=ch0, data1=10, data2=track.pan & 0x7F))
        events.append(SmfEvent(tick=base_tick, kind="control_change", channel=ch0, data1=11, data2=track.expression & 0x7F))
        events.append(SmfEvent(tick=base_tick, kind="control_change", channel=ch0, data1=91, data2=track.reverb_send & 0x7F))
        events.append(SmfEvent(tick=base_tick, kind="control_change", channel=ch0, data1=93, data2=track.chorus_send & 0x7F))

        # Additional mid-CV CCs (excluding tick-0 Bank/Vol/Pan/Expr/Rev/Cho duplicates)
        for cc in track.control_changes:
            if cc.tick == 0 and cc.controller in (0, 7, 10, 11, 32, 91, 93):
                continue
            rel = min(cv_end_rel, max(0, cc.tick))
            events.append(
                SmfEvent(
                    tick=base_tick + rel,
                    kind="control_change",
                    channel=ch0,
                    data1=cc.controller & 0x7F,
                    data2=cc.value & 0x7F,
                )
            )

        for pb in track.pitch_bends:
            rel = min(cv_end_rel, max(0, pb.tick))
            lsb = pb.value & 0x7F
            msb = (pb.value >> 7) & 0x7F
            events.append(SmfEvent(tick=base_tick + rel, kind="pitch_bend", channel=ch0, data1=lsb, data2=msb))

        # Notes: guarantee duration >= 1 and Note-Off strictly before CV boundary
        for n in track.notes:
            start_rel = max(0, min(cv_end_rel - 1, n.tick)) if cv_end_rel > 0 else 0
            dur = max(1, n.duration)
            end_rel = min(cv_end_rel, start_rel + dur)
            if end_rel <= start_rel:
                end_rel = start_rel + 1
            events.append(
                SmfEvent(
                    tick=base_tick + start_rel,
                    kind="note_on",
                    channel=ch0,
                    data1=n.pitch & 0x7F,
                    data2=max(1, n.velocity & 0x7F),
                )
            )
            events.append(
                SmfEvent(
                    tick=base_tick + end_rel,
                    kind="note_off",
                    channel=ch0,
                    data1=n.pitch & 0x7F,
                    data2=0,
                )
            )

    return events


class Pa5xSmfEmitter(TargetEmitter):
    """Emit Korg Pa5X OS v1.5+ compliant SMF0 file + optional per-element Generic MIDI files."""

    name = "pa5x_smf"

    def emit(self, ir: ArrangerStyleIR, out_dir: Path, **options: Any) -> EmissionResult:
        out_dir.mkdir(parents=True, exist_ok=True)
        split_elements = bool(options.get("split_elements", False))
        calibration: dict[str, Any] = options.get("calibration") or {}

        markers_cfg = load_yaml("korg_markers.yaml")
        allowed_markers: set[str] = set(markers_cfg.get("allowed_markers", []))
        if "allowed_markers" in calibration and isinstance(calibration["allowed_markers"], list):
            allowed_markers.update(str(m).lower() for m in calibration["allowed_markers"])

        chord_prefix = str(calibration.get("chord_track_prefix", ""))

        # Collect all CVs in canonical Korg element order
        ordered_cvs: list[tuple[str, ChordVariation]] = []
        for sec in ir.sections:
            for cv in sec.chord_variations:
                marker = cv.marker_name.lower()
                if marker not in allowed_markers:
                    ir.add_diagnostic(
                        "warning",
                        "MARKER_NOT_IN_ALLOWLIST",
                        f"Skipping CV with marker '{marker}' not in Pa5X allowlist.",
                        section=sec.name,
                    )
                    continue
                ordered_cvs.append((sec.korg_element, cv))

        ordered_cvs.sort(key=lambda item: (ELEMENT_ORDER.get(item[0], 99), item[1].cv_index))

        all_events: list[SmfEvent] = [
            SmfEvent(tick=0, kind="meta", meta_type=0x51, payload=_tempo_payload(ir.tempo_bpm))
        ]

        emitted_files: list[Path] = []
        cursor = 0
        elements_dir = out_dir / "elements"

        for _, cv in ordered_cvs:
            cv_events = _build_cv_events(cv, base_tick=cursor, chord_prefix=chord_prefix)
            all_events.extend(cv_events)

            if split_elements:
                elements_dir.mkdir(parents=True, exist_ok=True)
                elem_events = [
                    SmfEvent(tick=0, kind="meta", meta_type=0x51, payload=_tempo_payload(ir.tempo_bpm))
                ] + _build_cv_events(cv, base_tick=0, chord_prefix=chord_prefix)
                elem_bytes = write_smf0(elem_events, ppqn=ir.target_ppqn)
                elem_path = elements_dir / f"{cv.marker_name}.mid"
                elem_path.write_bytes(elem_bytes)
                emitted_files.append(elem_path)

            cursor += max(1, cv.length_ticks)

        smf_bytes = write_smf0(all_events, ppqn=ir.target_ppqn)
        main_smf_path = out_dir / f"{_safe_filename(ir.name)}.mid"
        main_smf_path.write_bytes(smf_bytes)
        emitted_files.insert(0, main_smf_path)

        # Dump verified Audio Style RIFF/WAVE payloads if present
        if ir.audio_style.extracted_wavs:
            audio_dir = out_dir / "audio_extracted"
            audio_dir.mkdir(parents=True, exist_ok=True)
            for idx, wav_bytes in enumerate(ir.audio_style.extracted_wavs, start=1):
                wav_path = audio_dir / f"audio_{idx:02d}.wav"
                wav_path.write_bytes(wav_bytes)
                emitted_files.append(wav_path)

        return EmissionResult(
            primary_file=main_smf_path,
            files=emitted_files,
            metadata={
                "ppqn": ir.target_ppqn,
                "cv_count": len(ordered_cvs),
                "markers": [cv.marker_name for _, cv in ordered_cvs],
                "split_elements": split_elements,
            },
        )
