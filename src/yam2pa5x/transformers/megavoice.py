"""MegaVoice De-Constructor (MSB 8 detection + YAML velocity/noise profiles)."""

from __future__ import annotations

from typing import Literal

from yam2pa5x.data_loader import load_yaml
from yam2pa5x.models.ir import ArrangerStyleIR, NoteEvent, TrackData


def _rescale(val: int, in_min: int, in_max: int, out_min: int, out_max: int) -> int:
    if in_max <= in_min:
        return out_min
    clamped = max(in_min, min(in_max, val))
    ratio = (clamped - in_min) / (in_max - in_min)
    return max(1, min(127, int(round(out_min + ratio * (out_max - out_min)))))


def is_megavoice_track(track: TrackData) -> bool:
    """Detect whether a track uses a Yamaha MegaVoice (MSB 8, excluding S.Art2 LSB 64..67)."""
    v = track.source_voice
    if v.is_megavoice:
        return True
    if v.msb == 8 and not (64 <= v.lsb <= 67):
        return True
    return "mega" in track.name.lower() or "mega" in v.name.lower()


def deconstruct_megavoices(
    ir: ArrangerStyleIR,
    *,
    noise_mode: Literal["strip", "rx_remap"] = "strip",
    dead_mute_mode: Literal["ghost_short", "drop"] = "ghost_short",
) -> ArrangerStyleIR:
    """Normalize MegaVoice velocity bands and handle MIDI >= 96 noise zone."""
    cfg = load_yaml("megavoice_profiles.yaml")
    noise_min = int(cfg.get("noise_zone_min_midi", 96))
    rx_vel_min, rx_vel_max = cfg.get("rx_remap_velocity_range", [30, 55])

    gtr_cfg = cfg["guitar"]
    bass_cfg = cfg["bass"]
    sbc_cfg = cfg["strings_brass_choir"]

    gtr_pcs = set(gtr_cfg["pc_list"])
    bass_pcs = set(bass_cfg["pc_list"])
    sbc_pcs = set(sbc_cfg["pc_list"])

    for section in ir.sections:
        for cv in section.chord_variations:
            for ch, track in cv.tracks.items():
                # Skip tracks already converted to Korg Guitar Mode 2 triggers
                if track.pa5x_params.track_type == "Gtr":
                    continue
                if not is_megavoice_track(track):
                    continue

                track.source_voice.is_megavoice = True
                pc = track.source_voice.pc
                if pc in gtr_pcs:
                    kind = "guitar"
                elif pc in bass_pcs:
                    kind = "bass"
                elif pc in sbc_pcs:
                    kind = "strings_brass_choir"
                else:
                    kind = "guitar" if ch >= 12 else "bass"

                new_notes: list[NoteEvent] = []
                stripped_noise = 0
                rx_remapped = 0
                dropped_fx = 0
                rescaled_count = 0

                for note in track.notes:
                    # 1. Noise zone: MIDI >= 96 (raw MIDI integer comparison)
                    if note.pitch >= noise_min:
                        if noise_mode == "rx_remap":
                            att_vel = _rescale(note.velocity, 1, 127, int(rx_vel_min), int(rx_vel_max))
                            new_notes.append(
                                NoteEvent(
                                    tick=note.tick,
                                    duration=min(note.duration, 48),
                                    pitch=note.pitch,
                                    velocity=att_vel,
                                )
                            )
                            rx_remapped += 1
                            track.pa5x_params.rx_noise_enabled = True
                        else:
                            stripped_noise += 1
                        continue

                    # 2. Pitch <= 95 velocity band processing
                    v = note.velocity
                    if kind == "guitar":
                        ob = gtr_cfg["open_band"]
                        db = gtr_cfg["dead_band"]
                        mb = gtr_cfg["mute_band"]
                        hb = gtr_cfg["hammer_band"]
                        sb = gtr_cfg["slide_band"]
                        if ob["in_min"] <= v <= ob["in_max"]:
                            new_vel = _rescale(v, ob["in_min"], ob["in_max"], ob["out_min"], ob["out_max"])
                            new_notes.append(note.model_copy(update={"velocity": new_vel}))
                            rescaled_count += 1
                        elif db["in_min"] <= v <= db["in_max"]:
                            if dead_mute_mode == "ghost_short":
                                new_vel = _rescale(v, db["in_min"], db["in_max"], db["out_min"], db["out_max"])
                                new_notes.append(
                                    note.model_copy(
                                        update={
                                            "velocity": new_vel,
                                            "duration": min(note.duration, int(db["max_gate_384"])),
                                        }
                                    )
                                )
                                rescaled_count += 1
                            else:
                                dropped_fx += 1
                        elif mb["in_min"] <= v <= mb["in_max"]:
                            if dead_mute_mode == "ghost_short":
                                new_vel = _rescale(v, mb["in_min"], mb["in_max"], mb["out_min"], mb["out_max"])
                                new_notes.append(
                                    note.model_copy(
                                        update={
                                            "velocity": new_vel,
                                            "duration": min(note.duration, int(mb["max_gate_384"])),
                                        }
                                    )
                                )
                                rescaled_count += 1
                            else:
                                dropped_fx += 1
                        elif hb["in_min"] <= v <= hb["in_max"]:
                            new_vel = _rescale(v, hb["in_min"], hb["in_max"], hb["out_min"], hb["out_max"])
                            new_notes.append(note.model_copy(update={"velocity": new_vel}))
                            rescaled_count += 1
                        elif sb["in_min"] <= v <= sb["in_max"]:
                            dropped_fx += 1
                        else:
                            # Harmonics 121..127 -> drop by default
                            dropped_fx += 1

                    elif kind == "bass":
                        ob = bass_cfg["open_band"]
                        db = bass_cfg["dead_band"]
                        slb = bass_cfg["slap_band"]
                        if ob["in_min"] <= v <= ob["in_max"]:
                            new_vel = _rescale(v, ob["in_min"], ob["in_max"], ob["out_min"], ob["out_max"])
                            new_notes.append(note.model_copy(update={"velocity": new_vel}))
                            rescaled_count += 1
                        elif db["in_min"] <= v <= db["in_max"]:
                            if dead_mute_mode == "ghost_short":
                                new_vel = _rescale(v, db["in_min"], db["in_max"], db["out_min"], db["out_max"])
                                new_notes.append(
                                    note.model_copy(
                                        update={
                                            "velocity": new_vel,
                                            "duration": min(note.duration, int(db["max_gate_384"])),
                                        }
                                    )
                                )
                                rescaled_count += 1
                            else:
                                dropped_fx += 1
                        else:
                            new_vel = _rescale(v, slb["in_min"], slb["in_max"], slb["out_min"], slb["out_max"])
                            new_notes.append(note.model_copy(update={"velocity": new_vel}))
                            rescaled_count += 1

                    else:
                        # Strings / Brass / Choir
                        sus = sbc_cfg["sustain_band"]
                        fx_thr = int(sbc_cfg["fx_spike_threshold"])
                        if v > fx_thr:
                            dropped_fx += 1
                        else:
                            new_vel = _rescale(v, sus["in_min"], sus["in_max"], sus["out_min"], sus["out_max"])
                            new_notes.append(note.model_copy(update={"velocity": new_vel}))
                            rescaled_count += 1

                track.notes = new_notes
                if stripped_noise or rx_remapped or dropped_fx or rescaled_count:
                    ir.add_diagnostic(
                        "info",
                        "MEGAVOICE_DECONSTRUCTED",
                        f"MegaVoice ({kind}) processed on Korg Ch {ch}: rescaled={rescaled_count}, "
                        f"stripped_noise={stripped_noise}, rx_remapped={rx_remapped}, dropped_fx={dropped_fx}.",
                        section=f"{section.name}/{cv.marker_name}",
                        channel=ch,
                        details={
                            "kind": kind,
                            "rescaled": rescaled_count,
                            "stripped_noise": stripped_noise,
                            "rx_remapped": rx_remapped,
                            "dropped_fx": dropped_fx,
                        },
                    )

    return ir
