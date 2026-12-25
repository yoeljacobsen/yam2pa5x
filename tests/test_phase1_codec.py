"""Phase 1 tests: SMF0 codec, SFF1/SFF2 binary parser, multi-CSEG, OTSc, FNRc, AASM/AFil, and MTrk overrun."""

from __future__ import annotations

import pytest

from tests.fixtures.sff2_builder import (
    SyntheticStyleSpec,
    build_audio_style_chunks,
    build_cntt_payload,
    build_cseg,
    build_ctab_payload,
    build_demo_sff2_style,
    build_style_binary,
)
from yam2pa5x.codecs.sff2_parser import parse_sff_bytes
from yam2pa5x.codecs.smf_codec import SmfEvent, read_smf, read_vlq, write_smf0, write_vlq


def test_vlq_roundtrip() -> None:
    for val in [0, 1, 127, 128, 384, 1920, 16383, 16384, 2097151]:
        enc = write_vlq(val)
        dec, pos = read_vlq(enc, 0, len(enc))
        assert dec == val
        assert pos == len(enc)


def test_smf0_roundtrip() -> None:
    events = [
        SmfEvent(tick=0, kind="meta", meta_type=0x58, payload=bytes([4, 2, 24, 8])),
        SmfEvent(tick=0, kind="meta", meta_type=0x06, payload=b"v1cv1"),
        SmfEvent(tick=0, kind="control_change", channel=8, data1=0, data2=121),
        SmfEvent(tick=0, kind="control_change", channel=8, data1=32, data2=0),
        SmfEvent(tick=0, kind="program_change", channel=8, data1=33),
        SmfEvent(tick=0, kind="note_on", channel=8, data1=36, data2=100),
        SmfEvent(tick=192, kind="note_off", channel=8, data1=36, data2=0),
    ]
    raw = write_smf0(events, ppqn=384)
    parsed = read_smf(raw)
    assert parsed.format_type == 0
    assert parsed.ppqn == 384
    assert len(parsed.tracks) == 1
    note_ons = [e for e in parsed.events if e.kind == "note_on"]
    note_offs = [e for e in parsed.events if e.kind == "note_off"]
    assert len(note_ons) == 1 and note_ons[0].data1 == 36 and note_ons[0].tick == 0
    assert len(note_offs) == 1 and note_offs[0].data1 == 36 and note_offs[0].tick == 192


def test_sff1_ctab_and_cntt_override() -> None:
    ppqn = 480
    bar = ppqn * 4
    events = [
        SmfEvent(tick=bar, kind="meta", meta_type=0x06, payload=b"Main A"),
        SmfEvent(tick=bar, kind="note_on", channel=10, data1=48, data2=90),
        SmfEvent(tick=bar + 240, kind="note_off", channel=10, data1=48, data2=0),
    ]
    ctab = build_ctab_payload(
        source_ch=10,
        dest_ch=10,
        voice_name="Bass    ",
        editable=False,
        note_mute_mask=0x0ABC,
        autostart=True,
        chord_mute_mask=0x155555555,
        src_root=7,  # G
        src_type=0x02,  # Maj7
        ntr=0,
        ntt=1,
        high_key=5,
        note_low=28,
        note_high=64,
        rtr=2,
    )
    cntt = build_cntt_payload(source_ch=10, ntt=0x0A, bass_on=True)
    cseg = build_cseg(["Main A"], ctabs=[ctab], cntts=[cntt])
    raw = build_style_binary(
        SyntheticStyleSpec(sff_format="SFF1", ppqn=ppqn, bpm=110.0, events=events, csegs=[cseg])
    )

    ir = parse_sff_bytes(raw, name="SFF1Test")
    assert ir.sff_format == "SFF1"
    assert ir.source_ppqn == 480
    assert len(ir.sections) == 1
    sec = ir.sections[0]
    assert sec.name == "Main A"
    assert len(sec.casm_rules) == 1
    rule = sec.casm_rules[0]
    assert rule.is_ctb2 is False
    assert rule.source_channel == 10
    assert rule.dest_channel == 10
    assert rule.voice_name == "Bass"
    assert rule.editable is False
    assert rule.note_mute_mask == 0x0ABC
    assert rule.autostart is True
    assert rule.chord_mute_mask == 0x155555555
    assert rule.source_chord_root == 7
    assert rule.source_chord_type == 0x02
    assert rule.cntt_overridden is True
    assert rule.mid_zone.ntt == 0x0A
    assert rule.mid_zone.bass_on is True
    assert rule.mid_zone.high_key == 5
    assert rule.mid_zone.note_low == 28
    assert rule.mid_zone.note_high == 64
    assert rule.mid_zone.rtr == 2


def test_sff2_ctb2_multi_cseg_otsc_fnrc_mh() -> None:
    raw = build_demo_sff2_style(overrun_bytes=0)
    ir = parse_sff_bytes(raw, name="DemoSFF2")

    assert ir.sff_format == "SFF2"
    assert ir.source_ppqn == 1920
    assert ir.tempo_bpm == pytest.approx(124.0, abs=0.1)
    assert "CASM" in ir.chunks_present
    assert "OTSc" in ir.chunks_present
    assert "FNRc" in ir.chunks_present
    assert any(c.startswith("MH") for c in ir.chunks_present)

    # Multi-CSEG: Main A gets CSEG 1 (5 rules), Main B gets CSEG 2 (2 rules)
    by_name = {s.name: s for s in ir.sections}
    assert set(by_name.keys()) == {"Intro A", "Main A", "Main B", "Fill In AA", "Ending A"}
    assert len(by_name["Main A"].casm_rules) == 5
    assert len(by_name["Main B"].casm_rules) == 2
    assert all(r.is_ctb2 for r in by_name["Main A"].casm_rules)
    gtr_rule = [r for r in by_name["Main A"].casm_rules if r.source_channel == 12][0]
    assert gtr_rule.mid_zone.ntr == 2  # SFF-GE Guitar

    # OTSc parsing
    assert len(ir.ots_slots) == 1
    slot1 = ir.ots_slots[0]
    assert slot1.parts[0].part_name == "Right 1"
    assert slot1.parts[0].enabled is True
    assert slot1.parts[0].volume == 110
    assert slot1.parts[0].dsp_on is True
    assert slot1.parts[0].source_voice.lsb == 112
    assert slot1.parts[3].part_name == "Left"
    assert slot1.parts[3].octave == -1
    assert slot1.parts[3].source_voice.pc == 32

    # FNRc parsing
    assert len(ir.mdb_records) == 1
    mdb = ir.mdb_records[0]
    assert mdb.music_name == "Demo Groove"
    assert mdb.genre_name == "Pop"
    assert mdb.tempo_bpm == pytest.approx(124.0, abs=0.1)


def test_mtrk_67_byte_overrun_recovery() -> None:
    raw = build_demo_sff2_style(overrun_bytes=67)
    ir = parse_sff_bytes(raw, name="OverrunStyle")

    assert ir.mtrk_overrun_bytes == 67
    overrun_diags = [d for d in ir.diagnostics if d.code == "MTRK_OVERRUN_RECOVERED"]
    assert len(overrun_diags) == 1
    assert overrun_diags[0].level == "info"
    assert "67" in overrun_diags[0].message

    # CASM, OTSc, FNRc must all still be parsed cleanly after recovery
    assert "CASM" in ir.chunks_present
    assert "OTSc" in ir.chunks_present
    assert "FNRc" in ir.chunks_present
    by_name = {s.name: s for s in ir.sections}
    assert len(by_name["Main A"].casm_rules) == 5
    assert len(by_name["Main B"].casm_rules) == 2
    assert len(ir.ots_slots) == 1


def test_audio_style_aasm_afil_detection() -> None:
    ppqn = 1920
    bar = ppqn * 4
    events = [
        SmfEvent(tick=bar, kind="meta", meta_type=0x06, payload=b"Main A"),
        SmfEvent(tick=bar, kind="note_on", channel=9, data1=36, data2=100),
        SmfEvent(tick=bar + 480, kind="note_off", channel=9, data1=36, data2=0),
    ]
    audio_chunks = build_audio_style_chunks(beat_points=[0, 1920, 3840, 5760], valid_wav=True)
    raw = build_style_binary(
        SyntheticStyleSpec(events=events, audio_chunks=audio_chunks)
    )
    ir = parse_sff_bytes(raw, name="AudioStyleDemo")
    assert ir.audio_style.present is True
    assert ir.audio_style.has_aasm is True
    assert ir.audio_style.has_afil is True
    assert ir.audio_style.beat_points == [0, 1920, 3840, 5760]
    assert ir.audio_style.wav_chunks_count == 1
    assert ir.audio_style.valid_wav_count == 1
    assert len(ir.audio_style.extracted_wavs) == 1
    assert ir.audio_style.extracted_wavs[0][:4] == b"RIFF"
    audio_warns = [d for d in ir.diagnostics if d.code == "AUDIO_STYLE_DETECTED"]
    assert len(audio_warns) == 1
    assert audio_warns[0].level == "warning"
