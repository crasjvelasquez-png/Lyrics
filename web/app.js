import { confirmTap, postFormWithProgress } from "/ui.js";

const elements = {
  projectName: document.querySelector("#project-name"),
  audio: document.querySelector("#audio-file"),
  audioFileName: document.querySelector("#audio-file-name"),
  audioFileHint: document.querySelector("#audio-file-hint"),
  lyricsStats: document.querySelector("#lyrics-stats"),
  lyrics: document.querySelector("#lyrics-text"),
  outputName: document.querySelector("#output-name"),
  format: document.querySelector("#format"),
  fps: document.querySelector("#fps"),
  uppercase: document.querySelector("#uppercase"),
  manualTimingButton: document.querySelector("#manual-timing-button"),
  manualStatus: document.querySelector("#manual-status"),
  projectsList: document.querySelector("#projects-list"),
  projectsCount: document.querySelector("#projects-count"),
  projectsSearchWrap: document.querySelector("#projects-search-wrap"),
  projectsSearch: document.querySelector("#projects-search"),
};

let allSavedProjects = [];

function formatDuration(seconds) {
  const s = Math.max(0, Number(seconds) || 0);
  const mins = Math.floor(s / 60);
  const rem = Math.floor(s % 60);
  return `${mins}:${String(rem).padStart(2, "0")}`;
}

function formatBytes(bytes) {
  const n = Number(bytes) || 0;
  if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(n / 1024))} KB`;
}

function formatWhen(iso) {
  const date = iso ? new Date(iso) : null;
  if (!date || Number.isNaN(date.getTime())) return "";
  const days = Math.floor((Date.now() - date.getTime()) / 86400000);
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  if (days < 7) return date.toLocaleDateString(undefined, { weekday: "long" });
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function lyricCounts() {
  const text = elements.lyrics.value;
  const lines = text.split(/\r?\n/).filter((line) => line.trim() && !/^\s*\[[^\]]*\]\s*$/.test(line));
  const words = lines.join(" ").split(/\s+/).filter(Boolean);
  return { lines: lines.length, words: words.length };
}

function updateReadiness() {
  const { lines, words } = lyricCounts();
  elements.lyricsStats.textContent = words
    ? `${lines} ${lines === 1 ? "line" : "lines"} · ${words} ${words === 1 ? "word" : "words"}`
    : "";
  if (elements.manualStatus.classList.contains("error") || elements.manualTimingButton.disabled) return;
  const hasAudio = Boolean(elements.audio.files?.length);
  elements.manualTimingButton.classList.toggle("is-ready", Boolean(hasAudio && words));
  if (hasAudio && words) {
    setManualStatus("Ready. Start timing when you are.", "ready");
  } else if (hasAudio) {
    setManualStatus("Now paste the lyrics.");
  } else if (words) {
    setManualStatus("Now choose the song file.");
  } else {
    setManualStatus("Choose a song and paste its lyrics to begin.");
  }
}

function deriveProjectName(file) {
  const typed = elements.projectName?.value.trim();
  if (typed) return typed;
  if (!file?.name) return "";
  return file.name.replace(/\.[^.]+$/, "").trim();
}

function manualOptionsPayload(audioFile) {
  return {
    project_name: deriveProjectName(audioFile),
    output_name: elements.outputName.value,
    format: elements.format.value,
    fps: elements.fps.value,
    uppercase: elements.uppercase.checked,
  };
}

function setManualStatus(message, mode = "") {
  elements.manualStatus.textContent = message;
  elements.manualStatus.className = `status ${mode}`.trim();
}

async function openManualTiming() {
  const [audioFile] = elements.audio.files;
  if (!audioFile) {
    setManualStatus("Choose an audio or video file before timing.", "error");
    return;
  }
  if (!elements.lyrics.value.trim()) {
    setManualStatus("Paste lyrics before timing.", "error");
    return;
  }
  elements.manualTimingButton.disabled = true;
  try {
    setManualStatus("Loading your song…");
    const formData = new FormData();
    formData.append("audio", audioFile);
    formData.append("lyrics", elements.lyrics.value);
    formData.append("options", JSON.stringify(manualOptionsPayload(audioFile)));

    const response = await postFormWithProgress("/api/timing-sessions", formData, (fraction) => {
      setManualStatus(fraction >= 1 ? "Opening the timing editor…" : `Loading your song… ${Math.round(fraction * 100)}%`);
    });
    const payload = response.data;
    if (!response.ok) throw new Error(payload.error || "Could not open the timing editor.");

    const url = new URL(payload.url, window.location.origin).href;
    const nativeApi = window.pywebview?.api;
    if (nativeApi?.open_manual_timing) {
      const opened = await nativeApi.open_manual_timing(url, payload.id);
      if (!opened) {
        await fetch(`/api/timing-sessions/${payload.id}`, { method: "DELETE" });
        setManualStatus("Manual timing is already open.", "ready");
        return;
      }
      setManualStatus("Manual timing is open in its own window.", "ready");
      return;
    }

    // Navigate directly in current window so browser pop-up blockers never interfere
    window.location.href = url;
  } catch (error) {
    setManualStatus(error.message, "error");
    elements.manualTimingButton.disabled = false;
  }
}

async function loadSavedProjects() {
  if (!elements.projectsList) return;
  try {
    const res = await fetch("/api/projects");
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || "Could not load saved songs.");
    allSavedProjects = data.projects || [];
    if (elements.projectsSearchWrap) {
      elements.projectsSearchWrap.hidden = allSavedProjects.length < 6;
    }
    renderSavedProjects(filteredProjects());
  } catch (err) {
    elements.projectsList.replaceChildren(
      Object.assign(document.createElement("p"), {
        className: "projects-empty",
        textContent: err.message || "Could not load saved songs.",
      })
    );
  }
}

function filteredProjects() {
  const q = (elements.projectsSearch?.value || "").trim().toLowerCase();
  if (!q) return allSavedProjects;
  return allSavedProjects.filter((p) => {
    const name = String(p.name || p.audio_filename || "").toLowerCase();
    return name.includes(q);
  });
}

function renderSavedProjects(projects) {
  if (elements.projectsCount) {
    const total = allSavedProjects.length || projects.length;
    elements.projectsCount.textContent = total ? `${total} ${total === 1 ? "song" : "songs"}` : "";
  }
  elements.projectsList.replaceChildren();

  if (!projects.length) {
    const empty = document.createElement("p");
    empty.className = "projects-empty";
    empty.textContent = allSavedProjects.length
      ? "No saved songs match that filter."
      : "No songs yet. When you finish timing a song, save it and it shows up here, ready for any video.";
    elements.projectsList.appendChild(empty);
    return;
  }

  for (const proj of projects) {
    const name = proj.name || proj.audio_filename || "Untitled song";
    const card = document.createElement("article");
    card.className = "project-card";

    const info = document.createElement("div");
    info.className = "project-card-info";

    const title = document.createElement("h3");
    title.textContent = name;
    title.title = name;

    const meta = document.createElement("p");
    meta.className = "project-card-meta";
    const countPart = proj.word_count
      ? `${proj.word_count} words`
      : `${proj.line_count || 0} lines`;
    const parts = [countPart];
    if (proj.audio_duration) parts.push(formatDuration(proj.audio_duration));
    const when = formatWhen(proj.updated_at || proj.created_at);
    if (when) parts.push(when);
    meta.textContent = parts.join(" · ");

    info.append(title, meta);

    const actions = document.createElement("div");
    actions.className = "project-card-actions";

    const openLink = document.createElement("a");
    openLink.className = "download-link project-open-btn";
    openLink.href = `/studio.html?project=${encodeURIComponent(proj.id)}`;
    openLink.textContent = "Video Studio";
    openLink.setAttribute("aria-label", `Open ${name} in Video Studio`);

    const packLink = document.createElement("a");
    packLink.className = "download-link secondary project-open-btn";
    packLink.href = `/pack.html?project=${encodeURIComponent(proj.id)}`;
    packLink.textContent = "Final Cut Pack";
    packLink.setAttribute("aria-label", `Make a Final Cut content pack from ${name}`);

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "project-delete-btn";
    delBtn.innerHTML = '<svg class="ui-icon ui-icon-sm" viewBox="0 0 16 16" aria-hidden="true"><path d="M2.75 4.25h10.5M6.25 4.25V2.75h3.5v1.5M4 4.25l.6 8.4a1 1 0 0 0 1 .93h4.8a1 1 0 0 0 1-.93l.6-8.4"/></svg>';
    delBtn.title = "Delete";
    delBtn.setAttribute("aria-label", `Delete ${name}`);
    confirmTap(delBtn, async () => {
      delBtn.disabled = true;
      try {
        const res = await fetch(`/api/projects/${encodeURIComponent(proj.id)}`, { method: "DELETE" });
        const data = await res.json();
        if (!res.ok || !data.ok) throw new Error(data.error || "Could not delete project.");
        await loadSavedProjects();
      } catch (err) {
        setManualStatus(err.message || "Could not delete project.", "error");
        delBtn.disabled = false;
      }
    }, { armedLabel: "Delete?", armedAriaLabel: `Click again to delete ${name}` });

    actions.append(openLink, packLink, delBtn);
    card.append(info, actions);
    elements.projectsList.appendChild(card);
  }
}

elements.audio.addEventListener("change", () => {
  const [file] = elements.audio.files;
  elements.audioFileName.textContent = file ? file.name : "Choose a song";
  elements.audioFileHint.textContent = file
    ? `${formatBytes(file.size)} · click or drop to replace`
    : "Audio or video file, or drop it here";
  if (file && elements.projectName && !elements.projectName.value.trim()) {
    elements.projectName.placeholder = file.name.replace(/\.[^.]+$/, "");
  }
  if (elements.manualStatus.classList.contains("error")) setManualStatus("");
  updateReadiness();
});

elements.lyrics.addEventListener("input", () => {
  if (elements.manualStatus.classList.contains("error")) setManualStatus("");
  updateReadiness();
});

elements.projectsSearch?.addEventListener("input", () => {
  renderSavedProjects(filteredProjects());
});

elements.manualTimingButton.addEventListener("click", openManualTiming);

document.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && (event.metaKey || event.ctrlKey) && !elements.manualTimingButton.disabled) {
    event.preventDefault();
    openManualTiming();
  }
});

updateReadiness();
loadSavedProjects();
