"""Phase 3 tests: Pa5X SMF emitter, manifest/HTML guide, STG stub, validator, calibrator, element splitter."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from tests.fixtures.sff2_builder import (
    SyntheticStyleSpec,
    build_audio_style_chunks,
    build_cseg,
    build_ctb2_payload,
    build_demo_sff2_style,
    build_style_binary,
)
from yam2pa5x.calibrator import calibrate_from_pa5x_smf
from yam2pa5x.codecs.smf_codec import SmfEvent, read_smf, write_smf0
from yam2pa5x.emitters import Pa5xStgEmitterStub
from yam2pa5x.models.ir import ArrangerStyleIR
from yam2pa5x.pipeline import ConversionOptions, convert_style_bytes
from yam2pa5x.validator import validate_pa5x_smf


def test_full_pa5x_smf_emission_and_strict_validation(tmp_path: Path) -> None:
    raw = build_demo_sff2_style(overrun_bytes=67)
    res = convert_style_bytes(
        raw,
        name="Genos2_Demo",
        out_dir=tmp_path,
        options=ConversionOptions(
            profile="gm2_safe",
            split_elements=True,
            create_zip=True,
        ),
    )

    assert res.validation.valid is True, f"Validation errors: {res.validation.errors}"
    assert res.validation.format_type == 0
    assert res.validation.ppqn == 384
    assert res.validation.markers == ["i1cv1", "v1cv1", "v2cv1", "f1cv1", "e1cv1"]

    # Re-parse emitted SMF and verify zero XG SysEx
    smf = read_smf(res.smf_path.read_bytes())
    assert smf.format_type == 0
    assert smf.ppqn == 384
    sysex_evs = [e for e in smf.events if e.kind == "sysex"]
    assert sysex_evs == []

    # Verify OS v1.5 individual element .mid files exist and each passes validation!
    elements_dir = tmp_path / "elements"
    assert elements_dir.is_dir()
    for marker in ["i1cv1", "v1cv1", "v2cv1", "f1cv1", "e1cv1"]:
        elem_file = elements_dir / f"{marker}.mid"
        assert elem_file.is_file()
        rep = validate_pa5x_smf(elem_file)
        assert rep.valid is True, f"Element {marker} failed validation: {rep.errors}"
        assert rep.markers == [marker]

    # Verify JSON manifest & self-contained HTML Conversion Guide
    manifest = json.loads(res.manifest_json_path.read_text(encoding="utf-8"))
    assert manifest["style_name"] == "Genos2_Demo"
    assert manifest["mtrk_overrun_bytes"] == 67
    assert len(manifest["keyboard_sets"]) == 1
    html_text = res.guide_html_path.read_text(encoding="utf-8")
    assert "Korg Pa5X Conversion Guide" in html_text
    assert "v1cv1" in html_text
    assert "KBD Set 1" in html_text

    # Verify ZIP bundle contains SMF, manifest, HTML guide, and elements
    assert res.zip_path is not None and res.zip_path.is_file()
    with zipfile.ZipFile(res.zip_path, "r") as zf:
        names = set(zf.namelist())
        assert "Genos2_Demo.mid" in names
        assert "Genos2_Demo_manifest.json" in names
        assert "Genos2_Demo_conversion_guide.html" in names
        assert "elements/v1cv1.mid" in names


def test_audio_style_wav_extraction(tmp_path: Path) -> None:
    ppqn = 1920
    bar = ppqn * 4
    events = [
        SmfEvent(tick=bar, kind="meta", meta_type=0x06, payload=b"Main A"),
        SmfEvent(tick=bar, kind="note_on", channel=9, data1=36, data2=110),
        SmfEvent(tick=bar + 480, kind="note_off", channel=9, data1=36, data2=0),
    ]
    cseg = build_cseg(["Main A"], ctb2s=[build_ctb2_payload(source_ch=9, dest_ch=9, drum_flag=1)])
    raw = build_style_binary(
        SyntheticStyleSpec(events=events, csegs=[cseg], audio_chunks=build_audio_style_chunks(valid_wav=True))
    )
    res = convert_style_bytes(raw, name="AudioDemo", out_dir=tmp_path)
    assert res.validation.valid is True
    wav_file = tmp_path / "audio_extracted" / "audio_01.wav"
    assert wav_file.is_file()
    assert wav_file.read_bytes()[:4] == b"RIFF"


def test_validator_rejects_bad_marker_and_xg_sysex_and_hanging_note() -> None:
    bad_events = [
        SmfEvent(tick=0, kind="meta", meta_type=0x58, payload=bytes([4, 2, 24, 8])),
        SmfEvent(tick=0, kind="meta", meta_type=0x06, payload=b"V1CV1"),  # uppercase -> invalid
        SmfEvent(tick=0, kind="sysex", payload=bytes([0xF0, 0x43, 0x10, 0x4C, 0xF7])),  # XG SysEx -> invalid
        SmfEvent(tick=0, kind="note_on", channel=9, data1=36, data2=100),  # no Note-Off -> hanging
    ]
    bad_smf = write_smf0(bad_events, ppqn=384)
    rep = validate_pa5x_smf(bad_smf)
    assert rep.valid is False
    assert any("lowercase" in e for e in rep.errors)
    assert any("XG SysEx" in e for e in rep.errors)
    assert any("hanging note" in e for e in rep.errors)


def test_calibrator_extracts_count_in_marker_and_ppqn(tmp_path: Path) -> None:
    # Simulate a user's Pa5X-exported SMF using 'cicv1' (Count In) instead of 'i3cv1'
    pa5x_export = write_smf0(
        [
            SmfEvent(tick=0, kind="meta", meta_type=0x58, payload=bytes([4, 2, 24, 8])),
            SmfEvent(tick=0, kind="meta", meta_type=0x06, payload=b"cicv1"),
            SmfEvent(tick=0, kind="meta", meta_type=0x01, payload=b"CMaj"),
            SmfEvent(tick=1536, kind="meta", meta_type=0x58, payload=bytes([4, 2, 24, 8])),
            SmfEvent(tick=1536, kind="meta", meta_type=0x06, payload=b"v1cv1"),
            SmfEvent(tick=1536, kind="meta", meta_type=0x01, payload=b"CMaj"),
        ],
        ppqn=384,
    )
    export_path = tmp_path / "pa5x_export.mid"
    export_path.write_bytes(pa5x_export)
    cal_yaml = tmp_path / "calibration.yaml"

    cal = calibrate_from_pa5x_smf(export_path, out_yaml=cal_yaml)
    assert cal_yaml.is_file()
    assert cal["ppqn"] == 384
    assert cal["section_to_element"]["Intro C"] == "ci"
    assert "cicv1" in cal["allowed_markers"]


def test_stg_emitter_stub_raises_honest_not_implemented(tmp_path: Path) -> None:
    stub = Pa5xStgEmitterStub()
    with pytest.raises(NotImplementedError, match="Pa5xSmfEmitter"):
        stub.emit(ArrangerStyleIR(), tmp_path)
