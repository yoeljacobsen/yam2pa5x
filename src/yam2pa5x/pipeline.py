"""End-to-end Yamaha SFF1/SFF2 -> Korg Pa5X conversion pipeline."""

from __future__ import annotations

import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from yam2pa5x.codecs.sff2_parser import parse_sff_bytes, parse_sff_file
from yam2pa5x.emitters.manifest import Pa5xManifestEmitter
from yam2pa5x.emitters.pa5x_smf import Pa5xSmfEmitter
from yam2pa5x.models.ir import ArrangerStyleIR
from yam2pa5x.transformers import (
    deconstruct_megavoices,
    map_casm_to_pa5x,
    normalize_ir,
    remap_voices,
    rescue_drum_keymaps,
    transform_sff_ge_guitar,
)
from yam2pa5x.validator import ValidationReport, load_calibration_file, validate_pa5x_smf


@dataclass
class ConversionOptions:
    """User-configurable options for the conversion pipeline."""

    profile: str = "gm2_safe"
    guitar_mode: Literal["realized", "guitar_mode2"] = "realized"
    megavoice_noise: Literal["strip", "rx_remap"] = "strip"
    megavoice_dead_mute: Literal["ghost_short", "drop"] = "ghost_short"
    split_elements: bool = False
    calibration_path: Path | None = None
    calibration: dict[str, Any] = field(default_factory=dict)
    channel_overrides: dict[int, dict[str, int | str]] = field(default_factory=dict)
    create_zip: bool = False


@dataclass
class ConversionResult:
    """Full output of a conversion run."""

    ir: ArrangerStyleIR
    smf_path: Path
    manifest_json_path: Path
    guide_html_path: Path
    guide_html: str
    manifest: dict[str, Any]
    validation: ValidationReport
    files: list[Path] = field(default_factory=list)
    zip_path: Path | None = None


def run_transformers(ir: ArrangerStyleIR, options: ConversionOptions) -> ArrangerStyleIR:
    """Execute the ordered chain of musical transformers on a parsed IR."""
    cal = options.calibration or load_calibration_file(options.calibration_path)
    normalize_ir(ir, calibration=cal)
    transform_sff_ge_guitar(ir, mode=options.guitar_mode)
    deconstruct_megavoices(
        ir,
        noise_mode=options.megavoice_noise,
        dead_mute_mode=options.megavoice_dead_mute,
    )
    rescue_drum_keymaps(ir)
    remap_voices(ir, profile=options.profile, channel_overrides=options.channel_overrides)
    map_casm_to_pa5x(ir)
    return ir


def convert_style_bytes(
    data: bytes,
    *,
    name: str,
    out_dir: str | Path,
    options: ConversionOptions | None = None,
    source_path: str | None = None,
) -> ConversionResult:
    """Convert raw Yamaha `.sty` bytes into a validated Pa5X output bundle."""
    opts = options or ConversionOptions()
    cal = opts.calibration or load_calibration_file(opts.calibration_path)
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    ir = parse_sff_bytes(data, name=name, source_path=source_path)
    run_transformers(ir, opts)

    smf_emitter = Pa5xSmfEmitter()
    smf_res = smf_emitter.emit(
        ir,
        out_path,
        split_elements=opts.split_elements,
        calibration=cal,
    )
    assert smf_res.primary_file is not None

    manifest_emitter = Pa5xManifestEmitter()
    man_res = manifest_emitter.emit(ir, out_path, profile=opts.profile)
    assert man_res.primary_file is not None

    validation = validate_pa5x_smf(smf_res.primary_file, calibration=cal)

    all_files = list(smf_res.files) + list(man_res.files)
    zip_path: Path | None = None
    if opts.create_zip:
        zip_path = out_path / f"{smf_res.primary_file.stem}_pa5x.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for f in all_files:
                zf.write(f, arcname=str(f.relative_to(out_path)))

    return ConversionResult(
        ir=ir,
        smf_path=smf_res.primary_file,
        manifest_json_path=man_res.files[0],
        guide_html_path=man_res.files[1],
        guide_html=str(man_res.metadata["html"]),
        manifest=dict(man_res.metadata["manifest"]),
        validation=validation,
        files=all_files,
        zip_path=zip_path,
    )


def convert_style_file(
    input_path: str | Path,
    *,
    out_dir: str | Path,
    options: ConversionOptions | None = None,
) -> ConversionResult:
    """Convert a Yamaha style file on disk into a validated Pa5X output bundle."""
    p = Path(input_path)
    # Validate extension via parse_sff_file helper
    ir = parse_sff_file(p)
    opts = options or ConversionOptions()
    cal = opts.calibration or load_calibration_file(opts.calibration_path)
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    run_transformers(ir, opts)

    smf_res = Pa5xSmfEmitter().emit(
        ir,
        out_path,
        split_elements=opts.split_elements,
        calibration=cal,
    )
    assert smf_res.primary_file is not None

    man_res = Pa5xManifestEmitter().emit(ir, out_path, profile=opts.profile)
    assert man_res.primary_file is not None

    validation = validate_pa5x_smf(smf_res.primary_file, calibration=cal)
    all_files = list(smf_res.files) + list(man_res.files)
    zip_path: Path | None = None
    if opts.create_zip:
        zip_path = out_path / f"{smf_res.primary_file.stem}_pa5x.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for f in all_files:
                zf.write(f, arcname=str(f.relative_to(out_path)))

    return ConversionResult(
        ir=ir,
        smf_path=smf_res.primary_file,
        manifest_json_path=man_res.files[0],
        guide_html_path=man_res.files[1],
        guide_html=str(man_res.metadata["html"]),
        manifest=dict(man_res.metadata["manifest"]),
        validation=validation,
        files=all_files,
        zip_path=zip_path,
    )
