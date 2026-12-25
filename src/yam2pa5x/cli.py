"""Typer + Rich CLI for yam2pa5x."""

from __future__ import annotations

import csv
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Literal

import typer
from rich.console import Console
from rich.table import Table

from yam2pa5x import __version__
from yam2pa5x.calibrator import calibrate_from_pa5x_smf
from yam2pa5x.codecs.sff2_parser import SUPPORTED_EXTENSIONS, parse_sff_file
from yam2pa5x.pipeline import ConversionOptions, convert_style_file, run_transformers
from yam2pa5x.preview import PreviewUnavailableError, render_preview_wav
from yam2pa5x.validator import load_calibration_file, validate_pa5x_smf

app = typer.Typer(
    name="yam2pa5x",
    help="Convert Yamaha SFF1/SFF2 (Genos2 / PSR-SX920) arranger styles to Korg Pa5X (OS v1.5+) Import SMF.",
    no_args_is_help=True,
)
console = Console()


@app.command()
def version() -> None:
    """Show yam2pa5x version."""
    console.print(f"yam2pa5x {__version__}")


@app.command()
def inspect(
    file: Path = typer.Argument(..., exists=True, readable=True, help="Yamaha style file (.sty/.prs/.sst/.fps/...)"),
    as_json: bool = typer.Option(False, "--json", help="Output inspection summary as JSON."),
    profile: str = typer.Option("gm2_safe", "--profile", help="Pa5X profile for preview voice mapping."),
) -> None:
    """Inspect a Yamaha SFF1/SFF2 style file and display structure, CASM, MegaVoices, OTS, and warnings."""
    ir = parse_sff_file(file)
    run_transformers(ir, ConversionOptions(profile=profile))

    megavoice_channels: set[int] = set()
    guitar_channels: set[int] = set()
    for sec in ir.sections:
        for cv in sec.chord_variations:
            for ch, trk in cv.tracks.items():
                if trk.source_voice.is_megavoice:
                    megavoice_channels.add(ch)
                if trk.casm_rule and trk.casm_rule.mid_zone.ntr == 2:
                    guitar_channels.add(ch)

    summary: dict[str, Any] = {
        "name": ir.name,
        "sff_format": ir.sff_format,
        "source_ppqn": ir.source_ppqn,
        "tempo_bpm": ir.tempo_bpm,
        "time_signature": f"{ir.time_signature.numerator}/{ir.time_signature.denominator}",
        "chunks_present": ir.chunks_present,
        "mtrk_overrun_bytes": ir.mtrk_overrun_bytes,
        "sections": [
            {
                "name": s.name,
                "korg_element": s.korg_element,
                "casm_rules": len(s.casm_rules),
                "chord_variations": [cv.marker_name for cv in s.chord_variations],
            }
            for s in ir.sections
        ],
        "megavoice_korg_channels": sorted(megavoice_channels),
        "sff_ge_guitar_korg_channels": sorted(guitar_channels),
        "ots_slots": len(ir.ots_slots),
        "audio_style": ir.audio_style.model_dump(),
        "diagnostics": [d.model_dump() for d in ir.diagnostics],
    }

    if as_json:
        typer.echo(json.dumps(summary, indent=2))
        return

    console.print(f"[bold cyan]{ir.name}[/bold cyan] — {ir.sff_format} | {ir.source_ppqn} PPQN | {ir.tempo_bpm} BPM | {summary['time_signature']}")
    console.print(f"Chunks: {', '.join(ir.chunks_present)}")
    if ir.mtrk_overrun_bytes:
        console.print(f"[yellow]MTrk overrun recovered:[/yellow] {ir.mtrk_overrun_bytes} bytes")
    if ir.audio_style.present:
        console.print(
            f"[bold yellow]Audio Style detected:[/bold yellow] {ir.audio_style.valid_wav_count}/{ir.audio_style.wav_chunks_count} valid WAV(s), "
            f"{len(ir.audio_style.beat_points)} beat points"
        )

    sec_table = Table(title="Sections & CASM Rules")
    sec_table.add_column("Yamaha Section")
    sec_table.add_column("Korg Element")
    sec_table.add_column("CASM Rules", justify="right")
    sec_table.add_column("CV Markers")
    for s in ir.sections:
        sec_table.add_row(s.name, s.korg_element or "—", str(len(s.casm_rules)), ", ".join(cv.marker_name for cv in s.chord_variations))
    console.print(sec_table)

    console.print(f"Detected MegaVoice Korg Channels: {sorted(megavoice_channels) or 'None'}")
    console.print(f"Detected SFF-GE Guitar Korg Channels: {sorted(guitar_channels) or 'None'}")
    console.print(f"OTS Slots: {len(ir.ots_slots)} | Diagnostics: {len(ir.diagnostics)}")


@app.command()
def convert(
    file: Path = typer.Argument(..., exists=True, readable=True, help="Input Yamaha style file."),
    out_dir: Path = typer.Option(..., "-o", "--out-dir", help="Output directory."),
    profile: str = typer.Option("gm2_safe", "--profile", help="Target Pa5X profile: gm2_safe|musikant|international."),
    guitar_mode: Literal["realized", "guitar_mode2"] = typer.Option("realized", "--guitar-mode", help="SFF-GE Guitar mode."),
    megavoice_noise: Literal["strip", "rx_remap"] = typer.Option("strip", "--megavoice-noise", help="MegaVoice >=96 noise handling."),
    split_elements: bool = typer.Option(False, "--split-elements", help="Also emit OS v1.5 individual element .mid files."),
    calibration: Path | None = typer.Option(None, "--calibration", exists=True, readable=True, help="Optional calibration.yaml."),
    create_zip: bool = typer.Option(False, "--zip", help="Also bundle all outputs into a .zip archive."),
) -> None:
    """Convert a Yamaha SFF1/SFF2 style into Korg Pa5X OS v1.5+ Import SMF + Conversion Guide."""
    opts = ConversionOptions(
        profile=profile,
        guitar_mode=guitar_mode,
        megavoice_noise=megavoice_noise,
        split_elements=split_elements,
        calibration_path=calibration,
        create_zip=create_zip,
    )
    res = convert_style_file(file, out_dir=out_dir, options=opts)

    status = "[bold green]VALID[/bold green]" if res.validation.valid else "[bold red]INVALID[/bold red]"
    console.print(f"Converted [bold]{res.ir.name}[/bold] -> {res.smf_path} ({status})")
    console.print(f"Manifest JSON : {res.manifest_json_path}")
    console.print(f"HTML Guide    : {res.guide_html_path}")
    if res.zip_path:
        console.print(f"ZIP Bundle    : {res.zip_path}")
    if not res.validation.valid:
        for err in res.validation.errors:
            console.print(f"[red]ERROR:[/red] {err}")
        raise typer.Exit(code=1)


@app.command()
def batch(
    input_dir: Path = typer.Argument(..., exists=True, file_okay=False, help="Root folder containing Yamaha styles."),
    out_dir: Path = typer.Option(..., "-o", "--out-dir", help="Output directory."),
    profile: str = typer.Option("gm2_safe", "--profile", help="Target Pa5X profile."),
    guitar_mode: Literal["realized", "guitar_mode2"] = typer.Option("realized", "--guitar-mode"),
    megavoice_noise: Literal["strip", "rx_remap"] = typer.Option("strip", "--megavoice-noise"),
    split_elements: bool = typer.Option(False, "--split-elements"),
    calibration: Path | None = typer.Option(None, "--calibration", exists=True, readable=True),
    create_zip: bool = typer.Option(False, "--zip"),
    workers: int = typer.Option(4, "--workers", min=1, max=16, help="Parallel worker threads."),
) -> None:
    """Recursively convert all Yamaha style files in a folder with aggregate JSON/CSV reports."""
    style_files = sorted(
        p for p in input_dir.rglob("*") if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    if not style_files:
        console.print(f"[yellow]No supported style files found in {input_dir}[/yellow]")
        raise typer.Exit(code=0)

    def _convert_one(src: Path) -> dict[str, Any]:
        rel = src.relative_to(input_dir)
        target_dir = out_dir / rel.parent / src.stem
        try:
            res = convert_style_file(
                src,
                out_dir=target_dir,
                options=ConversionOptions(
                    profile=profile,
                    guitar_mode=guitar_mode,
                    megavoice_noise=megavoice_noise,
                    split_elements=split_elements,
                    calibration_path=calibration,
                    create_zip=create_zip,
                ),
            )
            return {
                "source": str(rel),
                "status": "ok" if res.validation.valid else "validation_failed",
                "sff_format": res.ir.sff_format,
                "markers": len(res.validation.markers),
                "overrun_bytes": res.ir.mtrk_overrun_bytes,
                "diagnostics": len(res.ir.diagnostics),
                "error": "; ".join(res.validation.errors),
            }
        except Exception as exc:
            return {
                "source": str(rel),
                "status": "error",
                "sff_format": "",
                "markers": 0,
                "overrun_bytes": 0,
                "diagnostics": 0,
                "error": str(exc),
            }

    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_convert_one, f) for f in style_files]
        for fut in as_completed(futs):
            results.append(fut.result())

    results.sort(key=lambda r: r["source"])
    json_report = out_dir / "batch_report.json"
    json_report.write_text(json.dumps(results, indent=2), encoding="utf-8")

    csv_report = out_dir / "batch_report.csv"
    with csv_report.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=["source", "status", "sff_format", "markers", "overrun_bytes", "diagnostics", "error"],
        )
        writer.writeheader()
        writer.writerows(results)

    ok_count = sum(1 for r in results if r["status"] == "ok")
    console.print(f"Batch complete: {ok_count}/{len(results)} succeeded. Reports: {json_report}, {csv_report}")


@app.command()
def calibrate(
    pa5x_smf: Path = typer.Argument(..., exists=True, readable=True, help="SMF exported from your Korg Pa5X."),
    out_yaml: Path = typer.Option(Path("calibration.yaml"), "-o", "--output", help="Output calibration YAML path."),
) -> None:
    """Inspect a user's Pa5X-exported SMF to lock OS-exact markers, PPQN, and Chords Track format."""
    cal = calibrate_from_pa5x_smf(pa5x_smf, out_yaml=out_yaml)
    console.print(f"[green]Calibration written to {out_yaml}[/green]")
    console.print(f"PPQN: {cal['ppqn']} | Markers: {', '.join(cal['allowed_markers']) or 'None'}")


@app.command()
def validate(
    smf_file: Path = typer.Argument(..., exists=True, readable=True, help="Converted Pa5X .mid file to validate."),
    calibration: Path | None = typer.Option(None, "--calibration", exists=True, readable=True),
) -> None:
    """Validate a converted .mid file against strict Korg Pa5X Import SMF rules."""
    cal = load_calibration_file(calibration)
    rep = validate_pa5x_smf(smf_file, calibration=cal)
    if rep.valid:
        console.print(
            f"[bold green]PASS[/bold green] {smf_file.name} | SMF{rep.format_type} | {rep.ppqn} PPQN | "
            f"{len(rep.markers)} markers ({', '.join(rep.markers)})"
        )
        return
    console.print(f"[bold red]FAIL[/bold red] {smf_file.name}:")
    for err in rep.errors:
        console.print(f"  - [red]{err}[/red]")
    raise typer.Exit(code=1)


@app.command()
def preview(
    smf_file: Path = typer.Argument(..., exists=True, readable=True, help="Converted Pa5X .mid file."),
    section: str = typer.Option("v1cv1", "--section", help="Lowercase CV marker to render."),
    sf2: Path = typer.Option(..., "--sf2", help="Path to GM2/Pa5X SoundFont (.sf2)."),
    out_wav: Path = typer.Option(..., "-o", "--output", help="Output WAV path."),
) -> None:
    """Render an optional WAV audio preview via Linux `fluidsynth`."""
    try:
        out_p = render_preview_wav(smf_file, section=section, soundfont_path=sf2, out_wav=out_wav)
        console.print(f"[green]Rendered WAV preview:[/green] {out_p}")
    except (PreviewUnavailableError, ValueError, RuntimeError) as exc:
        console.print(f"[yellow]Preview unavailable:[/yellow] {exc}")
        raise typer.Exit(code=1) from None


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", "--host", help="Bind host."),
    port: int = typer.Option(8000, "--port", help="Bind port."),
) -> None:
    """Launch the local yam2pa5x FastAPI Web Interface."""
    import uvicorn

    console.print(f"Starting yam2pa5x Web UI at [bold cyan]http://{host}:{port}[/bold cyan]")
    uvicorn.run("yam2pa5x.web.app:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    app()
