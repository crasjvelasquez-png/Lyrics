import {
  FONT_MAP,
  DEFAULT_STYLE,
  buildDisplayGroups,
  renderOverlayFrame,
  videoCssFilter,
  drawVideoTexturesOverlay,
  FOOTAGE_KEYS,
  letterCase,
} from "/studio_engine.js";
import { confirmTap, syncRangeFill, syncAllRanges, postFormWithProgress } from "/ui.js";

const STYLE_STORAGE_KEY = "lyricStudio.lastStyle";

function loadSavedStyle() {
  try {
    const raw = localStorage.getItem(STYLE_STORAGE_KEY);
    const parsed = raw ? JSON.parse(raw) : null;
    if (!parsed || typeof parsed.style !== "object") return null;
    // Older versions quietly darkened every video (vignette 15, dim 10).
    // Footage is colored by the user now, so drop those old hidden defaults.
    const st = parsed.style;
    if (!("text_align" in st) && Number(st.texture_vignette) === 15 && Number(st.texture_dim) === 10) {
      st.texture_vignette = 0;
      st.texture_dim = 0;
    }
    return parsed;
  } catch {
    return null;
  }
}

function rememberStyle() {
  try {
    localStorage.setItem(
      STYLE_STORAGE_KEY,
      JSON.stringify({ style: state.style, presetId: state.activePresetId })
    );
  } catch {
    // Storage unavailable: the look simply resets next time.
  }
}

const initialProjectParam = new URLSearchParams(window.location.search).get("project") || "";

const state = {
  projects: [],
  projectCache: new Map(), // id -> full project payload
  selectedProjectId: initialProjectParam || "auto",
  presets: [],
  activePresetId: null,
  style: { ...DEFAULT_STYLE },
  clips: [],
  activeClipId: null,
  displayGroups: [],
  rafId: 0,
  frameCount: 0,
  pollTimer: 0,
  isExporting: false,
  uploadingCount: 0,
  trialSeed: 0,
  trialVariations: [],
  previewFrame: null,
  syncAdjustOpen: false,
  audioVersion: 0,
  showSafeZones: false,
  momentCounter: 1,
};

const el = {
  projectSelect: document.querySelector("#project-select"),
  projectMeta: document.querySelector("#project-meta"),
  btnOpenEdit: document.querySelector("#btn-open-edit"),
  btnSaveEdit: document.querySelector("#btn-save-edit"),
  btnSaveAs: document.querySelector("#btn-save-as"),
  editSaveStatus: document.querySelector("#edit-save-status"),
  saveAsForm: document.querySelector("#save-as-form"),
  saveAsName: document.querySelector("#save-as-name"),
  saveAsCancel: document.querySelector("#save-as-cancel"),
  clipCount: document.querySelector("#clip-count"),
  videoDropzone: document.querySelector("#video-dropzone"),
  videoInput: document.querySelector("#video-upload-input"),
  clipQueue: document.querySelector("#clip-queue"),

  stageBar: document.querySelector("#stage-bar"),
  stageClipName: document.querySelector("#stage-clip-name"),
  stageAudioPill: document.querySelector("#stage-audio-pill"),
  stageAudioPillText: document.querySelector("#stage-audio-pill-text"),
  btnSafeZones: document.querySelector("#btn-safe-zones"),
  stageSafeZones: document.querySelector("#stage-safe-zones"),
  stageFrameBar: document.querySelector("#stage-frame-bar"),

  clipTrimBar: document.querySelector("#clip-trim-bar"),
  trimRangeReadout: document.querySelector("#trim-range-readout"),
  trimDurBadge: document.querySelector("#trim-dur-badge"),
  btnTrimIn: document.querySelector("#btn-trim-in"),
  btnTrimOut: document.querySelector("#btn-trim-out"),
  btnTrimReset: document.querySelector("#btn-trim-reset"),
  btnSliceMoment: document.querySelector("#btn-slice-moment"),

  syncCard: document.querySelector("#sync-nudge-card"),
  syncReadout: document.querySelector("#sync-offset-readout"),
  syncStatusPill: document.querySelector("#sync-status-pill"),
  btnSyncToggle: document.querySelector("#btn-sync-toggle"),
  syncAdjustPanel: document.querySelector("#sync-adjust-panel"),
  nudgeSlider: document.querySelector("#nudge-slider"),
  nudgeMinus: document.querySelector("#nudge-minus"),
  nudgePlus: document.querySelector("#nudge-plus"),
  nudgeDelta: document.querySelector("#nudge-delta-readout"),
  nudgeReset: document.querySelector("#nudge-reset"),

  stageFrame: document.querySelector("#stage-frame"),
  stageEmpty: document.querySelector("#stage-empty"),
  stageChooseBtn: document.querySelector("#stage-choose-video"),
  stagePlayer: document.querySelector("#stage-player"),
  stageGuideLine: document.querySelector("#stage-guide-line"),
  stagePosPill: document.querySelector("#stage-pos-pill"),
  stagePlayFlash: document.querySelector("#stage-play-flash"),
  video: document.querySelector("#preview-video"),
  canvas: document.querySelector("#preview-canvas"),

  btnPlay: document.querySelector("#btn-play"),
  scrubber: document.querySelector("#video-scrubber"),
  videoTime: document.querySelector("#video-time"),
  btnMute: document.querySelector("#btn-mute"),

  tabs: document.querySelectorAll(".studio-tab"),
  tabPanels: {
    presets: document.querySelector("#tab-presets"),
    text: document.querySelector("#tab-text"),
    look: document.querySelector("#tab-look"),
    export: document.querySelector("#tab-export"),
  },

  eraKitBar: document.querySelector("#era-kit-bar"),
  eraKitTitle: document.querySelector("#era-kit-title"),
  eraKitSub: document.querySelector("#era-kit-sub"),
  btnEraClear: document.querySelector("#btn-era-clear"),
  presetsGrid: document.querySelector("#presets-grid"),
  savePresetForm: document.querySelector("#save-preset-form"),
  presetNameInput: document.querySelector("#preset-name-input"),
  btnSavePreset: document.querySelector("#btn-save-preset"),

  ctrlHookText: document.querySelector("#ctrl-hook-text"),
  hookDurationInputs: document.querySelectorAll('input[name="hook_duration"]'),
  displayModeInputs: document.querySelectorAll('input[name="display_mode"]'),
  densityLinesWrap: document.querySelector("#density-lines-wrap"),
  densityWordsWrap: document.querySelector("#density-words-wrap"),
  ctrlLinesVisible: document.querySelector("#ctrl-lines-visible"),
  valLinesVisible: document.querySelector("#val-lines-visible"),
  ctrlWordsPerChunk: document.querySelector("#ctrl-words-per-chunk"),
  valWordsPerChunk: document.querySelector("#val-words-per-chunk"),
  fontPicker: document.querySelector("#font-picker"),
  animationInputs: document.querySelectorAll('input[name="animation"]'),
  ctrlFontSize: document.querySelector("#ctrl-font-size"),
  valFontSize: document.querySelector("#val-font-size"),
  ctrlPositionY: document.querySelector("#ctrl-position-y"),
  valPositionY: document.querySelector("#val-position-y"),
  positionModeInputs: document.querySelectorAll('input[name="position_mode"]'),
  ctrlTextColor: document.querySelector("#ctrl-text-color"),
  ctrlHighlightColor: document.querySelector("#ctrl-highlight-color"),
  swatchRows: document.querySelectorAll(".color-swatch-row"),
  ctrlStrokeWidth: document.querySelector("#ctrl-stroke-width"),
  valStrokeWidth: document.querySelector("#val-stroke-width"),
  alignInputs: document.querySelectorAll('input[name="text_align"]'),
  caseInputs: document.querySelectorAll('input[name="letter_case"]'),
  ctrlShadow: document.querySelector("#ctrl-shadow"),
  ctrlGlow: document.querySelector("#ctrl-glow"),
  ctrlBoxEnabled: document.querySelector("#ctrl-box-enabled"),
  boxBgOptions: document.querySelector("#box-bg-options"),
  boxBgColorInputs: document.querySelectorAll('input[name="box_bg_color"]'),
  ctrlBoxOpacity: document.querySelector("#ctrl-box-opacity"),
  valBoxOpacity: document.querySelector("#val-box-opacity"),

  gradeInputs: document.querySelectorAll('input[name="color_grade"]'),
  btnResetLook: document.querySelector("#btn-reset-look"),
  ctrlGrain: document.querySelector("#ctrl-grain"),
  valGrain: document.querySelector("#val-grain"),
  ctrlVignette: document.querySelector("#ctrl-vignette"),
  valVignette: document.querySelector("#val-vignette"),
  ctrlDim: document.querySelector("#ctrl-dim"),
  valDim: document.querySelector("#val-dim"),

  exportProgressWrap: document.querySelector("#export-progress-wrap"),
  exportProgressFill: document.querySelector("#export-progress-fill"),
  exportStatusText: document.querySelector("#export-status-text"),
  exportSettingsChip: document.querySelector("#export-settings-chip"),
  btnDownloadMp4: document.querySelector("#btn-download-mp4"),
  btnOpenExports: document.querySelector("#btn-open-exports"),
  btnExportAll: document.querySelector("#btn-export-all"),
  btnTrialReels: document.querySelector("#btn-trial-reels"),
  btnExportOne: document.querySelector("#btn-export-one"),

  trialDialog: document.querySelector("#trial-reels-dialog"),
  btnTrialClose: document.querySelector("#btn-trial-close"),
  btnTrialCancel: document.querySelector("#btn-trial-cancel"),
  btnTrialShuffle: document.querySelector("#btn-trial-shuffle"),
  btnTrialExport: document.querySelector("#btn-trial-export"),
  trialCount: document.querySelector("#trial-count"),
  valTrialCount: document.querySelector("#val-trial-count"),
  trialVaryStart: document.querySelector("#trial-vary-start"),
  trialUseEra: document.querySelector("#trial-use-era"),
  trialEraHint: document.querySelector("#trial-era-hint"),
  trialHooksInput: document.querySelector("#trial-hooks-input"),
  trialHookChips: document.querySelectorAll(".trial-hook-chip"),
  trialVaryZoom: document.querySelector("#trial-vary-zoom"),
  trialVaryPosition: document.querySelector("#trial-vary-position"),
  trialVaryFont: document.querySelector("#trial-vary-font"),
  trialVaryColor: document.querySelector("#trial-vary-color"),
  trialPreviewList: document.querySelector("#trial-preview-list"),
  trialExportMeta: document.querySelector("#trial-export-meta"),

  lookTarget: document.querySelector("#look-target"),
  lookTargetText: document.querySelector("#look-target-text"),
  batchLooks: document.querySelector("#batch-looks"),
  btnMixLooks: document.querySelector("#btn-mix-looks"),
  btnSameLook: document.querySelector("#btn-same-look"),
  packLink: document.querySelector("#pack-link"),

  btnSwapAudio: document.querySelector("#btn-swap-audio"),
  swapAudioInput: document.querySelector("#swap-audio-input"),
  songAudio: document.querySelector("#song-audio"),
  songMap: document.querySelector("#song-map"),
  songMapRange: document.querySelector("#song-map-range"),
  songMapHead: document.querySelector("#song-map-head"),
  songPlaceText: document.querySelector("#song-place-text"),
  placeLineSelect: document.querySelector("#place-line-select"),
  frameInputs: document.querySelectorAll('input[name="output_frame"]'),
  qualityInputs: document.querySelectorAll('input[name="export_quality"]'),
  soundInputs: document.querySelectorAll('input[name="export_sound"]'),
  qualityHint: document.querySelector("#quality-hint"),
  soundHint: document.querySelector("#sound-hint"),
  exportSummary: document.querySelector("#export-summary"),
};

const ctx = el.canvas.getContext("2d");

/* ---------- Helpers ---------- */

function formatClock(seconds, decimals = 0) {
  const s = Math.max(0, Number(seconds) || 0);
  const mins = Math.floor(s / 60);
  const rem = s % 60;
  if (decimals > 0) {
    const fixed = rem.toFixed(decimals);
    const padLen = 3 + decimals;
    return `${mins}:${fixed.padStart(padLen, "0")}`;
  }
  return `${mins}:${String(Math.floor(rem)).padStart(2, "0")}`;
}

function activeClip() {
  return state.clips.find((c) => c.id === state.activeClipId) || null;
}

function clipProjectId(clip) {
  return clip?.projectId || (state.selectedProjectId !== "auto" ? state.selectedProjectId : null);
}

function jobProgressRatio(job) {
  const raw = Number(job?.progress) || 0;
  if (raw > 1) return Math.max(0, Math.min(1, raw / 100));
  return Math.max(0, Math.min(1, raw));
}

function isJobError(job) {
  return job?.status === "failed" || job?.status === "error";
}

function switchTab(target) {
  el.tabs.forEach((t) => {
    const active = t.dataset.tab === target;
    t.classList.toggle("is-active", active);
    t.setAttribute("aria-selected", String(active));
  });
  for (const [key, panel] of Object.entries(el.tabPanels)) {
    if (panel) panel.hidden = key !== target;
  }
}

/* ---------- Export settings (sizes, quality, sound) ---------- */

const EXPORT_SETTINGS_KEY = "lyricStudio.exportSettings";
const FRAME_INFO = {
  original: { label: "Original", ratio: null },
  "9x16": { label: "9:16", ratio: [9, 16] },
  "4x5": { label: "4:5", ratio: [4, 5] },
  "1x1": { label: "1:1", ratio: [1, 1] },
  "4x3": { label: "4:3", ratio: [4, 3] },
  "16x9": { label: "16:9", ratio: [16, 9] },
};

function exportSettings() {
  const frames = Array.from(el.frameInputs).filter((i) => i.checked).map((i) => i.value);
  const quality = Array.from(el.qualityInputs).find((i) => i.checked)?.value || "1080";
  const sound = Array.from(el.soundInputs).find((i) => i.checked)?.value || "song";
  return { frames, quality, sound };
}

function activePreviewFrame() {
  const { frames } = exportSettings();
  if (state.previewFrame && frames.includes(state.previewFrame)) {
    return state.previewFrame;
  }
  return frames[0] || "original";
}

function loadExportSettings() {
  try {
    const saved = JSON.parse(localStorage.getItem(EXPORT_SETTINGS_KEY) || "null");
    if (!saved) return;
    if (Array.isArray(saved.frames) && saved.frames.length) {
      el.frameInputs.forEach((i) => { i.checked = saved.frames.includes(i.value); });
    }
    el.qualityInputs.forEach((i) => { i.checked = i.value === saved.quality; });
    el.soundInputs.forEach((i) => { i.checked = i.value === saved.sound; });
    if (!exportSettings().frames.length) el.frameInputs[0].checked = true;
    if (!Array.from(el.qualityInputs).some((i) => i.checked)) el.qualityInputs[0].checked = true;
    if (!Array.from(el.soundInputs).some((i) => i.checked)) el.soundInputs[0].checked = true;
  } catch {
    // Storage unavailable: keep the defaults.
  }
  state.previewFrame = exportSettings().frames[0] || "original";
}

function saveExportSettings() {
  try {
    localStorage.setItem(EXPORT_SETTINGS_KEY, JSON.stringify(exportSettings()));
  } catch {
    // Storage unavailable: settings reset next time.
  }
}

function updateExportSummary() {
  const { frames, quality, sound } = exportSettings();
  const clipCount = Math.max(1, state.clips.length);
  const total = frames.length * clipCount;
  const sizes = frames.map((f) => FRAME_INFO[f]?.label || f).join(", ");
  const qualityLabel = quality === "4k" ? "4K" : "HD 1080";
  const soundShort = sound === "song" ? "Song audio" : "Clip's sound";

  if (el.qualityHint) {
    el.qualityHint.hidden = quality !== "4k";
    el.qualityHint.textContent = "4K takes longer to render.";
  }
  if (el.soundHint) {
    el.soundHint.textContent = sound === "song"
      ? "Uses your saved song from this clip's spot."
      : "Keeps the clip's original recorded sound.";
  }

  if (el.exportSummary) {
    el.exportSummary.textContent = frames.length
      ? `${total} ${total === 1 ? "video" : "videos"} · ${sizes} · ${qualityLabel} · ${soundShort}`
      : "Tick at least one frame size to export.";
    el.exportSummary.classList.toggle("is-warn", !frames.length);
  }

  if (el.exportSettingsChip) {
    const chipSize = !frames.length
      ? "No size picked"
      : frames.length === 1
        ? (FRAME_INFO[frames[0]]?.label || frames[0])
        : `${frames.length} sizes`;
    el.exportSettingsChip.textContent = `${chipSize} · ${qualityLabel} · ${soundShort}`;
    el.exportSettingsChip.classList.toggle("is-warn", !frames.length);
  }

  if (el.trialExportMeta) {
    const frameLabel = FRAME_INFO[activePreviewFrame()]?.label || "Original";
    el.trialExportMeta.textContent = `${frameLabel} · ${qualityLabel} · ${soundShort}`;
  }

  renderStageBar();
}

function renderStageBar() {
  const clip = activeClip();
  if (!el.stageBar) return;
  el.stageBar.hidden = !clip;
  if (!clip) return;

  if (el.stageClipName) {
    el.stageClipName.textContent = clip.filename;
    el.stageClipName.title = clip.filename;
  }

  const { frames, sound } = exportSettings();
  if (el.stageAudioPillText) {
    el.stageAudioPillText.textContent = sound === "song" ? "Song audio" : "Clip's sound";
  }
  if (el.stageAudioPill) {
    el.stageAudioPill.classList.toggle("is-song", sound === "song");
  }

  if (!el.stageFrameBar) return;
  el.stageFrameBar.replaceChildren();
  const activeFrame = activePreviewFrame();

  if (frames.length <= 1) {
    el.stageFrameBar.classList.add("is-single");
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "stage-meta-pill";
    btn.textContent = FRAME_INFO[activeFrame]?.label || "Original";
    btn.title = "Change export frame sizes";
    btn.addEventListener("click", () => switchTab("export"));
    el.stageFrameBar.appendChild(btn);
    return;
  }

  el.stageFrameBar.classList.remove("is-single");
  for (const frame of frames) {
    const btn = document.createElement("button");
    btn.type = "button";
    const isSelected = frame === activeFrame;
    btn.className = `stage-frame-pill${isSelected ? " is-active" : ""}`;
    btn.setAttribute("aria-pressed", String(isSelected));
    btn.textContent = FRAME_INFO[frame]?.label || frame;
    btn.title = `Preview ${FRAME_INFO[frame]?.label || frame} crop`;
    btn.addEventListener("click", () => {
      state.previewFrame = frame;
      renderStageBar();
      applyStageShape();
    });
    el.stageFrameBar.appendChild(btn);
  }
}

// The preview shows the active ticked size, trimmed the same way the export is.
function applyStageShape() {
  const clip = activeClip();
  if (!clip) return;
  const frame = activePreviewFrame();
  const ratio = FRAME_INFO[frame]?.ratio;
  const w = ratio ? ratio[0] : (el.video.videoWidth || clip.width || 1080);
  const h = ratio ? ratio[1] : (el.video.videoHeight || clip.height || 1920);
  el.stagePlayer.style.aspectRatio = `${w} / ${h}`;
  el.stagePlayer.style.setProperty("--stage-ratio", String(w / h));
  el.stagePlayer.dataset.orientation = w > h ? "horizontal" : "vertical";
  if (ratio) el.stagePlayer.dataset.crop = "fill";
  else delete el.stagePlayer.dataset.crop;
  resizeCanvas();
  drawFrame();
  requestAnimationFrame(() => {
    resizeCanvas();
    drawFrame();
  });
}

/* ---------- Song audio preview ---------- */

// With "Song audio" picked, the preview plays the saved song from the clip's
// place in the song, so what you hear matches the export.
function songAudioWanted() {
  const clip = activeClip();
  return exportSettings().sound === "song" && Boolean(clipProjectId(clip));
}

function syncSongAudio(forceSeek = false) {
  const clip = activeClip();
  const audio = el.songAudio;
  if (!audio) return;
  if (!clip || !songAudioWanted()) {
    if (!audio.paused) audio.pause();
    el.video.volume = 1;
    return;
  }
  const versionQuery = state.audioVersion ? `?v=${state.audioVersion}` : "";
  const src = `/api/projects/${encodeURIComponent(clipProjectId(clip))}/audio${versionQuery}`;
  if (audio.dataset.src !== src) {
    audio.dataset.src = src;
    audio.src = src;
    forceSeek = true;
  }
  el.video.volume = 0;
  audio.muted = el.video.muted;
  const target = (Number(el.video.currentTime) || 0) + effectiveOffset(clip);
  const playing = !el.video.paused && !el.video.ended;
  if (!playing || target < 0 || (audio.duration && target >= audio.duration)) {
    if (!audio.paused) audio.pause();
    if (target >= 0 && forceSeek && audio.readyState >= 1) {
      try { audio.currentTime = target; } catch { /* wait for metadata */ }
    }
    return;
  }
  if (audio.readyState >= 1 && (forceSeek || Math.abs((Number(audio.currentTime) || 0) - target) > 0.14)) {
    try { audio.currentTime = target; } catch { /* ignore seek race */ }
  }
  if (audio.paused) audio.play().catch(() => {});
}

/* ---------- Place in song ---------- */

// Lines of the saved song with their sung times, for "where is this clip".
function projectLines(project) {
  if (!project) return [];
  if (project._lineTimes) return project._lineTimes;
  const byLine = new Map();
  for (const w of project.words || []) {
    const key = Number(w.line_index);
    const start = Number(w.start);
    const end = Number(w.end);
    if (!Number.isFinite(start) || !Number.isFinite(end)) continue;
    const line = byLine.get(key) || { index: key, start, end, section: w.section_label || "" };
    line.start = Math.min(line.start, start);
    line.end = Math.max(line.end, end);
    byLine.set(key, line);
  }
  const texts = new Map((project.lyric_lines || []).map((l) => [Number(l.index), String(l.text || "")]));
  const lines = Array.from(byLine.values())
    .map((l) => ({ ...l, text: texts.get(l.index) || "" }))
    .sort((a, b) => a.start - b.start);
  Object.defineProperty(project, "_lineTimes", { value: lines, enumerable: false });
  return lines;
}

function songDuration(project) {
  const lines = projectLines(project);
  const lastEnd = lines.length ? lines[lines.length - 1].end : 0;
  return Math.max(Number(project?.audio_duration) || 0, lastEnd);
}

// Generic labels ("Section 2") and language tags ("es") say nothing about the arrangement.
function sectionName(label) {
  const text = String(label || "").trim();
  if (!text || /^Section \d+$/i.test(text) || /^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$/.test(text)) return "";
  return text;
}

function shorten(text, max = 34) {
  const t = String(text || "").trim();
  return t.length > max ? `${t.slice(0, max - 1).trimEnd()}…` : t;
}

function setSyncAdjustOpen(open) {
  state.syncAdjustOpen = Boolean(open);
  if (el.syncAdjustPanel) el.syncAdjustPanel.hidden = !state.syncAdjustOpen;
  if (el.btnSyncToggle) {
    el.btnSyncToggle.setAttribute("aria-expanded", String(state.syncAdjustOpen));
    el.btnSyncToggle.classList.toggle("is-open", state.syncAdjustOpen);
  }
}

function updateSongMapPlayhead() {
  if (!el.songMapHead) return;
  const clip = activeClip();
  const project = state.projectCache.get(clipProjectId(clip) || "");
  if (!clip || !project) {
    el.songMapHead.hidden = true;
    return;
  }
  const total = songDuration(project) || 1;
  const songNow = effectiveOffset(clip) + (Number(el.video.currentTime) || 0);
  const pct = Math.max(0, Math.min(1, songNow / total)) * 100;
  el.songMapHead.hidden = false;
  el.songMapHead.style.left = `${pct}%`;
}

function renderPlaceInSong() {
  const clip = activeClip();
  const project = state.projectCache.get(clipProjectId(clip) || "");
  if (!clip || !project) {
    el.songMapRange.style.width = "0";
    if (el.songMapHead) el.songMapHead.hidden = true;
    el.songPlaceText.textContent = clip ? "Pick a saved song to see where this clip sits." : "";
    el.placeLineSelect.replaceChildren(new Option("Found by sound (auto-match)", ""));
    el.placeLineSelect.disabled = true;
    return;
  }
  const total = songDuration(project) || 1;
  const from = effectiveOffset(clip);
  const to = from + (Number(clip.duration) || 0);
  const left = Math.max(0, Math.min(1, from / total));
  const right = Math.max(0, Math.min(1, to / total));
  el.songMapRange.style.left = `${left * 100}%`;
  el.songMapRange.style.width = `${Math.max(0.015, right - left) * 100}%`;
  updateSongMapPlayhead();

  const lines = projectLines(project);
  const covered = lines.filter((l) => l.end > from && l.start < to);
  const sections = [...new Set(covered.map((l) => sectionName(l.section)).filter(Boolean))];
  const parts = [`${formatClock(Math.max(0, from))}–${formatClock(Math.max(0, to))} of ${formatClock(total)}`];
  if (sections.length) parts.push(sections.join(" → "));
  if (covered.length) {
    const first = shorten(covered[0].text);
    const last = shorten(covered[covered.length - 1].text);
    parts.push(covered.length === 1 ? `“${first}”` : `“${first}” to “${last}”`);
  } else {
    parts.push("no lyrics in this part");
  }
  el.songPlaceText.textContent = parts.join(" · ");

  const options = [new Option("Found by sound (auto-match)", "")];
  lines.forEach((line, i) => {
    const label = sectionName(line.section);
    options.push(new Option(`${formatClock(line.start)}  ${label ? `[${label}] ` : ""}${shorten(line.text, 42)}`, String(i)));
  });
  el.placeLineSelect.replaceChildren(...options);
  el.placeLineSelect.disabled = false;
  el.placeLineSelect.value = clip.placedLine != null ? String(clip.placedLine) : "";
}

// For clips without the song in them: say by hand which lyric line they start on.
function placeClipOnLine(lineIndex) {
  const clip = activeClip();
  const project = state.projectCache.get(clipProjectId(clip) || "");
  if (!clip || !project) return;
  if (lineIndex === "") {
    clip.placedLine = null;
    rematchClip(clip.id, clipProjectId(clip));
    return;
  }
  const line = projectLines(project)[Number(lineIndex)];
  if (!line) return;
  clip.autoOffset = line.start;
  clip.nudge = 0;
  clip.placedLine = Number(lineIndex);
  updateSyncCard();
  renderClipQueue();
  syncSongAudio(true);
  drawFrame();
  setExportStatus(`${clip.filename} now starts on “${shorten(line.text)}” at ${formatClock(line.start, 1)}.`, null, "ready");
}

/* ---------- Swap song audio ---------- */

async function swapSongAudio(file) {
  const projectId = clipProjectId(activeClip()) || (state.selectedProjectId !== "auto" ? state.selectedProjectId : null);
  if (!file || !projectId) return;
  const before = state.projects.find((p) => p.id === projectId);
  setExportStatus(`Swapping the song audio for “${file.name}”…`);
  try {
    const form = new FormData();
    form.append("audio", file);
    const res = await fetch(`/api/projects/${encodeURIComponent(projectId)}/audio`, { method: "POST", body: form });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || "Could not swap the audio.");
    state.projectCache.set(projectId, data.project);
    const listed = state.projects.find((p) => p.id === projectId);
    if (listed) {
      listed.audio_filename = data.project.audio_filename;
      listed.audio_duration = data.project.audio_duration;
    }
    state.audioVersion += 1;
    el.songAudio.dataset.src = "";
    syncSongAudio(true);
    updateProjectMeta();
    renderPlaceInSong();
    const oldLen = Number(before?.audio_duration) || 0;
    const newLen = Number(data.project.audio_duration) || 0;
    const lengthChanged = oldLen && newLen && Math.abs(oldLen - newLen) > 1;
    setExportStatus(
      lengthChanged
        ? `Audio swapped. It is ${formatClock(newLen)} long; the old one was ${formatClock(oldLen)}. If the arrangement changed, check your timing.`
        : `Audio swapped to “${data.project.audio_filename}”. Lyric timing kept.`,
      null,
      lengthChanged ? "warning" : "ready",
    );
  } catch (err) {
    setExportStatus(err.message || "Could not swap the audio.", null, "error");
  } finally {
    el.swapAudioInput.value = "";
  }
}

function effectiveOffset(clip) {
  if (!clip) return 0;
  return (Number(clip.autoOffset) || 0) + (Number(clip.nudge) || 0);
}

/* ---------- Per-clip looks ---------- */

// Each clip keeps its own look, so a batch does not come out identical.
function lookName(presetId) {
  return state.presets.find((p) => p.id === presetId)?.name || "Custom look";
}

function distinctLookCount() {
  return new Set(state.clips.map((c) => JSON.stringify(c.style || state.style))).size;
}

function storeLookOnActiveClip() {
  const clip = activeClip();
  if (!clip) return;
  clip.style = { ...state.style };
  clip.presetId = state.activePresetId;
  const badge = el.clipQueue.querySelector(`[data-look-for="${CSS.escape(clip.id)}"]`);
  if (badge) badge.textContent = lookName(clip.presetId);
  updateLookTarget();
}

function updateLookTarget() {
  const clip = activeClip();
  el.lookTarget.hidden = !clip;
  el.batchLooks.hidden = state.clips.length < 2;
  if (!clip) return;
  const looks = distinctLookCount();
  const batch = state.clips.length >= 2
    ? ` · ${state.clips.length} clips, ${looks} ${looks === 1 ? "look" : "looks"}`
    : "";
  el.lookTargetText.textContent = `Styling “${clip.filename}”${batch}`;
}

function loadClipLook(clip) {
  if (!clip?.style) return;
  state.style = { ...DEFAULT_STYLE, ...clip.style };
  state.activePresetId = clip.presetId ?? null;
  syncControlsFromStyle();
  renderPresets();
}

// The clip on screen keeps its look; the others get the next presets in turn.
function currentSongProjectId() {
  return clipProjectId(activeClip()) || (state.selectedProjectId !== "auto" ? state.selectedProjectId : null);
}

function currentEraPresetIds() {
  const pid = currentSongProjectId();
  if (!pid) return [];
  const proj = state.projectCache.get(pid);
  const ids = proj?.brand_kit?.preset_ids;
  return Array.isArray(ids) ? ids.filter((id) => state.presets.some((p) => p.id === id)) : [];
}

function renderEraKitBar() {
  if (!el.eraKitBar) return;
  const pid = currentSongProjectId();
  if (!pid) {
    el.eraKitBar.hidden = true;
    return;
  }
  const pinned = currentEraPresetIds();
  el.eraKitBar.hidden = false;
  if (pinned.length) {
    const names = pinned
      .map((id) => state.presets.find((p) => p.id === id)?.name)
      .filter(Boolean);
    el.eraKitTitle.textContent = `Song Era · ${pinned.length} ${pinned.length === 1 ? "look" : "looks"}`;
    el.eraKitSub.textContent = names.join(" · ");
    el.btnEraClear.hidden = false;
  } else {
    el.eraKitTitle.textContent = "Song Era";
    el.eraKitSub.textContent = "Pin 2–3 looks to lock this song's visual world.";
    el.btnEraClear.hidden = true;
  }
}

async function saveEraPresetIds(presetIds) {
  const pid = currentSongProjectId();
  if (!pid) return;
  const proj = await ensureProjectLoaded(pid);
  if (!proj) return;
  const nextKit = {
    ...(proj.brand_kit || { preset_ids: [], color_grade: null }),
    preset_ids: presetIds,
  };
  proj.brand_kit = nextKit;
  renderEraKitBar();
  renderPresets();
  try {
    const res = await fetch(`/api/projects/${encodeURIComponent(pid)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ brand_kit: nextKit }),
    });
    const data = await res.json();
    if (res.ok && data.ok && data.project) {
      state.projectCache.set(pid, data.project);
      renderEraKitBar();
      renderPresets();
    }
  } catch {
    // Keep optimistic UI state; will retry on next pin change.
  }
}

function toggleEraPreset(presetId) {
  const current = currentEraPresetIds();
  const exists = current.includes(presetId);
  const next = exists ? current.filter((id) => id !== presetId) : [...current, presetId].slice(0, 6);
  saveEraPresetIds(next);
}

function clearEraPresets() {
  saveEraPresetIds([]);
}

function mixLooksAcrossClips() {
  if (state.clips.length < 2 || !state.presets.length) return;
  const pinnedIds = currentEraPresetIds();
  const pool = pinnedIds.length >= 2
    ? pinnedIds.map((id) => state.presets.find((p) => p.id === id)).filter(Boolean)
    : state.presets;
  const n = state.clips.length;
  const activeIndex = Math.max(0, state.clips.findIndex((c) => c.id === state.activeClipId));
  const activePreset = pool.findIndex((p) => p.id === state.clips[activeIndex].presetId);
  state.clips.forEach((clip, i) => {
    const turn = (i - activeIndex + n) % n;
    if (turn === 0) return;
    const slot = activePreset >= 0 ? activePreset + turn : turn - 1;
    const preset = pool[slot % pool.length];
    const keep = preset.builtin !== false ? footageOf(clip.style) : {};
    clip.style = { ...DEFAULT_STYLE, ...(preset.style || {}), ...keep };
    clip.presetId = preset.id;
  });
  loadClipLook(activeClip());
  renderClipQueue();
  updateLookTarget();
  rebuildGroupsForActiveClip();
  const msg = pinnedIds.length >= 2
    ? `Spread your ${pool.length} Song Era looks across all clips.`
    : `Each clip now has its own look. Click a clip to preview or tweak it.`;
  setExportStatus(msg, null, "ready");
}

function useLookOnAllClips() {
  state.clips.forEach((clip) => {
    clip.style = { ...state.style };
    clip.presetId = state.activePresetId;
  });
  renderClipQueue();
  updateLookTarget();
  setExportStatus(`All ${state.clips.length} clips now use “${lookName(state.activePresetId)}”.`, null, "ready");
}

function setExportStatus(message, progress = null, mode = "") {
  el.exportStatusText.textContent = message;
  // The status line is one line with "…" when long; hovering shows the whole message.
  el.exportStatusText.title = message;
  el.exportStatusText.className = `export-status-text ${mode}`.trim();
  if (progress === null) {
    el.exportProgressWrap.hidden = true;
  } else {
    el.exportProgressWrap.hidden = false;
    el.exportProgressFill.style.width = `${Math.max(0, Math.min(100, Math.round(progress)))}%`;
  }
}

function isTypingTarget(target) {
  return target instanceof HTMLElement && (
    target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT", "BUTTON", "A"].includes(target.tagName)
  );
}

/* ---------- Projects ---------- */

async function loadProjects() {
  try {
    const res = await fetch("/api/projects");
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || "Could not load projects.");
    state.projects = data.projects || [];
    state.libraryWarning = data.library_warning || "";
    renderProjectDropdown();

    if (initialProjectParam && state.projects.some((p) => p.id === initialProjectParam)) {
      state.selectedProjectId = initialProjectParam;
      el.projectSelect.value = initialProjectParam;
      await ensureProjectLoaded(initialProjectParam);
    } else if (state.projects.length === 1 && !initialProjectParam) {
      state.selectedProjectId = "auto";
      el.projectSelect.value = "auto";
    }
    updateProjectMeta();
    if (state.libraryWarning) setEditStatus("");
  } catch (err) {
    el.projectMeta.textContent = err.message || "Could not load saved songs.";
  }
}

function renderProjectDropdown() {
  const prev = state.selectedProjectId || "auto";
  el.projectSelect.replaceChildren();

  const autoOpt = document.createElement("option");
  autoOpt.value = "auto";
  autoOpt.textContent = "Auto-match from video";
  el.projectSelect.appendChild(autoOpt);

  for (const proj of state.projects) {
    const opt = document.createElement("option");
    opt.value = proj.id;
    opt.textContent = proj.name || proj.audio_filename || "Untitled song";
    el.projectSelect.appendChild(opt);
  }

  if (prev === "auto" || state.projects.some((p) => p.id === prev)) {
    el.projectSelect.value = prev;
  } else {
    state.selectedProjectId = "auto";
    el.projectSelect.value = "auto";
  }
}

function updateProjectMeta() {
  const activeProjId = clipProjectId(activeClip()) || (state.selectedProjectId !== "auto" ? state.selectedProjectId : null);
  el.packLink.href = activeProjId ? `/pack.html?project=${encodeURIComponent(activeProjId)}` : "/pack.html";
  if (el.btnSwapAudio) {
    el.btnSwapAudio.hidden = !activeProjId;
  }
  if (!state.projects.length) {
    el.projectMeta.textContent = "No saved songs yet. Time a song in Step 1 first.";
    return;
  }
  if (state.selectedProjectId === "auto" && !activeProjId) {
    el.projectMeta.textContent = `${state.projects.length} saved ${state.projects.length === 1 ? "song" : "songs"} · auto-matches clips`;
    return;
  }
  const proj = state.projects.find((p) => p.id === activeProjId);
  if (!proj) {
    el.projectMeta.textContent = "";
    return;
  }
  const words = proj.word_count ? `${proj.word_count} words` : `${proj.line_count || 0} lines`;
  const dur = proj.audio_duration ? formatClock(proj.audio_duration) : "—";
  el.projectMeta.textContent = `${words} · ${dur}`;
  renderEraKitBar();
  updateEditButtons();
}

/* ---------- Open / Save / Save as (the song file) ---------- */

const UNSAVED_CLIP_KEYS = new Set(["job", "jobs", "thumbUrl", "videoUrl"]);

function currentSongId() {
  if (state.selectedProjectId && state.selectedProjectId !== "auto") return state.selectedProjectId;
  return clipProjectId(activeClip()) || null;
}

function setEditStatus(text) {
  if (!el.editSaveStatus) return;
  const warning = state.libraryWarning || "";
  el.editSaveStatus.textContent = [warning, text].filter(Boolean).join(" ");
  el.editSaveStatus.classList.toggle("is-warning", Boolean(warning));
}

function songHasSavedEdit(projectId) {
  const project = state.projectCache.get(projectId || "");
  return Boolean(project?.studio?.clips?.length);
}

function updateEditButtons() {
  const pid = currentSongId();
  if (el.btnOpenEdit) el.btnOpenEdit.hidden = !songHasSavedEdit(pid);
  if (el.btnSaveEdit) el.btnSaveEdit.disabled = !pid;
  if (el.btnSaveAs) el.btnSaveAs.disabled = !pid;
}

function serializeClip(clip, projectId, projectName) {
  const out = {};
  for (const [key, value] of Object.entries(clip)) {
    if (!UNSAVED_CLIP_KEYS.has(key)) out[key] = value;
  }
  out.projectId = projectId;
  out.projectName = projectName;
  return out;
}

async function saveEdit({ quiet = false } = {}) {
  const pid = currentSongId();
  if (!pid) {
    setEditStatus("Pick a song first, then Save.");
    return null;
  }
  const project = await ensureProjectLoaded(pid);
  const name = project?.name || "song";
  const clips = state.clips
    .filter((clip) => !clip.projectId || clip.projectId === pid)
    .map((clip) => serializeClip(clip, pid, name));
  setEditStatus("Saving…");
  try {
    const res = await fetch(`/api/projects/${encodeURIComponent(pid)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ studio: { clips } }),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || "Could not save.");
    state.projectCache.set(pid, data.project);
    for (const clip of state.clips) {
      if (!clip.projectId) {
        clip.projectId = pid;
        clip.projectName = name;
      }
    }
    const others = state.clips.length - clips.length;
    setEditStatus(
      `Saved ${clips.length} ${clips.length === 1 ? "clip" : "clips"} to ${name}` +
        (others > 0 ? ` · ${others} belong to other songs` : "")
    );
    updateEditButtons();
    return data.project;
  } catch (err) {
    setEditStatus(err.message || "Could not save.");
    if (!quiet) setExportStatus(err.message || "Could not save.", null, "error");
    return null;
  }
}

async function openEdit(projectId) {
  const pid = projectId || currentSongId();
  if (!pid) return;
  state.projectCache.delete(pid);
  const project = await ensureProjectLoaded(pid);
  const saved = project?.studio?.clips || [];
  if (!saved.length) {
    setEditStatus("This song has no saved edit yet.");
    return;
  }
  clearActiveClip();
  state.clips = saved.map((item) => ({
    ...item,
    id: item.id || item.videoId,
    videoId: item.videoId || item.id,
    videoUrl: `/api/studio/videos/${encodeURIComponent(item.videoId || item.id)}`,
    job: null,
    jobs: [],
    thumbUrl: null,
    style: { ...DEFAULT_STYLE, ...(item.style || {}) },
  }));
  const momentNums = state.clips.map((c) => Number(String(c.id).match(/_m(\d+)$/)?.[1] || 0));
  state.momentCounter = Math.max(state.momentCounter, ...momentNums, 0) + 1;
  for (const clip of state.clips) captureClipThumb(clip);
  renderClipQueue();
  updateExportSummary();
  updateExportButtons();
  if (state.clips[0]) await selectClip(state.clips[0].id);
  setEditStatus(`Opened ${state.clips.length} ${state.clips.length === 1 ? "clip" : "clips"} from ${project.name}`);
  updateEditButtons();
}

async function showSaveAs() {
  const pid = currentSongId();
  if (!pid) {
    setEditStatus("Pick a song first.");
    return;
  }
  const source = await ensureProjectLoaded(pid);
  el.saveAsName.value = `${source?.name || "Song"} copy`;
  el.saveAsForm.hidden = false;
  el.saveAsName.focus();
  el.saveAsName.select();
}

async function saveEditAs(name) {
  const pid = currentSongId();
  if (!pid || !name) return;
  const source = await ensureProjectLoaded(pid);
  const clips = state.clips
    .filter((clip) => !clip.projectId || clip.projectId === pid)
    .map((clip) => serializeClip(clip, pid, source?.name || ""));
  setEditStatus("Making a copy…");
  try {
    const res = await fetch(`/api/projects/${encodeURIComponent(pid)}/duplicate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, studio: { clips } }),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || "Could not save a copy.");
    el.saveAsForm.hidden = true;
    state.projectCache.set(data.project.id, data.project);
    await loadProjects();
    state.selectedProjectId = data.project.id;
    el.projectSelect.value = data.project.id;
    await openEdit(data.project.id);
    setEditStatus(`Saved copy. Now working in ${data.project.name}`);
  } catch (err) {
    setEditStatus(err.message || "Could not save a copy.");
  }
}

async function ensureProjectLoaded(projectId) {
  if (!projectId || projectId === "auto") return null;
  if (state.projectCache.has(projectId)) return state.projectCache.get(projectId);
  try {
    const res = await fetch(`/api/projects/${encodeURIComponent(projectId)}`);
    const data = await res.json();
    if (!res.ok || !data.ok) return null;
    state.projectCache.set(projectId, data.project);
    return data.project;
  } catch {
    return null;
  }
}

async function rebuildGroupsForActiveClip() {
  const clip = activeClip();
  const pid = clipProjectId(clip);
  if (!pid) {
    state.displayGroups = [];
    renderPlaceInSong();
    drawFrame();
    return;
  }
  const project = await ensureProjectLoaded(pid);
  if (!project) {
    state.displayGroups = [];
    renderPlaceInSong();
    drawFrame();
    return;
  }
  state.displayGroups = buildDisplayGroups(project.words || [], project.lyric_lines || [], state.style);
  renderEraKitBar();
  renderPresets();
  renderPlaceInSong();
  drawFrame();
}

/* ---------- Presets ---------- */

async function loadPresets() {
  try {
    const res = await fetch("/api/presets");
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || "Could not load styles.");
    state.presets = data.presets || [];
    renderPresets();
    const saved = loadSavedStyle();
    if (saved) {
      const presetStillExists = state.presets.some((p) => p.id === saved.presetId);
      applyStyle(saved.style, presetStillExists ? saved.presetId : null);
    } else if (state.presets.length && !state.activePresetId) {
      applyStyle(state.presets[0].style, state.presets[0].id);
    }
  } catch (err) {
    el.presetsGrid.replaceChildren(
      Object.assign(document.createElement("p"), {
        className: "studio-meta",
        textContent: err.message || "Styles are unavailable right now.",
      })
    );
  }
}

function renderPresets() {
  el.presetsGrid.replaceChildren();
  if (!state.presets.length) {
    const p = document.createElement("p");
    p.className = "studio-meta";
    p.textContent = "No styles saved yet.";
    el.presetsGrid.appendChild(p);
    return;
  }

  for (const preset of state.presets) {
    const s = { ...DEFAULT_STYLE, ...(preset.style || {}) };
    const fontSpec = FONT_MAP[s.font] || FONT_MAP.TikTokSans;
    const card = document.createElement("div");
    card.className = `preset-card${state.activePresetId === preset.id ? " is-active" : ""}`;

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "preset-card-btn";
    btn.setAttribute("aria-pressed", String(state.activePresetId === preset.id));

    const preview = document.createElement("div");
    preview.className = "preset-preview";
    preview.style.fontFamily = fontSpec.family;
    preview.style.fontWeight = String(fontSpec.weight);
    preview.style.justifyItems = s.text_align === "left" ? "start" : s.text_align === "right" ? "end" : "center";
    if (Number(s.position_y) <= 0.30) {
      preview.style.alignItems = "start";
      preview.style.paddingTop = "10px";
    } else if (Number(s.position_y) >= 0.70) {
      preview.style.alignItems = "end";
      preview.style.paddingBottom = "10px";
    }
    preview.style.paddingInline = "12px";

    const sample = document.createElement("span");
    sample.className = "preset-sample";
    sample.style.color = s.text_color;
    if (s.box_bg && s.box_bg !== "none") {
      sample.style.background = s.box_bg;
      sample.style.padding = "3px 8px";
      sample.style.borderRadius = "6px";
    }
    if (s.glow) {
      sample.style.textShadow = `0 0 10px ${s.highlight_color}`;
    } else if (s.shadow) {
      sample.style.textShadow = "0 2px 6px rgba(0,0,0,0.85)";
    }

    if (s.display_mode === "scroll") {
      sample.classList.add("is-scroll");
      const prevEl = document.createElement("span");
      prevEl.className = "preset-scroll-dim";
      prevEl.textContent = letterCase("hold on", s);
      const curEl = document.createElement("span");
      curEl.textContent = letterCase("feel the", s);
      const nextEl = document.createElement("span");
      nextEl.className = "preset-scroll-dim";
      nextEl.textContent = letterCase("rhythm", s);
      sample.append(prevEl, curEl, nextEl);
    } else if (s.position_mode && s.position_mode !== "fixed") {
      sample.classList.add("is-dynamic");
      const w1 = document.createElement("span");
      const w2 = document.createElement("span");
      w1.textContent = letterCase("Feel", s);
      w2.textContent = letterCase("the", s);
      w2.style.color = s.highlight_color;
      sample.append(w1, w2);
    } else {
      const w1 = document.createElement("span");
      const w2 = document.createElement("span");
      if (s.display_mode === "stack") {
        sample.classList.add("is-stacked");
        w1.textContent = letterCase("Feel", s);
        w2.textContent = letterCase("the", s);
      } else if (Number(s.words_per_chunk) === 1 && s.display_mode !== "lines") {
        w1.textContent = letterCase("Feel", s);
        w2.textContent = "";
      } else {
        w1.textContent = letterCase("Feel ", s);
        w2.textContent = letterCase("the", s);
      }
      w2.style.color = s.highlight_color;
      sample.append(w1, w2);
    }
    preview.appendChild(sample);

    const nameRow = document.createElement("div");
    nameRow.className = "preset-name";
    nameRow.textContent = preset.name;

    btn.append(preview, nameRow);
    btn.addEventListener("click", () => applyStyle(s, preset.id, { keepFootage: preset.builtin !== false }));
    card.appendChild(btn);

    if (currentSongProjectId()) {
      const pinned = currentEraPresetIds().includes(preset.id);
      const pinBtn = document.createElement("button");
      pinBtn.type = "button";
      pinBtn.className = `preset-pin${pinned ? " is-pinned" : ""}`;
      pinBtn.title = pinned ? `Remove ${preset.name} from Song Era` : `Pin ${preset.name} to Song Era`;
      pinBtn.setAttribute("aria-label", pinBtn.title);
      pinBtn.setAttribute("aria-pressed", String(pinned));
      pinBtn.innerHTML = '<svg class="ui-icon" viewBox="0 0 12 12" aria-hidden="true"><path d="M3 2h6v8.5L6 8.3 3 10.5V2z"/></svg>';
      pinBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        toggleEraPreset(preset.id);
      });
      card.appendChild(pinBtn);
    }

    if (!preset.builtin) {
      const del = document.createElement("button");
      del.type = "button";
      del.className = "preset-delete";
      del.title = `Delete ${preset.name}`;
      del.setAttribute("aria-label", `Delete style ${preset.name}`);
      del.innerHTML = '<svg class="ui-icon" viewBox="0 0 12 12" aria-hidden="true"><path d="M3 3l6 6M9 3l-6 6"/></svg>';
      confirmTap(del, () => deletePreset(preset.id), {
        armedLabel: "Delete?",
        armedAriaLabel: `Click again to delete style ${preset.name}`,
      });
      card.appendChild(del);
    }

    el.presetsGrid.appendChild(card);
  }
}

async function saveCurrentPreset() {
  const name = el.presetNameInput.value.trim();
  if (!name) {
    el.presetNameInput.focus();
    return;
  }
  el.btnSavePreset.disabled = true;
  try {
    const res = await fetch("/api/presets", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, style: state.style }),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || "Could not save style.");
    state.presets.push(data.preset);
    state.activePresetId = data.preset.id;
    storeLookOnActiveClip();
    el.presetNameInput.value = "";
    renderPresets();
    setExportStatus(`Saved style “${data.preset.name}”.`);
  } catch (err) {
    setExportStatus(err.message || "Could not save style.", null, "error");
  } finally {
    el.btnSavePreset.disabled = false;
  }
}

async function deletePreset(presetId) {
  try {
    const res = await fetch(`/api/presets/${encodeURIComponent(presetId)}`, { method: "DELETE" });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || "Could not delete style.");
    state.presets = state.presets.filter((p) => p.id !== presetId);
    if (state.activePresetId === presetId) state.activePresetId = null;
    renderPresets();
  } catch (err) {
    setExportStatus(err.message || "Could not delete style.", null, "error");
  }
}

/* ---------- Style Controls ---------- */

function buildFontPicker() {
  el.fontPicker.replaceChildren();
  for (const [key, spec] of Object.entries(FONT_MAP)) {
    const label = document.createElement("label");
    label.className = "font-option";

    const input = document.createElement("input");
    input.type = "radio";
    input.name = "font_family";
    input.value = key;
    input.checked = state.style.font === key;
    input.addEventListener("change", () => {
      if (input.checked) updateStyle({ font: key });
    });

    const box = document.createElement("span");
    box.className = "font-option-label";
    box.style.fontFamily = spec.family;
    box.style.fontWeight = String(spec.weight);
    box.textContent = spec.label;

    label.append(input, box);
    el.fontPicker.appendChild(label);
  }
}

function syncControlsFromStyle() {
  const s = state.style;

  if (el.ctrlHookText && el.ctrlHookText.value !== (s.hook_text || "")) {
    el.ctrlHookText.value = s.hook_text || "";
  }
  const hookDurVal = String(Number(s.hook_duration) || 0);
  el.hookDurationInputs.forEach((inp) => {
    inp.checked = inp.value === hookDurVal;
  });

  el.displayModeInputs.forEach((inp) => {
    inp.checked = inp.value === s.display_mode;
  });
  el.densityLinesWrap.hidden = s.display_mode !== "lines";
  el.alignInputs.forEach((inp) => {
    inp.checked = inp.value === (s.text_align || "center");
  });
  el.positionModeInputs.forEach((inp) => {
    inp.checked = inp.value === (s.position_mode || "fixed");
  });
  const caseValue = s.uppercase ? "upper" : s.lowercase ? "lower" : "as_typed";
  el.caseInputs.forEach((inp) => {
    inp.checked = inp.value === caseValue;
  });
  el.densityWordsWrap.hidden = s.display_mode === "lines" || s.display_mode === "scroll";

  el.ctrlLinesVisible.value = String(s.lines_visible);
  el.valLinesVisible.textContent = String(s.lines_visible);

  el.ctrlWordsPerChunk.value = String(s.words_per_chunk);
  el.valWordsPerChunk.textContent = String(s.words_per_chunk);

  el.fontPicker.querySelectorAll('input[name="font_family"]').forEach((inp) => {
    inp.checked = inp.value === s.font;
  });

  el.animationInputs.forEach((inp) => {
    inp.checked = inp.value === s.animation;
  });

  el.ctrlFontSize.value = String(s.font_size);
  el.valFontSize.textContent = String(s.font_size);

  const posPct = Math.round((Number(s.position_y) || 0.55) * 100);
  el.ctrlPositionY.value = String(posPct);
  el.valPositionY.textContent = `${posPct}%`;

  el.ctrlTextColor.value = s.text_color || "#FFFFFF";
  el.ctrlHighlightColor.value = s.highlight_color || "#FFE600";
  el.swatchRows.forEach((row) => {
    const target = row.dataset.colorTarget;
    const currentVal = String(s[target] || "").toUpperCase();
    row.querySelectorAll(".swatch").forEach((sw) => {
      sw.classList.toggle("is-active", sw.dataset.color.toUpperCase() === currentVal);
    });
  });

  el.ctrlStrokeWidth.value = String(s.stroke_width);
  el.valStrokeWidth.textContent = String(s.stroke_width);

  el.ctrlShadow.checked = Boolean(s.shadow);
  el.ctrlGlow.checked = Boolean(s.glow);

  const boxOn = Boolean(s.box_bg && s.box_bg !== "none");
  el.ctrlBoxEnabled.checked = boxOn;
  el.boxBgOptions.hidden = !boxOn;
  if (boxOn) {
    el.boxBgColorInputs.forEach((inp) => {
      inp.checked = inp.value.toUpperCase() === String(s.box_bg).toUpperCase();
    });
  }
  const boxOpPct = Math.round((Number(s.box_opacity ?? 0.65)) * 100);
  el.ctrlBoxOpacity.value = String(boxOpPct);
  el.valBoxOpacity.textContent = `${boxOpPct}%`;

  el.gradeInputs.forEach((inp) => {
    inp.checked = inp.value === (s.color_grade || "none");
  });

  el.ctrlGrain.value = String(s.texture_grain || 0);
  el.valGrain.textContent = `${s.texture_grain || 0}%`;

  el.ctrlVignette.value = String(s.texture_vignette || 0);
  el.valVignette.textContent = `${s.texture_vignette || 0}%`;

  el.ctrlDim.value = String(s.texture_dim || 0);
  el.valDim.textContent = `${s.texture_dim || 0}%`;

  if (el.btnResetLook) {
    const lookModified = (s.color_grade && s.color_grade !== "none")
      || Number(s.texture_grain || 0) > 0
      || Number(s.texture_vignette || 0) > 0
      || Number(s.texture_dim || 0) > 0;
    el.btnResetLook.hidden = !lookModified;
  }

  el.video.style.filter = videoCssFilter(s);
  syncAllRanges();
}

function footageOf(style) {
  const out = {};
  for (const key of FOOTAGE_KEYS) {
    if (style && key in style) out[key] = style[key];
  }
  return out;
}

// A text style never changes the video itself, unless keepFootage is false
// (restoring a saved look, which carries its own footage settings).
function applyStyle(newStyle, presetId = null, { keepFootage = false } = {}) {
  const footage = keepFootage ? footageOf(state.style) : {};
  state.style = { ...DEFAULT_STYLE, ...(newStyle || {}), ...footage };
  state.activePresetId = presetId;
  rememberStyle();
  storeLookOnActiveClip();
  syncControlsFromStyle();
  renderPresets();
  rebuildGroupsForActiveClip();
}

function updateStyle(patch) {
  const needsRebuild =
    "display_mode" in patch ||
    "words_per_chunk" in patch ||
    "lines_visible" in patch;
  state.style = { ...state.style, ...patch };
  state.activePresetId = null;
  rememberStyle();
  storeLookOnActiveClip();
  syncControlsFromStyle();
  el.presetsGrid.querySelectorAll(".preset-card.is-active").forEach((c) => {
    c.classList.remove("is-active");
    c.querySelector(".preset-card-btn")?.setAttribute("aria-pressed", "false");
  });
  if (needsRebuild) {
    rebuildGroupsForActiveClip();
  } else {
    drawFrame();
  }
}

/* ---------- Video Upload & Clip Queue ---------- */

async function uploadVideos(fileList) {
  const files = Array.from(fileList || []).filter((f) => f && f.size > 0);
  if (!files.length) return;

  state.uploadingCount += files.length;
  updateExportButtons();
  const failed = [];

  for (let i = 0; i < files.length; i += 1) {
    const file = files[i];
    const counter = files.length > 1 ? ` (${i + 1} of ${files.length})` : "";
    setExportStatus(`Adding ${file.name}${counter}…`, 0);
    try {
      const formData = new FormData();
      formData.append("video", file);
      formData.append("project_id", state.selectedProjectId || "auto");

      // Upload is roughly the first 70% of the wait; finding the spot in the song is the rest.
      const res = await postFormWithProgress("/api/studio/upload-video", formData, (fraction) => {
        if (fraction >= 1) {
          setExportStatus(`Finding where ${file.name} sits in the song${counter}…`, 85);
        } else {
          setExportStatus(`Adding ${file.name}${counter}…`, fraction * 70);
        }
      });
      const data = res.data;
      if (!res.ok || !data.ok) throw new Error(data.error || `Could not add ${file.name}.`);

      const match = data.match || null;
      const clip = {
        id: data.video.id,
        videoId: data.video.id,
        filename: data.video.filename || file.name,
        momentLabel: "",
        trimStart: 0,
        trimEnd: null,
        duration: Number(data.video.duration) || 0,
        width: Number(data.video.width) || 1080,
        height: Number(data.video.height) || 1920,
        fps: Number(data.video.fps) || 30,
        has_audio: Boolean(data.video.has_audio),
        videoUrl: data.video_url,
        projectId: data.matched_project_id || (state.selectedProjectId !== "auto" ? state.selectedProjectId : null),
        projectName: data.matched_project_name || null,
        autoOffset: match ? Number(match.offset_seconds) || 0 : 0,
        nudge: 0,
        placedLine: null,
        confidence: match ? Number(match.confidence) || 0 : 0,
        matched: Boolean(match?.matched),
        job: null,
        jobs: [],
        thumbUrl: null,
        style: { ...state.style },
        presetId: state.activePresetId,
      };

      if (clip.projectId) {
        await ensureProjectLoaded(clip.projectId);
      }

      state.clips.push(clip);
      captureClipThumb(clip);
      renderClipQueue();
      updateExportSummary();

      if (!state.activeClipId) {
        await selectClip(clip.id);
      }
    } catch (err) {
      failed.push(err.message || `Could not add ${file.name}.`);
      setExportStatus(failed[failed.length - 1], null, "error");
    } finally {
      state.uploadingCount = Math.max(0, state.uploadingCount - 1);
    }
  }

  el.videoInput.value = "";
  updateExportButtons();
  if (failed.length) {
    // Keep the error on screen instead of covering it with a "Ready" message.
    const added = files.length - failed.length;
    setExportStatus(
      files.length === 1 ? failed[0] : `Added ${added} of ${files.length} clips. ${failed[0]}`,
      null,
      "error"
    );
  } else if (state.clips.length) {
    const clip = activeClip();
    setExportStatus(
      clip?.matched
        ? `Ready — matched ${clip.filename} at ${formatClock(clip.autoOffset, 1)}.`
        : `Loaded ${state.clips.length} ${state.clips.length === 1 ? "clip" : "clips"}. Pick a starting lyric line or nudge timing if needed.`
    );
  }
}

async function rematchClip(clipId, explicitProjectId = null) {
  const clip = state.clips.find((c) => c.id === clipId);
  if (!clip) return;
  const targetProject = explicitProjectId || state.selectedProjectId || "auto";
  setExportStatus(`Matching ${clip.filename}…`);
  try {
    const res = await fetch("/api/studio/match", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ video_id: clip.videoId || clip.id, project_id: targetProject }),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || "Could not match clip.");

    clip.projectId = data.project_id || clip.projectId;
    clip.projectName = data.project_name || clip.projectName;
    clip.autoOffset = Number(data.match?.offset_seconds) || 0;
    clip.nudge = 0;
    clip.placedLine = null;
    clip.confidence = Number(data.match?.confidence) || 0;
    clip.matched = Boolean(data.match?.matched);

    if (clip.projectId) await ensureProjectLoaded(clip.projectId);
    renderClipQueue();
    if (clip.id === state.activeClipId) {
      updateProjectMeta();
      updateSyncCard();
      syncSongAudio(true);
      await rebuildGroupsForActiveClip();
    }
    setExportStatus(
      clip.matched
        ? `Matched ${clip.filename} at ${formatClock(clip.autoOffset, 1)} (${Math.round(clip.confidence * 100)}%).`
        : `No strong audio match for ${clip.filename} — pick a starting line below.`
    );
  } catch (err) {
    setExportStatus(err.message || "Match failed.", null, "error");
  }
}

function removeClip(clipId) {
  const idx = state.clips.findIndex((c) => c.id === clipId);
  if (idx < 0) return;
  state.clips.splice(idx, 1);

  if (state.activeClipId === clipId) {
    const next = state.clips[Math.min(idx, state.clips.length - 1)] || null;
    if (next) {
      selectClip(next.id);
    } else {
      clearActiveClip();
    }
  }
  renderClipQueue();
  updateExportSummary();
  updateExportButtons();
}

function clearActiveClip() {
  state.activeClipId = null;
  state.displayGroups = [];
  stopRenderLoop();
  el.video.pause();
  el.video.removeAttribute("src");
  el.video.load();
  if (el.songAudio) el.songAudio.pause();
  el.stagePlayer.hidden = true;
  el.stageEmpty.hidden = false;
  el.syncCard.hidden = true;
  if (el.clipTrimBar) el.clipTrimBar.hidden = true;
  if (el.stageBar) el.stageBar.hidden = true;
  el.btnPlay.disabled = true;
  setTransportState(false, el.video.muted);
  el.scrubber.disabled = true;
  el.scrubber.value = "0";
  el.scrubber.max = "0";
  el.videoTime.textContent = "0:00 / 0:00";
  el.btnMute.disabled = true;
  el.btnDownloadMp4.hidden = true;
  updateProjectMeta();
  updateLookTarget();
  updateExportSummary();
  updateExportButtons();
}

async function selectClip(clipId) {
  const clip = state.clips.find((c) => c.id === clipId);
  if (!clip) return;
  state.activeClipId = clip.id;
  loadClipLook(clip);
  updateLookTarget();
  updateProjectMeta();

  el.stageEmpty.hidden = true;
  el.stagePlayer.hidden = false;

  el.video.pause();
  if (el.songAudio) el.songAudio.pause();
  el.video.src = clip.videoUrl;
  el.video.style.filter = videoCssFilter(state.style);
  el.video.load();

  el.btnPlay.disabled = false;
  setTransportState(false, el.video.muted);
  el.scrubber.disabled = false;
  el.scrubber.value = "0";
  el.scrubber.max = String(clip.duration || 0);
  el.videoTime.textContent = `0:00 / ${formatClock(clip.duration)}`;
  el.btnMute.disabled = false;

  // Auto-open timing adjustments only when a clip lacks a confident match
  setSyncAdjustOpen(!clip.matched && clip.placedLine == null);

  renderStageBar();
  applyStageShape();
  updateTrimBar();
  updateSyncCard();
  renderClipQueue();
  updateExportButtons();
  await rebuildGroupsForActiveClip();
  if (clip.trimStart > 0.01) {
    const seekToTrim = () => {
      el.video.currentTime = clip.trimStart;
      syncSongAudio(true);
      updateTransportUI();
      drawFrame();
    };
    if (el.video.readyState >= 1) {
      seekToTrim();
    } else {
      el.video.addEventListener("loadedmetadata", seekToTrim, { once: true });
    }
  } else {
    syncSongAudio(true);
  }
  resizeCanvas();
  drawFrame();
}

function clipTrimStart(clip) {
  return Math.max(0, Number(clip?.trimStart) || 0);
}

function clipTrimEnd(clip) {
  const dur = Number(clip?.duration) || Number(el.video?.duration) || 0;
  if (clip?.trimEnd != null && Number.isFinite(Number(clip.trimEnd))) {
    return Math.min(dur || Number(clip.trimEnd), Math.max(clipTrimStart(clip) + 0.5, Number(clip.trimEnd)));
  }
  return dur;
}

function isClipTrimmed(clip) {
  if (!clip) return false;
  const dur = Number(clip.duration) || 0;
  return clipTrimStart(clip) > 0.05 || (clip.trimEnd != null && dur > 0 && clip.trimEnd < dur - 0.05);
}

function updateTrimBar() {
  if (!el.clipTrimBar) return;
  const clip = activeClip();
  if (!clip) {
    el.clipTrimBar.hidden = true;
    return;
  }
  el.clipTrimBar.hidden = false;
  const start = clipTrimStart(clip);
  const end = clipTrimEnd(clip);
  const span = Math.max(0, end - start);
  el.trimRangeReadout.textContent = `${formatClock(start, 1)} – ${formatClock(end, 1)}`;
  el.trimDurBadge.textContent = `${span.toFixed(1)}s`;
  el.btnTrimReset.hidden = !isClipTrimmed(clip);
  if (el.btnSliceMoment) {
    el.btnSliceMoment.disabled = (Number(clip.duration) || 0) < 2;
  }
}

function setActiveClipTrimStart() {
  const clip = activeClip();
  if (!clip) return;
  const cur = Math.max(0, Number(el.video.currentTime) || 0);
  const end = clipTrimEnd(clip);
  if (end - cur < 0.5) {
    setExportStatus("Keep at least 0.5 seconds between start and end.", null, "warning");
    return;
  }
  clip.trimStart = Math.round(cur * 100) / 100;
  updateTrimBar();
  renderClipQueue();
  drawFrame();
}

function setActiveClipTrimEnd() {
  const clip = activeClip();
  if (!clip) return;
  const cur = Math.max(0, Number(el.video.currentTime) || 0);
  const start = clipTrimStart(clip);
  if (cur - start < 0.5) {
    setExportStatus("End must be at least 0.5 seconds after start.", null, "warning");
    return;
  }
  clip.trimEnd = Math.round(cur * 100) / 100;
  updateTrimBar();
  renderClipQueue();
  drawFrame();
}

function resetActiveClipTrim() {
  const clip = activeClip();
  if (!clip) return;
  clip.trimStart = 0;
  clip.trimEnd = null;
  updateTrimBar();
  renderClipQueue();
  drawFrame();
}

async function sliceMomentFromActiveClip() {
  const src = activeClip();
  if (!src) return;
  const dur = Number(src.duration) || Number(el.video.duration) || 0;
  if (dur < 2) return;

  const prevEnd = clipTrimEnd(src);
  const nextStart = prevEnd < dur - 1.5 ? Math.round(prevEnd * 100) / 100 : Math.min(Math.round((dur / 2) * 100) / 100, Math.max(0, dur - 2));
  const nextEnd = Math.min(dur, Math.round((nextStart + Math.min(12, dur - nextStart)) * 100) / 100);
  state.momentCounter += 1;
  const baseStem = src.filename.replace(/\.[^.]+$/, "").replace(/_moment\d+$/i, "");
  const extMatch = src.filename.match(/\.[^.]+$/);
  const ext = extMatch ? extMatch[0] : ".mp4";

  // Pick next pinned Song Era look if available so moments immediately have cohesive variety
  const pinnedIds = currentEraPresetIds();
  let nextStyle = { ...(src.style || state.style) };
  let nextPresetId = src.presetId;
  if (pinnedIds.length >= 2) {
    const idx = pinnedIds.indexOf(src.presetId);
    const chosenId = pinnedIds[(idx + 1) % pinnedIds.length];
    const preset = state.presets.find((p) => p.id === chosenId);
    if (preset) {
      const keep = preset.builtin !== false ? footageOf(nextStyle) : {};
      nextStyle = { ...DEFAULT_STYLE, ...(preset.style || {}), ...keep };
      nextPresetId = preset.id;
    }
  }

  const momentClip = {
    ...src,
    id: `${src.videoId || src.id}_m${state.momentCounter}`,
    videoId: src.videoId || src.id,
    filename: `${baseStem}_moment${state.momentCounter}${ext}`,
    momentLabel: `Moment ${state.momentCounter}`,
    trimStart: nextStart,
    trimEnd: nextEnd < dur - 0.1 ? nextEnd : null,
    job: null,
    jobs: [],
    style: nextStyle,
    presetId: nextPresetId,
  };

  const insertAt = state.clips.findIndex((c) => c.id === src.id);
  state.clips.splice(insertAt >= 0 ? insertAt + 1 : state.clips.length, 0, momentClip);
  renderClipQueue();
  updateExportSummary();
  updateExportButtons();
  await selectClip(momentClip.id);
  setExportStatus(`Added ${momentClip.momentLabel} (${formatClock(momentClip.trimStart, 1)} – ${formatClock(clipTrimEnd(momentClip), 1)}). Adjust start/end or pick a hook.`, null, "ready");
}

function setSafeZonesVisible(visible) {
  state.showSafeZones = Boolean(visible);
  if (el.stageSafeZones) el.stageSafeZones.hidden = !state.showSafeZones;
  if (el.btnSafeZones) {
    el.btnSafeZones.setAttribute("aria-pressed", String(state.showSafeZones));
    el.btnSafeZones.classList.toggle("is-active", state.showSafeZones);
  }
  try {
    localStorage.setItem("lyricStudio.safeZones", state.showSafeZones ? "1" : "0");
  } catch {
    // Ignore storage failures
  }
}

function captureClipThumb(clip) {
  if (!clip?.videoUrl || clip.thumbUrl) return;
  const probe = document.createElement("video");
  probe.muted = true;
  probe.playsInline = true;
  probe.preload = "auto";
  probe.crossOrigin = "anonymous";
  probe.src = clip.videoUrl;
  let captured = false;

  const finish = () => {
    probe.removeAttribute("src");
    probe.load();
  };

  probe.addEventListener("loadeddata", () => {
    const seekTo = Math.min(0.4, Math.max(0, (Number(probe.duration) || 0) * 0.1));
    if (seekTo > 0.05) {
      try { probe.currentTime = seekTo; } catch { draw(); }
    } else {
      draw();
    }
  }, { once: true });

  const draw = () => {
    if (captured || !probe.videoWidth || !probe.videoHeight) return;
    captured = true;
    try {
      const targetH = 96;
      const targetW = Math.max(48, Math.round((probe.videoWidth / probe.videoHeight) * targetH));
      const c = document.createElement("canvas");
      c.width = targetW;
      c.height = targetH;
      const g = c.getContext("2d");
      if (g) {
        g.drawImage(probe, 0, 0, targetW, targetH);
        clip.thumbUrl = c.toDataURL("image/jpeg", 0.72);
        const img = el.clipQueue.querySelector(`[data-thumb-for="${CSS.escape(clip.id)}"]`);
        if (img) {
          img.src = clip.thumbUrl;
          img.hidden = false;
          img.parentElement?.classList.add("has-thumb");
        }
      }
    } catch {
      // Ignore thumbnail capture failure; placeholder stays visible.
    } finally {
      finish();
    }
  };

  probe.addEventListener("seeked", draw, { once: true });
  probe.addEventListener("error", finish, { once: true });
}

function summarizeClipJobs(clip) {
  const jobs = Array.isArray(clip.jobs) && clip.jobs.length ? clip.jobs : (clip.job ? [clip.job] : []);
  if (!jobs.length) return null;
  const done = jobs.filter((j) => j.status === "done");
  const failed = jobs.filter((j) => isJobError(j));
  const pending = jobs.filter((j) => j.status !== "done" && !isJobError(j));
  if (pending.length) {
    const avg = jobs.reduce((acc, j) => acc + (j.status === "done" ? 1 : jobProgressRatio(j)), 0) / jobs.length;
    return { status: "rendering", pct: Math.round(avg * 100), count: jobs.length };
  }
  if (done.length && !failed.length) {
    return { status: "done", count: done.length, first: done[0] };
  }
  if (failed.length && !done.length) {
    return { status: "error", error: failed[0].error || "" };
  }
  return { status: "partial", done: done.length, total: jobs.length, first: done[0] };
}

function renderClipQueue() {
  updateLookTarget();
  el.clipCount.textContent = `${state.clips.length} ${state.clips.length === 1 ? "clip" : "clips"}`;
  el.videoDropzone.classList.toggle("is-compact", state.clips.length > 0);
  const strong = el.videoDropzone.querySelector("strong");
  if (strong) strong.textContent = state.clips.length > 0 ? "Add more clips" : "Add video clips";

  el.clipQueue.replaceChildren();

  if (!state.clips.length) {
    const p = document.createElement("p");
    p.className = "clip-queue-empty";
    p.textContent = "No clips added yet.";
    el.clipQueue.appendChild(p);
    return;
  }

  for (const clip of state.clips) {
    const item = document.createElement("div");
    item.className = `clip-item${clip.id === state.activeClipId ? " is-active" : ""}`;
    item.tabIndex = 0;
    item.setAttribute("role", "button");
    item.setAttribute("aria-pressed", String(clip.id === state.activeClipId));

    item.addEventListener("click", (e) => {
      if (e.target.closest("button, a")) return;
      selectClip(clip.id);
    });
    item.addEventListener("keydown", (e) => {
      if ((e.key === "Enter" || e.key === " ") && !e.target.closest("button, a")) {
        e.preventDefault();
        selectClip(clip.id);
      }
    });

    const thumbWrap = document.createElement("div");
    thumbWrap.className = `clip-thumb${clip.thumbUrl ? " has-thumb" : ""}`;
    const thumbImg = document.createElement("img");
    thumbImg.alt = "";
    thumbImg.dataset.thumbFor = clip.id;
    if (clip.thumbUrl) {
      thumbImg.src = clip.thumbUrl;
    } else {
      thumbImg.hidden = true;
    }
    const thumbIcon = document.createElement("span");
    thumbIcon.className = "clip-thumb-fallback";
    thumbIcon.setAttribute("aria-hidden", "true");
    thumbIcon.innerHTML = '<svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24"><rect x="3" y="5" width="14" height="14" rx="2"/><path d="M17 10l4-2v8l-4-2"/></svg>';
    thumbWrap.append(thumbIcon, thumbImg);

    const body = document.createElement("div");
    body.className = "clip-item-body";

    const top = document.createElement("div");
    top.className = "clip-item-top";

    const name = document.createElement("strong");
    name.className = "clip-filename";
    name.textContent = clip.filename;
    name.title = clip.filename;

    const dur = document.createElement("span");
    dur.className = "clip-duration";
    dur.textContent = formatClock(clip.duration);

    top.append(name, dur);

    const metaLine = document.createElement("div");
    metaLine.className = "clip-meta-line";

    const dot = document.createElement("span");
    dot.className = "clip-status-dot";
    const metaText = document.createElement("span");
    metaText.className = "clip-meta-text";

    const lookSpan = document.createElement("span");
    lookSpan.dataset.lookFor = clip.id;
    lookSpan.textContent = lookName(clip.presetId);

    if (clip.placedLine != null || clip.matched) {
      dot.classList.add("is-matched");
      const timePart = document.createTextNode(`${formatClock(effectiveOffset(clip), 1)} · `);
      metaText.append(timePart, lookSpan);
    } else if (clip.projectId) {
      dot.classList.add("is-warn");
      metaText.append(document.createTextNode("Needs sync · "), lookSpan);
    } else {
      dot.classList.add("is-neutral");
      metaText.append(document.createTextNode("No song · "), lookSpan);
    }
    metaLine.append(dot, metaText);

    const badges = document.createElement("div");
    badges.className = "clip-badges";

    const jobState = summarizeClipJobs(clip);
    if (jobState) {
      if (jobState.status === "done" && jobState.first?.download_url) {
        const dl = document.createElement("a");
        dl.className = "clip-badge is-done";
        dl.href = jobState.first.download_url;
        dl.download = jobState.first.filename || `${clip.filename.replace(/\.[^.]+$/, "")}_lyrics.mp4`;
        dl.textContent = jobState.count > 1 ? `Done · ${jobState.count} sizes` : "Done · Download";
        badges.appendChild(dl);
      } else if (jobState.status === "partial" && jobState.first?.download_url) {
        const dl = document.createElement("a");
        dl.className = "clip-badge is-warn";
        dl.href = jobState.first.download_url;
        dl.download = jobState.first.filename || "lyric_video.mp4";
        dl.textContent = `${jobState.done}/${jobState.total} exported`;
        badges.appendChild(dl);
      } else if (jobState.status === "error") {
        const err = document.createElement("span");
        err.className = "clip-badge is-error";
        err.textContent = "Export failed";
        err.title = jobState.error || "";
        badges.appendChild(err);
      } else {
        const prog = document.createElement("span");
        prog.className = "clip-badge is-rendering";
        prog.textContent = `Rendering ${jobState.pct}%`;
        badges.appendChild(prog);
      }
    }

    const actions = document.createElement("div");
    actions.className = "clip-item-actions";

    const rematchBtn = document.createElement("button");
    rematchBtn.type = "button";
    rematchBtn.className = "clip-mini-btn";
    rematchBtn.textContent = "Re-match";
    rematchBtn.addEventListener("click", () => rematchClip(clip.id));

    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "clip-mini-btn is-danger";
    removeBtn.textContent = "Remove";
    removeBtn.addEventListener("click", () => removeClip(clip.id));

    actions.append(rematchBtn, removeBtn);
    body.append(top, metaLine);
    if (badges.childElementCount) body.append(badges);
    body.append(actions);
    item.append(thumbWrap, body);
    el.clipQueue.appendChild(item);
  }
}

/* ---------- Timing Sync Nudge ---------- */

function updateSyncCard() {
  const clip = activeClip();
  if (!clip) {
    el.syncCard.hidden = true;
    return;
  }
  el.syncCard.hidden = false;
  const eff = effectiveOffset(clip);
  el.syncReadout.textContent = formatClock(eff, 2);
  el.nudgeSlider.value = String(Math.max(-2, Math.min(2, clip.nudge)));
  syncRangeFill(el.nudgeSlider);
  if (el.nudgeReset) el.nudgeReset.hidden = Math.abs(clip.nudge) < 0.001;
  const sign = clip.nudge > 0 ? "+" : "";
  el.nudgeDelta.textContent = `${sign}${clip.nudge.toFixed(2)}s`;

  if (el.syncStatusPill) {
    el.syncStatusPill.hidden = false;
    if (clip.nudge !== 0) {
      el.syncStatusPill.className = "sync-status-pill is-accent";
      el.syncStatusPill.textContent = `Nudged ${sign}${clip.nudge.toFixed(2)}s`;
    } else if (clip.placedLine != null) {
      el.syncStatusPill.className = "sync-status-pill is-matched";
      el.syncStatusPill.textContent = "Manual start";
    } else if (clip.matched) {
      el.syncStatusPill.className = "sync-status-pill is-matched";
      el.syncStatusPill.textContent = `Matched · ${Math.round((clip.confidence || 0) * 100)}%`;
    } else if (clipProjectId(clip)) {
      el.syncStatusPill.className = "sync-status-pill is-warn";
      el.syncStatusPill.textContent = "Pick a starting line";
    } else {
      el.syncStatusPill.hidden = true;
    }
  }

  renderPlaceInSong();
}

function setActiveClipNudge(value) {
  const clip = activeClip();
  if (!clip) return;
  clip.nudge = Math.round(Math.max(-2, Math.min(2, value)) * 100) / 100;
  updateSyncCard();
  renderClipQueue();
  syncSongAudio(true);
  drawFrame();
}

/* ---------- Live Canvas Preview ---------- */

function resizeCanvas() {
  const rect = el.stagePlayer.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const targetW = Math.round(rect.width * dpr);
  const targetH = Math.round(rect.height * dpr);
  if (el.canvas.width !== targetW || el.canvas.height !== targetH) {
    el.canvas.width = targetW;
    el.canvas.height = targetH;
  }
}

function drawFrame() {
  if (!ctx || el.stagePlayer.hidden) return;
  resizeCanvas();
  const w = el.canvas.width;
  const h = el.canvas.height;
  if (w <= 0 || h <= 0) return;

  ctx.clearRect(0, 0, w, h);

  const clip = activeClip();
  if (!clip) return;

  state.frameCount += 1;
  drawVideoTexturesOverlay(ctx, w, h, state.style, state.frameCount);

  const curVideoTime = Number(el.video.currentTime) || 0;
  const clipTime = Math.max(0, curVideoTime - clipTrimStart(clip));
  const songTime = curVideoTime + effectiveOffset(clip);
  if (state.displayGroups.length || String(state.style.hook_text || "").trim()) {
    renderOverlayFrame(ctx, w, h, songTime, state.displayGroups, state.style, clipTime);
  }
  updateSongMapPlayhead();
}

function startRenderLoop() {
  if (state.rafId) return;
  const tick = () => {
    drawFrame();
    if (!el.video.paused && !el.video.ended) {
      state.rafId = requestAnimationFrame(tick);
    } else {
      state.rafId = 0;
    }
  };
  state.rafId = requestAnimationFrame(tick);
}

function stopRenderLoop() {
  if (state.rafId) {
    cancelAnimationFrame(state.rafId);
    state.rafId = 0;
  }
}

function setTransportState(playing, muted) {
  el.btnPlay.dataset.state = playing ? "playing" : "paused";
  el.btnPlay.setAttribute("aria-label", playing ? "Pause" : "Play");
  el.btnPlay.title = playing ? "Pause (Space)" : "Play (Space)";
  el.btnMute.dataset.state = muted ? "muted" : "sound";
  el.btnMute.setAttribute("aria-label", muted ? "Unmute" : "Mute");
  el.btnMute.title = muted ? "Unmute (M)" : "Mute (M)";
}

function updateTransportUI() {
  const dur = Number(el.video.duration) || activeClip()?.duration || 0;
  const cur = Number(el.video.currentTime) || 0;
  if (dur > 0) el.scrubber.max = String(dur);
  el.scrubber.value = String(Math.min(cur, dur || cur));
  syncRangeFill(el.scrubber);
  el.videoTime.textContent = `${formatClock(cur)} / ${formatClock(dur)}`;
  setTransportState(!el.video.paused, el.video.muted);
  updateSongMapPlayhead();
}

let flashTimer = 0;
function triggerPlayFlash(playing) {
  if (!el.stagePlayFlash) return;
  clearTimeout(flashTimer);
  el.stagePlayFlash.dataset.icon = playing ? "play" : "pause";
  el.stagePlayFlash.classList.remove("is-visible");
  void el.stagePlayFlash.offsetWidth;
  el.stagePlayFlash.classList.add("is-visible");
  flashTimer = setTimeout(() => el.stagePlayFlash.classList.remove("is-visible"), 420);
}

async function toggleVideoPlay(showFlash = false) {
  if (!activeClip()) return;
  if (el.video.paused) {
    try {
      await el.video.play();
      syncSongAudio(true);
      if (showFlash) triggerPlayFlash(true);
    } catch {
      // Browser autoplay guard
    }
  } else {
    el.video.pause();
    syncSongAudio();
    if (showFlash) triggerPlayFlash(false);
  }
}

/* ---------- Export ---------- */

function updateExportButtons() {
  const clip = activeClip();
  const hasActive = Boolean(clip);
  const projId = clipProjectId(clip);
  const { frames } = exportSettings();
  const hasFrame = frames.length > 0;
  const busy = state.isExporting || state.uploadingCount > 0;

  el.btnExportOne.disabled = !hasActive || !projId || !hasFrame || busy;
  el.btnExportOne.textContent = frames.length > 1 ? `Export ${frames.length} Sizes` : "Export Video";

  if (el.btnTrialReels) {
    el.btnTrialReels.disabled = !hasActive || !projId || !hasFrame || busy;
  }

  if (state.clips.length >= 2) {
    el.btnExportAll.hidden = false;
    const totalCount = state.clips.length * Math.max(1, frames.length);
    el.btnExportAll.textContent = `Export All (${totalCount})`;
    const anyReady = state.clips.some((c) => clipProjectId(c));
    el.btnExportAll.disabled = !anyReady || !hasFrame || busy;
  } else {
    el.btnExportAll.hidden = true;
  }

  const jobState = clip ? summarizeClipJobs(clip) : null;
  if (jobState && (jobState.status === "done" || jobState.status === "partial") && jobState.first?.download_url) {
    el.btnDownloadMp4.hidden = false;
    el.btnDownloadMp4.href = jobState.first.download_url;
    el.btnDownloadMp4.download = jobState.first.filename || "lyric_video.mp4";
    el.btnDownloadMp4.textContent = jobState.count > 1 ? "Download First MP4" : "Download MP4";
  } else {
    el.btnDownloadMp4.hidden = true;
  }
}

async function startRender(clipsToRender) {
  const { frames, quality, sound } = exportSettings();
  if (!frames.length) {
    switchTab("export");
    setExportStatus("Tick at least one frame size before exporting.", null, "warning");
    return;
  }

  const items = [];
  const itemClipIds = [];
  for (const clip of clipsToRender) {
    const projectId = clipProjectId(clip);
    if (!projectId) continue;
    const stem = clip.filename.replace(/\.[^.]+$/, "");
    const trimStart = clipTrimStart(clip);
    const trimEnd = isClipTrimmed(clip) ? clipTrimEnd(clip) : null;
    for (const frame of frames) {
      const suffix = frames.length === 1 && frame === "original" ? "" : `_${frame}`;
      const payloadItem = {
        video_id: clip.videoId || clip.id,
        project_id: projectId,
        offset_seconds: effectiveOffset(clip),
        trim_start_seconds: trimStart,
        style: { ...(clip.style || state.style) },
        output_frame: frame,
        quality,
        sound,
        output_name: `${stem}_lyrics${suffix}.mp4`,
      };
      if (trimEnd !== null) payloadItem.trim_end_seconds = trimEnd;
      items.push(payloadItem);
      itemClipIds.push(clip.id);
    }
  }

  if (!items.length) {
    setExportStatus("Pick a saved song before exporting.", null, "warning");
    return;
  }

  state.isExporting = true;
  updateExportButtons();
  setExportStatus(`Starting export for ${items.length} ${items.length === 1 ? "video" : "videos"}…`, 4);

  try {
    const res = await fetch("/api/studio/render", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items }),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || "Could not start render.");

    const jobs = data.jobs || [];
    for (const clip of clipsToRender) {
      clip.jobs = [];
      clip.job = null;
    }
    jobs.forEach((job, i) => {
      const targetClipId = itemClipIds[i];
      const clip = state.clips.find((c) => c.id === targetClipId);
      if (clip) {
        clip.jobs.push(job);
        clip.job = clip.jobs[0];
      }
    });
    renderClipQueue();
    pollJobs(jobs.map((j) => j.id));
  } catch (err) {
    state.isExporting = false;
    updateExportButtons();
    setExportStatus(err.message || "Export failed to start.", null, "error");
  }
}

function pollJobs(jobIds, batchMeta = null) {
  if (state.pollTimer) clearTimeout(state.pollTimer);
  const isTrialBatch = Boolean(batchMeta?.isTrialBatch);
  const batchNoun = isTrialBatch ? "Trial Reels" : "videos";

  const poll = async () => {
    let totalProgress = 0;
    let allFinished = true;
    let doneCount = 0;
    let errorCount = 0;
    let firstError = "";

    for (const jobId of jobIds) {
      try {
        const res = await fetch(`/api/studio/jobs/${encodeURIComponent(jobId)}`);
        const data = await res.json();
        if (!res.ok || !data.ok) continue;
        const job = data.job;
        if (!isTrialBatch) {
          for (const clip of state.clips) {
            const idx = (clip.jobs || []).findIndex((j) => j.id === jobId);
            if (idx >= 0) {
              clip.jobs[idx] = job;
              if (idx === 0) clip.job = job;
            } else if (clip.job?.id === jobId) {
              clip.job = job;
            }
          }
        }

        if (job.status === "done") {
          totalProgress += 1;
          doneCount += 1;
        } else if (isJobError(job)) {
          totalProgress += 1;
          errorCount += 1;
          if (!firstError && job.error) firstError = job.error;
        } else {
          totalProgress += Math.min(0.99, jobProgressRatio(job));
          allFinished = false;
        }
      } catch {
        allFinished = false;
      }
    }

    renderClipQueue();
    const avgPct = Math.round((totalProgress / Math.max(1, jobIds.length)) * 100);

    if (!allFinished) {
      setExportStatus(
        jobIds.length === 1
          ? `Rendering MP4… ${avgPct}%`
          : `Rendering ${jobIds.length} ${batchNoun} (${doneCount} done)… ${avgPct}%`,
        avgPct
      );
      state.pollTimer = setTimeout(poll, 700);
    } else {
      state.isExporting = false;
      updateExportButtons();
      if (errorCount > 0 && doneCount === 0) {
        const fallbackErr = state.clips.flatMap((c) => c.jobs || (c.job ? [c.job] : [])).find((j) => isJobError(j))?.error;
        setExportStatus(firstError || fallbackErr || "Export failed.", null, "error");
      } else if (errorCount > 0) {
        setExportStatus(`Exported ${doneCount} of ${jobIds.length} ${batchNoun} (${errorCount} failed).`, 100, "warning");
      } else {
        setExportStatus(
          isTrialBatch
            ? `All ${doneCount} Trial Reels exported. Click Exports to open them.`
            : doneCount === 1
              ? "MP4 ready. Click Download MP4 or open Exports."
              : `All ${doneCount} MP4 videos exported. Click Exports to view them.`,
          100,
          "ready"
        );
      }
    }
  };

  poll();
}

/* ---------- Trial Reels ---------- */

function getTrialOptions() {
  const pinnedIds = currentEraPresetIds();
  const useEra = Boolean(el.trialUseEra?.checked) && pinnedIds.length > 0;
  const hooks = String(el.trialHooksInput?.value || "")
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  return {
    vary_start: Boolean(el.trialVaryStart?.checked),
    snap_to_lyrics: Boolean(el.trialVaryStart?.checked),
    use_era_kit: useEra,
    hooks,
    vary_zoom: Boolean(el.trialVaryZoom?.checked),
    vary_position: Boolean(el.trialVaryPosition?.checked),
    vary_font: Boolean(el.trialVaryFont?.checked),
    vary_size: false,
    vary_color: Boolean(el.trialVaryColor?.checked),
  };
}

function updateTrialEraToggle() {
  if (!el.trialUseEra || !el.trialEraHint) return;
  const pinned = currentEraPresetIds();
  if (pinned.length > 0) {
    el.trialUseEra.disabled = false;
    el.trialEraHint.textContent = `${pinned.length} pinned ${pinned.length === 1 ? "look" : "looks"}`;
  } else {
    el.trialUseEra.checked = false;
    el.trialUseEra.disabled = true;
    el.trialEraHint.textContent = "Pin looks in Styles first";
  }
}

function updateTrialCountUI() {
  const count = Number(el.trialCount?.value) || 5;
  if (el.trialCount) syncRangeFill(el.trialCount);
  if (el.valTrialCount) el.valTrialCount.textContent = `${count} videos`;
  if (el.btnTrialExport) el.btnTrialExport.textContent = `Export ${count} Trial Reels`;
}

function renderTrialPreviewList(variations) {
  if (!el.trialPreviewList) return;
  el.trialPreviewList.replaceChildren();
  if (!variations.length) {
    const empty = document.createElement("p");
    empty.className = "studio-meta";
    empty.textContent = "No variations planned.";
    el.trialPreviewList.appendChild(empty);
    return;
  }

  for (const item of variations) {
    const s = item.summary || {};
    const row = document.createElement("div");
    row.className = "trial-preview-row";

    const num = document.createElement("span");
    num.className = "trial-preview-num";
    num.textContent = `#${item.index}`;

    const tags = document.createElement("div");
    tags.className = "trial-preview-tags";

    if (s.preset_name) {
      const eraTag = document.createElement("span");
      eraTag.className = "trial-tag trial-tag-era";
      eraTag.textContent = s.preset_name;
      eraTag.title = "Song Era look";
      tags.append(eraTag);
    } else {
      const fontSpec = FONT_MAP[s.font] || FONT_MAP.TikTokSans;
      const fontTag = document.createElement("span");
      fontTag.className = "trial-tag trial-tag-font";
      fontTag.style.fontFamily = fontSpec.family;
      fontTag.textContent = `${fontSpec.label} ${s.font_size || 72}`;
      tags.append(fontTag);
    }

    const startLabel = s.start_lyric
      ? `“${shorten(s.start_lyric, 22)}”`
      : (s.trim_start_seconds > 0 ? `+${Number(s.trim_start_seconds).toFixed(1)}s` : "0.0s");
    const startTag = document.createElement("span");
    startTag.className = "trial-tag";
    startTag.textContent = startLabel;
    startTag.title = s.start_lyric
      ? `Starts at ${Number(s.trim_start_seconds || 0).toFixed(1)}s on “${s.start_lyric}”`
      : "Start time offset";

    const zoomPct = Math.round((Number(s.video_zoom) || 1) * 100);
    const zoomTag = document.createElement("span");
    zoomTag.className = "trial-tag";
    zoomTag.textContent = `${zoomPct}%`;
    zoomTag.title = "Zoom level";

    const posPct = Math.round((Number(s.position_y) || 0.55) * 100);
    const posTag = document.createElement("span");
    posTag.className = "trial-tag";
    posTag.textContent = `Y ${posPct}%`;
    posTag.title = "Vertical lyric position";

    tags.append(startTag, zoomTag, posTag);

    if (s.hook_text) {
      const hookTag = document.createElement("span");
      hookTag.className = "trial-tag trial-tag-hook";
      hookTag.textContent = `Hook: ${shorten(s.hook_text, 28)}`;
      hookTag.title = s.hook_text;
      tags.append(hookTag);
    }

    const swatches = document.createElement("span");
    swatches.className = "trial-preview-swatches";
    const dotText = document.createElement("span");
    dotText.className = "trial-swatch-dot";
    dotText.style.background = s.text_color || "#FFFFFF";
    dotText.title = `Text ${s.text_color || "#FFFFFF"}`;
    const dotHi = document.createElement("span");
    dotHi.className = "trial-swatch-dot";
    dotHi.style.background = s.highlight_color || "#FFE600";
    dotHi.title = `Highlight ${s.highlight_color || "#FFE600"}`;
    swatches.append(dotText, dotHi);

    row.append(num, tags, swatches);
    el.trialPreviewList.appendChild(row);
  }
}

async function refreshTrialPlan() {
  const clip = activeClip();
  if (!clip || !el.trialPreviewList) return;
  updateTrialEraToggle();
  updateTrialCountUI();
  updateExportSummary();
  const count = Number(el.trialCount?.value) || 5;
  const trimStart = clipTrimStart(clip);
  const trimEnd = isClipTrimmed(clip) ? clipTrimEnd(clip) : null;

  try {
    const res = await fetch("/api/studio/trial-reels/plan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        video_id: clip.videoId || clip.id,
        project_id: clipProjectId(clip) || "",
        offset_seconds: effectiveOffset(clip),
        trim_start_seconds: trimStart,
        trim_end_seconds: trimEnd,
        style: { ...(clip.style || state.style) },
        count,
        options: getTrialOptions(),
        seed: state.trialSeed,
      }),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || "Could not plan variations.");
    state.trialVariations = data.variations || [];
    renderTrialPreviewList(state.trialVariations);
  } catch (err) {
    el.trialPreviewList.textContent = err.message || "Could not preview variations.";
  }
}

function openTrialReelsDialog() {
  const clip = activeClip();
  if (!clip || !el.trialDialog) return;
  const pinned = currentEraPresetIds();
  if (el.trialUseEra && pinned.length > 0) {
    el.trialUseEra.checked = true;
  }
  if (el.trialHooksInput && !el.trialHooksInput.value.trim() && String(state.style.hook_text || "").trim()) {
    el.trialHooksInput.value = String(state.style.hook_text).trim();
  }
  if (typeof el.trialDialog.showModal === "function") {
    el.trialDialog.showModal();
  } else {
    el.trialDialog.setAttribute("open", "");
  }
  refreshTrialPlan();
}

function closeTrialReelsDialog() {
  if (!el.trialDialog) return;
  if (typeof el.trialDialog.close === "function") {
    el.trialDialog.close();
  } else {
    el.trialDialog.removeAttribute("open");
  }
}

async function startTrialReelsExport() {
  const clip = activeClip();
  if (!clip) return;
  const projectId = clipProjectId(clip);
  if (!projectId) {
    setExportStatus("Pick a saved song before exporting.", null, "warning");
    closeTrialReelsDialog();
    return;
  }

  const { quality, sound } = exportSettings();
  const outputFrame = activePreviewFrame();
  const count = Number(el.trialCount?.value) || 5;
  const stem = clip.filename.replace(/\.[^.]+$/, "");
  const trimStart = clipTrimStart(clip);
  const trimEnd = isClipTrimmed(clip) ? clipTrimEnd(clip) : null;
  closeTrialReelsDialog();

  state.isExporting = true;
  updateExportButtons();
  setExportStatus(`Starting ${count} Trial Reels…`, 4);

  try {
    const res = await fetch("/api/studio/trial-reels", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        video_id: clip.videoId || clip.id,
        project_id: projectId,
        offset_seconds: effectiveOffset(clip),
        trim_start_seconds: trimStart,
        trim_end_seconds: trimEnd,
        style: { ...(clip.style || state.style) },
        output_frame: outputFrame,
        quality,
        sound,
        count,
        options: getTrialOptions(),
        seed: state.trialSeed,
        output_prefix: stem,
      }),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || "Could not start Trial Reels export.");

    const jobs = data.jobs || [];
    pollJobs(jobs.map((j) => j.id), { isTrialBatch: true });
  } catch (err) {
    state.isExporting = false;
    updateExportButtons();
    setExportStatus(err.message || "Trial Reels export failed to start.", null, "error");
  }
}

async function openExportsFolder() {
  try {
    const res = await fetch("/api/studio/open-exports", { method: "POST" });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || "Could not open exports folder.");
  } catch (err) {
    setExportStatus(err.message || "Could not open exports folder.", null, "error");
  }
}

/* ---------- Event Wiring ---------- */

el.projectSelect.addEventListener("change", async () => {
  state.selectedProjectId = el.projectSelect.value;
  updateProjectMeta();
  const clip = activeClip();
  if (state.selectedProjectId !== "auto") {
    await ensureProjectLoaded(state.selectedProjectId);
    updateEditButtons();
    if (!state.clips.length && songHasSavedEdit(state.selectedProjectId)) {
      await openEdit(state.selectedProjectId);
    } else if (clip) {
      clip.projectId = state.selectedProjectId;
      clip.placedLine = null;
      await rematchClip(clip.id, state.selectedProjectId);
    }
  }
  renderPlaceInSong();
  syncSongAudio(true);
  updateExportButtons();
});

// Swap song audio
el.btnSwapAudio?.addEventListener("click", () => el.swapAudioInput?.click());
el.swapAudioInput?.addEventListener("change", () => {
  const [file] = el.swapAudioInput.files || [];
  if (file) swapSongAudio(file);
});

// Song audio metadata readiness
el.songAudio?.addEventListener("loadedmetadata", () => syncSongAudio(true));

// Dropzones (both left panel dropzone & center stage)
function bindDropTarget(target) {
  ["dragenter", "dragover"].forEach((evt) => {
    target.addEventListener(evt, (e) => {
      e.preventDefault();
      target.classList.add("is-dragover");
    });
  });
  ["dragleave", "drop"].forEach((evt) => {
    target.addEventListener(evt, (e) => {
      e.preventDefault();
      target.classList.remove("is-dragover");
    });
  });
  target.addEventListener("drop", (e) => {
    const files = e.dataTransfer?.files;
    if (files?.length) uploadVideos(files);
  });
}

bindDropTarget(el.videoDropzone);
bindDropTarget(el.stageFrame);

el.videoInput.addEventListener("change", () => {
  if (el.videoInput.files?.length) uploadVideos(el.videoInput.files);
});
el.stageChooseBtn.addEventListener("click", () => el.videoInput.click());

// Stage pointer gesture: click to play/pause, vertical drag to reposition lyrics 1:1
let stageDrag = null;
el.stagePlayer.addEventListener("pointerdown", (e) => {
  if (e.button !== 0 || !activeClip()) return;
  el.stagePlayer.setPointerCapture(e.pointerId);
  stageDrag = {
    pointerId: e.pointerId,
    startY: e.clientY,
    startPos: Number(state.style.position_y) || 0.55,
    moved: false,
  };
});

el.stagePlayer.addEventListener("pointermove", (e) => {
  if (!stageDrag || e.pointerId !== stageDrag.pointerId) return;
  const dy = e.clientY - stageDrag.startY;
  if (!stageDrag.moved && Math.abs(dy) < 6) return;
  stageDrag.moved = true;
  el.stagePlayer.classList.add("is-dragging-lyrics");

  const rect = el.stagePlayer.getBoundingClientRect();
  if (rect.height <= 0) return;
  let nextPos = Math.max(0.12, Math.min(0.88, stageDrag.startPos + dy / rect.height));
  const snappedCenter = Math.abs(nextPos - 0.5) < 0.016;
  if (snappedCenter) nextPos = 0.5;
  const pct = Math.round(nextPos * 100);

  if (el.stageGuideLine) {
    el.stageGuideLine.hidden = false;
    el.stageGuideLine.style.top = `${pct}%`;
    el.stageGuideLine.classList.toggle("is-center", snappedCenter);
  }
  if (el.stagePosPill) {
    el.stagePosPill.hidden = false;
    el.stagePosPill.textContent = snappedCenter ? "50% · Center" : `${pct}%`;
  }
  state.style = { ...state.style, position_y: pct / 100 };
  el.ctrlPositionY.value = String(pct);
  el.valPositionY.textContent = `${pct}%`;
  syncRangeFill(el.ctrlPositionY);
  drawFrame();
});

const endStagePointer = (e, cancelled = false) => {
  if (!stageDrag || e.pointerId !== stageDrag.pointerId) return;
  const wasDrag = stageDrag.moved;
  stageDrag = null;
  el.stagePlayer.classList.remove("is-dragging-lyrics");
  if (el.stageGuideLine) el.stageGuideLine.hidden = true;
  if (el.stagePosPill) el.stagePosPill.hidden = true;
  if (wasDrag) {
    state.activePresetId = null;
    rememberStyle();
    storeLookOnActiveClip();
    el.presetsGrid.querySelectorAll(".preset-card.is-active").forEach((c) => {
      c.classList.remove("is-active");
      c.querySelector(".preset-card-btn")?.setAttribute("aria-pressed", "false");
    });
  } else if (!cancelled) {
    toggleVideoPlay(true);
  }
};

el.stagePlayer.addEventListener("pointerup", (e) => endStagePointer(e, false));
el.stagePlayer.addEventListener("pointercancel", (e) => endStagePointer(e, true));

// Click song map: jump inside the clip's range, or open Adjust timing if clicked outside
el.songMap?.addEventListener("click", (e) => {
  const clip = activeClip();
  const project = state.projectCache.get(clipProjectId(clip) || "");
  if (!clip || !project) return;
  const rect = el.songMap.getBoundingClientRect();
  if (rect.width <= 0) return;
  const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
  const total = songDuration(project) || 1;
  const clickedSongTime = ratio * total;
  const from = effectiveOffset(clip);
  const clipDur = Number(el.video.duration) || Number(clip.duration) || 0;
  if (clipDur > 0 && clickedSongTime >= from && clickedSongTime <= from + clipDur) {
    el.video.currentTime = Math.max(0, Math.min(clipDur, clickedSongTime - from));
    updateTransportUI();
    syncSongAudio(true);
    drawFrame();
  } else {
    setSyncAdjustOpen(true);
  }
});

// Stage audio pill toggles between song audio and clip's sound
el.stageAudioPill?.addEventListener("click", () => {
  const next = exportSettings().sound === "song" ? "clip" : "song";
  el.soundInputs.forEach((i) => { i.checked = i.value === next; });
  saveExportSettings();
  updateExportSummary();
  syncSongAudio(true);
  if (next === "song" && !clipProjectId(activeClip())) {
    setExportStatus("Pick a saved song to preview song audio.", null, "warning");
  }
});

// Export settings controls (sizes, quality, sound)
const onExportSettingsChange = () => {
  const { frames } = exportSettings();
  if (!state.previewFrame || !frames.includes(state.previewFrame)) {
    state.previewFrame = frames[0] || "original";
  }
  saveExportSettings();
  updateExportSummary();
  updateExportButtons();
  applyStageShape();
  syncSongAudio(true);
};

el.frameInputs.forEach((inp) => inp.addEventListener("change", onExportSettingsChange));
el.qualityInputs.forEach((inp) => inp.addEventListener("change", onExportSettingsChange));
el.soundInputs.forEach((inp) => inp.addEventListener("change", onExportSettingsChange));

el.exportSettingsChip?.addEventListener("click", () => switchTab("export"));

// Sync & Place in Song controls
el.btnSyncToggle?.addEventListener("click", () => setSyncAdjustOpen(!state.syncAdjustOpen));
el.placeLineSelect?.addEventListener("change", () => placeClipOnLine(el.placeLineSelect.value));
el.nudgeSlider.addEventListener("input", () => setActiveClipNudge(Number(el.nudgeSlider.value)));
el.nudgeMinus.addEventListener("click", () => {
  const clip = activeClip();
  if (clip) setActiveClipNudge(clip.nudge - 0.05);
});
el.nudgePlus.addEventListener("click", () => {
  const clip = activeClip();
  if (clip) setActiveClipNudge(clip.nudge + 0.05);
});
el.nudgeReset.addEventListener("click", () => setActiveClipNudge(0));

// Video transport events
el.btnPlay.addEventListener("click", toggleVideoPlay);
el.btnMute.addEventListener("click", () => {
  el.video.muted = !el.video.muted;
  if (el.songAudio) el.songAudio.muted = el.video.muted;
  updateTransportUI();
});
el.scrubber.addEventListener("input", () => {
  el.video.currentTime = Number(el.scrubber.value) || 0;
  updateTransportUI();
  syncSongAudio(true);
  drawFrame();
});

el.video.addEventListener("loadedmetadata", () => {
  applyStageShape();
  updateTransportUI();
  resizeCanvas();
  drawFrame();
});
el.video.addEventListener("loadeddata", () => {
  resizeCanvas();
  drawFrame();
});
el.video.addEventListener("play", () => {
  updateTransportUI();
  syncSongAudio(true);
  startRenderLoop();
});
el.video.addEventListener("pause", () => {
  updateTransportUI();
  syncSongAudio();
  stopRenderLoop();
  drawFrame();
});
el.video.addEventListener("ended", () => {
  updateTransportUI();
  syncSongAudio();
  stopRenderLoop();
  drawFrame();
});
el.video.addEventListener("timeupdate", () => {
  const clip = activeClip();
  if (clip && !el.video.paused && clip.trimEnd != null && Number(el.video.currentTime) >= clipTrimEnd(clip)) {
    el.video.pause();
    el.video.currentTime = clipTrimStart(clip);
    syncSongAudio(true);
  }
  updateTransportUI();
  syncSongAudio(false);
});
el.video.addEventListener("seeked", () => {
  syncSongAudio(true);
  drawFrame();
});

// Keyboard: Space play/pause, arrows skip, M mute
el.btnOpenEdit?.addEventListener("click", () => openEdit());
el.btnSaveEdit?.addEventListener("click", () => saveEdit());
el.btnSaveAs?.addEventListener("click", () => showSaveAs());
el.saveAsForm?.addEventListener("submit", (e) => {
  e.preventDefault();
  const name = el.saveAsName.value.trim();
  if (name) saveEditAs(name);
});
el.saveAsCancel?.addEventListener("click", () => {
  el.saveAsForm.hidden = true;
});
document.addEventListener("keydown", (e) => {
  if ((e.metaKey || e.ctrlKey) && !e.altKey && e.key.toLowerCase() === "s") {
    e.preventDefault();
    if (e.shiftKey) showSaveAs();
    else saveEdit();
  }
});

document.addEventListener("keydown", (e) => {
  if (e.metaKey || e.ctrlKey || e.altKey || !activeClip()) return;
  if (el.trialDialog?.open) return;
  if (e.code === "Space" && !isTypingTarget(e.target)) {
    e.preventDefault();
    toggleVideoPlay(true);
    return;
  }
  const typing = e.target instanceof HTMLElement &&
    (e.target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(e.target.tagName));
  if (typing) return;
  if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
    if (e.target instanceof HTMLElement && e.target.closest(".studio-tabs")) return;
    e.preventDefault();
    const step = (e.shiftKey ? 0.1 : 2) * (e.key === "ArrowLeft" ? -1 : 1);
    const dur = Number(el.video.duration) || activeClip()?.duration || 0;
    el.video.currentTime = Math.max(0, Math.min(dur || Infinity, (Number(el.video.currentTime) || 0) + step));
    updateTransportUI();
    syncSongAudio(true);
    drawFrame();
  } else if (e.key.toLowerCase() === "m" && !e.repeat) {
    el.video.muted = !el.video.muted;
    if (el.songAudio) el.songAudio.muted = el.video.muted;
    updateTransportUI();
  }
});

// Tabs (click + arrow-key navigation)
const tabList = Array.from(el.tabs);
tabList.forEach((tab, idx) => {
  tab.addEventListener("click", () => switchTab(tab.dataset.tab));
  tab.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    const nextIdx = (idx + (e.key === "ArrowRight" ? 1 : -1) + tabList.length) % tabList.length;
    switchTab(tabList[nextIdx].dataset.tab);
    tabList[nextIdx].focus();
  });
});

// Preset save form & Song Era Kit
el.savePresetForm.addEventListener("submit", saveCurrentPreset);
el.btnEraClear?.addEventListener("click", clearEraPresets);

// Safe zones & Clip Trimmer
el.btnSafeZones?.addEventListener("click", () => setSafeZonesVisible(!state.showSafeZones));
el.btnTrimIn?.addEventListener("click", setActiveClipTrimStart);
el.btnTrimOut?.addEventListener("click", setActiveClipTrimEnd);
el.btnTrimReset?.addEventListener("click", resetActiveClipTrim);
el.btnSliceMoment?.addEventListener("click", sliceMomentFromActiveClip);

// Top Hook Line controls
el.ctrlHookText?.addEventListener("input", () => {
  updateStyle({ hook_text: el.ctrlHookText.value });
});
el.hookDurationInputs.forEach((inp) => {
  inp.addEventListener("change", () => {
    if (inp.checked) updateStyle({ hook_duration: Number(inp.value) || 0 });
  });
});

// Text controls
el.displayModeInputs.forEach((inp) => {
  inp.addEventListener("change", () => {
    if (inp.checked) updateStyle({ display_mode: inp.value });
  });
});
el.ctrlLinesVisible.addEventListener("input", () => {
  updateStyle({ lines_visible: Number(el.ctrlLinesVisible.value) });
});
el.ctrlWordsPerChunk.addEventListener("input", () => {
  updateStyle({ words_per_chunk: Number(el.ctrlWordsPerChunk.value) });
});
el.animationInputs.forEach((inp) => {
  inp.addEventListener("change", () => {
    if (inp.checked) updateStyle({ animation: inp.value });
  });
});
el.ctrlFontSize.addEventListener("input", () => {
  updateStyle({ font_size: Number(el.ctrlFontSize.value) });
});
el.ctrlPositionY.addEventListener("input", () => {
  updateStyle({ position_y: Number(el.ctrlPositionY.value) / 100 });
});
el.positionModeInputs.forEach((inp) => {
  inp.addEventListener("change", () => {
    if (inp.checked) updateStyle({ position_mode: inp.value });
  });
});

el.swatchRows.forEach((row) => {
  const target = row.dataset.colorTarget;
  row.querySelectorAll(".swatch").forEach((sw) => {
    sw.addEventListener("click", () => updateStyle({ [target]: sw.dataset.color }));
  });
});
el.ctrlTextColor.addEventListener("input", () => {
  updateStyle({ text_color: el.ctrlTextColor.value.toUpperCase() });
});
el.ctrlHighlightColor.addEventListener("input", () => {
  updateStyle({ highlight_color: el.ctrlHighlightColor.value.toUpperCase() });
});
el.ctrlStrokeWidth.addEventListener("input", () => {
  updateStyle({ stroke_width: Number(el.ctrlStrokeWidth.value) });
});
el.alignInputs.forEach((inp) => {
  inp.addEventListener("change", () => {
    if (inp.checked) updateStyle({ text_align: inp.value });
  });
});
el.caseInputs.forEach((inp) => {
  inp.addEventListener("change", () => {
    if (!inp.checked) return;
    updateStyle({ uppercase: inp.value === "upper", lowercase: inp.value === "lower" });
  });
});
el.ctrlShadow.addEventListener("change", () => {
  updateStyle({ shadow: el.ctrlShadow.checked });
});
el.ctrlGlow.addEventListener("change", () => {
  updateStyle({ glow: el.ctrlGlow.checked });
});
el.ctrlBoxEnabled.addEventListener("change", () => {
  if (el.ctrlBoxEnabled.checked) {
    const selectedColor = Array.from(el.boxBgColorInputs).find((i) => i.checked)?.value || "#000000";
    updateStyle({ box_bg: selectedColor });
  } else {
    updateStyle({ box_bg: "none" });
  }
});
el.boxBgColorInputs.forEach((inp) => {
  inp.addEventListener("change", () => {
    if (inp.checked && el.ctrlBoxEnabled.checked) {
      updateStyle({ box_bg: inp.value });
    }
  });
});
el.ctrlBoxOpacity.addEventListener("input", () => {
  updateStyle({ box_opacity: Number(el.ctrlBoxOpacity.value) / 100 });
});

el.btnResetLook?.addEventListener("click", () => {
  updateStyle({
    color_grade: "none",
    texture_grain: 0,
    texture_vignette: 0,
    texture_dim: 0,
  });
});

// Video Look controls
el.gradeInputs.forEach((inp) => {
  inp.addEventListener("change", () => {
    if (inp.checked) updateStyle({ color_grade: inp.value });
  });
});
el.ctrlGrain.addEventListener("input", () => {
  updateStyle({ texture_grain: Number(el.ctrlGrain.value) });
});
el.ctrlVignette.addEventListener("input", () => {
  updateStyle({ texture_vignette: Number(el.ctrlVignette.value) });
});
el.ctrlDim.addEventListener("input", () => {
  updateStyle({ texture_dim: Number(el.ctrlDim.value) });
});

// Export buttons
el.btnExportOne.addEventListener("click", () => {
  const clip = activeClip();
  if (clip) startRender([clip]);
});
el.btnExportAll.addEventListener("click", () => {
  if (state.clips.length) startRender(state.clips);
});
el.btnTrialReels?.addEventListener("click", openTrialReelsDialog);
el.btnTrialClose?.addEventListener("click", closeTrialReelsDialog);
el.btnTrialCancel?.addEventListener("click", closeTrialReelsDialog);
el.btnTrialShuffle?.addEventListener("click", () => {
  state.trialSeed += 1;
  refreshTrialPlan();
});
el.btnTrialExport?.addEventListener("click", startTrialReelsExport);
el.trialCount?.addEventListener("input", refreshTrialPlan);
[
  el.trialVaryStart,
  el.trialUseEra,
  el.trialVaryZoom,
  el.trialVaryPosition,
  el.trialVaryFont,
  el.trialVaryColor,
].forEach((inp) => {
  inp?.addEventListener("change", refreshTrialPlan);
});
let trialHooksDebounce = 0;
el.trialHooksInput?.addEventListener("input", () => {
  clearTimeout(trialHooksDebounce);
  trialHooksDebounce = setTimeout(refreshTrialPlan, 220);
});
el.trialHookChips?.forEach((chip) => {
  chip.addEventListener("click", () => {
    if (!el.trialHooksInput) return;
    const text = chip.dataset.hook || "";
    const cur = el.trialHooksInput.value.trim();
    el.trialHooksInput.value = cur ? `${cur}\n${text}` : text;
    refreshTrialPlan();
  });
});
el.trialDialog?.addEventListener("click", (e) => {
  if (e.target === el.trialDialog) closeTrialReelsDialog();
});
el.btnOpenExports.addEventListener("click", openExportsFolder);

// Both replace other clips' looks, so they ask for a second click first.
confirmTap(el.btnMixLooks, mixLooksAcrossClips, {
  armedLabel: "Replace other looks?",
  armedAriaLabel: "Click again to give every other clip a different style",
});
confirmTap(el.btnSameLook, useLookOnAllClips, {
  armedLabel: "Apply to every clip?",
  armedAriaLabel: "Click again to use this look on every clip",
});

window.addEventListener("resize", () => {
  resizeCanvas();
  drawFrame();
});

// Re-draw once bundled fonts finish loading
if (document.fonts?.ready) {
  document.fonts.ready.then(() => drawFrame());
  // A font picked while paused loads after the first draw; repaint when it lands.
  document.fonts.addEventListener?.("loadingdone", () => drawFrame());
}

/* ---------- Init ---------- */

try {
  setSafeZonesVisible(localStorage.getItem("lyricStudio.safeZones") === "1");
} catch {
  // Ignore storage failures
}
loadExportSettings();
buildFontPicker();
syncControlsFromStyle();
updateExportSummary();
updateExportButtons();
Promise.all([loadProjects(), loadPresets()]);
