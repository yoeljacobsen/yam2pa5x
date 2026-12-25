"""FastAPI backend for yam2pa5x local Web Interface."""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from yam2pa5x import __version__
from yam2pa5x.codecs.sff2_parser import parse_sff_bytes
from yam2pa5x.data_loader import list_pa5x_profiles, load_pa5x_profile
from yam2pa5x.pipeline import ConversionOptions, convert_style_bytes, run_transformers
from yam2pa5x.preview import (
    PreviewUnavailableError,
    is_fluidsynth_available,
    render_preview_wav,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"


class ChannelOverrideModel(BaseModel):
    msb: int = Field(ge=0, le=127)
    lsb: int = Field(ge=0, le=127)
    pc: int = Field(ge=0, le=127)
    name: str = ""


class ConvertRequestModel(BaseModel):
    session_token: str
    profile: str = "gm2_safe"
    guitar_mode: Literal["realized", "guitar_mode2"] = "realized"
    megavoice_noise: Literal["strip", "rx_remap"] = "strip"
    split_elements: bool = False
    channel_overrides: dict[str, ChannelOverrideModel] = Field(default_factory=dict)


class PreviewRequestModel(BaseModel):
    bundle_id: str
    section: str = "v1cv1"


def create_app() -> FastAPI:
    web_app = FastAPI(
        title="yam2pa5x",
        version=__version__,
        description="Yamaha SFF1/SFF2 to Korg Pa5X (OS v1.5+) Style Converter",
    )

    # Bounded in-memory session & output bundle stores (local single-user tool)
    sessions: dict[str, tuple[str, bytes]] = {}
    bundles: dict[str, dict[str, Path]] = {}

    if STATIC_DIR.is_dir():
        web_app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @web_app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        index_html = STATIC_DIR / "index.html"
        if not index_html.is_file():
            return HTMLResponse("<h1>yam2pa5x Web UI</h1>")
        return HTMLResponse(index_html.read_text(encoding="utf-8"))

    @web_app.get("/api/profiles")
    async def get_profiles() -> JSONResponse:
        profile_names = list_pa5x_profiles()
        profiles_payload: dict[str, Any] = {}
        for name in profile_names:
            pdata = load_pa5x_profile(name)
            profiles_payload[name] = {
                "name": name,
                "description": pdata.get("description", ""),
                "catalog": pdata.get("catalog", []),
            }
        sf2_env = os.environ.get("YAM2PA5X_SOUNDFONT", "").strip()
        preview_ready = is_fluidsynth_available() and bool(sf2_env) and Path(sf2_env).is_file()
        return JSONResponse(
            {
                "version": __version__,
                "profiles": profiles_payload,
                "preview_enabled": preview_ready,
            }
        )

    @web_app.post("/api/inspect")
    async def inspect_style(
        file: UploadFile = File(...),
        profile: str = Form("gm2_safe"),
    ) -> JSONResponse:
        raw = await file.read()
        if not raw:
            raise HTTPException(status_code=400, detail="Uploaded file is empty.")
        filename = file.filename or "uploaded.sty"
        stem = Path(filename).stem

        try:
            ir = parse_sff_bytes(raw, name=stem, source_path=filename)
            run_transformers(ir, ConversionOptions(profile=profile))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Failed to parse style: {exc}") from exc

        token = uuid.uuid4().hex
        if len(sessions) >= 32:
            sessions.pop(next(iter(sessions)))
        sessions[token] = (stem, raw)

        # Collect representative voice per Korg channel (9..16) across sections
        channel_voices: dict[int, dict[str, Any]] = {}
        for sec in ir.sections:
            for cv in sec.chord_variations:
                for ch, trk in cv.tracks.items():
                    if ch not in channel_voices:
                        channel_voices[ch] = {
                            "korg_channel": ch,
                            "track_type": trk.pa5x_params.track_type,
                            "name": trk.name,
                            "source_voice": trk.source_voice.model_dump(),
                            "target_voice": trk.target_voice.model_dump(),
                        }

        return JSONResponse(
            {
                "session_token": token,
                "style_name": ir.name,
                "sff_format": ir.sff_format,
                "source_ppqn": ir.source_ppqn,
                "target_ppqn": ir.target_ppqn,
                "tempo_bpm": ir.tempo_bpm,
                "time_signature": f"{ir.time_signature.numerator}/{ir.time_signature.denominator}",
                "chunks_present": ir.chunks_present,
                "mtrk_overrun_bytes": ir.mtrk_overrun_bytes,
                "audio_style": ir.audio_style.model_dump(),
                "sections": [
                    {
                        "name": s.name,
                        "korg_element": s.korg_element,
                        "markers": [cv.marker_name for cv in s.chord_variations],
                    }
                    for s in ir.sections
                ],
                "channels": [channel_voices[ch] for ch in sorted(channel_voices.keys())],
                "ots_count": len(ir.ots_slots),
                "diagnostics": [d.model_dump() for d in ir.diagnostics],
            }
        )

    @web_app.post("/api/convert")
    async def convert_style_api(req: ConvertRequestModel) -> JSONResponse:
        if req.session_token not in sessions:
            raise HTTPException(status_code=404, detail="Session expired or not found. Please re-upload style.")
        stem, raw = sessions[req.session_token]

        overrides: dict[int, dict[str, int | str]] = {}
        for ch_str, ov in req.channel_overrides.items():
            try:
                ch_int = int(ch_str)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"Invalid channel key: {ch_str}") from exc
            overrides[ch_int] = {
                "msb": ov.msb,
                "lsb": ov.lsb,
                "pc": ov.pc,
                "name": ov.name or f"Custom {ov.msb}:{ov.lsb}:{ov.pc}",
            }

        bundle_id = uuid.uuid4().hex
        work_dir = Path(tempfile.mkdtemp(prefix=f"yam2pa5x_{bundle_id[:8]}_"))
        res = convert_style_bytes(
            raw,
            name=stem,
            out_dir=work_dir,
            options=ConversionOptions(
                profile=req.profile,
                guitar_mode=req.guitar_mode,
                megavoice_noise=req.megavoice_noise,
                split_elements=req.split_elements,
                channel_overrides=overrides,
                create_zip=True,
            ),
        )
        assert res.zip_path is not None
        if len(bundles) >= 32:
            bundles.pop(next(iter(bundles)))
        bundles[bundle_id] = {
            "zip": res.zip_path,
            "smf": res.smf_path,
            "work_dir": work_dir,
        }

        return JSONResponse(
            {
                "bundle_id": bundle_id,
                "download_url": f"/api/download/{bundle_id}",
                "validation": res.validation.to_dict(),
                "manifest": res.manifest,
                "guide_html": res.guide_html,
            }
        )

    @web_app.get("/api/download/{bundle_id}")
    async def download_bundle(bundle_id: str) -> FileResponse:
        if bundle_id not in bundles:
            raise HTTPException(status_code=404, detail="Bundle not found.")
        zip_path = bundles[bundle_id]["zip"]
        if not zip_path.is_file():
            raise HTTPException(status_code=404, detail="ZIP archive missing.")
        return FileResponse(
            path=str(zip_path),
            media_type="application/zip",
            filename=zip_path.name,
        )

    @web_app.post("/api/preview")
    async def preview_audio(req: PreviewRequestModel) -> Response:
        sf2_env = os.environ.get("YAM2PA5X_SOUNDFONT", "").strip()
        if not sf2_env or not Path(sf2_env).is_file():
            raise HTTPException(
                status_code=503,
                detail="Audio preview disabled: YAM2PA5X_SOUNDFONT is not set to a valid .sf2 file.",
            )
        if req.bundle_id not in bundles:
            raise HTTPException(status_code=404, detail="Bundle not found.")
        smf_path = bundles[req.bundle_id]["smf"]
        work_dir = bundles[req.bundle_id]["work_dir"]
        wav_path = work_dir / f"preview_{req.section}.wav"
        try:
            render_preview_wav(smf_path, section=req.section, soundfont_path=sf2_env, out_wav=wav_path)
        except PreviewUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return Response(content=wav_path.read_bytes(), media_type="audio/wav")

    # Also support direct multipart upload conversion on /api/convert-upload for API callers
    @web_app.post("/api/convert-upload")
    async def convert_upload(
        file: UploadFile = File(...),
        options: str = Form("{}"),
    ) -> JSONResponse:
        raw = await file.read()
        if not raw:
            raise HTTPException(status_code=400, detail="Uploaded file is empty.")
        stem = Path(file.filename or "uploaded.sty").stem
        opts_dict = json.loads(options) if options else {}
        bundle_id = uuid.uuid4().hex
        work_dir = Path(tempfile.mkdtemp(prefix=f"yam2pa5x_{bundle_id[:8]}_"))
        res = convert_style_bytes(
            raw,
            name=stem,
            out_dir=work_dir,
            options=ConversionOptions(
                profile=str(opts_dict.get("profile", "gm2_safe")),
                guitar_mode=opts_dict.get("guitar_mode", "realized"),
                megavoice_noise=opts_dict.get("megavoice_noise", "strip"),
                split_elements=bool(opts_dict.get("split_elements", False)),
                create_zip=True,
            ),
        )
        assert res.zip_path is not None
        bundles[bundle_id] = {"zip": res.zip_path, "smf": res.smf_path, "work_dir": work_dir}
        return JSONResponse(
            {
                "bundle_id": bundle_id,
                "download_url": f"/api/download/{bundle_id}",
                "validation": res.validation.to_dict(),
                "manifest": res.manifest,
                "guide_html": res.guide_html,
            }
        )

    return web_app


app = create_app()
