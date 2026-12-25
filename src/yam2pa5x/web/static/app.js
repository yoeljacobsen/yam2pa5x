const state = {
  profiles: {},
  previewEnabled: false,
  sessionToken: null,
  bundleId: null,
  inspectData: null,
};

const $ = (sel) => document.querySelector(sel);

async function init() {
  const res = await fetch("/api/profiles");
  const data = await res.json();
  state.profiles = data.profiles || {};
  state.previewEnabled = Boolean(data.preview_enabled);
  $("#version-badge").textContent = `v${data.version}`;

  const profSel = $("#opt-profile");
  profSel.innerHTML = "";
  for (const [key, p] of Object.entries(state.profiles)) {
    const opt = document.createElement("option");
    opt.value = key;
    opt.textContent = `${key} — ${p.description}`;
    profSel.appendChild(opt);
  }
  bindEvents();
}

function bindEvents() {
  const dropzone = $("#dropzone");
  const fileInput = $("#file-input");

  dropzone.addEventListener("click", () => fileInput.click());
  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
  dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
    if (e.dataTransfer.files.length) uploadAndInspect(e.dataTransfer.files[0]);
  });
  fileInput.addEventListener("change", () => {
    if (fileInput.files.length) uploadAndInspect(fileInput.files[0]);
  });

  $("#opt-profile").addEventListener("change", () => {
    if (state.inspectData) renderVoiceTable(state.inspectData.channels);
  });

  $("#btn-convert").addEventListener("click", runConvert);
  $("#btn-preview").addEventListener("click", runPreview);
}

function setStatus(msg) {
  const bar = $("#status-bar");
  bar.textContent = msg;
  bar.classList.remove("hidden");
}

async function uploadAndInspect(file) {
  setStatus(`Inspecting ${file.name}...`);
  const fd = new FormData();
  fd.append("file", file);
  fd.append("profile", $("#opt-profile").value || "gm2_safe");

  const res = await fetch("/api/inspect", { method: "POST", body: fd });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    setStatus(`Error: ${err.detail}`);
    return;
  }
  const data = await res.json();
  state.sessionToken = data.session_token;
  state.inspectData = data;
  setStatus(`Loaded ${data.style_name} (${data.sff_format}, ${data.source_ppqn} PPQN).`);
  renderInspection(data);
}

function renderInspection(data) {
  $("#inspect-card").classList.remove("hidden");
  $("#result-card").classList.add("hidden");

  const meta = $("#meta-grid");
  meta.innerHTML = [
    ["Style Name", data.style_name],
    ["Format", `${data.sff_format} (${data.source_ppqn} PPQN)`],
    ["Tempo / Meter", `${data.tempo_bpm} BPM · ${data.time_signature}`],
    ["MTrk Overrun", `${data.mtrk_overrun_bytes} B`],
    ["OTS Slots", String(data.ots_count)],
    ["Audio Style", data.audio_style.present ? "YES (Manual Time Slice)" : "No"],
  ]
    .map(([k, v]) => `<div class="meta-item"><span>${k}</span><strong>${v}</strong></div>`)
    .join("");

  renderVoiceTable(data.channels);

  const diagList = $("#diag-list");
  diagList.innerHTML = data.diagnostics
    .map((d) => `<li class="${d.level}"><strong>[${d.code}]</strong> ${d.message}</li>`)
    .join("");
}

function renderVoiceTable(channels) {
  const tbody = $("#voice-table tbody");
  const profKey = $("#opt-profile").value || "gm2_safe";
  const catalog = (state.profiles[profKey] && state.profiles[profKey].catalog) || [];

  tbody.innerHTML = "";
  for (const ch of channels) {
    const tr = document.createElement("tr");
    tr.dataset.channel = String(ch.korg_channel);

    const presetOptions = [
      `<option value="">— Auto (${ch.target_voice.name}) —</option>`,
      ...catalog.map(
        (c) => `<option value="${c.msb}:${c.lsb}:${c.pc}:${c.name}">${c.name} (${c.msb}:${c.lsb}:${c.pc})</option>`
      ),
    ].join("");

    tr.innerHTML = `
      <td><strong>Ch ${ch.korg_channel}</strong></td>
      <td>${ch.track_type}</td>
      <td>${ch.source_voice.name} <small>(${ch.source_voice.msb}:${ch.source_voice.lsb}:${ch.source_voice.pc})</small></td>
      <td><select class="preset-sel">${presetOptions}</select></td>
      <td><input type="number" class="in-msb" min="0" max="127" value="${ch.target_voice.msb}" /></td>
      <td><input type="number" class="in-lsb" min="0" max="127" value="${ch.target_voice.lsb}" /></td>
      <td><input type="number" class="in-pc" min="0" max="127" value="${ch.target_voice.pc}" /></td>
    `;

    tr.querySelector(".preset-sel").addEventListener("change", (e) => {
      const val = e.target.value;
      if (!val) return;
      const [msb, lsb, pc] = val.split(":");
      tr.querySelector(".in-msb").value = msb;
      tr.querySelector(".in-lsb").value = lsb;
      tr.querySelector(".in-pc").value = pc;
    });

    tbody.appendChild(tr);
  }
}

async function runConvert() {
  if (!state.sessionToken) return;
  const overrides = {};
  for (const tr of document.querySelectorAll("#voice-table tbody tr")) {
    const ch = tr.dataset.channel;
    const msb = Number(tr.querySelector(".in-msb").value);
    const lsb = Number(tr.querySelector(".in-lsb").value);
    const pc = Number(tr.querySelector(".in-pc").value);
    overrides[ch] = { msb, lsb, pc, name: `Pa5X ${msb}:${lsb}:${pc}` };
  }

  const payload = {
    session_token: state.sessionToken,
    profile: $("#opt-profile").value || "gm2_safe",
    guitar_mode: $("#opt-guitar").value,
    megavoice_noise: $("#opt-megavoice").value,
    split_elements: $("#opt-split").checked,
    channel_overrides: overrides,
  };

  setStatus("Converting style...");
  const res = await fetch("/api/convert", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    setStatus(`Conversion error: ${err.detail}`);
    return;
  }

  const data = await res.json();
  state.bundleId = data.bundle_id;
  setStatus("Conversion complete.");

  $("#result-card").classList.remove("hidden");
  const pill = $("#validation-pill");
  pill.textContent = data.validation.valid
    ? `VALID · ${data.validation.markers.length} CVs · ${data.validation.ppqn} PPQN`
    : `INVALID (${data.validation.errors.length} errors)`;
  pill.className = `pill ${data.validation.valid ? "ok" : "err"}`;

  $("#btn-download").href = data.download_url;
  $("#guide-frame").srcdoc = data.guide_html;

  if (state.previewEnabled && data.validation.markers.length) {
    const pbox = $("#preview-box");
    pbox.classList.remove("hidden");
    const psel = $("#preview-section");
    psel.innerHTML = data.validation.markers.map((m) => `<option value="${m}">${m}</option>`).join("");
  }
}

async function runPreview() {
  if (!state.bundleId) return;
  const sec = $("#preview-section").value || "v1cv1";
  const res = await fetch("/api/preview", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ bundle_id: state.bundleId, section: sec }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    setStatus(`Preview error: ${err.detail}`);
    return;
  }
  const blob = await res.blob();
  const audio = $("#preview-audio");
  audio.src = URL.createObjectURL(blob);
  audio.classList.remove("hidden");
  audio.play();
}

init();
