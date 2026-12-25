"""Pydantic v2 canonical Intermediate Representation (ArrangerStyleIR)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class DiagnosticEvent(BaseModel):
    """Structured diagnostic event emitted during parsing, transformation, or emission."""

    level: Literal["info", "warning", "error"] = "info"
    code: str
    message: str
    section: str | None = None
    channel: int | None = None  # 1-indexed MIDI channel when applicable
    details: dict[str, Any] = Field(default_factory=dict)


class VoiceProgram(BaseModel):
    """MIDI Bank Select + Program Change (0-indexed wire PC 0..127)."""

    msb: int = 0
    lsb: int = 0
    pc: int = 0  # 0-indexed wire byte (0..127)
    name: str = ""
    family: str = ""
    is_drum: bool = False
    is_megavoice: bool = False


class NoteEvent(BaseModel):
    """Canonical note event in raw MIDI integer pitch space (0..127)."""

    tick: int
    duration: int
    pitch: int = Field(ge=0, le=127)
    velocity: int = Field(ge=1, le=127)


class ControlChangeEvent(BaseModel):
    """MIDI Control Change event."""

    tick: int
    controller: int = Field(ge=0, le=127)
    value: int = Field(ge=0, le=127)


class PitchBendEvent(BaseModel):
    """MIDI Pitch Bend event (14-bit value 0..16383, center 8192)."""

    tick: int
    value: int = Field(ge=0, le=16383)


class TimeSignatureEvent(BaseModel):
    """Time signature meta event."""

    tick: int
    numerator: int = 4
    denominator: int = 4


class CasmZone(BaseModel):
    """A 6-byte CASM NTR/NTT/HighKey/Range/RTR zone."""

    ntr: int = 0  # 0=Root Trans, 1=Root Fixed, 2=Guitar (Ctb2)
    ntt: int = 0  # bits 6..0
    bass_on: bool = False  # bit 7 (0x80) in Ctb2 / Cntt
    high_key: int = 0  # 0..11 (C..B)
    note_low: int = 0  # 0..127
    note_high: int = 127  # 0..127
    rtr: int = 0  # 0..5


class CasmRule(BaseModel):
    """Parsed Ctab (27B) or Ctb2 (47B) CASM channel mapping rule."""

    source_channel: int = Field(ge=0, le=15)  # 0-indexed (0..15)
    dest_channel: int = Field(ge=0, le=15)  # 0-indexed (8..15 for Yamaha Ch 9..16)
    voice_name: str = ""
    editable: bool = True
    note_mute_mask: int = 0x0FFF  # 12-bit mask
    autostart: bool = False
    chord_mute_mask: int = 0x3FFFFFFFF  # 34-bit mask (all 34 chord types enabled)
    source_chord_root: int = 0  # 0..11 (C..B)
    source_chord_type: int = 2  # 0..33 (default 0x02 = Maj7)
    is_ctb2: bool = False
    low_mid_split: int = 0
    mid_high_split: int = 127
    low_zone: CasmZone | None = None
    mid_zone: CasmZone = Field(default_factory=CasmZone)
    high_zone: CasmZone | None = None
    # Ctb2 7-byte Break/Drum tail (bytes 40..46)
    extra_break_voice: int = 0
    drum_flag: int = 0
    drum_ind: int = 0
    perc_key: int = 0x80
    perc_vol: int = 0x7F
    cntt_overridden: bool = False


class Pa5xTrackParams(BaseModel):
    """Derived Korg Pa5X Style Edit parameters for a track (used in Conversion Guide)."""

    track_type: Literal["Drum", "Perc", "Bass", "Acc", "Gtr"] = "Acc"
    ntt_type: Literal["Parallel", "Fixed"] = "Parallel"
    ntt_table: str = "Root"
    wrap_around: int = 1  # 1..12
    sound_range_low: int = 0
    sound_range_high: int = 127
    trigger_mode: Literal["Off", "Rt", "Rp"] = "Rt"
    guitar_capo: int | None = None
    rx_noise_enabled: bool = False


class TrackData(BaseModel):
    """Events and metadata for a single channel within a ChordVariation."""

    channel: int = Field(ge=1, le=16)  # 1-indexed MIDI channel
    source_channel: int | None = None  # original 1-indexed Yamaha channel
    name: str = ""
    source_voice: VoiceProgram = Field(default_factory=VoiceProgram)
    target_voice: VoiceProgram = Field(default_factory=VoiceProgram)
    volume: int = Field(default=100, ge=0, le=127)
    pan: int = Field(default=64, ge=0, le=127)
    expression: int = Field(default=127, ge=0, le=127)
    reverb_send: int = Field(default=40, ge=0, le=127)
    chorus_send: int = Field(default=0, ge=0, le=127)
    notes: list[NoteEvent] = Field(default_factory=list)
    control_changes: list[ControlChangeEvent] = Field(default_factory=list)
    pitch_bends: list[PitchBendEvent] = Field(default_factory=list)
    casm_rule: CasmRule | None = None
    pa5x_params: Pa5xTrackParams = Field(default_factory=Pa5xTrackParams)
    muted: bool = False


class ChordVariation(BaseModel):
    """A single Korg Chord Variation (CV1..CV6) within a StyleSection."""

    cv_index: int = Field(ge=1, le=6)
    marker_name: str = ""  # e.g., "v1cv1"
    chord_category: str = "Major"  # Major, Minor, 7th, 6th, Sus, Dim
    length_ticks: int = 0
    time_signature: TimeSignatureEvent = Field(default_factory=lambda: TimeSignatureEvent(tick=0))
    tracks: dict[int, TrackData] = Field(default_factory=dict)  # keyed by 1-indexed channel
    chord_track_events: list[tuple[int, str]] = Field(default_factory=list)


class StyleSection(BaseModel):
    """A musical section (e.g., Main A, Intro A, Fill In AA, Ending A)."""

    name: str  # Yamaha canonical section name, e.g. "Main A"
    korg_element: str = ""  # e.g. "v1", "i1", "f1", "br", "e1"
    start_tick: int = 0
    end_tick: int = 0
    length_ticks: int = 0
    time_signature: TimeSignatureEvent = Field(default_factory=lambda: TimeSignatureEvent(tick=0))
    casm_rules: list[CasmRule] = Field(default_factory=list)
    # Raw source tracks (keyed by 1-indexed Yamaha source channel) before normalization
    source_tracks: dict[int, TrackData] = Field(default_factory=dict)
    # Normalized / split Chord Variations (CV1..CV6)
    chord_variations: list[ChordVariation] = Field(default_factory=list)


class OtsPart(BaseModel):
    """Single keyboard part (Right 1-3, Left) inside a Yamaha OTS slot."""

    part_name: Literal["Right 1", "Right 2", "Right 3", "Left"]
    part_index: int  # 0..3
    enabled: bool = False
    octave: int = 0  # -2..+2
    volume: int = 100
    dsp_on: bool = False
    source_voice: VoiceProgram = Field(default_factory=VoiceProgram)
    target_voice: VoiceProgram = Field(default_factory=VoiceProgram)


class OtsSlot(BaseModel):
    """One Touch Setting slot (1..4) mapping to Korg Pa5X Keyboard Set 1..4."""

    slot_index: int = Field(ge=1, le=4)
    parts: list[OtsPart] = Field(default_factory=list)


class MdbRecord(BaseModel):
    """Parsed FNRc/FNRP Music Database metadata."""

    tempo_bpm: float | None = None
    time_sig_num: int = 4
    time_sig_den: int = 4
    music_name: str = ""
    genre_name: str = ""
    keywords: list[str] = Field(default_factory=list)


class AudioStyleInfo(BaseModel):
    """Detected AASM / AFil Audio Style metadata."""

    present: bool = False
    has_aasm: bool = False
    has_afil: bool = False
    beat_points: list[int] = Field(default_factory=list)
    wav_chunks_count: int = 0
    valid_wav_count: int = 0
    # Raw extracted WAV bytes are kept outside JSON serialization via exclude=True
    extracted_wavs: list[bytes] = Field(default_factory=list, exclude=True)


class ArrangerStyleIR(BaseModel):
    """Canonical Intermediate Representation of a Yamaha arranger style."""

    name: str = "Untitled"
    source_path: str | None = None
    sff_format: Literal["SFF1", "SFF2", "UNKNOWN"] = "UNKNOWN"
    source_ppqn: int = 1920
    target_ppqn: int = 384
    tempo_bpm: float = 120.0
    time_signature: TimeSignatureEvent = Field(default_factory=lambda: TimeSignatureEvent(tick=0))
    chunks_present: list[str] = Field(default_factory=list)
    mtrk_overrun_bytes: int = 0
    setup_markers: list[str] = Field(default_factory=list)
    initial_voices: dict[int, VoiceProgram] = Field(default_factory=dict)  # 1-indexed channel
    initial_cc: dict[int, dict[int, int]] = Field(default_factory=dict)  # ch -> {cc: val}
    sections: list[StyleSection] = Field(default_factory=list)
    ots_slots: list[OtsSlot] = Field(default_factory=list)
    mdb_records: list[MdbRecord] = Field(default_factory=list)
    audio_style: AudioStyleInfo = Field(default_factory=AudioStyleInfo)
    diagnostics: list[DiagnosticEvent] = Field(default_factory=list)

    def add_diagnostic(
        self,
        level: Literal["info", "warning", "error"],
        code: str,
        message: str,
        *,
        section: str | None = None,
        channel: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.diagnostics.append(
            DiagnosticEvent(
                level=level,
                code=code,
                message=message,
                section=section,
                channel=channel,
                details=details or {},
            )
        )
