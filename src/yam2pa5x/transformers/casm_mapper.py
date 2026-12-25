"""CASM -> Korg Pa5X Style Edit parameter mapper."""

from __future__ import annotations

from typing import Literal

from yam2pa5x.models.ir import ArrangerStyleIR, CasmRule, Pa5xTrackParams

# Yamaha NTT -> Korg Pa5X NTT Table mapping
YAMAHA_NTT_TO_KORG: dict[int, str] = {
    0: "No Transpose",  # Bypass
    1: "i-Series",      # Melody
    2: "Chord",         # Chord
    3: "Root",          # Bass
    4: "i-Series",      # Melodic Minor
    5: "i-Series",      # Harmonic Minor
    6: "Fifth",         # Extended Bass / Fifth
    7: "Root",          # Extended Melody
    8: "Chord",         # Extended Chord
    9: "Root",          # Extended Bass Root
    10: "i-Series",     # Extended Melodic
}

# Yamaha RTR -> Korg Pa5X Trigger Mode
YAMAHA_RTR_TO_KORG: dict[int, Literal["Off", "Rt", "Rp"]] = {
    0: "Off",  # Stop
    1: "Rp",   # Pitch Shift -> Repitch
    2: "Rp",   # Pitch Shift to Root -> Repitch
    3: "Rt",   # Retrigger -> Retrigger
    4: "Rt",   # Retrigger to Root -> Retrigger
    5: "Rt",   # Note Generator -> Retrigger
}


def derive_pa5x_params(channel: int, rule: CasmRule | None, existing: Pa5xTrackParams) -> Pa5xTrackParams:
    """Derive Korg Pa5X Style Edit parameters for a single track."""
    track_type: Literal["Drum", "Perc", "Bass", "Acc", "Gtr"]
    if existing.track_type == "Gtr":
        track_type = "Gtr"
    elif channel == 10:
        track_type = "Drum"
    elif channel == 11:
        track_type = "Perc"
    elif channel == 9:
        track_type = "Bass"
    else:
        track_type = "Acc"

    if rule is None:
        return existing.model_copy(
            update={
                "track_type": track_type,
                "ntt_type": "Fixed" if track_type in ("Drum", "Perc") else existing.ntt_type,
                "ntt_table": "No Transpose" if track_type in ("Drum", "Perc") else existing.ntt_table,
            }
        )

    zone = rule.mid_zone
    ntt_type: Literal["Parallel", "Fixed"] = "Fixed" if zone.ntr in (1, 2) else "Parallel"
    if track_type in ("Drum", "Perc"):
        ntt_type = "Fixed"
        ntt_table = "No Transpose"
    elif zone.ntr == 2:
        ntt_table = "Chord"
    else:
        ntt_table = YAMAHA_NTT_TO_KORG.get(zone.ntt, "Root")

    # Wrap Around = ((HighKey - SourceRoot) % 12) + 1
    wrap_around = ((zone.high_key - rule.source_chord_root) % 12) + 1
    trigger_mode: Literal["Off", "Rt", "Rp"] = YAMAHA_RTR_TO_KORG.get(zone.rtr, "Rt")

    return Pa5xTrackParams(
        track_type=track_type,
        ntt_type=ntt_type,
        ntt_table=ntt_table,
        wrap_around=wrap_around,
        sound_range_low=zone.note_low,
        sound_range_high=zone.note_high,
        trigger_mode=trigger_mode,
        guitar_capo=existing.guitar_capo,
        rx_noise_enabled=existing.rx_noise_enabled,
    )


def map_casm_to_pa5x(ir: ArrangerStyleIR) -> ArrangerStyleIR:
    """Populate `track.pa5x_params` across all sections and chord variations."""
    for section in ir.sections:
        for cv in section.chord_variations:
            for ch, track in cv.tracks.items():
                track.pa5x_params = derive_pa5x_params(ch, track.casm_rule, track.pa5x_params)
    return ir
