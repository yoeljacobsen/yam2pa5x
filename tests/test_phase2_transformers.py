"""Phase 2 tests: IR normalization, Ch 9<->11 swap, CV1/CV2 split, MegaVoice, SFF-GE Guitar, Drums, Voices, CASM."""

from __future__ import annotations

from tests.fixtures.sff2_builder import (
    SyntheticStyleSpec,
    build_cseg,
    build_ctb2_payload,
    build_demo_sff2_style,
    build_style_binary,
)
from yam2pa5x.codecs.sff2_parser import parse_sff_bytes
from yam2pa5x.codecs.smf_codec import SmfEvent
from yam2pa5x.transformers import (
    deconstruct_megavoices,
    map_casm_to_pa5x,
    normalize_ir,
    remap_voices,
    rescue_drum_keymaps,
    transform_sff_ge_guitar,
)


def test_ppqn_1920_to_384_and_channel_9_11_swap() -> None:
    raw = build_demo_sff2_style()
    ir = parse_sff_bytes(raw, name="SwapTest")
    normalize_ir(ir)

    assert ir.target_ppqn == 384
    main_a = [s for s in ir.sections if s.name == "Main A"][0]
    assert len(main_a.chord_variations) == 1
    cv1 = main_a.chord_variations[0]
    assert cv1.marker_name == "v1cv1"
    # 1 bar at 1920 PPQN = 7680 ticks -> 1536 ticks at 384 PPQN (exact 5:1)
    assert cv1.length_ticks == 1536

    # Ch 9 <-> Ch 11 SWAP:
    # Yamaha Ch 9 (Perc shaker note 70) -> Korg Ch 11
    assert 11 in cv1.tracks
    assert cv1.tracks[11].notes[0].pitch == 70
    assert cv1.tracks[11].notes[0].duration == 96  # 480 / 5 = 96

    # Yamaha Ch 10 (Drum kick 36 + snare 38) -> Korg Ch 10
    assert 10 in cv1.tracks
    assert [n.pitch for n in cv1.tracks[10].notes] == [36, 38]
    assert cv1.tracks[10].notes[1].tick == 384  # 1920 / 5 = 384

    # Yamaha Ch 11 (Bass note 36) -> Korg Ch 9
    assert 9 in cv1.tracks
    assert cv1.tracks[9].notes[0].pitch == 36
    assert cv1.tracks[9].notes[0].duration == 384  # 1920 / 5 = 384


def test_disjoint_chord_mute_splits_into_cv1_and_cv2() -> None:
    ppqn = 1920
    bar = ppqn * 4
    events = [
        SmfEvent(tick=bar, kind="meta", meta_type=0x06, payload=b"Main A"),
        # Source Ch 0 (Major phrase, pitch 64 = E) -> Dest Ch 11 (Yamaha Ch 12)
        SmfEvent(tick=bar, kind="note_on", channel=0, data1=64, data2=90),
        SmfEvent(tick=bar + ppqn, kind="note_off", channel=0, data1=64, data2=0),
        # Source Ch 1 (Minor phrase, pitch 63 = Eb) -> Dest Ch 11 (Yamaha Ch 12)
        SmfEvent(tick=bar, kind="note_on", channel=1, data1=63, data2=90),
        SmfEvent(tick=bar + ppqn, kind="note_off", channel=1, data1=63, data2=0),
        # Source Ch 15 (unmapped in CASM -> MUST be muted in Main A)
        SmfEvent(tick=bar, kind="note_on", channel=15, data1=72, data2=80),
        SmfEvent(tick=bar + ppqn, kind="note_off", channel=15, data1=72, data2=0),
    ]
    maj_mask = (1 << 0) | (1 << 2)   # Maj, Maj7
    min_mask = (1 << 8) | (1 << 10)  # m, m7
    cseg = build_cseg(
        ["Main A"],
        ctb2s=[
            build_ctb2_payload(source_ch=0, dest_ch=11, voice_name="MajPad  ", chord_mute_mask=maj_mask),
            build_ctb2_payload(source_ch=1, dest_ch=11, voice_name="MinPad  ", chord_mute_mask=min_mask),
        ],
    )
    raw = build_style_binary(SyntheticStyleSpec(events=events, csegs=[cseg]))
    ir = parse_sff_bytes(raw, name="CVSplit")
    normalize_ir(ir)

    main_a = ir.sections[0]
    assert len(main_a.chord_variations) == 2
    cv1, cv2 = main_a.chord_variations
    assert cv1.marker_name == "v1cv1"
    assert cv1.chord_category == "Major"
    assert cv1.tracks[12].notes[0].pitch == 64

    assert cv2.marker_name == "v1cv2"
    assert cv2.chord_category == "Minor"
    assert cv2.tracks[12].notes[0].pitch == 63

    # Unmapped Ch 16 must have been muted
    assert 16 not in cv1.tracks
    assert any(d.code == "CASM_UNMAPPED_CHANNEL_MUTED" for d in ir.diagnostics)


def test_megavoice_guitar_and_bass_deconstruction() -> None:
    ppqn = 1920
    bar = ppqn * 4
    events = [
        # MegaVoice Guitar on Ch 11 (Yamaha Ch 12): MSB 8, LSB 0, PC 24
        SmfEvent(tick=0, kind="control_change", channel=11, data1=0, data2=8),
        SmfEvent(tick=0, kind="control_change", channel=11, data1=32, data2=0),
        SmfEvent(tick=0, kind="program_change", channel=11, data1=24),
        # MegaVoice Bass on Ch 10 (Yamaha Ch 11 -> Korg Ch 9): MSB 8, LSB 0, PC 33
        SmfEvent(tick=0, kind="control_change", channel=10, data1=0, data2=8),
        SmfEvent(tick=0, kind="control_change", channel=10, data1=32, data2=0),
        SmfEvent(tick=0, kind="program_change", channel=10, data1=33),
        SmfEvent(tick=bar, kind="meta", meta_type=0x06, payload=b"Main A"),
        # Guitar open note (vel 30 -> rescaled into 48..112)
        SmfEvent(tick=bar, kind="note_on", channel=11, data1=60, data2=30),
        SmfEvent(tick=bar + ppqn, kind="note_off", channel=11, data1=60, data2=0),
        # Guitar dead note (vel 68 -> ghost_short, gate <= 48 at 384 PPQN)
        SmfEvent(tick=bar + ppqn, kind="note_on", channel=11, data1=64, data2=68),
        SmfEvent(tick=bar + ppqn * 2, kind="note_off", channel=11, data1=64, data2=0),
        # Guitar fret noise (MIDI 100 >= 96 -> stripped in strip mode)
        SmfEvent(tick=bar + ppqn, kind="note_on", channel=11, data1=100, data2=90),
        SmfEvent(tick=bar + ppqn + 480, kind="note_off", channel=11, data1=100, data2=0),
        # Bass open note (vel 40 -> rescaled into 72..118)
        SmfEvent(tick=bar, kind="note_on", channel=10, data1=36, data2=40),
        SmfEvent(tick=bar + ppqn, kind="note_off", channel=10, data1=36, data2=0),
        # Bass slide noise (MIDI 98 >= 96 -> stripped)
        SmfEvent(tick=bar + ppqn, kind="note_on", channel=10, data1=98, data2=80),
        SmfEvent(tick=bar + ppqn + 480, kind="note_off", channel=10, data1=98, data2=0),
    ]
    cseg = build_cseg(
        ["Main A"],
        ctb2s=[
            build_ctb2_payload(source_ch=10, dest_ch=10, voice_name="MegaBass"),
            build_ctb2_payload(source_ch=11, dest_ch=11, voice_name="MegaGtr "),
        ],
    )
    raw = build_style_binary(SyntheticStyleSpec(events=events, csegs=[cseg]))

    # Mode 1: strip noise >= 96
    ir_strip = parse_sff_bytes(raw, name="MegaStrip")
    normalize_ir(ir_strip)
    deconstruct_megavoices(ir_strip, noise_mode="strip")
    cv = ir_strip.sections[0].chord_variations[0]

    gtr_notes = cv.tracks[12].notes
    assert all(n.pitch < 96 for n in gtr_notes)
    assert len(gtr_notes) == 2
    assert 48 <= gtr_notes[0].velocity <= 112
    assert 38 <= gtr_notes[1].velocity <= 55
    assert gtr_notes[1].duration <= 48

    bass_notes = cv.tracks[9].notes
    assert all(n.pitch < 96 for n in bass_notes)
    assert len(bass_notes) == 1
    assert 72 <= bass_notes[0].velocity <= 118

    # Mode 2: rx_remap preserves attenuated MIDI >= 96
    ir_rx = parse_sff_bytes(raw, name="MegaRX")
    normalize_ir(ir_rx)
    deconstruct_megavoices(ir_rx, noise_mode="rx_remap")
    rx_gtr_notes = ir_rx.sections[0].chord_variations[0].tracks[12].notes
    noise_kept = [n for n in rx_gtr_notes if n.pitch >= 96]
    assert len(noise_kept) == 1
    assert 30 <= noise_kept[0].velocity <= 55
    assert ir_rx.sections[0].chord_variations[0].tracks[12].pa5x_params.rx_noise_enabled is True


def test_sff_ge_guitar_realized_and_mode2() -> None:
    ppqn = 1920
    bar = ppqn * 4
    events = [
        SmfEvent(tick=bar, kind="meta", meta_type=0x06, payload=b"Main A"),
        # Strum cluster (4 strings within 30 ticks at 1920 PPQN = 6 ticks at 384 PPQN):
        # D3(50)=6th, E3(52)=5th, F3(53)=4th, G3(55)=3rd (low-to-high open strum)
        SmfEvent(tick=bar, kind="note_on", channel=12, data1=50, data2=50),
        SmfEvent(tick=bar + 10, kind="note_on", channel=12, data1=52, data2=52),
        SmfEvent(tick=bar + 20, kind="note_on", channel=12, data1=53, data2=54),
        SmfEvent(tick=bar + 30, kind="note_on", channel=12, data1=55, data2=55),
        SmfEvent(tick=bar + ppqn, kind="note_off", channel=12, data1=50, data2=0),
        SmfEvent(tick=bar + ppqn, kind="note_off", channel=12, data1=52, data2=0),
        SmfEvent(tick=bar + ppqn, kind="note_off", channel=12, data1=53, data2=0),
        SmfEvent(tick=bar + ppqn, kind="note_off", channel=12, data1=55, data2=0),
        # Isolated single string: B3 (59, pc 11 = 1st string)
        SmfEvent(tick=bar + ppqn * 2, kind="note_on", channel=12, data1=59, data2=50),
        SmfEvent(tick=bar + ppqn * 3, kind="note_off", channel=12, data1=59, data2=0),
    ]
    cseg = build_cseg(
        ["Main A"],
        ctb2s=[build_ctb2_payload(source_ch=12, dest_ch=12, voice_name="GEGtr   ", ntr=2, ntt=1)],
    )
    raw = build_style_binary(SyntheticStyleSpec(events=events, csegs=[cseg]))

    # 1. Realized chords mode
    ir_real = parse_sff_bytes(raw, name="GtrReal")
    normalize_ir(ir_real)
    transform_sff_ge_guitar(ir_real, mode="realized")
    real_notes = ir_real.sections[0].chord_variations[0].tracks[13].notes
    # Realized into C Major voicing: E2(40), C3(48), E3(52), G3(55), E4(64)
    assert [n.pitch for n in real_notes] == [40, 48, 52, 55, 64]

    # 2. Korg Guitar Mode 2
    ir_gm2 = parse_sff_bytes(raw, name="GtrMode2")
    normalize_ir(ir_gm2)
    transform_sff_ge_guitar(ir_gm2, mode="guitar_mode2")
    gm2_track = ir_gm2.sections[0].chord_variations[0].tracks[13]
    assert gm2_track.pa5x_params.track_type == "Gtr"
    assert gm2_track.pa5x_params.guitar_capo == 0
    # Cluster -> MIDI 24 (C1 Full Down Open); isolated 1st string -> MIDI 45 (A2 white key)
    assert [n.pitch for n in gm2_track.notes] == [24, 45]


def test_genos2_low_note_kick_rescue_and_revo_drums() -> None:
    ppqn = 1920
    bar = ppqn * 4
    events = [
        # Ambient! Dirty Kit (MSB 127, LSB 0, PC 25) on Yamaha Ch 10 (0-idx 9)
        SmfEvent(tick=0, kind="control_change", channel=9, data1=0, data2=127),
        SmfEvent(tick=0, kind="control_change", channel=9, data1=32, data2=0),
        SmfEvent(tick=0, kind="program_change", channel=9, data1=25),
        SmfEvent(tick=bar, kind="meta", meta_type=0x06, payload=b"Main A"),
        # Low-note kick at MIDI 24 on beat 1 -> rescued to MIDI 36
        SmfEvent(tick=bar, kind="note_on", channel=9, data1=24, data2=115),
        SmfEvent(tick=bar + 480, kind="note_off", channel=9, data1=24, data2=0),
        # Non-GM loop trigger at MIDI 15 -> dropped
        SmfEvent(tick=bar + ppqn, kind="note_on", channel=9, data1=15, data2=100),
        SmfEvent(tick=bar + ppqn + 480, kind="note_off", channel=9, data1=15, data2=0),
        # Standard hi-hat at MIDI 42 -> preserved
        SmfEvent(tick=bar + ppqn, kind="note_on", channel=9, data1=42, data2=85),
        SmfEvent(tick=bar + ppqn + 480, kind="note_off", channel=9, data1=42, data2=0),
    ]
    cseg = build_cseg(
        ["Main A"],
        ctb2s=[build_ctb2_payload(source_ch=9, dest_ch=9, voice_name="DirtyKit", ntr=1, ntt=0, drum_flag=1)],
    )
    raw = build_style_binary(SyntheticStyleSpec(events=events, csegs=[cseg]))
    ir = parse_sff_bytes(raw, name="DirtyKitTest")
    normalize_ir(ir)
    rescue_drum_keymaps(ir)

    drum_notes = ir.sections[0].chord_variations[0].tracks[10].notes
    assert [n.pitch for n in drum_notes] == [36, 42]
    assert any(d.code == "DRUM_KICK_RESCUED" for d in ir.diagnostics)
    assert any(d.code == "DRUM_LOOP_TRIGGER_DROPPED" for d in ir.diagnostics)


def test_voice_remapper_profiles_and_casm_wrap_around() -> None:
    raw = build_demo_sff2_style()
    ir = parse_sff_bytes(raw, name="VoiceCasmTest")
    normalize_ir(ir)
    remap_voices(ir, profile="musikant")
    map_casm_to_pa5x(ir)

    main_a_cv1 = [s for s in ir.sections if s.name == "Main A"][0].chord_variations[0]
    # Korg Ch 9 (Bass, MegaVoice 8:0:33) -> Musikant MSB 121 LSB 75 PC 33
    assert main_a_cv1.tracks[9].target_voice.msb == 121
    assert main_a_cv1.tracks[9].target_voice.lsb == 75
    assert main_a_cv1.tracks[9].target_voice.pc == 33
    assert main_a_cv1.tracks[9].pa5x_params.track_type == "Bass"
    assert main_a_cv1.tracks[9].pa5x_params.ntt_table == "Root"
    assert main_a_cv1.tracks[9].pa5x_params.wrap_around == 1

    # Korg Ch 10 (Drum, Revo 127:0:24) -> Musikant MSB 120 LSB 69 PC 24
    assert main_a_cv1.tracks[10].target_voice.msb == 120
    assert main_a_cv1.tracks[10].target_voice.lsb == 69
    assert main_a_cv1.tracks[10].pa5x_params.track_type == "Drum"
    assert main_a_cv1.tracks[10].pa5x_params.ntt_table == "No Transpose"

    # OTS slot 1 Right 1 remapped to Musikant Grand Piano (121:74:0)
    assert ir.ots_slots[0].parts[0].target_voice.msb == 121
    assert ir.ots_slots[0].parts[0].target_voice.lsb == 74


def test_edm_drum_kits_and_sound_range_folding() -> None:
    ppqn = 1920
    bar = ppqn * 4
    events = [
        # EDM Drum Kit 127:0:59 on Yamaha Ch 10 (0-idx 9)
        SmfEvent(tick=0, kind="control_change", channel=9, data1=0, data2=127),
        SmfEvent(tick=0, kind="control_change", channel=9, data1=32, data2=0),
        SmfEvent(tick=0, kind="program_change", channel=9, data1=59),
        # Dance/Analog Drum Kit 127:0:58 on Yamaha Ch 9 (0-idx 8 -> Korg Ch 11)
        SmfEvent(tick=0, kind="control_change", channel=8, data1=0, data2=127),
        SmfEvent(tick=0, kind="control_change", channel=8, data1=32, data2=0),
        SmfEvent(tick=0, kind="program_change", channel=8, data1=58),
        # Pad MSB 104 on Ch 14 (0-idx 13) with restrictive Sound Range 59..70
        SmfEvent(tick=0, kind="control_change", channel=13, data1=0, data2=104),
        SmfEvent(tick=0, kind="control_change", channel=13, data1=32, data2=2),
        SmfEvent(tick=0, kind="program_change", channel=13, data1=50),
        SmfEvent(tick=bar, kind="meta", meta_type=0x06, payload=b"Main A"),
        SmfEvent(tick=bar, kind="note_on", channel=9, data1=36, data2=110),
        SmfEvent(tick=bar + 480, kind="note_off", channel=9, data1=36, data2=0),
        SmfEvent(tick=bar, kind="note_on", channel=8, data1=38, data2=100),
        SmfEvent(tick=bar + 480, kind="note_off", channel=8, data1=38, data2=0),
        # Out-of-range Pad notes: MIDI 48 (too low -> folded to 60) and MIDI 84 (too high -> folded to 60)
        SmfEvent(tick=bar, kind="note_on", channel=13, data1=48, data2=85),
        SmfEvent(tick=bar + 480, kind="note_off", channel=13, data1=48, data2=0),
        SmfEvent(tick=bar + ppqn, kind="note_on", channel=13, data1=84, data2=85),
        SmfEvent(tick=bar + ppqn + 480, kind="note_off", channel=13, data1=84, data2=0),
    ]
    cseg = build_cseg(
        ["Main A"],
        ctb2s=[
            build_ctb2_payload(source_ch=8, dest_ch=8, voice_name="AddDrum ", ntr=1, ntt=0, drum_flag=1),
            build_ctb2_payload(source_ch=9, dest_ch=9, voice_name="MainDrum", ntr=1, ntt=0, drum_flag=1),
            build_ctb2_payload(source_ch=13, dest_ch=13, voice_name="Pad     ", note_low=59, note_high=70),
        ],
    )
    raw = build_style_binary(SyntheticStyleSpec(events=events, csegs=[cseg]))
    ir = parse_sff_bytes(raw, name="EdmRangeTest")
    normalize_ir(ir)
    remap_voices(ir, profile="gm2_safe")

    cv = ir.sections[0].chord_variations[0]
    assert cv.tracks[10].target_voice.pc == 24  # Electronic Kit GM2
    assert cv.tracks[11].target_voice.pc == 25  # TR-808 / Analog Kit GM2
    assert cv.tracks[14].source_voice.family == "panel_voices"
    # Both out-of-range pad notes folded into [59, 70]
    assert [n.pitch for n in cv.tracks[14].notes] == [60, 60]
    assert any(d.code == "SOUND_RANGE_ENFORCED" for d in ir.diagnostics)
