import WaveSurfer from "/vendor/wavesurfer.esm.js";

const sessionId = new URLSearchParams(window.location.search).get("session") || "";

const state = {
  session: null,
  grouping: "word",
  modes: {
    word: { selected: 0, timings: [], downloads: { csv: null, fcpxml: null, urls: [] }, exported: false },
    line: { selected: 0, timings: [], downloads: { csv: null, fcpxml: null, urls: [] }, exported: false },
  },
  holding: null,
  waveformReady: false,
  waveformFailed: false,
  lyricNodes: {
    groupNodes: [], lineNodes: [], lineGroupIndexes: [], groupLineIndexes: [],
    centers: [], previous: { active: -1, selected: -1, recording: -1 },
    lastFollowLine: -1, layoutValid: false, scrollAnimation: 0,
  },
  cleaned: false,
  keepSessionForCompose: false,
  savedToStudio: false,
};

const elements = {
  audio: document.querySelector("#manual-audio"),
  audioName: document.querySelector("#manual-audio-name"),
  play: document.querySelector("#manual-play"),
  seek: document.querySelector("#manual-seek"),
  elapsed: document.querySelector("#manual-elapsed"),
  count: document.querySelector("#manual-word-count"),
  status: document.querySelector("#manual-status"),
  recording: document.querySelector("#manual-recording"),
  instructions: document.querySelector("#manual-instructions"),
  waveform: document.querySelector("#manual-waveform"),
  waveformStatus: document.querySelector("#manual-waveform-status"),
  waveformFallback: document.querySelector("#manual-waveform-fallback"),
  lyrics: document.querySelector("#manual-lyrics"),
  lyricsTrack: document.querySelector("#manual-lyrics-track"),
  speedInputs: document.querySelectorAll('input[name="manual-speed"]'),
  groupingInputs: document.querySelectorAll('input[name="manual-grouping"]'),
  undo: document.querySelector("#manual-undo"),
  saveStudio: document.querySelector("#manual-save-studio"),
  moreExports: document.querySelector("#manual-more-exports"),
  csv: document.querySelector("#manual-csv"),
  fcpxml: document.querySelector("#manual-fcpxml"),
  compose: document.querySelector("#manual-compose"),
};

const wavesurfer = WaveSurfer.create({
  container: elements.waveform,
  media: elements.audio,
  height: 96,
  waveColor: "#a1a1a6",
  progressColor: "#0a84ff",
  cursorColor: "#0a84ff",
  cursorWidth: 2,
  barWidth: 2,
  barGap: 1,
  barRadius: 2,
  normalize: true,
  minPxPerSec: 24,
  dragToSeek: true,
});

function formatTime(value) {
  const time = Math.max(0, Number(value) || 0);
  const minutes = Math.floor(time / 60);
  return `${minutes}:${(time % 60).toFixed(3).padStart(6, "0")}`;
}

function setStatus(message, mode = "") {
  elements.status.textContent = message;
  elements.status.className = `status ${mode}`.trim();
}

function setRecording(message, active = false) {
  elements.recording.textContent = message;
  elements.recording.dataset.state = active ? "recording" : "idle";
}

function currentMode() {
  return state.modes[state.grouping];
}

function groupsFor(grouping = state.grouping) {
  if (!state.session) return [];
  return grouping === "line" ? (state.session.lyric_lines || []) : (state.session.words || []);
}

function groupText(item, grouping = state.grouping) {
  return grouping === "line" ? String(item?.text || "") : String(item?.word || "");
}

function groupNoun(grouping = state.grouping, capitalize = false) {
  const noun = grouping === "line" ? "line" : "word";
  return capitalize ? noun[0].toUpperCase() + noun.slice(1) : noun;
}

function isComplete(mode = currentMode(), groups = groupsFor()) {
  return groups.length > 0 && mode.timings.length === groups.length && mode.timings.every(Boolean);
}

function isReducedMotion() {
  return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true;
}

function isTypingTarget(target) {
  // Keep recording shortcuts available after clicking Play or Undo.
  // Preventing Space below also prevents native button reactivation.
  return target instanceof HTMLElement && (
    target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT", "A"].includes(target.tagName)
  );
}

function invalidateModeDownloads(mode) {
  mode.downloads.urls.forEach((url) => URL.revokeObjectURL(url));
  mode.downloads = { csv: null, fcpxml: null, urls: [] };
  mode.exported = false;
}

function clearDownloadLink(element, label) {
  element.textContent = label;
  element.removeAttribute("href");
  element.removeAttribute("download");
}

function renderDownloads(complete) {
  const mode = currentMode();
  const noun = groupNoun();
  const csvLabel = `Download ${noun} timing CSV`;
  clearDownloadLink(elements.csv, csvLabel);
  clearDownloadLink(elements.fcpxml, "Export Final Cut XML");
  if (elements.saveStudio) elements.saveStudio.hidden = !complete;
  if (elements.moreExports) elements.moreExports.hidden = !complete;
  elements.csv.hidden = !complete;
  elements.fcpxml.hidden = !complete;
  if (!complete || !mode.exported) return;
  if (mode.downloads.csv) {
    elements.csv.href = mode.downloads.csv.url;
    elements.csv.download = mode.downloads.csv.filename;
  }
  if (mode.downloads.fcpxml) {
    elements.fcpxml.href = mode.downloads.fcpxml.url;
    elements.fcpxml.download = mode.downloads.fcpxml.filename;
  }
}

function setDownload(mode, slot, filename, content, type) {
  const url = URL.createObjectURL(new Blob([content], { type }));
  mode.downloads.urls.push(url);
  mode.downloads[slot] = { url, filename, text: slot === "csv" ? String(content) : "" };
}

function activeGroupIndex(mode = currentMode(), groups = groupsFor()) {
  if (!groups.length) return -1;
  if (state.holding?.grouping === state.grouping) return state.holding.index;
  // While timing, highlight the recording target even during undo pre-roll.
  // Following existing timings here makes the target jump backward and forward.
  if (mode.selected < groups.length) return mode.selected;
  const time = Number(elements.audio.currentTime);
  const timedIndex = mode.timings.findIndex((timing) => (
    timing && Number.isFinite(time) && time >= Number(timing.start) && time < Number(timing.end)
  ));
  if (timedIndex >= 0) return timedIndex;
  return groups.length - 1;
}

function renderLyrics() {
  const lines = state.session?.lyric_lines || [];
  const words = state.session?.words || [];
  const grouping = state.grouping;
  const groupNodes = [];
  const lineNodes = [];
  const lineGroupIndexes = [];
  elements.lyricsTrack.replaceChildren();

  lines.forEach((line) => {
    const lineNode = document.createElement("p");
    lineNode.className = "manual-lyric-line";
    lineNode.dataset.section = String(line.section_label || line.section_index || "");
    if (Number(line.break_before) > 0) {
      lineNode.style.marginTop = `${Math.min(3, Number(line.break_before)) * 1.25}rem`;
    }
    const indexes = grouping === "line"
      ? [Math.max(0, Number(line.index) - 1)]
      : (line.word_indexes || []);
    if (grouping === "line") {
      lineNode.textContent = String(line.text || "");
      lineNode.dataset.groupIndex = String(indexes[0]);
      groupNodes[indexes[0]] = lineNode;
    } else {
      indexes.forEach((wordIndex, position) => {
        const wordNode = document.createElement("span");
        wordNode.className = "manual-word";
        wordNode.textContent = words[wordIndex]?.word || "";
        wordNode.dataset.groupIndex = String(wordIndex);
        lineNode.appendChild(wordNode);
        if (position < indexes.length - 1) lineNode.appendChild(document.createTextNode(" "));
        groupNodes[wordIndex] = wordNode;
      });
    }
    elements.lyricsTrack.appendChild(lineNode);
    lineNodes.push(lineNode);
    lineGroupIndexes.push(indexes);
  });

  if (!lineNodes.length) {
    const placeholder = document.createElement("p");
    placeholder.className = "manual-lyric-placeholder";
    placeholder.textContent = state.session ? "No lyric lines available." : "Loading lyrics…";
    elements.lyricsTrack.appendChild(placeholder);
  }
  cancelLyricScroll();
  state.lyricNodes = {
    groupNodes, lineNodes, lineGroupIndexes, groupLineIndexes: [], centers: [],
    previous: { active: -1, selected: -1, recording: -1 },
    lastFollowLine: -1, layoutValid: false, scrollAnimation: 0,
  };
  cacheLyricLayout();
  updateLyricHighlight(true);
}

function cacheLyricLayout() {
  const lyricNodes = state.lyricNodes;
  const viewportRect = elements.lyrics.getBoundingClientRect();
  const rects = lyricNodes.groupNodes.map((node) => node?.getBoundingClientRect());
  const scrollTop = elements.lyrics.scrollTop;
  let visualLine = -1;
  let previousTop = Number.NEGATIVE_INFINITY;
  rects.forEach((rect, index) => {
    if (!rect) return;
    if (Math.abs(rect.top - previousTop) > 1) {
      visualLine += 1;
      previousTop = rect.top;
    }
    lyricNodes.groupLineIndexes[index] = state.grouping === "line" ? index : visualLine;
    lyricNodes.centers[index] = rect.top - viewportRect.top + scrollTop + rect.height / 2;
  });
  lyricNodes.layoutValid = true;
}

function cancelLyricScroll() {
  if (state.lyricNodes.scrollAnimation) cancelAnimationFrame(state.lyricNodes.scrollAnimation);
  state.lyricNodes.scrollAnimation = 0;
}

function scrollLyricsTo(top) {
  cancelLyricScroll();
  const maxScroll = Math.max(0, elements.lyrics.scrollHeight - elements.lyrics.clientHeight);
  const destination = Math.max(0, Math.min(maxScroll, top));
  if (isReducedMotion()) {
    elements.lyrics.scrollTo({ top: destination, behavior: "auto" });
    return;
  }
  const start = elements.lyrics.scrollTop;
  const distance = destination - start;
  if (Math.abs(distance) < 1) return;
  const startedAt = performance.now();
  const step = (now) => {
    const progress = Math.min(1, (now - startedAt) / 180);
    const eased = 1 - ((1 - progress) ** 3);
    elements.lyrics.scrollTo({ top: start + distance * eased, behavior: "auto" });
    state.lyricNodes.scrollAnimation = progress < 1 ? requestAnimationFrame(step) : 0;
  };
  state.lyricNodes.scrollAnimation = requestAnimationFrame(step);
}

function updateGroupHighlight(index, kind, enabled) {
  if (index < 0) return;
  const node = state.lyricNodes.groupNodes[index];
  if (!node) return;
  const highlightClasses = { active: "is-active", selected: "is-selected", recording: "is-recording" };
  node.classList.toggle(highlightClasses[kind], enabled);
  if (kind === "active") {
    if (enabled) node.setAttribute("aria-current", "true");
    else node.removeAttribute("aria-current");
  }
  const lineIndex = state.lyricNodes.lineGroupIndexes.findIndex((indexes) => indexes.includes(index));
  state.lyricNodes.lineNodes[lineIndex]?.classList.toggle(highlightClasses[kind],
    state.lyricNodes.lineGroupIndexes[lineIndex]?.some((groupIndex) => (
      groupIndex !== index
      && groupIndex === state.lyricNodes.previous[kind]
    )) || enabled);
}

function updateLyricHighlight(scroll = false) {
  const mode = currentMode();
  const groups = groupsFor();
  const activeIndex = activeGroupIndex(mode, groups);
  const selectedIndex = mode.selected < groups.length ? mode.selected : -1;
  const recordingIndex = state.holding?.grouping === state.grouping ? state.holding.index : -1;
  const next = { active: activeIndex, selected: selectedIndex, recording: recordingIndex };
  for (const kind of Object.keys(next)) {
    const previousIndex = state.lyricNodes.previous[kind];
    if (previousIndex === next[kind]) continue;
    updateGroupHighlight(previousIndex, kind, false);
    state.lyricNodes.previous[kind] = next[kind];
    updateGroupHighlight(next[kind], kind, true);
  }
  const followIndex = state.grouping === "line" ? selectedIndex : activeIndex;
  if (scroll && followIndex >= 0) {
    if (!state.lyricNodes.layoutValid) cacheLyricLayout();
    const followLine = state.lyricNodes.groupLineIndexes[followIndex];
    if (followLine !== state.lyricNodes.lastFollowLine) {
      scrollLyricsTo(state.lyricNodes.centers[followIndex] - elements.lyrics.clientHeight / 2);
      state.lyricNodes.lastFollowLine = followLine;
    }
  }
}

function render() {
  const mode = currentMode();
  const groups = groupsFor();
  const noun = groupNoun();
  const complete = isComplete(mode, groups);
  const position = groups.length ? Math.min(mode.selected + 1, groups.length) : "—";
  elements.count.textContent = groups.length
    ? `${groupNoun(state.grouping, true)} ${complete ? groups.length : position} of ${groups.length}${complete ? " · complete" : ""}`
    : `${groupNoun(state.grouping, true)} — of —`;
  const progressFill = document.querySelector("#manual-progress-fill");
  if (progressFill && progressFill.style) {
    const done = mode.timings.filter(Boolean).length;
    const ratio = groups.length ? Math.max(0, Math.min(1, done / groups.length)) : 0;
    progressFill.style.transform = `scaleX(${ratio.toFixed(4)})`;
  }
  elements.undo.textContent = `Undo last ${noun}`;
  elements.undo.disabled = !mode.timings.some(Boolean);
  elements.instructions.textContent = state.grouping === "word"
    ? "Press Play, then tap Space as each word starts. After the last word of a line, tap once more when it ends. P plays or pauses."
    : "Press Play, then tap Space when each line starts and tap again when it ends. P plays or pauses.";
  renderDownloads(complete);
}

function cancelHold(reason = "Recording canceled. The current timing is unchanged.") {
  if (!state.holding) return;
  state.holding = null;
  setRecording("Not recording");
  setStatus(reason, "warning");
  updateLyricHighlight();
}

function updatePlayback() {
  const currentTime = Number(elements.audio.currentTime) || 0;
  const duration = Number(elements.audio.duration);
  if (Number.isFinite(duration) && duration > 0) {
    elements.seek.max = String(duration);
    elements.seek.setAttribute("aria-valuemax", String(duration));
  }
  const safeValue = Math.min(currentTime, Number(elements.seek.max) || currentTime);
  elements.seek.value = String(safeValue);
  if (elements.seek.style && typeof elements.seek.style.setProperty === "function") {
    const maxVal = Number(elements.seek.max) || 0;
    const pct = maxVal > 0 ? Math.max(0, Math.min(100, (safeValue / maxVal) * 100)) : 0;
    elements.seek.style.setProperty("--range-pct", `${pct.toFixed(2)}%`);
  }
  elements.seek.setAttribute("aria-valuenow", String(safeValue));
  elements.seek.setAttribute("aria-valuetext", formatTime(safeValue));
  elements.elapsed.value = formatTime(currentTime);
  elements.elapsed.textContent = formatTime(currentTime);
  elements.play.textContent = elements.audio.paused ? "Play" : "Pause";
  elements.play.setAttribute("aria-pressed", String(!elements.audio.paused));
  updateLyricHighlight(true);
}

async function togglePlayback() {
  if (!state.session) return;
  if (elements.audio.paused) {
    try {
      await elements.audio.play();
    } catch (error) {
      setStatus(`Audio could not play: ${error.message}`, "error");
    }
  } else {
    elements.audio.pause();
  }
}

// Line endings need their own "end" tap; every other word ends where the next one starts.
function needsEndTap(index) {
  return state.grouping === "line" || index === groupsFor().length - 1
    || (state.session?.lyric_lines || []).some((line) => line.word_indexes?.at(-1) === index);
}

function startHold(start = elements.audio.currentTime) {
  const mode = currentMode();
  const groups = groupsFor();
  if (!state.session || state.holding || mode.selected >= groups.length) return;
  if (elements.audio.paused || elements.audio.ended) {
    setStatus("Press Play before recording a timing.", "warning");
    return;
  }
  state.holding = { grouping: state.grouping, index: mode.selected, start,
    needsEndTap: needsEndTap(mode.selected) };
  setRecording(`Recording “${groupText(groups[mode.selected])}” from ${formatTime(state.holding.start)}`, true);
  setStatus(state.holding.needsEndTap
    ? `Tap Space again when this ${state.grouping === "line" ? "line" : "line's last word"} ends.`
    : "Tap Space when the next word starts. This word will end at that same instant.", "ready");
  updateLyricHighlight(true);
}

function finishHold(end = elements.audio.currentTime) {
  const held = state.holding;
  if (!held) return;
  state.holding = null;
  const mode = state.modes[held.grouping];
  const groups = groupsFor(held.grouping);
  if (
    elements.audio.paused || elements.audio.ended || held.grouping !== state.grouping
    || held.index !== mode.selected || end <= held.start
  ) {
    setRecording("Not recording");
    setStatus("Recording canceled. The current timing is unchanged.", "warning");
    updateLyricHighlight();
    return;
  }
  mode.timings[held.index] = {
    index: groups[held.index].index,
    word: groupText(groups[held.index], held.grouping),
    start: held.start,
    end,
  };
  invalidateModeDownloads(mode);
  mode.selected = held.index + 1;
  setRecording("Not recording");
  if (mode.selected === groups.length) {
    setStatus(`All ${groups.length} ${groupNoun(held.grouping)}s are timed. Save Song & Open Video Studio, or export CSV/Final Cut XML.`, "ready");
  } else {
    setStatus(`Recorded “${groupText(groups[held.index], held.grouping)}”. Next: “${groupText(groups[mode.selected], held.grouping)}”.`, "ready");
  }
  render();
  updateLyricHighlight(true);
}

function undoLastGroup() {
  const mode = currentMode();
  const groups = groupsFor();
  cancelHold();
  elements.audio.pause();
  let index = mode.selected - 1;
  if (index < 0 || !mode.timings[index]) index = mode.timings.map(Boolean).lastIndexOf(true);
  if (index < 0) return;
  const timing = mode.timings[index];
  mode.timings[index] = null;
  mode.selected = index;
  invalidateModeDownloads(mode);
  elements.audio.currentTime = Math.max(0, Number(timing.start) - 1);
  updatePlayback();
  setRecording("Not recording");
  setStatus(`Undid “${groupText(groups[index])}”. Positioned one second before its start.`, "warning");
  render();
  updateLyricHighlight(true);
}

function switchGrouping(grouping) {
  if (!state.session || !state.modes[grouping] || grouping === state.grouping) return;
  cancelHold("Recording canceled because the timing grouping changed.");
  elements.audio.pause();
  state.grouping = grouping;
  renderLyrics();
  render();
  setStatus(`Paused. Continuing ${grouping === "line" ? "Line breaks" : "One word"} timing.`, "ready");
}

async function exportArtifacts() {
  const grouping = state.grouping;
  const mode = state.modes[grouping];
  const groups = groupsFor(grouping);
  if (!state.session || !isComplete(mode, groups)) return;
  const response = await fetch(`/api/timing-sessions/${sessionId}/export`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ grouping, rows: mode.timings }),
  });
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || "Could not build exports.");
  invalidateModeDownloads(mode);
  setDownload(mode, "csv", payload.csv_name, payload.csv_text, "text/csv;charset=utf-8");
  setDownload(mode, "fcpxml", payload.output_name, payload.fcpxml, "application/xml;charset=utf-8");
  mode.exported = true;
  renderDownloads(true);
  if (elements.compose) elements.compose.hidden = grouping !== "word";
}

elements.saveStudio?.addEventListener("click", async () => {
  const grouping = state.grouping;
  const mode = state.modes[grouping];
  const groups = groupsFor(grouping);
  if (!state.session || !isComplete(mode, groups)) return;

  elements.saveStudio.disabled = true;
  setStatus("Saving song project…");
  try {
    const rawName = state.session.options?.project_name
      || (state.session.audio_name || "Untitled song").replace(/\.[^.]+$/, "");
    const response = await fetch("/api/projects", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        session_id: sessionId,
        name: rawName.trim() || "Untitled song",
        rows: mode.timings,
        grouping,
      }),
    });
    const payload = await response.json();
    if (!response.ok || !payload.ok) {
      throw new Error(payload.error || "Could not save song project.");
    }
    state.savedToStudio = true;
    mode.exported = true;
    const projectId = payload.project?.id;
    window.location.href = projectId
      ? `/studio.html?project=${encodeURIComponent(projectId)}`
      : "/studio.html";
  } catch (error) {
    setStatus(error.message || "Could not save song project.", "error");
    elements.saveStudio.disabled = false;
  }
});

elements.compose?.addEventListener("click", () => {
  const mode = state.modes.word;
  if (!state.session || !isComplete(mode, groupsFor("word")) || !mode.downloads.csv) return;
  const rows = groupsFor("word").map((word, i) => ({ index: word.index, word: word.word, ...mode.timings[i], section_index: word.section_index, section_label: word.section_label }));
  sessionStorage.setItem("lyric-compose-source", JSON.stringify({
    rows, csvText: mode.downloads.csv.text, audio_url: state.session.audio_url,
    options: { format: state.session.options.format || "vertical", fps: state.session.options.fps || "30", uppercase: Boolean(state.session.options.uppercase), output_name: "lyrics_composed.fcpxml" },
    title: state.session.audio_name,
    sourceKey: state.session.audio_name,
  }));
  state.keepSessionForCompose = true;
  sessionStorage.setItem("lyric-compose-session", sessionId);
  window.location.href = "/compose.html";
});

function showWaveformFallback(message = "Waveform preview is unavailable. Use Play and the Playback position slider to move through the audio.") {
  state.waveformFailed = true;
  elements.waveform.dataset.state = "error";
  elements.waveformStatus.textContent = "Waveform unavailable";
  elements.waveformFallback.textContent = message;
  elements.waveformFallback.hidden = false;
}

function showWaveformReady(duration) {
  state.waveformReady = true;
  state.waveformFailed = false;
  elements.waveform.dataset.state = "ready";
  elements.waveformFallback.hidden = true;
  elements.waveformStatus.textContent = `${formatTime(duration)} audio · drag to seek`;
  elements.seek.max = String(duration || elements.audio.duration || 0);
  updatePlayback();
}

elements.play.addEventListener("click", togglePlayback);
elements.undo.addEventListener("click", undoLastGroup);
elements.speedInputs.forEach((input) => input.addEventListener("change", () => {
  if (!input.checked) return;
  const playbackRate = Number(input.value);
  if (![1, 0.75, 0.5].includes(playbackRate)) return;
  // currentTime remains on the source-audio timeline at every playback rate,
  // so recorded starts, ends, and exported clip lengths need no rescaling.
  elements.audio.playbackRate = playbackRate;
  elements.audio.defaultPlaybackRate = playbackRate;
  elements.audio.preservesPitch = true;
  setStatus(`${input.nextElementSibling.textContent} playback. Clip times still match the original audio.`, "ready");
}));
elements.groupingInputs.forEach((input) => input.addEventListener("change", () => {
  if (input.checked) switchGrouping(input.value);
}));
elements.seek.addEventListener("input", () => {
  cancelHold("Recording canceled because playback position changed.");
  elements.audio.currentTime = Number(elements.seek.value);
  updatePlayback();
});
["wheel", "touchstart", "pointerdown"].forEach((eventName) => {
  elements.lyrics.addEventListener(eventName, cancelLyricScroll, { passive: true });
});
let lyricResizeFrame = 0;
window.addEventListener("resize", () => {
  state.lyricNodes.layoutValid = false;
  cancelAnimationFrame(lyricResizeFrame);
  lyricResizeFrame = requestAnimationFrame(() => {
    cacheLyricLayout();
    state.lyricNodes.lastFollowLine = -1;
    updateLyricHighlight(true);
  });
});
elements.fcpxml.addEventListener("click", async (event) => {
  if (elements.fcpxml.hasAttribute("href")) return;
  event.preventDefault();
  try {
    await exportArtifacts();
    elements.fcpxml.click();
    setStatus("Final Cut XML is ready. The timing CSV backup is also available.", "ready");
  } catch (error) { setStatus(error.message, "error"); }
});
elements.csv.addEventListener("click", async (event) => {
  if (elements.csv.hasAttribute("href")) return;
  event.preventDefault();
  try {
    await exportArtifacts();
    elements.csv.click();
  } catch (error) { setStatus(error.message, "error"); }
});

document.addEventListener("keydown", (event) => {
  if (isTypingTarget(event.target) || event.metaKey || event.ctrlKey || event.altKey) return;
  if (event.key.toLowerCase() === "p" && !event.repeat) {
    event.preventDefault();
    togglePlayback();
    return;
  }
  if (event.code === "Space") {
    event.preventDefault();
    if (!event.repeat) {
      // Tap-only timing: a tap ends the open word. Line endings stop there;
      // other words hand straight over to the next word at the same instant.
      const boundary = elements.audio.currentTime;
      if (state.holding) {
        if (boundary <= state.holding.start) return;
        const endedLine = state.holding.needsEndTap;
        finishHold(boundary);
        if (endedLine) return;
      }
      startHold(boundary);
    }
  }
});
// Releasing Space does nothing, but still swallow it so a focused button
// (Play, Undo) is never clicked by the release.
document.addEventListener("keyup", (event) => {
  if (event.code !== "Space" || isTypingTarget(event.target)) return;
  if (event.metaKey || event.ctrlKey || event.altKey) return;
  event.preventDefault();
});

wavesurfer.on("ready", (duration) => showWaveformReady(duration));
wavesurfer.on("interaction", () => cancelHold("Recording canceled because playback position changed."));
wavesurfer.on("error", (error) => showWaveformFallback(`Waveform decoding failed. Use Play and the Playback position slider to continue. (${error?.message || "audio could not be decoded"})`));

elements.audio.addEventListener("loadedmetadata", () => {
  elements.seek.max = String(elements.audio.duration || 0);
  updatePlayback();
  if (!state.waveformReady && !state.waveformFailed) setStatus("Ready. Press Play to begin timing.");
});
elements.audio.addEventListener("error", () => {
  cancelHold("Recording canceled because audio failed to load.");
  showWaveformFallback("Audio decoding failed. Choose another audio file, or use the playback controls if the browser can still play it.");
  setStatus("Audio could not load for this timing session. Close this window and choose another audio file.", "error");
  updatePlayback();
});
elements.audio.addEventListener("timeupdate", updatePlayback);
elements.audio.addEventListener("play", updatePlayback);
elements.audio.addEventListener("pause", () => { cancelHold("Recording canceled because playback paused."); updatePlayback(); });
elements.audio.addEventListener("seeking", () => cancelHold("Recording canceled because playback position changed."));
elements.audio.addEventListener("ended", () => { cancelHold("Recording canceled because audio ended."); setStatus("Audio ended. The current timing is unchanged.", "warning"); updatePlayback(); });
window.addEventListener("blur", () => cancelHold("Recording canceled because this window lost focus."));
document.addEventListener("visibilitychange", () => { if (document.hidden) cancelHold("Recording canceled because this window lost focus."); });

function cleanupSession() {
  if (state.cleaned || !sessionId) return;
  if (state.keepSessionForCompose) return;
  state.cleaned = true;
  fetch(`/api/timing-sessions/${sessionId}`, { method: "DELETE", keepalive: true }).catch(() => {});
}

function hasUnexportedWork() {
  if (state.savedToStudio) return false;
  return Object.values(state.modes).some((mode) => mode.timings.some(Boolean) && !mode.exported);
}

window.addEventListener("beforeunload", (event) => {
  if (hasUnexportedWork()) {
    event.preventDefault();
    event.returnValue = "";
  }
});
window.addEventListener("pagehide", cleanupSession);
window.addEventListener("unload", () => {
  Object.values(state.modes).forEach((mode) => mode.downloads.urls.forEach((url) => URL.revokeObjectURL(url)));
  cleanupSession();
});

async function loadSession() {
  if (!/^[a-f0-9]{32}$/.test(sessionId)) {
    setStatus("This manual timing link is invalid.", "error");
    return;
  }
  try {
    const response = await fetch(`/api/timing-sessions/${sessionId}`);
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "Timing session is unavailable.");
    state.session = payload;
    state.modes.word.timings = Array((payload.words || []).length).fill(null);
    state.modes.line.timings = Array((payload.lyric_lines || []).length).fill(null);
    elements.audioName.textContent = payload.audio_name;
    elements.audio.src = payload.audio_url;
    elements.audio.load();
    renderLyrics();
    render();
    try {
      await wavesurfer.load(payload.audio_url);
    } catch (error) {
      showWaveformFallback(`Waveform decoding failed. Use Play and the Playback position slider to continue. (${error?.message || "audio could not be decoded"})`);
    }
  } catch (error) {
    setStatus(error.message, "error");
    elements.lyricsTrack.replaceChildren(Object.assign(document.createElement("p"), { textContent: "Session unavailable", className: "manual-lyric-placeholder" }));
  }
}

loadSession();
