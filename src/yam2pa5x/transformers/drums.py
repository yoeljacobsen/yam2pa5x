"""Genos2 Ambient & Revo! Drum Keymap Rescue transformer (raw MIDI 0..127)."""

from __future__ import annotations

from yam2pa5x.data_loader import load_yaml
from yam2pa5x.models.ir import ArrangerStyleIR, NoteEvent


def rescue_drum_keymaps(ir: ArrangerStyleIR) -> ArrangerStyleIR:
    """Rescue low-note Genos2 Ambient kicks (13..35), remap Revo! snares (25..34), drop loops (13..22)."""
    cfg = load_yaml("drum_remaps.yaml")
    drum_msbs = set(cfg.get("drum_bank_msbs", [127, 126]))
    known_low_kick_kits = set(cfg.get("known_low_kick_kits", []))
    loop_min, loop_max = cfg.get("loop_trigger_range", [13, 22])
    low_kick_min, low_kick_max = cfg.get("low_kick_range", [23, 35])
    kick_primary = int(cfg.get("low_kick_primary_target", 36))
    kick_secondary = int(cfg.get("low_kick_secondary_target", 35))
    revo_map: dict[int, int] = {int(k): int(v) for k, v in cfg.get("revo_snare_brush_map", {}).items()}

    for section in ir.sections:
        for cv in section.chord_variations:
            for ch, track in cv.tracks.items():
                if ch not in (10, 11) and track.source_voice.msb not in drum_msbs:
                    continue
                if track.source_voice.msb not in drum_msbs:
                    continue

                kit_key = f"{track.source_voice.msb}:{track.source_voice.lsb}:{track.source_voice.pc}"
                is_known_low_kick = kit_key in known_low_kick_kits

                # Heuristic: MIDI 36 is absent while MIDI 13..35 has downbeat hits on beats 1/3
                pitches = {n.pitch for n in track.notes}
                has_gm_kick = 36 in pitches
                downbeat_low_pitches = {
                    n.pitch
                    for n in track.notes
                    if 13 <= n.pitch <= 35 and (n.tick % 768) < 24
                }
                heuristic_low_kick = (not has_gm_kick) and bool(downbeat_low_pitches)
                rescue_kicks = is_known_low_kick or heuristic_low_kick

                new_notes: list[NoteEvent] = []
                rescued_kicks = 0
                remapped_revo = 0
                dropped_loops = 0

                for note in track.notes:
                    p = note.pitch
                    if rescue_kicks and (
                        (is_known_low_kick and low_kick_min <= p <= low_kick_max)
                        or (heuristic_low_kick and p in downbeat_low_pitches)
                    ):
                        target_kick = kick_primary if (p % 2 == 0 or p <= 24) else kick_secondary
                        # For downbeat primary kicks, prefer MIDI 36
                        if (note.tick % 768) < 24:
                            target_kick = kick_primary
                        new_notes.append(note.model_copy(update={"pitch": target_kick}))
                        rescued_kicks += 1
                    elif loop_min <= p <= loop_max:
                        dropped_loops += 1
                    elif p in revo_map:
                        new_notes.append(note.model_copy(update={"pitch": revo_map[p]}))
                        remapped_revo += 1
                    else:
                        new_notes.append(note)

                track.notes = new_notes
                if rescued_kicks:
                    ir.add_diagnostic(
                        "info",
                        "DRUM_KICK_RESCUED",
                        f"Rescued {rescued_kicks} low-note Genos2 kick(s) on Korg Ch {ch} ({kit_key}) to MIDI {kick_primary}/{kick_secondary}.",
                        section=f"{section.name}/{cv.marker_name}",
                        channel=ch,
                        details={"kit": kit_key, "rescued_kicks": rescued_kicks, "heuristic": heuristic_low_kick},
                    )
                if remapped_revo:
                    ir.add_diagnostic(
                        "info",
                        "DRUM_REVO_REMAPPED",
                        f"Remapped {remapped_revo} Revo! brush/snare hit(s) (MIDI 25..34) on Korg Ch {ch} to GM/Korg keys.",
                        section=f"{section.name}/{cv.marker_name}",
                        channel=ch,
                        details={"remapped_revo": remapped_revo},
                    )
                if dropped_loops:
                    ir.add_diagnostic(
                        "warning",
                        "DRUM_LOOP_TRIGGER_DROPPED",
                        f"Dropped {dropped_loops} non-GM drum loop trigger(s) (MIDI {loop_min}..{loop_max}) on Korg Ch {ch}.",
                        section=f"{section.name}/{cv.marker_name}",
                        channel=ch,
                        details={"dropped_loops": dropped_loops},
                    )

    return ir
