"""Fault-tolerant Yamaha SFF1 / SFF2 (SFF GE) binary style parser."""

from __future__ import annotations

import struct
from pathlib import Path

from yam2pa5x.codecs.smf_codec import SmfEvent, parse_mtrk
from yam2pa5x.models.ir import (
    ArrangerStyleIR,
    CasmRule,
    CasmZone,
    ControlChangeEvent,
    MdbRecord,
    NoteEvent,
    OtsPart,
    OtsSlot,
    PitchBendEvent,
    StyleSection,
    TimeSignatureEvent,
    TrackData,
    VoiceProgram,
)

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(
    {".sty", ".prs", ".sst", ".fps", ".pcs", ".pst", ".bcs", ".scp", ".aus"}
)

SETUP_MARKERS: frozenset[str] = frozenset({"SFF1", "SFF2", "SInt", "SFF GE"})

KNOWN_SECTION_NAMES: frozenset[str] = frozenset(
    {
        "Intro A",
        "Intro B",
        "Intro C",
        "Intro D",
        "Main A",
        "Main B",
        "Main C",
        "Main D",
        "Fill In AA",
        "Fill In BB",
        "Fill In CC",
        "Fill In DD",
        "Fill In BA",
        "Fill In AB",
        "Ending A",
        "Ending B",
        "Ending C",
        "Ending D",
    }
)

OTS_PART_NAMES: dict[int, str] = {
    0: "Right 1",
    1: "Right 2",
    2: "Right 3",
    3: "Left",
}


def find_casm_offset(data: bytes, search_start: int) -> int | None:
    """Scan for a valid 'CASM' chunk signature with a 'CSEG' child signature."""
    pos = search_start
    total = len(data)
    while pos < total - 12:
        idx = data.find(b"CASM", pos)
        if idx == -1 or idx + 12 > total:
            return None
        casm_len = struct.unpack(">I", data[idx + 4 : idx + 8])[0]
        child_sig = data[idx + 8 : idx + 12]
        if casm_len >= 8 and child_sig == b"CSEG" and idx + 8 + casm_len <= total + 16:
            return idx
        pos = idx + 1
    return None


def _is_playable_section_marker(text: str) -> bool:
    cleaned = text.strip()
    if cleaned in KNOWN_SECTION_NAMES:
        return True
    lower = cleaned.lower()
    return lower.startswith(("intro ", "main ", "fill in ", "ending "))


def _parse_ctab(payload: bytes) -> CasmRule:
    """Parse a 27-byte SFF1 Ctab payload."""
    if len(payload) < 27:
        raise ValueError(f"Ctab payload too short: expected >= 27 bytes, got {len(payload)}")
    src_ch = payload[0] & 0x0F
    voice_name = payload[1:9].decode("ascii", errors="replace").strip()
    dest_ch = payload[9] & 0x0F
    editable = payload[10] == 0x00
    note_mute = ((payload[11] & 0x0F) << 8) | payload[12]
    autostart = bool(payload[13] & 0x04)
    chord_mute = (
        ((payload[13] & 0x03) << 32)
        | (payload[14] << 24)
        | (payload[15] << 16)
        | (payload[16] << 8)
        | payload[17]
    )
    src_root = payload[18] % 12
    src_type = payload[19]

    zone = CasmZone(
        ntr=payload[20],
        ntt=payload[21] & 0x7F,
        bass_on=bool(payload[21] & 0x80),
        high_key=payload[22] % 12,
        note_low=payload[23] & 0x7F,
        note_high=payload[24] & 0x7F,
        rtr=payload[25],
    )
    return CasmRule(
        source_channel=src_ch,
        dest_channel=dest_ch,
        voice_name=voice_name,
        editable=editable,
        note_mute_mask=note_mute,
        autostart=autostart,
        chord_mute_mask=chord_mute,
        source_chord_root=src_root,
        source_chord_type=src_type,
        is_ctb2=False,
        mid_zone=zone,
    )


def _parse_zone6(chunk: bytes) -> CasmZone:
    return CasmZone(
        ntr=chunk[0],
        ntt=chunk[1] & 0x7F,
        bass_on=bool(chunk[1] & 0x80),
        high_key=chunk[2] % 12,
        note_low=chunk[3] & 0x7F,
        note_high=chunk[4] & 0x7F,
        rtr=chunk[5],
    )


def _parse_ctb2(payload: bytes) -> CasmRule:
    """Parse a 47-byte SFF2 Ctb2 payload."""
    if len(payload) < 47:
        raise ValueError(f"Ctb2 payload too short: expected >= 47 bytes, got {len(payload)}")
    src_ch = payload[0] & 0x0F
    voice_name = payload[1:9].decode("ascii", errors="replace").strip()
    dest_ch = payload[9] & 0x0F
    editable = payload[10] == 0x00
    note_mute = ((payload[11] & 0x0F) << 8) | payload[12]
    autostart = bool(payload[13] & 0x04)
    chord_mute = (
        ((payload[13] & 0x03) << 32)
        | (payload[14] << 24)
        | (payload[15] << 16)
        | (payload[16] << 8)
        | payload[17]
    )
    src_root = payload[18] % 12
    src_type = payload[19]

    low_mid_split = payload[20] & 0x7F
    mid_high_split = payload[21] & 0x7F
    low_zone = _parse_zone6(payload[22:28])
    mid_zone = _parse_zone6(payload[28:34])
    high_zone = _parse_zone6(payload[34:40])

    return CasmRule(
        source_channel=src_ch,
        dest_channel=dest_ch,
        voice_name=voice_name,
        editable=editable,
        note_mute_mask=note_mute,
        autostart=autostart,
        chord_mute_mask=chord_mute,
        source_chord_root=src_root,
        source_chord_type=src_type,
        is_ctb2=True,
        low_mid_split=low_mid_split,
        mid_high_split=mid_high_split,
        low_zone=low_zone,
        mid_zone=mid_zone,
        high_zone=high_zone,
        extra_break_voice=payload[40],
        drum_flag=payload[41],
        drum_ind=payload[43],
        perc_key=payload[44],
        perc_vol=payload[45],
    )


def _parse_casm(payload: bytes, ir: ArrangerStyleIR) -> list[tuple[list[str], list[CasmRule]]]:
    """Parse CASM chunk iterating over ALL 1..N CSEG sub-chunks."""
    csegs: list[tuple[list[str], list[CasmRule]]] = []
    pos = 0
    end = len(payload)

    while pos + 8 <= end:
        sub_id = payload[pos : pos + 4]
        sub_len = struct.unpack(">I", payload[pos + 4 : pos + 8])[0]
        pos += 8
        sub_end = min(pos + sub_len, end)

        if sub_id == b"CSEG":
            sdec_names: list[str] = []
            rules: list[CasmRule] = []
            cntt_overrides: dict[int, tuple[int, bool]] = {}

            cpos = pos
            while cpos + 8 <= sub_end:
                cid = payload[cpos : cpos + 4]
                clen = struct.unpack(">I", payload[cpos + 4 : cpos + 8])[0]
                cpos += 8
                cend = min(cpos + clen, sub_end)
                cpayload = payload[cpos:cend]

                if cid == b"Sdec":
                    raw_sdec = cpayload.decode("ascii", errors="replace").strip("\x00 ")
                    if raw_sdec:
                        sdec_names = [s.strip() for s in raw_sdec.split(",") if s.strip()]
                elif cid == b"Ctab":
                    try:
                        rules.append(_parse_ctab(cpayload))
                    except ValueError as exc:
                        ir.add_diagnostic("warning", "CTAB_PARSE_ERROR", str(exc))
                elif cid == b"Ctb2":
                    try:
                        rules.append(_parse_ctb2(cpayload))
                        if ir.sff_format == "UNKNOWN":
                            ir.sff_format = "SFF2"
                    except ValueError as exc:
                        ir.add_diagnostic("warning", "CTB2_PARSE_ERROR", str(exc))
                elif cid == b"Cntt":
                    if len(cpayload) >= 2:
                        src_ch = cpayload[0] & 0x0F
                        ntt_byte = cpayload[1]
                        cntt_overrides[src_ch] = (ntt_byte & 0x7F, bool(ntt_byte & 0x80))
                    else:
                        ir.add_diagnostic(
                            "warning",
                            "CNTT_TRUNCATED",
                            f"Cntt chunk too short ({len(cpayload)} bytes)",
                        )
                cpos = cend

            # Apply Cntt overrides to matching legacy Ctab rules in this CSEG
            for rule in rules:
                if rule.source_channel in cntt_overrides:
                    ntt_val, bass_on = cntt_overrides[rule.source_channel]
                    rule.mid_zone.ntt = ntt_val
                    rule.mid_zone.bass_on = bass_on
                    rule.cntt_overridden = True

            csegs.append((sdec_names, rules))
        pos = sub_end

    return csegs


def _parse_otsc(payload: bytes, ir: ArrangerStyleIR) -> list[OtsSlot]:
    """Parse OTSc chunk containing up to 4 MTrk sub-chunks (OTS 1..4)."""
    slots: list[OtsSlot] = []
    pos = 0
    end = len(payload)
    slot_idx = 0

    while pos + 8 <= end and slot_idx < 4:
        cid = payload[pos : pos + 4]
        clen = struct.unpack(">I", payload[pos + 4 : pos + 8])[0]
        pos += 8
        cend = min(pos + clen, end)
        if cid == b"MTrk":
            slot_idx += 1
            events, _ = parse_mtrk(payload, pos, cend)

            parts_map: dict[int, OtsPart] = {
                idx: OtsPart(
                    part_name=name,  # type: ignore[arg-type]
                    part_index=idx,
                )
                for idx, name in OTS_PART_NAMES.items()
            }

            # Standard MIDI CC00/CC32/PC/CC07 per channel (Ch 0..3 -> Right 1..3, Left)
            # Also track Yamaha XG/OTS SysEx: F0 43 73 01 50 08 <part> <param> <val> F7
            for ev in events:
                if ev.kind == "control_change" and ev.channel in parts_map:
                    part = parts_map[ev.channel]
                    if ev.data1 == 0:
                        part.source_voice.msb = ev.data2
                    elif ev.data1 == 32:
                        part.source_voice.lsb = ev.data2
                    elif ev.data1 == 7:
                        part.volume = ev.data2
                elif ev.kind == "program_change" and ev.channel in parts_map:
                    part = parts_map[ev.channel]
                    part.source_voice.pc = ev.data1
                elif ev.kind == "sysex":
                    raw = ev.payload
                    # Check F0 43 73 01 50 08 <part> <param> <val> F7
                    if (
                        len(raw) >= 10
                        and raw[0] == 0xF0
                        and raw[1] == 0x43
                        and raw[2] == 0x73
                        and raw[3] == 0x01
                        and raw[4] == 0x50
                        and raw[5] == 0x08
                    ):
                        p_idx = raw[6]
                        param = raw[7]
                        val = raw[8]
                        if p_idx in parts_map:
                            part = parts_map[p_idx]
                            if param == 0x00:
                                part.enabled = val != 0x00
                            elif param == 0x03:
                                part.octave = max(-2, min(2, val - 0x40))
                            elif param == 0x04:
                                part.volume = val & 0x7F
                            elif param == 0x08:
                                part.dsp_on = val != 0x00

            slots.append(OtsSlot(slot_index=slot_idx, parts=[parts_map[i] for i in range(4)]))
        pos = cend

    if slots:
        ir.add_diagnostic(
            "info",
            "OTSC_PARSED",
            f"Parsed {len(slots)} One Touch Setting (OTS) slots.",
            details={"ots_count": len(slots)},
        )
    return slots


def _parse_fnrc(payload: bytes) -> list[MdbRecord]:
    """Parse FNRc (Music Database) chunk containing FNRP records."""
    records: list[MdbRecord] = []
    pos = 0
    end = len(payload)

    while pos + 8 <= end:
        cid = payload[pos : pos + 4]
        clen = struct.unpack(">I", payload[pos + 4 : pos + 8])[0]
        pos += 8
        cend = min(pos + clen, end)

        if cid == b"FNRP" and cend - pos >= 5:
            rec_data = payload[pos:cend]
            us_per_quarter = (rec_data[0] << 16) | (rec_data[1] << 8) | rec_data[2]
            bpm = round(60_000_000.0 / us_per_quarter, 2) if us_per_quarter > 0 else None
            ts_num = rec_data[3] or 4
            ts_den_raw = rec_data[4]
            if ts_den_raw in (1, 2, 3):
                ts_den = 2**ts_den_raw
            elif ts_den_raw in (4, 8, 16):
                ts_den = ts_den_raw
            else:
                ts_den = 4

            music_name = ""
            genre_name = ""
            keywords: list[str] = []

            tpos = 5
            while tpos + 8 <= len(rec_data):
                tag = rec_data[tpos : tpos + 4]
                tlen = struct.unpack(">I", rec_data[tpos + 4 : tpos + 8])[0]
                tpos += 8
                tend = min(tpos + tlen, len(rec_data))
                val = rec_data[tpos:tend].decode("ascii", errors="replace").strip("\x00 ")
                if tag == b"Mnam":
                    music_name = val
                elif tag == b"Gnam":
                    genre_name = val
                elif tag in (b"Kwd1", b"Kwd2") and val:
                    keywords.append(val)
                tpos = tend

            records.append(
                MdbRecord(
                    tempo_bpm=bpm,
                    time_sig_num=ts_num,
                    time_sig_den=ts_den,
                    music_name=music_name,
                    genre_name=genre_name,
                    keywords=keywords,
                )
            )
        pos = cend

    return records


def _parse_aasm(payload: bytes, ir: ArrangerStyleIR) -> None:
    """Parse AASM Audio Style metadata chunk (ASEG / AInf / BPnt)."""
    ir.audio_style.present = True
    ir.audio_style.has_aasm = True

    def _scan(buf: bytes) -> None:
        pos = 0
        end = len(buf)
        while pos + 8 <= end:
            cid = buf[pos : pos + 4]
            clen = struct.unpack(">I", buf[pos + 4 : pos + 8])[0]
            pos += 8
            cend = min(pos + clen, end)
            sub = buf[pos:cend]
            if cid == b"ASEG":
                _scan(sub)
            elif cid == b"BPnt":
                # Sequence of 4-byte big-endian beat-point positions
                for offset in range(0, len(sub) - 3, 4):
                    ir.audio_style.beat_points.append(struct.unpack(">I", sub[offset : offset + 4])[0])
            pos = cend

    _scan(payload)


def _parse_afil(payload: bytes, ir: ArrangerStyleIR) -> None:
    """Parse AFil Audio Style audio payload chunk (ADSg / AWav)."""
    ir.audio_style.present = True
    ir.audio_style.has_afil = True

    def _scan(buf: bytes) -> None:
        pos = 0
        end = len(buf)
        while pos + 8 <= end:
            cid = buf[pos : pos + 4]
            clen = struct.unpack(">I", buf[pos + 4 : pos + 8])[0]
            pos += 8
            cend = min(pos + clen, end)
            sub = buf[pos:cend]
            if cid == b"ADSg":
                _scan(sub)
            elif cid == b"AWav":
                ir.audio_style.wav_chunks_count += 1
                if len(sub) >= 12 and sub[:4] == b"RIFF" and sub[8:12] == b"WAVE":
                    ir.audio_style.valid_wav_count += 1
                    ir.audio_style.extracted_wavs.append(sub)
                else:
                    ir.add_diagnostic(
                        "warning",
                        "AWAV_INVALID_RIFF",
                        "Detected AWav chunk without valid RIFF....WAVE header; skipping WAV extraction.",
                    )
            pos = cend

    _scan(payload)


def _extract_sections_from_events(events: list[SmfEvent], ir: ArrangerStyleIR) -> None:
    """Split Measure 1 setup from Measure 2+ playable sections and build TrackData."""
    # Find all playable section markers
    section_markers: list[tuple[int, str]] = []
    time_sigs: list[TimeSignatureEvent] = []
    max_tick = 0

    for ev in events:
        if ev.tick > max_tick:
            max_tick = ev.tick
        if ev.kind == "meta":
            if ev.meta_type == 0x51 and len(ev.payload) >= 3:
                us = (ev.payload[0] << 16) | (ev.payload[1] << 8) | ev.payload[2]
                if us > 0:
                    ir.tempo_bpm = round(60_000_000.0 / us, 2)
            elif ev.meta_type == 0x58 and len(ev.payload) >= 2:
                num = ev.payload[0]
                den = 2 ** ev.payload[1]
                time_sigs.append(TimeSignatureEvent(tick=ev.tick, numerator=num, denominator=den))
            elif ev.meta_type in (0x06, 0x01):
                txt = ev.text.strip()
                if txt in SETUP_MARKERS:
                    ir.setup_markers.append(txt)
                    if txt == "SFF1":
                        ir.sff_format = "SFF1"
                    elif txt in ("SFF2", "SFF GE"):
                        ir.sff_format = "SFF2"
                elif _is_playable_section_marker(txt):
                    section_markers.append((ev.tick, txt))

    if time_sigs:
        ir.time_signature = time_sigs[0]
        # Warn if time signature changes mid-style
        first_ts = (time_sigs[0].numerator, time_sigs[0].denominator)
        for ts in time_sigs[1:]:
            if (ts.numerator, ts.denominator) != first_ts:
                ir.add_diagnostic(
                    "warning",
                    "MID_STYLE_METER_CHANGE",
                    f"Mid-style time signature change to {ts.numerator}/{ts.denominator} at tick {ts.tick}. "
                    "Korg Pa5X SMF import does not support mid-style meter changes.",
                    details={"tick": ts.tick, "numerator": ts.numerator, "denominator": ts.denominator},
                )

    first_section_tick = section_markers[0][0] if section_markers else max_tick + 1

    # Measure 1 setup: collect initial Bank MSB/LSB, PC, and CCs per 1-indexed channel
    for ev in events:
        if ev.tick >= first_section_tick:
            break
        ch1 = ev.channel + 1
        if ev.kind == "control_change":
            ir.initial_cc.setdefault(ch1, {})[ev.data1] = ev.data2
            vp = ir.initial_voices.setdefault(ch1, VoiceProgram())
            if ev.data1 == 0:
                vp.msb = ev.data2
            elif ev.data1 == 32:
                vp.lsb = ev.data2
        elif ev.kind == "program_change":
            vp = ir.initial_voices.setdefault(ch1, VoiceProgram())
            vp.pc = ev.data1

    # Build StyleSection objects for each playable section marker
    if not section_markers:
        ir.add_diagnostic("warning", "NO_SECTIONS_FOUND", "No playable Yamaha section markers found in MTrk.")
        return

    for idx, (start_tick, sec_name) in enumerate(section_markers):
        if idx + 1 < len(section_markers):
            end_tick = section_markers[idx + 1][0]
        else:
            # Round up to at least one bar past the last event if needed
            bar_ticks = int(ir.source_ppqn * 4 * ir.time_signature.numerator / ir.time_signature.denominator)
            end_tick = max(max_tick, start_tick + bar_ticks)
            if end_tick == start_tick:
                end_tick = start_tick + bar_ticks

        sec_len = max(1, end_tick - start_tick)
        # Find active time signature at start_tick
        active_ts = ir.time_signature
        for ts in time_sigs:
            if ts.tick <= start_tick:
                active_ts = ts
            else:
                break

        section = StyleSection(
            name=sec_name,
            start_tick=start_tick,
            end_tick=end_tick,
            length_ticks=sec_len,
            time_signature=TimeSignatureEvent(
                tick=0,
                numerator=active_ts.numerator,
                denominator=active_ts.denominator,
            ),
        )

        # Pair notes & collect CCs/pitch bends per channel within [start_tick, end_tick)
        active_notes: dict[tuple[int, int], list[tuple[int, int]]] = {}
        tracks: dict[int, TrackData] = {}

        def _get_track(ch1: int, _tracks: dict[int, TrackData] = tracks) -> TrackData:
            if ch1 not in _tracks:
                init_vp = ir.initial_voices.get(ch1, VoiceProgram()).model_copy(deep=True)
                init_ccs = ir.initial_cc.get(ch1, {})
                _tracks[ch1] = TrackData(
                    channel=ch1,
                    source_channel=ch1,
                    source_voice=init_vp,
                    volume=init_ccs.get(7, 100),
                    pan=init_ccs.get(10, 64),
                    expression=init_ccs.get(11, 127),
                    reverb_send=init_ccs.get(91, 40),
                    chorus_send=init_ccs.get(93, 0),
                )
            return _tracks[ch1]

        for ev in events:
            if ev.tick < start_tick or ev.tick >= end_tick:
                continue
            rel_tick = ev.tick - start_tick
            ch1 = ev.channel + 1

            if ev.kind == "note_on":
                _get_track(ch1)
                active_notes.setdefault((ch1, ev.data1), []).append((rel_tick, ev.data2))
            elif ev.kind == "note_off":
                key = (ch1, ev.data1)
                stack = active_notes.get(key)
                if stack:
                    on_tick, vel = stack.pop(0)
                    dur = max(1, rel_tick - on_tick)
                    _get_track(ch1).notes.append(
                        NoteEvent(tick=on_tick, duration=dur, pitch=ev.data1, velocity=max(1, vel))
                    )
            elif ev.kind == "control_change":
                trk = _get_track(ch1)
                if ev.data1 == 0 and rel_tick == 0:
                    trk.source_voice.msb = ev.data2
                elif ev.data1 == 32 and rel_tick == 0:
                    trk.source_voice.lsb = ev.data2
                elif ev.data1 == 7 and rel_tick == 0:
                    trk.volume = ev.data2
                elif ev.data1 == 10 and rel_tick == 0:
                    trk.pan = ev.data2
                elif ev.data1 == 11 and rel_tick == 0:
                    trk.expression = ev.data2
                elif ev.data1 == 91 and rel_tick == 0:
                    trk.reverb_send = ev.data2
                elif ev.data1 == 93 and rel_tick == 0:
                    trk.chorus_send = ev.data2
                else:
                    trk.control_changes.append(
                        ControlChangeEvent(tick=rel_tick, controller=ev.data1, value=ev.data2)
                    )
            elif ev.kind == "program_change":
                trk = _get_track(ch1)
                trk.source_voice.pc = ev.data1
            elif ev.kind == "pitch_bend":
                trk = _get_track(ch1)
                bend_val = (ev.data2 << 7) | ev.data1
                trk.pitch_bends.append(PitchBendEvent(tick=rel_tick, value=bend_val))

        # Auto-close any notes still open at section boundary
        for (ch1, pitch), stack in active_notes.items():
            trk = _get_track(ch1)
            for on_tick, vel in stack:
                dur = max(1, sec_len - 1 - on_tick)
                trk.notes.append(NoteEvent(tick=on_tick, duration=dur, pitch=pitch, velocity=max(1, vel)))

        for trk in tracks.values():
            trk.notes.sort(key=lambda n: (n.tick, n.pitch))

        section.source_tracks = tracks
        ir.sections.append(section)


def parse_sff_bytes(data: bytes, name: str = "Untitled", source_path: str | None = None) -> ArrangerStyleIR:
    """Parse raw Yamaha SFF1 / SFF2 binary data into an ArrangerStyleIR."""
    if len(data) < 14 or data[:4] != b"MThd":
        raise ValueError("Invalid Yamaha style file: missing MThd header")

    hdr_len, fmt, ntrks, division = struct.unpack(">IHHH", data[4:14])
    if hdr_len < 6:
        raise ValueError(f"Invalid MThd header length: {hdr_len}")
    if division & 0x8000:
        raise ValueError("SMPTE time division is not supported")

    ir = ArrangerStyleIR(
        name=name,
        source_path=source_path,
        source_ppqn=division,
        chunks_present=["MThd"],
    )

    pos = 8 + hdr_len
    total = len(data)

    # Parse MTrk with MANDATORY OVERRUN GUARD
    if pos + 8 > total or data[pos : pos + 4] != b"MTrk":
        raise ValueError("Invalid Yamaha style file: missing MTrk chunk after MThd")

    ir.chunks_present.append("MTrk")
    declared_mtrk_len = struct.unpack(">I", data[pos + 4 : pos + 8])[0]
    mtrk_data_start = pos + 8
    declared_mtrk_end = mtrk_data_start + declared_mtrk_len

    casm_offset = find_casm_offset(data, mtrk_data_start)
    if casm_offset is not None and declared_mtrk_end > casm_offset:
        overrun = declared_mtrk_end - casm_offset
        ir.mtrk_overrun_bytes = overrun
        ir.add_diagnostic(
            "info",
            "MTRK_OVERRUN_RECOVERED",
            f"Recovered from MTrk length overrun of {overrun} bytes (capped at CASM offset {casm_offset}).",
            details={"overrun_bytes": overrun, "casm_offset": casm_offset},
        )
        effective_mtrk_end = casm_offset
    else:
        effective_mtrk_end = min(declared_mtrk_end, total)

    mtrk_events, mtrk_warnings = parse_mtrk(data, mtrk_data_start, effective_mtrk_end)
    for w in mtrk_warnings:
        ir.add_diagnostic("warning", "MTRK_PARSE_WARNING", w)

    _extract_sections_from_events(mtrk_events, ir)

    # Advance cursor to next top-level chunk (CASM if overrun occurred)
    pos = casm_offset if (casm_offset is not None and declared_mtrk_end > casm_offset) else effective_mtrk_end

    # Scan remaining top-level chunks: CASM, OTSc, FNRc, AASM, AFil, MH, etc.
    csegs_all: list[tuple[list[str], list[CasmRule]]] = []
    while pos + 8 <= total:
        chunk_id_bytes = data[pos : pos + 4]
        chunk_len = struct.unpack(">I", data[pos + 4 : pos + 8])[0]
        pos += 8
        chunk_end = min(pos + chunk_len, total)
        payload = data[pos:chunk_end]
        chunk_name = chunk_id_bytes.decode("ascii", errors="replace").strip()
        ir.chunks_present.append(chunk_name)

        if chunk_id_bytes == b"CASM":
            csegs_all.extend(_parse_casm(payload, ir))
        elif chunk_id_bytes == b"OTSc":
            ir.ots_slots = _parse_otsc(payload, ir)
        elif chunk_id_bytes == b"FNRc":
            ir.mdb_records = _parse_fnrc(payload)
        elif chunk_id_bytes == b"AASM":
            _parse_aasm(payload, ir)
        elif chunk_id_bytes == b"AFil":
            _parse_afil(payload, ir)
        elif chunk_id_bytes[:2] == b"MH":
            ir.add_diagnostic(
                "info",
                "MH_CHUNK_SKIPPED",
                f"Skipped optional '{chunk_name}' chunk ({chunk_len} bytes).",
                details={"chunk": chunk_name, "length": chunk_len},
            )
        else:
            ir.add_diagnostic(
                "info",
                "UNKNOWN_CHUNK_SKIPPED",
                f"Skipped unrecognized top-level chunk '{chunk_name}' ({chunk_len} bytes).",
                details={"chunk": chunk_name, "length": chunk_len},
            )

        pos = chunk_end

    if ir.audio_style.present:
        ir.add_diagnostic(
            "warning",
            "AUDIO_STYLE_DETECTED",
            "Audio Style chunks (AASM/AFil) detected. Audio tracks cannot be imported via Pa5X SMF; "
            f"found {ir.audio_style.wav_chunks_count} AWav chunk(s) ({ir.audio_style.valid_wav_count} valid RIFF/WAVE) "
            "for manual Pa5X Time Slice workflow.",
            details={
                "has_aasm": ir.audio_style.has_aasm,
                "has_afil": ir.audio_style.has_afil,
                "beat_points": len(ir.audio_style.beat_points),
                "valid_wav_count": ir.audio_style.valid_wav_count,
            },
        )

    # Attach CSEG rules to matching StyleSections
    for sdec_names, rules in csegs_all:
        if not sdec_names:
            for sec in ir.sections:
                sec.casm_rules.extend(rules)
        else:
            sdec_lower = {s.lower() for s in sdec_names}
            for sec in ir.sections:
                if sec.name.lower() in sdec_lower:
                    sec.casm_rules.extend(rules)

    # Infer SFF format if still UNKNOWN
    if ir.sff_format == "UNKNOWN":
        has_ctb2 = any(r.is_ctb2 for sec in ir.sections for r in sec.casm_rules)
        ir.sff_format = "SFF2" if (has_ctb2 or ir.source_ppqn == 1920) else "SFF1"

    return ir


def parse_sff_file(path: str | Path) -> ArrangerStyleIR:
    """Read and parse a Yamaha SFF1/SFF2 style file from disk."""
    p = Path(path)
    if p.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise ValueError(
            f"Unsupported style extension '{p.suffix}'. Supported: {sorted(SUPPORTED_EXTENSIONS)}"
        )
    data = p.read_bytes()
    return parse_sff_bytes(data, name=p.stem, source_path=str(p))
