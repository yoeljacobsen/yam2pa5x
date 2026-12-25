# yam2pa5x

**`yam2pa5x`** is an open-source Linux application (CLI + local Web Interface) that parses modern **Yamaha SFF1 / SFF2 (SFF GE)** arranger styles (targeting **Yamaha Genos2 v2.00** and **PSR-SX920**) and converts them into **Korg Pa5X (OS v1.5+)** ready outputs.

---

## Honest Architecture (Why Import SMF, Not Fabricated `.STG`)

Korg Pa5X's proprietary `.STG` / `.KST` binary style format has no public open-source specification and changed internally in Pa5X OS v1.4. Rather than guessing binary headers, `yam2pa5x` provides:

1. **Pure-Python Overrun-Safe SFF1/SFF2 Parser (`ArrangerStyleIR`)** — Does **not** rely on `mido`; recovers cleanly from real-world Yamaha `MTrk` length overruns (e.g., 67-byte overruns into `CASM`), iterates all `1..N` `CSEG` chunks, parses `Ctab` (27 B), `Ctb2` (47 B), `Cntt`, `OTSc` (including Yamaha OTS SysEx), `FNRc`/`FNRP`, and detects `AASM`/`AFil` Audio Styles.
2. **`Pa5xSmfEmitter`** — Targets Korg's officially documented **Pa5X Import SMF** workflow:
   - SMF Format 0, **384 PPQN** (exact 5:1 scaling from SFF2 1920 PPQN)
   - Strict lowercase `EnCVn` markers (`i1cv1..e3cv2`, `v1cv1..v4cv6`, `brcv1..2`, `cicv1..2`)
   - Mandatory **Channel 9 ↔ Channel 11 swap** (Yamaha Rhythm 1/Sub Ch 9 → Korg Perc Ch 11; Yamaha Bass Ch 11 → Korg Bass Ch 9)
   - Tick-0 Time Signature, Bank MSB/LSB, 0-indexed PC, Volume, Pan, Expression, Reverb, Chorus on all active Korg channels 9–16
   - Zero Yamaha XG SysEx (`F0 43 ...`) and zero hanging notes
   - Pa5X OS v1.2+ Chords Track Text Meta Events and optional **OS v1.5 `"Generic MIDI file"`** per-element `.mid` exports (`elements/*.mid`)
3. **`Pa5xManifestEmitter`** — Generates `<style>_manifest.json` and a self-contained HTML5 **Conversion Guide** detailing Pa5X Style Edit parameters (`NTT Type/Table`, `Wrap Around`, `Sound Range`, `Trigger Mode`, `Capo`) and **OTS 1–4 → Keyboard Sets 1–4** mappings.
4. **Clean-Room `TargetEmitter` Architecture** — Includes `Pa5xStgEmitterStub` and a `calibrate` command to lock OS-exact markers and PPQN from your own Pa5X-exported SMF.

---

## Linux Installation

Requires **Python 3.11+** on Linux. No Node.js or external GUI toolkit is required.

```bash
git clone https://github.com/yoeljacobsen/yam2pa5x.git
cd yam2pa5x

# Using uv (recommended) or python3 -m venv
uv venv .venv
source .venv/bin/activate
uv pip install -e ".[dev]"

# Verify CLI entry point
yam2pa5x --help
```

### Optional: Audio Preview via FluidSynth

```bash
sudo apt install fluidsynth   # Debian/Ubuntu (or your distro's package manager)
export YAM2PA5X_SOUNDFONT=/path/to/your_gm2.sf2
```

---

## CLI Usage

### Inspect a Yamaha Style
```bash
yam2pa5x inspect MyStyle.sty
yam2pa5x inspect MyStyle.sty --json
```

### Convert a Single Style
```bash
yam2pa5x convert MyStyle.sty -o ./out \
  --profile gm2_safe \
  --guitar-mode realized \
  --megavoice-noise strip \
  --split-elements \
  --zip
```

**Options:**
- `--profile`: `gm2_safe` (default, universal `MSB 121` / `MSB 120`), `musikant`, or `international`
- `--guitar-mode`: `realized` (default C Major voicing on `Acc`) or `guitar_mode2` (experimental Korg Guitar Mode 2 strum + white-key single-string mapping)
- `--megavoice-noise`: `strip` (default, drops `MIDI >= 96` fret/strum noises) or `rx_remap` (attenuated RX noise triggers)
- `--split-elements`: Also emit OS v1.5 individual element `.mid` files under `out/elements/`
- `--calibration <cal.yaml>`: Apply local OS-exact calibration
- `--zip`: Bundle all outputs into `<style>_pa5x.zip`

### Batch Convert a Folder
```bash
yam2pa5x batch ./yamaha_styles -o ./pa5x_out --profile gm2_safe --workers 4
```
Writes `batch_report.json` and `batch_report.csv` with per-file conversion and validation status.

### Calibrate Against Your Korg Pa5X
Export any factory or user style from your Pa5X as SMF, then run:
```bash
yam2pa5x calibrate pa5x_exported.mid -o calibration.yaml
yam2pa5x convert MyStyle.sty -o ./out --calibration calibration.yaml
```

### Validate a Converted SMF
```bash
yam2pa5x validate ./out/MyStyle.mid
```
Exits `0` on full Pa5X compliance and non-zero if any marker, PPQN, Tick-0 setup, XG SysEx, or hanging-note check fails.

### Render a Section WAV Preview
```bash
yam2pa5x preview ./out/MyStyle.mid --section v1cv1 --sf2 /path/to/gm2.sf2 -o v1cv1.wav
```

---

## Local Web Interface

Launch the built-in FastAPI + vanilla ES6 single-page Web UI (zero build step):

```bash
yam2pa5x serve --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000` to:
- Drag-and-drop `.sty`/`.prs`/`.sst`/`.fps`/`.aus` files
- Inspect format, `MTrk` overrun recovery, CASM sections, and diagnostics
- Select Pa5X sound profiles and override individual Korg Ch 9–16 `MSB/LSB/PC` voices interactively
- Download the validated `.zip` bundle and read the inline HTML Conversion Guide
- Optionally render section WAV previews when `YAM2PA5X_SOUNDFONT` is configured

---

## Korg Pa5X (OS v1.5+) USB Import Workflow

1. **Copy to USB:** Place `<style>.mid` (and optionally `elements/*.mid`) onto a FAT32-formatted USB drive.
2. **Create New Style:** On Korg Pa5X, press **STYLE** → **RECORD** → **New Style**.
3. **Import Full Style SMF:** Open the page menu → **Import** → **Import SMF**, select `<style>.mid`, ensure **Initialize** is enabled, and execute. Pa5X reads the Tick-0 Bank/PC/Mixer headers and maps all lowercase `EnCVn` markers automatically.
4. **OS v1.5 Per-Element Import (Optional):** If you passed `--split-elements`, you can import any individual `elements/<marker>.mid` file directly into a single Style Element / CV using Pa5X OS v1.5's *"Generic MIDI file"* import.
5. **Apply Conversion Guide Tweaks:** Open `<style>_conversion_guide.html` to review any `NTT Type/Table`, `Wrap Around`, `Guitar Capo`, and **Keyboard Sets 1–4** (from Yamaha OTS 1–4) settings.
6. **Audio Styles (`AASM`/`AFil`):** Audio tracks cannot be imported via SMF. Any verified `RIFF/WAVE` audio slices extracted to `audio_extracted/` can be imported manually via Pa5X **Sampling → Time Slice**.
7. **Save:** Write the finished style to a User Style bank on Pa5X.

---

## Development & Testing

```bash
pytest
ruff check src tests
mypy src/
```

> **Note:** Never commit copyrighted style files (`.sty`, `.prs`, `.sst`, `.fps`, `.stg`, `.kst`). All tests use synthetic binary fixtures generated in `tests/fixtures/sff2_builder.py`.
