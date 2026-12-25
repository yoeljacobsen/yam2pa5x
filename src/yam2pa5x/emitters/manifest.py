"""Pa5X Manifest & self-contained HTML Conversion Guide emitter."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any

from yam2pa5x.emitters.base import EmissionResult, TargetEmitter
from yam2pa5x.models.ir import ArrangerStyleIR


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name.strip()).strip("_")
    return cleaned or "converted_style"


def build_manifest_dict(ir: ArrangerStyleIR, *, profile: str = "gm2_safe") -> dict[str, Any]:
    """Build a structured JSON-serializable manifest dictionary from the transformed IR."""
    sections_summary: list[dict[str, Any]] = []
    for sec in ir.sections:
        cvs_list: list[dict[str, Any]] = []
        for cv in sec.chord_variations:
            tracks_list: list[dict[str, Any]] = []
            for ch in sorted(cv.tracks.keys()):
                t = cv.tracks[ch]
                tracks_list.append(
                    {
                        "korg_channel": ch,
                        "yamaha_source_channel": t.source_channel,
                        "name": t.name,
                        "note_count": len(t.notes),
                        "source_voice": t.source_voice.model_dump(),
                        "target_voice": t.target_voice.model_dump(),
                        "mixer": {
                            "volume": t.volume,
                            "pan": t.pan,
                            "expression": t.expression,
                            "reverb_send": t.reverb_send,
                            "chorus_send": t.chorus_send,
                        },
                        "pa5x_style_edit": t.pa5x_params.model_dump(),
                    }
                )
            cvs_list.append(
                {
                    "cv_index": cv.cv_index,
                    "marker": cv.marker_name,
                    "chord_category": cv.chord_category,
                    "length_ticks": cv.length_ticks,
                    "time_signature": f"{cv.time_signature.numerator}/{cv.time_signature.denominator}",
                    "tracks": tracks_list,
                }
            )
        sections_summary.append(
            {
                "yamaha_section": sec.name,
                "korg_element": sec.korg_element,
                "chord_variations": cvs_list,
            }
        )

    ots_summary: list[dict[str, Any]] = []
    for slot in ir.ots_slots:
        ots_summary.append(
            {
                "keyboard_set": slot.slot_index,
                "parts": [
                    {
                        "part": p.part_name,
                        "enabled": p.enabled,
                        "octave": p.octave,
                        "volume": p.volume,
                        "dsp_on": p.dsp_on,
                        "yamaha_voice": f"{p.source_voice.msb}:{p.source_voice.lsb}:{p.source_voice.pc} ({p.source_voice.name})",
                        "pa5x_voice": f"{p.target_voice.msb}:{p.target_voice.lsb}:{p.target_voice.pc} ({p.target_voice.name})",
                    }
                    for p in slot.parts
                ],
            }
        )

    return {
        "style_name": ir.name,
        "sff_format": ir.sff_format,
        "source_ppqn": ir.source_ppqn,
        "target_ppqn": ir.target_ppqn,
        "tempo_bpm": ir.tempo_bpm,
        "time_signature": f"{ir.time_signature.numerator}/{ir.time_signature.denominator}",
        "profile": profile,
        "chunks_present": ir.chunks_present,
        "mtrk_overrun_bytes": ir.mtrk_overrun_bytes,
        "audio_style": ir.audio_style.model_dump(),
        "mdb_records": [r.model_dump() for r in ir.mdb_records],
        "sections": sections_summary,
        "keyboard_sets": ots_summary,
        "diagnostics": [d.model_dump() for d in ir.diagnostics],
    }


def render_conversion_guide_html(manifest: dict[str, Any]) -> str:
    """Render a self-contained HTML5 Pa5X Conversion Guide."""
    esc = html.escape
    style_name = esc(str(manifest["style_name"]))

    # Build Style Edit parameter rows
    track_rows: list[str] = []
    for sec in manifest["sections"]:
        for cv in sec["chord_variations"]:
            for trk in cv["tracks"]:
                p = trk["pa5x_style_edit"]
                sv = trk["source_voice"]
                tv = trk["target_voice"]
                capo = str(p["guitar_capo"]) if p["guitar_capo"] is not None else "—"
                track_rows.append(
                    f"<tr>"
                    f"<td><code>{esc(cv['marker'])}</code></td>"
                    f"<td>Ch {trk['korg_channel']} ({esc(p['track_type'])})</td>"
                    f"<td>{esc(sv['name'])} <small>({sv['msb']}:{sv['lsb']}:{sv['pc']})</small></td>"
                    f"<td><strong>{esc(tv['name'])}</strong> <small>({tv['msb']}:{tv['lsb']}:{tv['pc']})</small></td>"
                    f"<td>{esc(p['ntt_type'])} / {esc(p['ntt_table'])}</td>"
                    f"<td>{p['wrap_around']}</td>"
                    f"<td>{p['sound_range_low']}–{p['sound_range_high']}</td>"
                    f"<td>{esc(p['trigger_mode'])}</td>"
                    f"<td>{esc(capo)}</td>"
                    f"</tr>"
                )

    ots_rows: list[str] = []
    for ks in manifest["keyboard_sets"]:
        for part in ks["parts"]:
            state = "ON" if part["enabled"] else "off"
            ots_rows.append(
                f"<tr>"
                f"<td>KBD Set {ks['keyboard_set']}</td>"
                f"<td>{esc(part['part'])}</td>"
                f"<td>{state}</td>"
                f"<td>{part['octave']:+d}</td>"
                f"<td>{part['volume']}</td>"
                f"<td>{esc(part['yamaha_voice'])}</td>"
                f"<td><strong>{esc(part['pa5x_voice'])}</strong></td>"
                f"</tr>"
            )

    diag_rows: list[str] = []
    for d in manifest["diagnostics"]:
        lvl = esc(str(d["level"]))
        diag_rows.append(
            f"<tr class='lvl-{lvl}'>"
            f"<td><span class='badge badge-{lvl}'>{lvl.upper()}</span></td>"
            f"<td><code>{esc(str(d['code']))}</code></td>"
            f"<td>{esc(str(d.get('section') or '—'))}</td>"
            f"<td>{esc(str(d['message']))}</td>"
            f"</tr>"
        )

    audio_banner = ""
    if manifest["audio_style"]["present"]:
        audio_banner = (
            "<div class='alert-warn'><strong>Audio Style Detected:</strong> "
            "Yamaha AASM/AFil audio tracks cannot be imported via SMF. "
            f"Verified WAV files ({manifest['audio_style']['valid_wav_count']}) have been exported to "
            "<code>audio_extracted/</code> for manual Pa5X Time Slice import.</div>"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Pa5X Conversion Guide — {style_name}</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; margin: 2rem auto; max-width: 1120px; padding: 0 1rem; color: #1b222c; background: #f8fafc; }}
  h1, h2 {{ color: #0f172a; }}
  .meta {{ display: flex; flex-wrap: wrap; gap: 1rem; background: #fff; padding: 1rem; border-radius: 8px; border: 1px solid #e2e8f0; margin-bottom: 1.5rem; }}
  .meta div {{ min-width: 140px; }}
  .meta span {{ display: block; font-size: 0.78rem; color: #64748b; text-transform: uppercase; }}
  .alert-warn {{ background: #fffbeb; border-left: 4px solid #d97706; padding: 0.9rem 1rem; margin-bottom: 1.5rem; border-radius: 4px; }}
  table {{ width: 100%; border-collapse: collapse; background: #fff; margin-bottom: 1.8rem; font-size: 0.9rem; border: 1px solid #e2e8f0; }}
  th, td {{ padding: 0.55rem 0.7rem; border-bottom: 1px solid #e2e8f0; text-align: left; }}
  th {{ background: #f1f5f9; font-weight: 600; }}
  code {{ background: #f1f5f9; padding: 0.1rem 0.35rem; border-radius: 4px; }}
  .badge {{ padding: 0.15rem 0.45rem; border-radius: 4px; font-size: 0.75rem; font-weight: 700; }}
  .badge-info {{ background: #e0f2fe; color: #0369a1; }}
  .badge-warning {{ background: #fef3c7; color: #b45309; }}
  .badge-error {{ background: #fee2e2; color: #b91c1c; }}
  ol.steps {{ background: #fff; padding: 1.2rem 1.2rem 1.2rem 2.2rem; border: 1px solid #e2e8f0; border-radius: 8px; }}
</style>
</head>
<body>
  <h1>Korg Pa5X Conversion Guide: {style_name}</h1>
  <div class="meta">
    <div><span>Source Format</span><strong>{esc(str(manifest['sff_format']))} ({manifest['source_ppqn']} PPQN)</strong></div>
    <div><span>Target Format</span><strong>Pa5X SMF0 ({manifest['target_ppqn']} PPQN)</strong></div>
    <div><span>Tempo / Meter</span><strong>{manifest['tempo_bpm']} BPM · {esc(str(manifest['time_signature']))}</strong></div>
    <div><span>Sound Profile</span><strong>{esc(str(manifest['profile']))}</strong></div>
    <div><span>MTrk Overrun</span><strong>{manifest['mtrk_overrun_bytes']} bytes</strong></div>
  </div>
  {audio_banner}
  <h2>1. Pa5X OS v1.5+ USB Import Workflow</h2>
  <ol class="steps">
    <li>Copy <code>{esc(_safe_filename(str(manifest['style_name'])))}.mid</code> (and optional <code>elements/*.mid</code>) to a FAT32 USB drive.</li>
    <li>On Korg Pa5X, press <strong>STYLE</strong> &rarr; <strong>RECORD</strong> &rarr; <strong>New Style</strong>.</li>
    <li>Open the page menu &rarr; <strong>Import</strong> &rarr; <strong>Import SMF</strong> and select the converted <code>.mid</code> file.</li>
    <li>Verify <strong>Initialize</strong> is checked so Pa5X reads Tick-0 Bank/PC/Mixer headers and <code>EnCVn</code> markers.</li>
    <li>Apply any track-specific NTT / Wrap Around / Capo tweaks listed below, then save to a User Style bank.</li>
  </ol>

  <h2>2. Style Tracks &amp; Pa5X Style Edit Parameters</h2>
  <table>
    <thead>
      <tr><th>Marker</th><th>Korg Track</th><th>Yamaha Voice</th><th>Pa5X Voice</th><th>NTT Type / Table</th><th>Wrap</th><th>Range</th><th>Trig</th><th>Capo</th></tr>
    </thead>
    <tbody>
      {''.join(track_rows) or '<tr><td colspan="9">No tracks emitted.</td></tr>'}
    </tbody>
  </table>

  <h2>3. Yamaha OTS 1–4 &rarr; Pa5X Keyboard Sets 1–4</h2>
  <table>
    <thead>
      <tr><th>Keyboard Set</th><th>Part</th><th>Active</th><th>Oct</th><th>Vol</th><th>Yamaha Voice</th><th>Pa5X Voice</th></tr>
    </thead>
    <tbody>
      {''.join(ots_rows) or '<tr><td colspan="7">No OTSc data present in source style.</td></tr>'}
    </tbody>
  </table>

  <h2>4. Conversion Diagnostics</h2>
  <table>
    <thead>
      <tr><th>Level</th><th>Code</th><th>Section</th><th>Message</th></tr>
    </thead>
    <tbody>
      {''.join(diag_rows) or '<tr><td colspan="4">No diagnostics logged.</td></tr>'}
    </tbody>
  </table>
</body>
</html>
"""


class Pa5xManifestEmitter(TargetEmitter):
    """Emit JSON manifest and self-contained HTML Conversion Guide."""

    name = "pa5x_manifest"

    def emit(self, ir: ArrangerStyleIR, out_dir: Path, **options: Any) -> EmissionResult:
        out_dir.mkdir(parents=True, exist_ok=True)
        profile = str(options.get("profile", "gm2_safe"))
        stem = _safe_filename(ir.name)

        manifest = build_manifest_dict(ir, profile=profile)
        json_path = out_dir / f"{stem}_manifest.json"
        json_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

        html_content = render_conversion_guide_html(manifest)
        html_path = out_dir / f"{stem}_conversion_guide.html"
        html_path.write_text(html_content, encoding="utf-8")

        return EmissionResult(
            primary_file=html_path,
            files=[json_path, html_path],
            metadata={"manifest": manifest, "html": html_content},
        )
