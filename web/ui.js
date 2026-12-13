// Small shared behaviors for every page: file pickers that accept drops,
// menus that close like native menus, filled range tracks, and two-tap delete confirms.

function syncFileDrop(drop) {
  const input = drop.querySelector('input[type="file"]');
  if (!input) return;
  drop.classList.toggle("has-file", Boolean(input.files?.length));
}

document.querySelectorAll(".file-drop").forEach((drop) => {
  const input = drop.querySelector('input[type="file"]');
  if (!input) return;
  input.addEventListener("change", () => syncFileDrop(drop));
  ["dragenter", "dragover"].forEach((type) =>
    drop.addEventListener(type, () => drop.classList.add("is-dragover"))
  );
  ["dragleave", "drop"].forEach((type) =>
    drop.addEventListener(type, () => drop.classList.remove("is-dragover"))
  );
  syncFileDrop(drop);
});

// Keep every range slider's filled track synced with its value.
export function syncRangeFill(input) {
  if (!input || input.type !== "range") return;
  const min = Number(input.min);
  const max = Number(input.max);
  const val = Number(input.value);
  const lo = Number.isFinite(min) ? min : 0;
  const hi = Number.isFinite(max) ? max : 100;
  const pct = hi > lo ? Math.max(0, Math.min(100, ((val - lo) / (hi - lo)) * 100)) : 0;
  input.style.setProperty("--range-pct", `${pct.toFixed(2)}%`);
}

export function syncAllRanges(root = document) {
  root.querySelectorAll('input[type="range"]').forEach(syncRangeFill);
}

document.addEventListener("input", (event) => {
  if (event.target instanceof HTMLInputElement && event.target.type === "range") {
    syncRangeFill(event.target);
  }
});
document.addEventListener("change", (event) => {
  if (event.target instanceof HTMLInputElement && event.target.type === "range") {
    syncRangeFill(event.target);
  }
});
syncAllRanges();

// Close open menus on outside click or Escape.
const menus = () => document.querySelectorAll("details.more-tools-menu[open], details.more-exports[open]");
document.addEventListener("click", (event) => {
  menus().forEach((menu) => {
    if (!menu.contains(event.target)) menu.open = false;
  });
});
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  menus().forEach((menu) => {
    menu.open = false;
    menu.querySelector("summary")?.focus();
  });
});

// First tap arms the button, second tap within 3 s runs the action.
export function confirmTap(button, onConfirm, { armedLabel = "Delete?", armedAriaLabel } = {}) {
  let timer = 0;
  const original = button.innerHTML;
  const originalAria = button.getAttribute("aria-label");
  const disarm = () => {
    clearTimeout(timer);
    timer = 0;
    button.innerHTML = original;
    if (originalAria) button.setAttribute("aria-label", originalAria);
    button.classList.remove("danger-confirm");
  };
  button.addEventListener("click", (event) => {
    event.stopPropagation();
    if (timer) {
      disarm();
      onConfirm();
      return;
    }
    button.textContent = armedLabel;
    button.setAttribute("aria-label", armedAriaLabel || `${armedLabel} Click again to confirm`);
    button.classList.add("danger-confirm");
    timer = setTimeout(disarm, 3000);
  });
  button.addEventListener("blur", () => {
    if (timer) disarm();
  });
}

// POST a form and report upload progress (0–1). fetch() can't report upload
// progress, so big song and video files used to sit silently at "Uploading…".
// Resolves like fetch: { ok, status, data } where data is the parsed JSON body.
export function postFormWithProgress(url, formData, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    xhr.responseType = "text";
    if (onProgress) {
      xhr.upload.addEventListener("progress", (event) => {
        if (event.lengthComputable && event.total > 0) onProgress(event.loaded / event.total);
      });
      xhr.upload.addEventListener("load", () => onProgress(1));
    }
    xhr.addEventListener("load", () => {
      let data = {};
      try {
        data = JSON.parse(xhr.responseText || "{}");
      } catch {
        data = {};
      }
      resolve({ ok: xhr.status >= 200 && xhr.status < 300, status: xhr.status, data });
    });
    xhr.addEventListener("error", () => reject(new Error("Lost connection to Lyric Studio. Is the app still open?")));
    xhr.addEventListener("abort", () => reject(new Error("Upload was cancelled.")));
    xhr.send(formData);
  });
}
