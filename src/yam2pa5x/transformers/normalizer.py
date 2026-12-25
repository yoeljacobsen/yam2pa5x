"""IR normalizer: PPQN scaling, Ch 9<->11 swap, CASM mute, Root->C, Chord Mute -> CV1-6."""

from __future__ import annotations

from typing import Any

from yam2pa5x.data_loader import load_yaml
from yam2pa5x.models.ir import (
    ArrangerStyleIR,
    CasmRule,
    ChordVariation,
    ControlChangeEvent,
    NoteEvent,
    PitchBendEvent,
    StyleSection,
    TimeSignatureEvent,
    TrackData,
)

# Mandatory 1-indexed Yamaha Destination Channel -> Korg Pa5X MIDI Channel mapping
# Note the Ch 9 <-> Ch 11 SWAP!
YAMAHA_TO_KORG_CHANNEL: dict[int, int] = {
    9: 11,   # Yamaha Rhythm 1 / Sub -> Korg Percussion (Ch 11)
    10: 10,  # Yamaha Rhythm 2 / Main -> Korg Drum (Ch 10)
    11: 9,   # Yamaha Bass -> Korg Bass (Ch 9)
    12: 12,  # Yamaha Chord 1 -> Korg Acc 1 (Ch 12)
    13: 13,  # Yamaha Chord 2 -> Korg Acc 2 (Ch 13)
    14: 14,  # Yamaha Pad -> Korg Acc 3 (Ch 14)
    15: 15,  # Yamaha Phrase 1 -> Korg Acc 4 (Ch 15)
    16: 16,  # Yamaha Phrase 2 -> Korg Acc 5 (Ch 16)
}

# Yamaha 34-bit Chord Mute category bitmasks (bit 0 = Maj .. bit 33 = 1+2+5)
# Representative masks for CV1..CV6 categories
CV_CHORD_CATEGORIES: list[tuple[int, str, int, str]] = [
    (1, "Major", (1 << 0) | (1 << 2), "CMaj"),         # Maj (0), Maj7 (2)
    (2, "Minor", (1 << 8) | (1 << 10), "Cm"),          # m (8), m7 (10)
    (3, "7th", (1 << 19) | (1 << 20), "C7"),           # 7 (19), 7sus4 (20)
    (4, "6th", (1 << 1) | (1 << 9), "C6"),             # Maj6 (1), m6 (9)
    (5, "Sus", (1 << 32), "Csus4"),                    # sus4 (32)
    (6, "Dim", (1 << 17) | (1 << 18), "Cdim"),         # dim (17), dim7 (18)
]


def scale_tick(tick: int, source_ppqn: int, target_ppqn: int = 384) -> int:
    """Rescale a tick from source_ppqn to target_ppqn (exact 5:1 for 1920 -> 384)."""
    if source_ppqn == target_ppqn:
        return tick
    return int(round(tick * target_ppqn / source_ppqn))


def map_yamaha_dest_to_korg_channel(yamaha_dest_1idx: int) -> int:
    """Map 1-indexed Yamaha destination channel (9..16) to Korg Pa5X channel (9..16)."""
    return YAMAHA_TO_KORG_CHANNEL.get(yamaha_dest_1idx, yamaha_dest_1idx)


def _is_main_or_fill(section_name: str) -> bool:
    low = section_name.lower()
    return low.startswith("main ") or low.startswith("fill in ")


def _scale_track(
    src_track: TrackData,
    *,
    korg_ch: int,
    source_ppqn: int,
    target_ppqn: int,
    cv_length_ticks: int,
    casm_rule: CasmRule | None,
    ir: ArrangerStyleIR,
    section_name: str,
) -> TrackData:
    """Clone and rescale a TrackData to target_ppqn, applying Root->C normalization."""
    is_drum = korg_ch in (10, 11) or src_track.source_voice.msb in (126, 127)
    is_sff_ge_guitar = casm_rule is not None and casm_rule.mid_zone.ntr == 2

    # Normalize non-C source chord root back to C for melodic non-guitar tracks
    root_shift = 0
    if casm_rule is not None and casm_rule.source_chord_root != 0 and not is_drum and not is_sff_ge_guitar:
        raw_root = casm_rule.source_chord_root % 12
        # Prefer shortest octave-preserving shift (-6..+5)
        root_shift = -raw_root if raw_root <= 6 else (12 - raw_root)
        ir.add_diagnostic(
            "info",
            "SOURCE_ROOT_NORMALIZED",
            f"Normalized source chord root ({raw_root} semitones above C) by {root_shift:+d} semitones.",
            section=section_name,
            channel=korg_ch,
            details={"source_root": raw_root, "shift": root_shift},
        )

    # Enforce restrictive CASM Sound Range (note_low..note_high) automatically via octave folding
    range_low = casm_rule.mid_zone.note_low if casm_rule else 0
    range_high = casm_rule.mid_zone.note_high if casm_rule else 127
    enforce_range = (not is_drum) and (not is_sff_ge_guitar) and (range_low > 0 or range_high < 127) and (range_low <= range_high)
    folded_count = 0

    max_end = max(1, cv_length_ticks - 1)
    scaled_notes: list[NoteEvent] = []
    for n in src_track.notes:
        st = scale_tick(n.tick, source_ppqn, target_ppqn)
        if st >= max_end:
            continue
        dur = max(1, scale_tick(n.duration, source_ppqn, target_ppqn))
        if st + dur > max_end:
            dur = max(1, max_end - st)
        pitch = max(0, min(127, n.pitch + root_shift))
        if enforce_range and (pitch < range_low or pitch > range_high):
            orig_pitch = pitch
            while pitch < range_low and pitch + 12 <= 127:
                pitch += 12
            while pitch > range_high and pitch - 12 >= 0:
                pitch -= 12
            pitch = max(range_low, min(range_high, pitch))
            if pitch != orig_pitch:
                folded_count += 1
        scaled_notes.append(NoteEvent(tick=st, duration=dur, pitch=pitch, velocity=n.velocity))

    if folded_count:
        ir.add_diagnostic(
            "info",
            "SOUND_RANGE_ENFORCED",
            f"Automatically folded {folded_count} note(s) into CASM Sound Range {range_low}–{range_high} on Korg Ch {korg_ch}.",
            section=section_name,
            channel=korg_ch,
            details={"folded": folded_count, "note_low": range_low, "note_high": range_high},
        )

    scaled_ccs = [
        ControlChangeEvent(
            tick=min(max_end, scale_tick(cc.tick, source_ppqn, target_ppqn)),
            controller=cc.controller,
            value=cc.value,
        )
        for cc in src_track.control_changes
    ]
    scaled_bends = [
        PitchBendEvent(
            tick=min(max_end, scale_tick(pb.tick, source_ppqn, target_ppqn)),
            value=pb.value,
        )
        for pb in src_track.pitch_bends
    ]

    return TrackData(
        channel=korg_ch,
        source_channel=src_track.source_channel,
        name=casm_rule.voice_name if (casm_rule and casm_rule.voice_name) else src_track.name,
        source_voice=src_track.source_voice.model_copy(deep=True),
        target_voice=src_track.source_voice.model_copy(deep=True),
        volume=src_track.volume,
        pan=src_track.pan,
        expression=src_track.expression,
        reverb_send=src_track.reverb_send,
        chorus_send=src_track.chorus_send,
        notes=scaled_notes,
        control_changes=scaled_ccs,
        pitch_bends=scaled_bends,
        casm_rule=casm_rule.model_copy(deep=True) if casm_rule else None,
        muted=False,
    )


def _detect_disjoint_cv_categories(rules: list[CasmRule], max_cv: int) -> list[tuple[int, str, int, str]]:
    """Determine if multiple source channels share a dest channel with disjoint Chord Mute masks."""
    by_dest: dict[int, list[CasmRule]] = {}
    for r in rules:
        by_dest.setdefault(r.dest_channel, []).append(r)

    has_disjoint = False
    for dest_rules in by_dest.values():
        if len(dest_rules) < 2:
            continue
        for i in range(len(dest_rules)):
            for j in range(i + 1, len(dest_rules)):
                m1 = dest_rules[i].chord_mute_mask
                m2 = dest_rules[j].chord_mute_mask
                if m1 != m2 and (m1 & m2) == 0:
                    has_disjoint = True
                    break
            if has_disjoint:
                break
        if has_disjoint:
            break

    if not has_disjoint:
        return [CV_CHORD_CATEGORIES[0]]

    # Find which CV categories are actually matched by at least one disjoint rule
    active_cats: list[tuple[int, str, int, str]] = []
    for cv_idx, cat_name, cat_mask, chord_label in CV_CHORD_CATEGORIES:
        if cv_idx > max_cv:
            break
        if any((r.chord_mute_mask & cat_mask) != 0 for r in rules):
            active_cats.append((cv_idx, cat_name, cat_mask, chord_label))

    return active_cats or [CV_CHORD_CATEGORIES[0]]


def normalize_ir(
    ir: ArrangerStyleIR,
    *,
    target_ppqn: int = 384,
    calibration: dict[str, Any] | None = None,
) -> ArrangerStyleIR:
    """Normalize parsed Yamaha IR into Korg Pa5X 384-PPQN ChordVariations."""
    markers_cfg = load_yaml("korg_markers.yaml")
    sec_to_elem: dict[str, str] = dict(markers_cfg.get("section_to_element", {}))
    elem_max_cv: dict[str, int] = dict(markers_cfg.get("element_max_cv", {}))

    if calibration:
        if "ppqn" in calibration:
            target_ppqn = int(calibration["ppqn"])
        if "section_to_element" in calibration and isinstance(calibration["section_to_element"], dict):
            sec_to_elem.update(calibration["section_to_element"])

    ir.target_ppqn = target_ppqn

    for section in ir.sections:
        _normalize_section(section, ir, sec_to_elem, elem_max_cv, target_ppqn)

    return ir


def _normalize_section(
    section: StyleSection,
    ir: ArrangerStyleIR,
    sec_to_elem: dict[str, str],
    elem_max_cv: dict[str, int],
    target_ppqn: int,
) -> None:
    korg_elem = sec_to_elem.get(section.name)
    if not korg_elem:
        ir.add_diagnostic(
            "warning",
            "UNMAPPED_SECTION",
            f"Yamaha section '{section.name}' has no Korg Pa5X element mapping; skipping.",
            section=section.name,
        )
        return

    section.korg_element = korg_elem
    max_cv = elem_max_cv.get(korg_elem, 2)
    cv_len = max(1, scale_tick(section.length_ticks, ir.source_ppqn, target_ppqn))

    # Map 1-indexed source channel -> list of CasmRule(s)
    rules_by_src: dict[int, list[CasmRule]] = {}
    for rule in section.casm_rules:
        rules_by_src.setdefault(rule.source_channel + 1, []).append(rule)

    categories = _detect_disjoint_cv_categories(section.casm_rules, max_cv)
    if len(categories) > 1:
        ir.add_diagnostic(
            "info",
            "CHORD_MUTE_CV_SPLIT",
            f"Split '{section.name}' into {len(categories)} Chord Variations based on disjoint CASM Chord Mute masks.",
            section=section.name,
            details={"cv_categories": [c[1] for c in categories]},
        )

    cvs: list[ChordVariation] = []
    for cv_num, (orig_cv_idx, cat_name, cat_mask, chord_label) in enumerate(categories, start=1):
        cv_idx = orig_cv_idx if orig_cv_idx <= max_cv else cv_num
        marker = f"{korg_elem}cv{cv_idx}".lower()
        cv_tracks: dict[int, TrackData] = {}

        for src_ch1, src_track in sorted(section.source_tracks.items()):
            matching_rules = rules_by_src.get(src_ch1, [])
            is_drum_ch = src_ch1 in (9, 10) or src_track.source_voice.msb in (126, 127)

            # CASM Mute Rule: in Main and Fill sections, non-drum accompaniment channels
            # with no matching Ctab/Ctb2 record in the active CSEG MUST be muted.
            if not matching_rules:
                if _is_main_or_fill(section.name) and not is_drum_ch and section.casm_rules:
                    if cv_num == 1:
                        ir.add_diagnostic(
                            "info",
                            "CASM_UNMAPPED_CHANNEL_MUTED",
                            f"Muted Yamaha source channel {src_ch1} in '{section.name}' (no matching CASM Ctab/Ctb2 rule).",
                            section=section.name,
                            channel=src_ch1,
                        )
                    continue
                # Fallback direct mapping for drums or Intro/Ending without CASM
                if 9 <= src_ch1 <= 16:
                    korg_ch = map_yamaha_dest_to_korg_channel(src_ch1)
                    if korg_ch not in cv_tracks:
                        cv_tracks[korg_ch] = _scale_track(
                            src_track,
                            korg_ch=korg_ch,
                            source_ppqn=ir.source_ppqn,
                            target_ppqn=target_ppqn,
                            cv_length_ticks=cv_len,
                            casm_rule=None,
                            ir=ir,
                            section_name=section.name,
                        )
                continue

            for rule in matching_rules:
                # Filter by Chord Mute mask when splitting into multiple CVs
                if len(categories) > 1 and (rule.chord_mute_mask & cat_mask) == 0:
                    continue
                yamaha_dest_1idx = rule.dest_channel + 1
                korg_ch = map_yamaha_dest_to_korg_channel(yamaha_dest_1idx)
                if korg_ch < 9 or korg_ch > 16:
                    continue
                scaled = _scale_track(
                    src_track,
                    korg_ch=korg_ch,
                    source_ppqn=ir.source_ppqn,
                    target_ppqn=target_ppqn,
                    cv_length_ticks=cv_len,
                    casm_rule=rule,
                    ir=ir,
                    section_name=section.name,
                )
                if korg_ch in cv_tracks:
                    # Merge notes if two active source channels share a dest channel in the same CV
                    cv_tracks[korg_ch].notes.extend(scaled.notes)
                    cv_tracks[korg_ch].notes.sort(key=lambda n: (n.tick, n.pitch))
                else:
                    cv_tracks[korg_ch] = scaled

        cvs.append(
            ChordVariation(
                cv_index=cv_idx,
                marker_name=marker,
                chord_category=cat_name,
                length_ticks=cv_len,
                time_signature=TimeSignatureEvent(
                    tick=0,
                    numerator=section.time_signature.numerator,
                    denominator=section.time_signature.denominator,
                ),
                tracks=cv_tracks,
                chord_track_events=[(0, chord_label)],
            )
        )

    section.chord_variations = cvs
