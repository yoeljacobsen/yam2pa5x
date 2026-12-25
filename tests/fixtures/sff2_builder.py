"""Synthetic binary Yamaha SFF1 / SFF2 style fixture builder for deterministic tests."""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

from yam2pa5x.codecs.smf_codec import SmfEvent, encode_mtrk


def _chunk(tag: bytes, payload: bytes) -> bytes:
    assert len(tag) == 4
    return tag + struct.pack(">I", len(payload)) + payload


def build_ctab_payload(
    *,
    source_ch: int,
    dest_ch: int,
    voice_name: str = "Voice   ",
    editable: bool = True,
    note_mute_mask: int = 0x0FFF,
    autostart: bool = False,
    chord_mute_mask: int = 0x3FFFFFFFF,
    src_root: int = 0,
    src_type: int = 2,
    ntr: int = 0,
    ntt: int = 1,
    high_key: int = 0,
    note_low: int = 0,
    note_high: int = 127,
    rtr: int = 3,
) -> bytes:
    """Build an exact 27-byte SFF1 Ctab payload."""
    name_bytes = voice_name.encode("ascii")[:8].ljust(8, b" ")
    b11 = (note_mute_mask >> 8) & 0x0F
    b12 = note_mute_mask & 0xFF
    b13 = ((1 if autostart else 0) << 2) | ((chord_mute_mask >> 32) & 0x03)
    b14 = (chord_mute_mask >> 24) & 0xFF
    b15 = (chord_mute_mask >> 16) & 0xFF
    b16 = (chord_mute_mask >> 8) & 0xFF
    b17 = chord_mute_mask & 0xFF

    payload = (
        bytes([source_ch & 0x0F])
        + name_bytes
        + bytes(
            [
                dest_ch & 0x0F,
                0x00 if editable else 0x01,
                b11,
                b12,
                b13,
                b14,
                b15,
                b16,
                b17,
                src_root % 12,
                src_type & 0xFF,
                ntr & 0xFF,
                ntt & 0xFF,
                high_key % 12,
                note_low & 0x7F,
                note_high & 0x7F,
                rtr & 0xFF,
                0x00,
            ]
        )
    )
    assert len(payload) == 27
    return payload


def build_ctb2_payload(
    *,
    source_ch: int,
    dest_ch: int,
    voice_name: str = "Voice   ",
    editable: bool = True,
    note_mute_mask: int = 0x0FFF,
    autostart: bool = False,
    chord_mute_mask: int = 0x3FFFFFFFF,
    src_root: int = 0,
    src_type: int = 2,
    low_mid_split: int = 0,
    mid_high_split: int = 127,
    ntr: int = 0,
    ntt: int = 1,
    bass_on: bool = False,
    high_key: int = 0,
    note_low: int = 0,
    note_high: int = 127,
    rtr: int = 3,
    drum_flag: int = 0,
) -> bytes:
    """Build an exact 47-byte SFF2 Ctb2 payload."""
    name_bytes = voice_name.encode("ascii")[:8].ljust(8, b" ")
    b11 = (note_mute_mask >> 8) & 0x0F
    b12 = note_mute_mask & 0xFF
    b13 = ((1 if autostart else 0) << 2) | ((chord_mute_mask >> 32) & 0x03)
    b14 = (chord_mute_mask >> 24) & 0xFF
    b15 = (chord_mute_mask >> 16) & 0xFF
    b16 = (chord_mute_mask >> 8) & 0xFF
    b17 = chord_mute_mask & 0xFF

    ntt_byte = (0x80 if bass_on else 0x00) | (ntt & 0x7F)
    zone6 = bytes([ntr & 0xFF, ntt_byte, high_key % 12, note_low & 0x7F, note_high & 0x7F, rtr & 0xFF])
    tail7 = bytes([0x00, drum_flag & 0xFF, 0x00, 0x00, 0x80, 0x7F, 0x00])

    payload = (
        bytes([source_ch & 0x0F])
        + name_bytes
        + bytes(
            [
                dest_ch & 0x0F,
                0x00 if editable else 0x01,
                b11,
                b12,
                b13,
                b14,
                b15,
                b16,
                b17,
                src_root % 12,
                src_type & 0xFF,
                low_mid_split & 0x7F,
                mid_high_split & 0x7F,
            ]
        )
        + zone6
        + zone6
        + zone6
        + tail7
    )
    assert len(payload) == 47
    return payload


def build_cntt_payload(source_ch: int, ntt: int, bass_on: bool = False) -> bytes:
    return bytes([source_ch & 0x0F, (0x80 if bass_on else 0x00) | (ntt & 0x7F)])


def build_cseg(
    sections: list[str],
    ctabs: list[bytes] | None = None,
    ctb2s: list[bytes] | None = None,
    cntts: list[bytes] | None = None,
) -> bytes:
    body = bytearray()
    body.extend(_chunk(b"Sdec", ",".join(sections).encode("ascii")))
    for p in ctabs or []:
        body.extend(_chunk(b"Ctab", p))
    for p in ctb2s or []:
        body.extend(_chunk(b"Ctb2", p))
    for p in cntts or []:
        body.extend(_chunk(b"Cntt", p))
    return _chunk(b"CSEG", bytes(body))


def build_ots_slot_mtrk(
    parts: list[tuple[int, int, int, int, bool, int, int, bool]],
) -> bytes:
    """Build an OTSc MTrk sub-chunk.

    Each tuple in `parts` is:
    `(part_idx, msb, lsb, pc, enabled, octave, volume, dsp_on)`.
    """
    events: list[SmfEvent] = []
    for part_idx, msb, lsb, pc, enabled, octave, volume, dsp_on in parts:
        events.append(SmfEvent(tick=0, kind="control_change", channel=part_idx, data1=0, data2=msb))
        events.append(SmfEvent(tick=0, kind="control_change", channel=part_idx, data1=32, data2=lsb))
        events.append(SmfEvent(tick=0, kind="program_change", channel=part_idx, data1=pc))
        # Yamaha OTS SysEx: F0 43 73 01 50 08 <part> <param> <val> F7
        events.append(
            SmfEvent(
                tick=0,
                kind="sysex",
                payload=bytes([0xF0, 0x43, 0x73, 0x01, 0x50, 0x08, part_idx, 0x00, 0x7F if enabled else 0x00, 0xF7]),
            )
        )
        events.append(
            SmfEvent(
                tick=0,
                kind="sysex",
                payload=bytes([0xF0, 0x43, 0x73, 0x01, 0x50, 0x08, part_idx, 0x03, (0x40 + octave) & 0x7F, 0xF7]),
            )
        )
        events.append(
            SmfEvent(
                tick=0,
                kind="sysex",
                payload=bytes([0xF0, 0x43, 0x73, 0x01, 0x50, 0x08, part_idx, 0x04, volume & 0x7F, 0xF7]),
            )
        )
        events.append(
            SmfEvent(
                tick=0,
                kind="sysex",
                payload=bytes([0xF0, 0x43, 0x73, 0x01, 0x50, 0x08, part_idx, 0x08, 0x7F if dsp_on else 0x00, 0xF7]),
            )
        )
    return encode_mtrk(events)


def build_fnrc_chunk(
    *,
    bpm: float = 120.0,
    ts_num: int = 4,
    ts_den_exp: int = 2,
    music_name: str = "Test Song",
    genre_name: str = "Pop",
    kwd1: str = "Modern",
    kwd2: str = "Groove",
) -> bytes:
    us = int(round(60_000_000.0 / bpm))
    rec = bytearray(
        [
            (us >> 16) & 0xFF,
            (us >> 8) & 0xFF,
            us & 0xFF,
            ts_num & 0xFF,
            ts_den_exp & 0xFF,
        ]
    )
    rec.extend(_chunk(b"Mnam", music_name.encode("ascii")))
    rec.extend(_chunk(b"Gnam", genre_name.encode("ascii")))
    rec.extend(_chunk(b"Kwd1", kwd1.encode("ascii")))
    rec.extend(_chunk(b"Kwd2", kwd2.encode("ascii")))
    fnrp = _chunk(b"FNRP", bytes(rec))
    return _chunk(b"FNRc", fnrp)


def build_minimal_wav() -> bytes:
    """Build a tiny valid 44-byte RIFF/WAVE PCM header + 4 sample bytes."""
    pcm = b"\x00\x00\x10\x00"
    fmt_chunk = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 1, 44100, 88200, 2, 16)
    data_chunk = struct.pack("<4sI", b"data", len(pcm)) + pcm
    riff_size = 4 + len(fmt_chunk) + len(data_chunk)
    return struct.pack("<4sI4s", b"RIFF", riff_size, b"WAVE") + fmt_chunk + data_chunk


def build_audio_style_chunks(beat_points: list[int] | None = None, valid_wav: bool = True) -> bytes:
    pts = beat_points if beat_points is not None else [0, 1920, 3840, 5760]
    bpnt_payload = b"".join(struct.pack(">I", p) for p in pts)
    aseg = _chunk(b"ASEG", _chunk(b"BPnt", bpnt_payload))
    aasm = _chunk(b"AASM", aseg)

    wav_bytes = build_minimal_wav() if valid_wav else b"NOT_A_WAV_PAYLOAD"
    adsg = _chunk(b"ADSg", _chunk(b"AWav", wav_bytes))
    afil = _chunk(b"AFil", adsg)
    return aasm + afil


@dataclass
class SyntheticStyleSpec:
    """High-level spec for generating a binary Yamaha SFF1/SFF2 fixture."""

    sff_format: str = "SFF2"
    ppqn: int = 1920
    bpm: float = 120.0
    ts_num: int = 4
    ts_den_exp: int = 2
    mtrk_overrun_bytes: int = 0
    events: list[SmfEvent] = field(default_factory=list)
    csegs: list[bytes] = field(default_factory=list)
    ots_mtrks: list[bytes] = field(default_factory=list)
    fnrc_chunk: bytes = b""
    audio_chunks: bytes = b""
    include_mh_chunk: bool = False


def build_style_binary(spec: SyntheticStyleSpec) -> bytes:
    """Compile a SyntheticStyleSpec into a complete Yamaha `.sty` binary buffer."""
    mthd = b"MThd" + struct.pack(">IHHH", 6, 0, 1, spec.ppqn)

    us_per_q = int(round(60_000_000.0 / spec.bpm))
    setup_events: list[SmfEvent] = [
        SmfEvent(tick=0, kind="meta", meta_type=0x58, payload=bytes([spec.ts_num, spec.ts_den_exp, 24, 8])),
        SmfEvent(
            tick=0,
            kind="meta",
            meta_type=0x51,
            payload=bytes([(us_per_q >> 16) & 0xFF, (us_per_q >> 8) & 0xFF, us_per_q & 0xFF]),
        ),
        SmfEvent(tick=0, kind="meta", meta_type=0x06, payload=spec.sff_format.encode("ascii")),
        SmfEvent(tick=0, kind="meta", meta_type=0x06, payload=b"SInt"),
        # XG System On SysEx (must be stripped in Pa5X output)
        SmfEvent(tick=0, kind="sysex", payload=bytes([0xF0, 0x43, 0x10, 0x4C, 0x00, 0x00, 0x7E, 0x00, 0xF7])),
    ]

    mtrk = encode_mtrk(setup_events + spec.events)
    if spec.mtrk_overrun_bytes > 0:
        # Corrupt the declared MTrk length to overrun by exactly `mtrk_overrun_bytes`
        actual_len = struct.unpack(">I", mtrk[4:8])[0]
        mtrk = b"MTrk" + struct.pack(">I", actual_len + spec.mtrk_overrun_bytes) + mtrk[8:]

    out = bytearray(mthd + mtrk)
    if spec.csegs:
        out.extend(_chunk(b"CASM", b"".join(spec.csegs)))
    if spec.ots_mtrks:
        out.extend(_chunk(b"OTSc", b"".join(spec.ots_mtrks)))
    if spec.fnrc_chunk:
        out.extend(spec.fnrc_chunk)
    if spec.audio_chunks:
        out.extend(spec.audio_chunks)
    if spec.include_mh_chunk:
        out.extend(_chunk(b"MH\x00\x00", b"\x01\x02\x03\x04"))
    return bytes(out)


def build_demo_sff2_style(*, overrun_bytes: int = 0) -> bytes:
    """Build a rich multi-section SFF2 style fixture with Main A, Main B, Fill In AA, Intro A, Ending A."""
    ppqn = 1920
    bar = ppqn * 4  # 7680 ticks per 4/4 bar

    events: list[SmfEvent] = [
        # Measure 1 initial voices (0-indexed channels)
        # Ch 8 (Yamaha Ch 9, Rhythm 1/Sub): Ambient Drum Kit (MSB 127, LSB 0, PC 0)
        SmfEvent(tick=0, kind="control_change", channel=8, data1=0, data2=127),
        SmfEvent(tick=0, kind="control_change", channel=8, data1=32, data2=0),
        SmfEvent(tick=0, kind="program_change", channel=8, data1=0),
        # Ch 9 (Yamaha Ch 10, Rhythm 2/Main): Revo! Drum Kit (MSB 127, LSB 0, PC 24)
        SmfEvent(tick=0, kind="control_change", channel=9, data1=0, data2=127),
        SmfEvent(tick=0, kind="control_change", channel=9, data1=32, data2=0),
        SmfEvent(tick=0, kind="program_change", channel=9, data1=24),
        # Ch 10 (Yamaha Ch 11, Bass): MegaVoice Bass (MSB 8, LSB 0, PC 33)
        SmfEvent(tick=0, kind="control_change", channel=10, data1=0, data2=8),
        SmfEvent(tick=0, kind="control_change", channel=10, data1=32, data2=0),
        SmfEvent(tick=0, kind="program_change", channel=10, data1=33),
        # Ch 11 (Yamaha Ch 12, Chord 1): Acoustic Piano (MSB 0, LSB 112, PC 0)
        SmfEvent(tick=0, kind="control_change", channel=11, data1=0, data2=0),
        SmfEvent(tick=0, kind="control_change", channel=11, data1=32, data2=112),
        SmfEvent(tick=0, kind="program_change", channel=11, data1=0),
        # Ch 12 (Yamaha Ch 13, Chord 2): MegaVoice Acoustic Guitar (MSB 8, LSB 0, PC 24)
        SmfEvent(tick=0, kind="control_change", channel=12, data1=0, data2=8),
        SmfEvent(tick=0, kind="control_change", channel=12, data1=32, data2=0),
        SmfEvent(tick=0, kind="program_change", channel=12, data1=24),
        # Measure 2: Intro A (1 bar)
        SmfEvent(tick=bar, kind="meta", meta_type=0x06, payload=b"Intro A"),
        SmfEvent(tick=bar, kind="note_on", channel=11, data1=60, data2=90),
        SmfEvent(tick=bar + ppqn * 2, kind="note_off", channel=11, data1=60, data2=0),
        # Measure 3: Main A (1 bar)
        SmfEvent(tick=bar * 2, kind="meta", meta_type=0x06, payload=b"Main A"),
        # Drum kick + snare on Ch 9 (Yamaha Ch 10)
        SmfEvent(tick=bar * 2, kind="note_on", channel=9, data1=36, data2=110),
        SmfEvent(tick=bar * 2 + 480, kind="note_off", channel=9, data1=36, data2=0),
        SmfEvent(tick=bar * 2 + ppqn, kind="note_on", channel=9, data1=38, data2=100),
        SmfEvent(tick=bar * 2 + ppqn + 480, kind="note_off", channel=9, data1=38, data2=0),
        # Perc shaker on Ch 8 (Yamaha Ch 9)
        SmfEvent(tick=bar * 2, kind="note_on", channel=8, data1=70, data2=80),
        SmfEvent(tick=bar * 2 + 480, kind="note_off", channel=8, data1=70, data2=0),
        # Bass on Ch 10 (Yamaha Ch 11)
        SmfEvent(tick=bar * 2, kind="note_on", channel=10, data1=36, data2=60),
        SmfEvent(tick=bar * 2 + ppqn, kind="note_off", channel=10, data1=36, data2=0),
        # Piano chord on Ch 11 (Yamaha Ch 12)
        SmfEvent(tick=bar * 2, kind="note_on", channel=11, data1=60, data2=85),
        SmfEvent(tick=bar * 2, kind="note_on", channel=11, data1=64, data2=85),
        SmfEvent(tick=bar * 2, kind="note_on", channel=11, data1=67, data2=85),
        SmfEvent(tick=bar * 2 + ppqn * 2, kind="note_off", channel=11, data1=60, data2=0),
        SmfEvent(tick=bar * 2 + ppqn * 2, kind="note_off", channel=11, data1=64, data2=0),
        SmfEvent(tick=bar * 2 + ppqn * 2, kind="note_off", channel=11, data1=67, data2=0),
        # Measure 4: Main B (1 bar)
        SmfEvent(tick=bar * 3, kind="meta", meta_type=0x06, payload=b"Main B"),
        SmfEvent(tick=bar * 3, kind="note_on", channel=9, data1=36, data2=115),
        SmfEvent(tick=bar * 3 + 480, kind="note_off", channel=9, data1=36, data2=0),
        SmfEvent(tick=bar * 3, kind="note_on", channel=10, data1=48, data2=70),
        SmfEvent(tick=bar * 3 + ppqn, kind="note_off", channel=10, data1=48, data2=0),
        # Measure 5: Fill In AA (1 bar)
        SmfEvent(tick=bar * 4, kind="meta", meta_type=0x06, payload=b"Fill In AA"),
        SmfEvent(tick=bar * 4, kind="note_on", channel=9, data1=45, data2=105),
        SmfEvent(tick=bar * 4 + 480, kind="note_off", channel=9, data1=45, data2=0),
        # Measure 6: Ending A (1 bar)
        SmfEvent(tick=bar * 5, kind="meta", meta_type=0x06, payload=b"Ending A"),
        SmfEvent(tick=bar * 5, kind="note_on", channel=11, data1=60, data2=90),
        SmfEvent(tick=bar * 5 + ppqn * 3, kind="note_off", channel=11, data1=60, data2=0),
    ]

    cseg1 = build_cseg(
        ["Intro A", "Main A", "Fill In AA", "Ending A"],
        ctb2s=[
            build_ctb2_payload(source_ch=8, dest_ch=8, voice_name="SubDrum ", ntr=1, ntt=0, drum_flag=1),
            build_ctb2_payload(source_ch=9, dest_ch=9, voice_name="MainDrum", ntr=1, ntt=0, drum_flag=1),
            build_ctb2_payload(source_ch=10, dest_ch=10, voice_name="MegaBass", ntr=0, ntt=3, bass_on=True),
            build_ctb2_payload(source_ch=11, dest_ch=11, voice_name="Piano   ", ntr=0, ntt=2),
            build_ctb2_payload(source_ch=12, dest_ch=12, voice_name="MegaGtr ", ntr=2, ntt=1),
        ],
    )
    cseg2 = build_cseg(
        ["Main B"],
        ctb2s=[
            build_ctb2_payload(source_ch=9, dest_ch=9, voice_name="MainDrum", ntr=1, ntt=0, drum_flag=1),
            build_ctb2_payload(source_ch=10, dest_ch=10, voice_name="MegaBass", ntr=0, ntt=3, bass_on=True),
        ],
    )

    ots1 = build_ots_slot_mtrk(
        [
            (0, 0, 112, 0, True, 0, 110, True),
            (1, 0, 112, 48, True, 0, 85, False),
            (2, 0, 0, 0, False, 0, 0, False),
            (3, 0, 112, 32, True, -1, 90, False),
        ]
    )

    spec = SyntheticStyleSpec(
        sff_format="SFF2",
        ppqn=ppqn,
        bpm=124.0,
        mtrk_overrun_bytes=overrun_bytes,
        events=events,
        csegs=[cseg1, cseg2],
        ots_mtrks=[ots1],
        fnrc_chunk=build_fnrc_chunk(bpm=124.0, music_name="Demo Groove", genre_name="Pop"),
        include_mh_chunk=True,
    )
    return build_style_binary(spec)
