"""Phase 4 tests: Typer CLI commands and FastAPI Web API end-to-end round-trips."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from tests.fixtures.sff2_builder import build_demo_sff2_style
from yam2pa5x.cli import app as cli_app
from yam2pa5x.codecs.smf_codec import read_smf
from yam2pa5x.web.app import create_app

runner = CliRunner()


def test_cli_inspect_convert_validate_calibrate_batch(tmp_path: Path) -> None:
    sty_file = tmp_path / "inputs" / "sub" / "Genos2_Pop.sty"
    sty_file.parent.mkdir(parents=True, exist_ok=True)
    sty_file.write_bytes(build_demo_sff2_style(overrun_bytes=67))

    # 1. inspect --json
    r_ins = runner.invoke(cli_app, ["inspect", str(sty_file), "--json"])
    assert r_ins.exit_code == 0, r_ins.output
    data = json.loads(r_ins.output)
    assert data["sff_format"] == "SFF2"
    assert data["mtrk_overrun_bytes"] == 67
    assert data["ots_slots"] == 1

    # 2. convert --profile musikant --split-elements --zip
    out_single = tmp_path / "out_single"
    r_conv = runner.invoke(
        cli_app,
        [
            "convert",
            str(sty_file),
            "-o",
            str(out_single),
            "--profile",
            "musikant",
            "--split-elements",
            "--zip",
        ],
    )
    assert r_conv.exit_code == 0, r_conv.output
    mid_path = out_single / "Genos2_Pop.mid"
    assert mid_path.is_file()
    assert (out_single / "Genos2_Pop_pa5x.zip").is_file()
    assert (out_single / "elements" / "v1cv1.mid").is_file()

    # 3. validate (PASS)
    r_val = runner.invoke(cli_app, ["validate", str(mid_path)])
    assert r_val.exit_code == 0, r_val.output
    assert "PASS" in r_val.output

    # 4. calibrate
    cal_yaml = tmp_path / "cal.yaml"
    r_cal = runner.invoke(cli_app, ["calibrate", str(mid_path), "-o", str(cal_yaml)])
    assert r_cal.exit_code == 0, r_cal.output
    assert cal_yaml.is_file()

    # 5. batch
    out_batch = tmp_path / "out_batch"
    r_batch = runner.invoke(
        cli_app,
        ["batch", str(tmp_path / "inputs"), "-o", str(out_batch), "--workers", "2"],
    )
    assert r_batch.exit_code == 0, r_batch.output
    assert (out_batch / "batch_report.json").is_file()
    assert (out_batch / "batch_report.csv").is_file()
    rep = json.loads((out_batch / "batch_report.json").read_text(encoding="utf-8"))
    assert len(rep) == 1
    assert rep[0]["status"] == "ok"

    # 6. preview graceful failure when SoundFont missing
    r_prev = runner.invoke(
        cli_app,
        [
            "preview",
            str(mid_path),
            "--section",
            "v1cv1",
            "--sf2",
            str(tmp_path / "nonexistent.sf2"),
            "-o",
            str(tmp_path / "out.wav"),
        ],
    )
    assert r_prev.exit_code == 1
    assert "Preview unavailable" in r_prev.output


def test_web_api_inspect_override_convert_zip_roundtrip() -> None:
    client = TestClient(create_app())

    # 1. GET /
    r_idx = client.get("/")
    assert r_idx.status_code == 200
    assert "yam2pa5x" in r_idx.text

    # 2. GET /api/profiles
    r_prof = client.get("/api/profiles")
    assert r_prof.status_code == 200
    profs = r_prof.json()["profiles"]
    assert {"gm2_safe", "musikant", "international"}.issubset(profs.keys())

    # 3. POST /api/inspect
    raw_sty = build_demo_sff2_style(overrun_bytes=67)
    r_ins = client.post(
        "/api/inspect",
        files={"file": ("WebDemo.sty", raw_sty, "application/octet-stream")},
        data={"profile": "gm2_safe"},
    )
    assert r_ins.status_code == 200, r_ins.text
    ins = r_ins.json()
    token = ins["session_token"]
    assert ins["sff_format"] == "SFF2"
    assert ins["mtrk_overrun_bytes"] == 67

    # 4. POST /api/convert with custom voice override on Korg Ch 9 (Bass -> MSB 121, LSB 75, PC 34)
    r_conv = client.post(
        "/api/convert",
        json={
            "session_token": token,
            "profile": "gm2_safe",
            "guitar_mode": "realized",
            "megavoice_noise": "strip",
            "split_elements": True,
            "channel_overrides": {
                "9": {"msb": 121, "lsb": 75, "pc": 34, "name": "Custom Pick Bass"}
            },
        },
    )
    assert r_conv.status_code == 200, r_conv.text
    conv = r_conv.json()
    assert conv["validation"]["valid"] is True
    assert "Korg Pa5X Conversion Guide" in conv["guide_html"]

    # 5. GET /api/download/{bundle_id} -> verify ZIP & custom voice override in emitted SMF0!
    r_zip = client.get(conv["download_url"])
    assert r_zip.status_code == 200
    assert r_zip.headers["content-type"] == "application/zip"

    with zipfile.ZipFile(io.BytesIO(r_zip.content), "r") as zf:
        names = set(zf.namelist())
        assert "WebDemo.mid" in names
        assert "WebDemo_manifest.json" in names
        assert "WebDemo_conversion_guide.html" in names
        assert "elements/v1cv1.mid" in names

        smf = read_smf(zf.read("WebDemo.mid"))
        # Korg Ch 9 is 0-indexed channel 8
        ch8_cc0 = [e.data2 for e in smf.events if e.kind == "control_change" and e.channel == 8 and e.data1 == 0]
        ch8_cc32 = [e.data2 for e in smf.events if e.kind == "control_change" and e.channel == 8 and e.data1 == 32]
        ch8_pc = [e.data1 for e in smf.events if e.kind == "program_change" and e.channel == 8]
        assert ch8_cc0 and all(v == 121 for v in ch8_cc0)
        assert ch8_cc32 and all(v == 75 for v in ch8_cc32)
        assert ch8_pc and all(v == 34 for v in ch8_pc)

    # 6. POST /api/preview without YAM2PA5X_SOUNDFONT returns clean 503
    r_prev = client.post("/api/preview", json={"bundle_id": conv["bundle_id"], "section": "v1cv1"})
    assert r_prev.status_code == 503
