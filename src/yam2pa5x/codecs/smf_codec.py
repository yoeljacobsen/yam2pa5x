"""Pure-Python overrun-safe SMF0/SMF1 reader and deterministic SMF0 writer.

Does NOT depend on `mido`, because real Yamaha `.sty` files contain non-MIDI
chunks and `MTrk` length overruns that break standard MIDI libraries.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Literal

EventKind = Literal[
    "note_off",
    "note_on",
    "poly_aftertouch",
    "control_change",
    "program_change",
    "channel_aftertouch",
    "pitch_bend",
    "meta",
    "sysex",
]


@dataclass(slots=True)
class SmfEvent:
    """Low-level MIDI event with absolute tick."""

    tick: int
    kind: EventKind
    channel: int = 0  # 0-indexed (0..15) for channel voice messages
    data1: int = 0
    data2: int = 0
    meta_type: int = 0
    payload: bytes = b""
    order_hint: int = 0  # tie-breaker for deterministic serialization

    @property
    def text(self) -> str:
        """Decode meta text payload safely as ASCII/Latin-1."""
        return self.payload.decode("latin-1", errors="replace")


@dataclass(slots=True)
class SmfFile:
    """Parsed Standard MIDI File."""

    format_type: int
    ppqn: int
    tracks: list[list[SmfEvent]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def events(self) -> list[SmfEvent]:
        """Return track 0 events (for SMF0) or merged events."""
        if not self.tracks:
            return []
        if len(self.tracks) == 1:
            return self.tracks[0]
        merged: list[SmfEvent] = []
        for trk in self.tracks:
            merged.extend(trk)
        merged.sort(key=lambda e: e.tick)
        return merged


def read_vlq(buf: bytes | memoryview, pos: int, end: int) -> tuple[int, int]:
    """Read a MIDI Variable-Length Quantity starting at `pos` up to `end`.

    Returns `(value, new_pos)`.
    """
    value = 0
    count = 0
    while pos < end and count < 5:
        b = buf[pos]
        pos += 1
        value = (value << 7) | (b & 0x7F)
        count += 1
        if not (b & 0x80):
            return value, pos
    return value, pos


def write_vlq(value: int) -> bytes:
    """Encode a non-negative integer as a MIDI Variable-Length Quantity."""
    if value < 0:
        raise ValueError(f"VLQ value must be non-negative, got {value}")
    chunks = [value & 0x7F]
    value >>= 7
    while value > 0:
        chunks.append((value & 0x7F) | 0x80)
        value >>= 7
    chunks.reverse()
    return bytes(chunks)


def parse_mtrk(
    buf: bytes | memoryview,
    start: int,
    end: int,
) -> tuple[list[SmfEvent], list[str]]:
    """Parse a raw MIDI track byte stream from `start` to `end` (exclusive).

    Supports running status, SysEx (F0/F7), Meta events (FF), and recovers
    cleanly if the stream terminates early (e.g., due to an MTrk overrun cap).
    """
    events: list[SmfEvent] = []
    warnings: list[str] = []
    pos = start
    abs_tick = 0
    running_status = 0

    while pos < end:
        delta, pos = read_vlq(buf, pos, end)
        abs_tick += delta
        if pos >= end:
            break

        status_byte = buf[pos]
        if status_byte < 0x80:
            # Running status
            if running_status == 0:
                warnings.append(f"Unexpected data byte 0x{status_byte:02X} without running status at offset {pos}")
                pos += 1
                continue
            status = running_status
        else:
            status = status_byte
            pos += 1
            if status < 0xF0:
                running_status = status
            elif status in (0xF0, 0xF7, 0xFF):
                running_status = 0

        if status == 0xFF:
            # Meta event: FF <type> <vlq len> <data>
            if pos >= end:
                warnings.append(f"Truncated meta event at offset {pos}")
                break
            meta_type = buf[pos]
            pos += 1
            length, pos = read_vlq(buf, pos, end)
            if pos + length > end:
                warnings.append(f"Truncated meta payload (type 0x{meta_type:02X}) at offset {pos}")
                payload = bytes(buf[pos:end])
                pos = end
            else:
                payload = bytes(buf[pos : pos + length])
                pos += length
            events.append(
                SmfEvent(
                    tick=abs_tick,
                    kind="meta",
                    meta_type=meta_type,
                    payload=payload,
                )
            )
            if meta_type == 0x2F:
                # End of Track
                break
        elif status in (0xF0, 0xF7):
            # SysEx event
            length, pos = read_vlq(buf, pos, end)
            if pos + length > end:
                warnings.append(f"Truncated SysEx payload at offset {pos}")
                raw = bytes(buf[pos:end])
                pos = end
            else:
                raw = bytes(buf[pos : pos + length])
                pos += length
            payload = (bytes([status]) + raw) if status == 0xF0 else raw
            events.append(
                SmfEvent(
                    tick=abs_tick,
                    kind="sysex",
                    payload=payload,
                )
            )
        elif 0x80 <= status <= 0xEF:
            msg_type = status & 0xF0
            channel = status & 0x0F
            if msg_type in (0xC0, 0xD0):
                # 1 data byte
                if pos >= end:
                    warnings.append(f"Truncated 1-byte channel message 0x{status:02X} at offset {pos}")
                    break
                d1 = buf[pos] & 0x7F
                pos += 1
                kind: EventKind = "program_change" if msg_type == 0xC0 else "channel_aftertouch"
                events.append(SmfEvent(tick=abs_tick, kind=kind, channel=channel, data1=d1))
            else:
                # 2 data bytes
                if pos + 1 >= end:
                    warnings.append(f"Truncated 2-byte channel message 0x{status:02X} at offset {pos}")
                    break
                d1 = buf[pos] & 0x7F
                d2 = buf[pos + 1] & 0x7F
                pos += 2
                if msg_type == 0x80:
                    events.append(SmfEvent(tick=abs_tick, kind="note_off", channel=channel, data1=d1, data2=d2))
                elif msg_type == 0x90:
                    if d2 == 0:
                        events.append(SmfEvent(tick=abs_tick, kind="note_off", channel=channel, data1=d1, data2=0))
                    else:
                        events.append(SmfEvent(tick=abs_tick, kind="note_on", channel=channel, data1=d1, data2=d2))
                elif msg_type == 0xA0:
                    events.append(SmfEvent(tick=abs_tick, kind="poly_aftertouch", channel=channel, data1=d1, data2=d2))
                elif msg_type == 0xB0:
                    events.append(SmfEvent(tick=abs_tick, kind="control_change", channel=channel, data1=d1, data2=d2))
                elif msg_type == 0xE0:
                    events.append(SmfEvent(tick=abs_tick, kind="pitch_bend", channel=channel, data1=d1, data2=d2))
        else:
            # System common / realtime bytes that shouldn't appear in SMF
            warnings.append(f"Skipping unexpected status byte 0x{status:02X} at offset {pos - 1}")

    return events, warnings


def _event_sort_priority(ev: SmfEvent) -> tuple[int, int, int, int]:
    """Deterministic ordering priority for events occurring at the same tick."""
    if ev.kind == "meta":
        if ev.meta_type == 0x2F:
            return (99, 0, 0, ev.order_hint)  # End of track always last
        if ev.meta_type == 0x58:
            return (0, 0, 0, ev.order_hint)  # Time Signature first
        if ev.meta_type == 0x51:
            return (1, 0, 0, ev.order_hint)  # Tempo second
        if ev.meta_type == 0x06:
            return (2, 0, 0, ev.order_hint)  # Marker third
        if ev.meta_type == 0x01:
            return (3, 0, 0, ev.order_hint)  # Text / Chords Track
        return (4, ev.meta_type, 0, ev.order_hint)
    if ev.kind == "sysex":
        return (5, 0, 0, ev.order_hint)
    if ev.kind == "note_off":
        # Note-offs before new setup / note-ons at boundary ticks
        return (10, ev.channel, ev.data1, ev.order_hint)
    if ev.kind == "control_change":
        # Bank MSB (0) -> Bank LSB (32) -> other CCs
        cc_prio = 0 if ev.data1 == 0 else (1 if ev.data1 == 32 else 2 + ev.data1)
        return (20, ev.channel, cc_prio, ev.order_hint)
    if ev.kind == "program_change":
        return (25, ev.channel, ev.data1, ev.order_hint)
    if ev.kind == "pitch_bend":
        return (30, ev.channel, 0, ev.order_hint)
    if ev.kind == "note_on":
        return (40, ev.channel, ev.data1, ev.order_hint)
    return (50, ev.channel, ev.data1, ev.order_hint)


def encode_mtrk(events: list[SmfEvent]) -> bytes:
    """Serialize a list of SmfEvent objects into an MTrk chunk (with End-of-Track)."""
    # Filter out any pre-existing End-of-Track events; we append one deterministically.
    filtered = [ev for ev in events if not (ev.kind == "meta" and ev.meta_type == 0x2F)]
    ordered = sorted(filtered, key=lambda e: (e.tick, _event_sort_priority(e)))

    out = bytearray()
    prev_tick = 0
    for ev in ordered:
        tick = max(ev.tick, prev_tick)
        delta = tick - prev_tick
        prev_tick = tick
        out.extend(write_vlq(delta))

        if ev.kind == "meta":
            out.append(0xFF)
            out.append(ev.meta_type & 0x7F)
            out.extend(write_vlq(len(ev.payload)))
            out.extend(ev.payload)
        elif ev.kind == "sysex":
            payload = ev.payload
            if payload.startswith(b"\xF0"):
                body = payload[1:]
                out.append(0xF0)
                out.extend(write_vlq(len(body)))
                out.extend(body)
            else:
                out.append(0xF7)
                out.extend(write_vlq(len(payload)))
                out.extend(payload)
        elif ev.kind == "note_off":
            out.extend(bytes([0x80 | (ev.channel & 0x0F), ev.data1 & 0x7F, ev.data2 & 0x7F]))
        elif ev.kind == "note_on":
            out.extend(bytes([0x90 | (ev.channel & 0x0F), ev.data1 & 0x7F, ev.data2 & 0x7F]))
        elif ev.kind == "poly_aftertouch":
            out.extend(bytes([0xA0 | (ev.channel & 0x0F), ev.data1 & 0x7F, ev.data2 & 0x7F]))
        elif ev.kind == "control_change":
            out.extend(bytes([0xB0 | (ev.channel & 0x0F), ev.data1 & 0x7F, ev.data2 & 0x7F]))
        elif ev.kind == "program_change":
            out.extend(bytes([0xC0 | (ev.channel & 0x0F), ev.data1 & 0x7F]))
        elif ev.kind == "channel_aftertouch":
            out.extend(bytes([0xD0 | (ev.channel & 0x0F), ev.data1 & 0x7F]))
        elif ev.kind == "pitch_bend":
            out.extend(bytes([0xE0 | (ev.channel & 0x0F), ev.data1 & 0x7F, ev.data2 & 0x7F]))

    # End of Track meta event (delta=0)
    out.extend(b"\x00\xFF\x2F\x00")
    return b"MTrk" + struct.pack(">I", len(out)) + bytes(out)


def write_smf0(events: list[SmfEvent], ppqn: int = 384) -> bytes:
    """Serialize events into a complete SMF Format 0 byte stream."""
    mthd = b"MThd" + struct.pack(">IHHH", 6, 0, 1, ppqn)
    mtrk = encode_mtrk(events)
    return mthd + mtrk


def read_smf(data: bytes) -> SmfFile:
    """Read a Standard MIDI File (Format 0 or 1) into an SmfFile object."""
    if len(data) < 14 or data[:4] != b"MThd":
        raise ValueError("Invalid SMF: missing MThd header")
    hdr_len, fmt, ntrks, division = struct.unpack(">IHHH", data[4:14])
    if hdr_len < 6:
        raise ValueError(f"Invalid MThd header length: {hdr_len}")
    if division & 0x8000:
        raise ValueError("SMPTE time division is not supported")

    pos = 8 + hdr_len
    tracks: list[list[SmfEvent]] = []
    warnings: list[str] = []

    for _ in range(ntrks):
        if pos + 8 > len(data):
            warnings.append("Truncated SMF: missing expected MTrk chunk")
            break
        chunk_id = data[pos : pos + 4]
        chunk_len = struct.unpack(">I", data[pos + 4 : pos + 8])[0]
        pos += 8
        chunk_end = min(pos + chunk_len, len(data))
        if chunk_id == b"MTrk":
            evs, trk_warnings = parse_mtrk(data, pos, chunk_end)
            tracks.append(evs)
            warnings.extend(trk_warnings)
        else:
            warnings.append(f"Skipping non-MTrk chunk {chunk_id!r} inside SMF")
        pos = chunk_end

    return SmfFile(format_type=fmt, ppqn=division, tracks=tracks, warnings=warnings)
