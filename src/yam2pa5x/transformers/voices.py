"""3-Tier YAML-driven Yamaha -> Korg Pa5X Voice & Drum Bank Remapper."""

from __future__ import annotations

from typing import Any

from yam2pa5x.data_loader import load_pa5x_profile, load_yaml
from yam2pa5x.models.ir import ArrangerStyleIR, VoiceProgram


def _classify_yamaha_family(v: VoiceProgram, yamaha_catalog: dict[str, Any]) -> tuple[str, str, bool]:
    """Identify Yamaha voice name, family, and drum status."""
    key = f"{v.msb}:{v.lsb}:{v.pc}"
    voices_db: dict[str, Any] = yamaha_catalog.get("voices", {})
    if key in voices_db:
        entry = voices_db[key]
        return (
            str(entry.get("name", v.name)),
            str(entry.get("family", "")),
            bool(entry.get("is_drum", v.msb in (126, 127))),
        )
    if v.msb == 127:
        if v.pc >= 50:
            return (v.name or f"Yamaha EDM/Dance Drum PC {v.pc}", "electronic_drums", True)
        return (v.name or f"Yamaha Revo/Ambient Drum PC {v.pc}", "revo_drums", True)
    if v.msb == 126:
        return (v.name or f"Yamaha SFX Drum PC {v.pc}", "sfx_drums", True)
    if v.msb == 62:
        return (v.name or f"Yamaha Expansion Drum PC {v.pc}", "electronic_drums", True)
    if v.msb == 104:
        return (v.name or f"Yamaha Panel Synth PC {v.pc}", "panel_voices", False)
    if v.msb == 63:
        return (v.name or f"Yamaha Panel Voice PC {v.pc}", "panel_voices", False)
    if v.msb == 11:
        return (v.name or f"Yamaha DX7 FM PC {v.pc}", "dx7_fm", False)
    if v.msb == 10:
        return (v.name or f"Yamaha OrganFlutes PC {v.pc}", "organ_flutes", False)
    if v.msb == 8 and 64 <= v.lsb <= 67:
        return (v.name or f"Yamaha S.Art2 PC {v.pc}", "sart2", False)
    if v.msb == 8:
        return (v.name or f"Yamaha MegaVoice PC {v.pc}", "megavoice", False)
    return (v.name or f"Yamaha GM/XG PC {v.pc}", "gm_xg", False)


def resolve_pa5x_voice(
    source_voice: VoiceProgram,
    *,
    profile_data: dict[str, Any],
    yamaha_catalog: dict[str, Any],
    is_drum_channel: bool = False,
) -> tuple[VoiceProgram, str]:
    """Resolve a Yamaha VoiceProgram into a Pa5X VoiceProgram using 3-tier resolution.

    Returns `(target_voice, tier_used)` where `tier_used` is `"exact"`, `"family"`, or `"gm_fallback"`.
    """
    src_name, family, cat_is_drum = _classify_yamaha_family(source_voice, yamaha_catalog)
    source_voice.name = source_voice.name or src_name
    source_voice.family = family
    is_drum = is_drum_channel or cat_is_drum or source_voice.msb in (126, 127)
    source_voice.is_drum = is_drum

    key = f"{source_voice.msb}:{source_voice.lsb}:{source_voice.pc}"
    exact_map: dict[str, Any] = profile_data.get("exact_overrides", {})

    # Tier 1: Exact Yamaha (MSB, LSB, PC) override
    if key in exact_map:
        e = exact_map[key]
        return (
            VoiceProgram(
                msb=int(e["msb"]),
                lsb=int(e["lsb"]),
                pc=int(e["pc"]),
                name=str(e.get("name", f"Pa5X {e['msb']}:{e['lsb']}:{e['pc']}")),
                family=family,
                is_drum=bool(e.get("is_drum", is_drum)),
            ),
            "exact",
        )

    def_mel_msb = int(profile_data.get("default_melodic_msb", 121))
    def_mel_lsb = int(profile_data.get("default_melodic_lsb", 0))
    def_drm_msb = int(profile_data.get("default_drum_msb", 120))
    def_drm_lsb = int(profile_data.get("default_drum_lsb", 0))

    # Tier 2: Voice-family heuristic
    if family in (
        "dx7_fm",
        "sart2",
        "organ_flutes",
        "megavoice",
        "panel_voices",
        "revo_drums",
        "ambient_drums",
        "electronic_drums",
        "sfx_drums",
    ):
        if is_drum:
            if family == "electronic_drums" or source_voice.pc >= 50:
                drum_pc = 24  # GM2 Electronic Kit
                drum_name = "Pa5X Electronic Kit (EDM/Dance)"
            else:
                drum_pc = source_voice.pc if source_voice.pc in (0, 8, 16, 24, 25, 32, 40, 48) else 0
                drum_name = f"Pa5X Drum Kit ({family})"
            return (
                VoiceProgram(
                    msb=def_drm_msb,
                    lsb=def_drm_lsb,
                    pc=drum_pc,
                    name=drum_name,
                    family=family,
                    is_drum=True,
                ),
                "family",
            )
        return (
            VoiceProgram(
                msb=def_mel_msb,
                lsb=def_mel_lsb,
                pc=source_voice.pc,
                name=f"Pa5X {family.upper()} PC {source_voice.pc}",
                family=family,
                is_drum=False,
            ),
            "family",
        )

    # Tier 3: GM Program Change fallback onto Pa5X MSB 121 / MSB 120
    if is_drum:
        return (
            VoiceProgram(
                msb=def_drm_msb,
                lsb=def_drm_lsb,
                pc=0,
                name="Pa5X Standard Kit (GM Fallback)",
                family="gm_fallback",
                is_drum=True,
            ),
            "gm_fallback",
        )
    return (
        VoiceProgram(
            msb=def_mel_msb,
            lsb=def_mel_lsb,
            pc=source_voice.pc,
            name=f"Pa5X GM2 PC {source_voice.pc}",
            family="gm_fallback",
            is_drum=False,
        ),
        "gm_fallback",
    )


def remap_voices(
    ir: ArrangerStyleIR,
    *,
    profile: str = "gm2_safe",
    channel_overrides: dict[int, dict[str, int | str]] | None = None,
) -> ArrangerStyleIR:
    """Remap all track voices and OTS 1..4 parts to the target Korg Pa5X profile."""
    profile_data = load_pa5x_profile(profile)
    yamaha_catalog = load_yaml("yamaha_voices.yaml")
    overrides = channel_overrides or {}

    fallback_logged: set[tuple[int, int, int, int]] = set()

    for section in ir.sections:
        for cv in section.chord_variations:
            for ch, track in cv.tracks.items():
                is_drum_ch = ch in (10, 11)
                if ch in overrides:
                    ov = overrides[ch]
                    track.target_voice = VoiceProgram(
                        msb=int(ov["msb"]),
                        lsb=int(ov["lsb"]),
                        pc=int(ov["pc"]),
                        name=str(ov.get("name", f"Custom Pa5X {ov['msb']}:{ov['lsb']}:{ov['pc']}")),
                        is_drum=is_drum_ch,
                    )
                    continue

                target, tier = resolve_pa5x_voice(
                    track.source_voice,
                    profile_data=profile_data,
                    yamaha_catalog=yamaha_catalog,
                    is_drum_channel=is_drum_ch,
                )
                track.target_voice = target
                sig = (ch, track.source_voice.msb, track.source_voice.lsb, track.source_voice.pc)
                if tier == "gm_fallback" and sig not in fallback_logged:
                    fallback_logged.add(sig)
                    ir.add_diagnostic(
                        "info",
                        "VOICE_GM_FALLBACK",
                        f"Korg Ch {ch} Yamaha ({track.source_voice.msb}:{track.source_voice.lsb}:{track.source_voice.pc}) "
                        f"mapped via GM2 fallback to Pa5X ({target.msb}:{target.lsb}:{target.pc}).",
                        channel=ch,
                        details={"profile": profile, "tier": tier},
                    )

    # Remap OTS 1..4 parts -> Pa5X Keyboard Sets 1..4
    for slot in ir.ots_slots:
        for part in slot.parts:
            target, _ = resolve_pa5x_voice(
                part.source_voice,
                profile_data=profile_data,
                yamaha_catalog=yamaha_catalog,
                is_drum_channel=False,
            )
            part.target_voice = target

    return ir
