const $ = (selector) => document.querySelector(selector);

const PACK_LIMIT = 60;
const initialProject = new URLSearchParams(window.location.search).get("project") || "";

const el = {
  song: $("#pack-song"),
  songMeta: $("#pack-song-meta"),
  uploadFields: $("#pack-upload-fields"),
  count: $("#pack-count"),
  audio: $("#pack-audio"),
  audioName: $("#pack-audio-name"),
  timing: $("#pack-timing"),
  timingName: $("#pack-timing-name"),
  sample: $("#pack-sample"),
  sampleName: $("#pack-sample-name"),
  name: $("#pack-name"),
  looks: $("#pack-looks"),
  hooks: $("#pack-hooks"),
  captions: $("#pack-captions"),
  lyrics: $("#pack-lyrics"),
  hookLengths: $("#pack-hook-lengths"),
  fps: $("#pack-fps"),
  horizontal: $("#pack-horizontal"),
  button: $("#pack-button"),
  status: $("#pack-status"),
  result: $("#pack-result"),
  projects: $("#pack-projects"),
  openFcp: $("#pack-open-fcp"),
  reveal: $("#pack-reveal"),
};

let lastPack = null;
let savedSongs = [];
let building = false;

function usingSavedSong() {
  return Boolean(el.song.value);
}

function formatClock(seconds) {
  const s = Math.max(0, Math.round(Number(seconds) || 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function syncSongChoice() {
  const saved = savedSongs.find((song) => song.id === el.song.value);
  el.uploadFields.hidden = Boolean(saved);
  el.songMeta.textContent = saved
    ? [`${saved.word_count || 0} timed words`, saved.audio_duration ? formatClock(saved.audio_duration) : ""]
      .filter(Boolean).join(" · ")
    : savedSongs.length ? "Or pick a song you already timed above." : "";
  if (el.status.classList.contains("error")) setStatus("");
  if (!el.status.textContent) setStatus(saved ? "Ready when you are." : "Choose the song audio and its lyric timing.");
}

async function loadSavedSongs() {
  try {
    const response = await fetch("/api/projects");
    const payload = await response.json();
    if (!response.ok || !payload.ok) throw new Error();
    savedSongs = payload.projects || [];
  } catch {
    savedSongs = [];
  }
  const uploadOption = el.song.lastElementChild;
  for (const song of savedSongs) {
    const option = document.createElement("option");
    option.value = song.id;
    option.textContent = song.name || song.audio_filename || "Untitled song";
    el.song.insertBefore(option, uploadOption);
  }
  if (savedSongs.length) {
    const wanted = savedSongs.some((song) => song.id === initialProject) ? initialProject : savedSongs[0].id;
    el.song.value = wanted;
  }
  setStatus("");
  syncSongChoice();
}

// Upper bound: lengths that would pick the same lyrics are skipped when the pack is made.
function updateCount() {
  const hooks = Number(el.hooks.value) || 0;
  const lengths = new Set(hookLengthList()).size;
  const looks = selectedLooks().length;
  const modes = selectedModes().length;
  const full = 1 + (el.horizontal.checked ? 1 : 0);
  const hookClips = hooks * lengths * looks * modes;
  const total = full + hookClips;
  const over = total > PACK_LIMIT;
  el.count.classList.toggle("is-over", over);
  el.count.textContent = over
    ? `Up to ${total} clips — the limit is ${PACK_LIMIT}. Turn off a look, length or text style.`
    : `Up to ${total} clips: ${full} full song + ${hookClips} hook clips (${hooks} hooks × ${lengths} ${lengths === 1 ? "length" : "lengths"} × ${looks} ${looks === 1 ? "look" : "looks"} × ${modes} text ${modes === 1 ? "style" : "styles"}).`;
  el.button.disabled = over || building;
}

function setStatus(message, mode = "") {
  el.status.textContent = message;
  el.status.className = `status ${mode}`.trim();
}

function showFileName(input, label, empty) {
  input.addEventListener("change", () => {
    const [file] = input.files;
    label.textContent = file ? file.name : empty;
  });
}

showFileName(el.audio, el.audioName, "Choose audio");
showFileName(el.timing, el.timingName, "Choose .csv, .json, .rtf or .lrc");
showFileName(el.sample, el.sampleName, "FCPXML of one title styled in Final Cut");

function selectedModes() {
  return ["build", "word", "line"].filter((mode) => $(`#mode-${mode}`).checked);
}

function selectedLooks() {
  return [...el.looks.querySelectorAll("input:checked")].map((box) => box.value);
}

function captionList() {
  return el.captions.value.split("\n").map((line) => line.trim()).filter(Boolean);
}

function hookLengthList() {
  return el.hookLengths.value.split(",").map((part) => Number(part.trim())).filter((n) => Number.isFinite(n) && n > 0);
}

async function makePack() {
  const [audio] = el.audio.files;
  const [timing] = el.timing.files;
  const projectId = el.song.value;
  if (!projectId && (!audio || !timing)) {
    setStatus("Choose the song audio and its lyric timing file.", "error");
    return;
  }
  const modes = selectedModes();
  if (!modes.length) {
    setStatus("Turn on at least one text style under Clips.", "error");
    return;
  }
  const looks = selectedLooks();
  if (!looks.length) {
    setStatus("Tick at least one look.", "error");
    return;
  }
  const hookLengths = hookLengthList();
  if (!hookLengths.length) {
    setStatus("Type a hook length in seconds, like 20.", "error");
    return;
  }
  const form = new FormData();
  if (!projectId) {
    form.append("audio", audio);
    form.append("timing", timing);
  }
  if (el.sample.files[0]) form.append("sample", el.sample.files[0]);
  form.append("lyrics", el.lyrics.value);
  form.append("options", JSON.stringify({
    project_id: projectId || undefined,
    name: el.name.value.trim(),
    looks,
    hooks: Number(el.hooks.value),
    hook_lengths: hookLengths,
    captions: captionList(),
    modes,
    horizontal: el.horizontal.checked,
    fps: el.fps.value,
  }));
  building = true;
  el.button.disabled = true;
  el.result.hidden = true;
  el.projects.hidden = true;
  setStatus("Making the content pack.");
  try {
    const response = await fetch("/api/content-pack", { method: "POST", body: form });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "Could not make the content pack.");
    lastPack = payload;
    el.projects.replaceChildren(...payload.projects.map((project) => {
      const item = document.createElement("li");
      item.textContent = `${project.name} · ${Math.round(project.length)} s`;
      return item;
    }));
    el.projects.hidden = false;
    el.result.hidden = false;
    const warnings = payload.warnings.length ? ` Check: ${payload.warnings.join(" ")}` : "";
    setStatus(`${payload.projects.length} projects saved to ${payload.folder}.${warnings}`, warnings ? "warning" : "ready");
  } catch (error) {
    setStatus(error.message, "error");
  } finally {
    building = false;
    updateCount();
  }
}

async function openPack(action) {
  if (!lastPack) return;
  try {
    const response = await fetch("/api/content-pack/open", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, path: lastPack.fcpxml }),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "Could not open the pack.");
  } catch (error) {
    setStatus(error.message, "error");
  }
}

el.button.addEventListener("click", makePack);
el.openFcp.addEventListener("click", () => openPack("fcp"));
el.reveal.addEventListener("click", () => openPack("finder"));

el.song.addEventListener("change", () => {
  setStatus("");
  syncSongChoice();
});

el.form = $("#pack-form");
el.form.addEventListener("input", updateCount);
el.form.addEventListener("change", updateCount);

function syncCaptionIdeaPills() {
  const active = new Set(captionList());
  document.querySelectorAll(".caption-idea").forEach((button) => {
    const idea = button.dataset.caption || "";
    const on = active.has(idea);
    button.classList.toggle("is-active", on);
    button.setAttribute("aria-pressed", String(on));
  });
}

document.querySelectorAll(".caption-idea").forEach((button) => {
  button.addEventListener("click", () => {
    const idea = button.dataset.caption || "";
    const existing = captionList();
    if (existing.includes(idea)) {
      el.captions.value = existing.filter((line) => line !== idea).join("\n");
    } else {
      el.captions.value = [...existing, idea].join("\n");
    }
    el.captions.focus();
    syncCaptionIdeaPills();
    updateCount();
  });
});

el.captions.addEventListener("input", syncCaptionIdeaPills);

syncCaptionIdeaPills();
updateCount();
loadSavedSongs();
