"""SFF-GE Guitar (NTR = 0x02) Transformer: realized_chords & korg_guitar_mode2."""

from __future__ import annotations

from typing import Literal

from yam2pa5x.models.ir import ArrangerStyleIR, NoteEvent

# Yamaha SFF-GE pitch-class string encoding (across 4 positions MIDI 48..95):
#   2 (D)  = 6th string (Low E)
#   4 (E)  = 5th string (A)
#   5 (F)  = 4th string (D)
#   7 (G)  = 3rd string (G)
#   9 (A)  = 2nd string (B)
#  11 (B)  = 1st string (High E)
#   0 (C)  = Root
#   1 (C#) = Quint

# C Major guitar voicing in raw MIDI integer space (6th -> 1st string, plus Root & Quint)
REALIZED_C_MAJOR_VOICING: dict[int, int] = {
    2: 40,   # 6th string -> E2
    4: 48,   # 5th string -> C3
    5: 52,   # 4th string -> E3
    7: 55,   # 3rd string -> G3
    9: 60,   # 2nd string -> C4
    11: 64,  # 1st string -> E4
    0: 48,   # Root -> C3
    1: 55,   # Quint -> G3
}

# Korg Pa5X Guitar Mode 2 strictly white-key single-string mapping:
#   36 (C2)=6th, 38 (D2)=5th, 40 (E2)=4th, 41 (F2)=3rd, 43 (G2)=2nd, 45 (A2)=1st
#   37 (C#2)=Root, 39 (D#2)=Fifth (42 F#2 reserved as Reset)
KORG_GM2_STRING_KEYS: dict[int, int] = {
    2: 36,   # 6th string -> C2
    4: 38,   # 5th string -> D2
    5: 40,   # 4th string -> E2
    7: 41,   # 3rd string -> F2
    9: 43,   # 2nd string -> G2
    11: 45,  # 1st string -> A2
    0: 37,   # Root -> C#2
    1: 39,   # Fifth -> D#2
}

# Korg Guitar Mode 2 strum trigger keys (C1..F1)
GM2_STRUM_DOWN_OPEN = 24     # C1
GM2_STRUM_DOWN_MUTE = 25     # C#1
GM2_STRUM_UP_OPEN = 26       # D1
GM2_STRUM_UP_MUTE = 27       # D#1
GM2_STRUM_DOWN_SLOW = 29     # F1


def _position_index(pitch: int) -> int:
    """Return Yamaha SFF-GE fretboard position 0..3 from MIDI 48..95."""
    if pitch < 48:
        return 0
    return min(3, (pitch - 48) // 12)


def _group_strum_clusters(notes: list[NoteEvent], max_span_ticks: int = 15) -> list[list[NoteEvent]]:
    """Group consecutive notes within `max_span_ticks` into candidate strum clusters."""
    if not notes:
        return []
    ordered = sorted(notes, key=lambda n: (n.tick, n.pitch))
    clusters: list[list[NoteEvent]] = [[ordered[0]]]
    for n in ordered[1:]:
        if n.tick - clusters[-1][0].tick <= max_span_ticks:
            clusters[-1].append(n)
        else:
            clusters.append([n])
    return clusters


def transform_sff_ge_guitar(
    ir: ArrangerStyleIR,
    *,
    mode: Literal["realized", "guitar_mode2"] = "realized",
) -> ArrangerStyleIR:
    """Transform Yamaha SFF-GE Guitar tracks (NTR = 0x02)."""
    for section in ir.sections:
        for cv in section.chord_variations:
            for ch, track in cv.tracks.items():
                rule = track.casm_rule
                if rule is None or rule.mid_zone.ntr != 2:
                    continue

                if mode == "realized":
                    realized: list[NoteEvent] = []
                    for note in track.notes:
                        if note.pitch >= 96:
                            # Preserve for MegaVoice noise processor to strip/remap
                            realized.append(note)
                            continue
                        pc = note.pitch % 12
                        base_midi = REALIZED_C_MAJOR_VOICING.get(pc)
                        if base_midi is None:
                            # Keep unmapped pitches intact
                            realized.append(note)
                            continue
                        pos = _position_index(note.pitch)
                        # Shift slightly up for higher fretboard positions (+0, +0, +5, +12)
                        pos_shift = (0, 0, 5, 12)[pos]
                        new_pitch = max(0, min(95, base_midi + pos_shift))
                        realized.append(note.model_copy(update={"pitch": new_pitch}))

                    track.notes = realized
                    track.pa5x_params.track_type = "Acc"
                    track.pa5x_params.ntt_type = "Fixed"
                    track.pa5x_params.ntt_table = "Chord"
                    ir.add_diagnostic(
                        "info",
                        "SFF_GE_GUITAR_REALIZED",
                        f"Realized {len(realized)} SFF-GE Guitar events into C Major guitar voicing on Korg Ch {ch}.",
                        section=f"{section.name}/{cv.marker_name}",
                        channel=ch,
                        details={"mode": "realized", "note_count": len(realized)},
                    )
                else:
                    # Experimental Korg Guitar Mode 2
                    playable = [n for n in track.notes if n.pitch < 96]
                    positions = [_position_index(n.pitch) for n in playable]
                    avg_pos = round(sum(positions) / len(positions)) if positions else 0
                    derived_capo = (0, 3, 5, 7)[min(3, max(0, avg_pos))]

                    clusters = _group_strum_clusters(playable, max_span_ticks=15)
                    gm2_notes: list[NoteEvent] = []
                    strum_count = 0
                    single_count = 0

                    for cl in clusters:
                        if len(cl) >= 3:
                            # Detect strum direction and muted/slow characteristics
                            first_pitch = cl[0].pitch
                            last_pitch = cl[-1].pitch
                            span = cl[-1].tick - cl[0].tick
                            avg_vel = sum(n.velocity for n in cl) / len(cl)
                            is_muted = 61 <= avg_vel <= 90
                            is_up = last_pitch < first_pitch

                            if is_up:
                                trig_key = GM2_STRUM_UP_MUTE if is_muted else GM2_STRUM_UP_OPEN
                            elif is_muted:
                                trig_key = GM2_STRUM_DOWN_MUTE
                            elif span > 8:
                                trig_key = GM2_STRUM_DOWN_SLOW
                            else:
                                trig_key = GM2_STRUM_DOWN_OPEN

                            out_vel = max(48, min(115, int(round(avg_vel * 1.2))))
                            max_dur = max(n.duration for n in cl)
                            gm2_notes.append(
                                NoteEvent(
                                    tick=cl[0].tick,
                                    duration=max_dur,
                                    pitch=trig_key,
                                    velocity=out_vel,
                                )
                            )
                            strum_count += 1
                        else:
                            for n in cl:
                                korg_key = KORG_GM2_STRING_KEYS.get(n.pitch % 12)
                                if korg_key is None:
                                    continue
                                gm2_notes.append(
                                    NoteEvent(
                                        tick=n.tick,
                                        duration=n.duration,
                                        pitch=korg_key,
                                        velocity=max(48, min(115, n.velocity)),
                                    )
                                )
                                single_count += 1

                    track.notes = gm2_notes
                    track.pa5x_params.track_type = "Gtr"
                    track.pa5x_params.guitar_capo = derived_capo
                    ir.add_diagnostic(
                        "info",
                        "SFF_GE_GUITAR_MODE2",
                        f"Converted SFF-GE Guitar on Korg Ch {ch} to Korg Guitar Mode 2 "
                        f"(strums={strum_count}, single_strings={single_count}, capo={derived_capo}).",
                        section=f"{section.name}/{cv.marker_name}",
                        channel=ch,
                        details={
                            "mode": "guitar_mode2",
                            "strums": strum_count,
                            "single_strings": single_count,
                            "capo": derived_capo,
                        },
                    )

    return ir
