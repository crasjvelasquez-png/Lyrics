/**
 * Lyric Compose - Multi-word lyric arrangement and animated export.
 * Organizes timed lyric words into expressive 1–3 word typographic groups
 * contained within a configurable boundary guide (rectangle, ellipse, triangle).
 */

const source = JSON.parse(sessionStorage.getItem("lyric-compose-source") || "null");

// DOM elements
const $ = (selector) => document.querySelector(selector);
const stage = $("#compose-stage");
const guide = $("#shape-guide");
const wordsLayer = $("#composition-words");
const lyricsList = $("#compose-lyrics");
const statusEl = $("#compose-status");
const audioEl = $("#compose-audio");
const seekEl = $("#compose-seek");
const timeEl = $("#compose-time");
const playBtn = $("#compose-play");
const undoBtn = $("#undo-compose");
const redoBtn = $("#redo-compose");
const lockBtn = $("#lock-layout");
const approveBtn = $("#approve-layout");
const colorSelect = $("#compose-color");
const fontSelect = $("#compose-font");
const minSizeInput = $("#min-size");
const maxSizeInput = $("#max-size");
const uppercaseCheckbox = $("#compose-uppercase");
const shapeWidthInput = $("#shape-width");
const shapeHeightInput = $("#shape-height");
const shapeXInput = $("#shape-x");
const shapeYInput = $("#shape-y");

// Offscreen measurement canvas
const canvas = document.createElement("canvas");
const ctx = canvas.getContext("2d");

// Pre-computed row lookups
const rowByIndex = new Map(source?.rows?.map((r) => [Number(r.index), r]) || []);
const rowPosByIndex = new Map(source?.rows?.map((r, i) => [Number(r.index), i]) || []);

const dims = () => (source?.options?.format === "horizontal" ? [1920, 1080] : [1080, 1920]);

let doc = null;
let selected = new Set();
let history = [];
let future = [];
let playTimer = null;
let drag = null;

const clone = (obj) => JSON.parse(JSON.stringify(obj));
const storageKey = () => `lyric-composition-v1-${source?.sourceKey || source?.title || "lyrics"}`;

/** Mulberry32 seeded pseudo-random number generator */
function rand(seed) {
  let t = (seed >>> 0) || 1;
  return () => {
    t += 0x6d2b79f5;
    let n = t;
    n = Math.imul(n ^ (n >>> 15), n | 1);
    n ^= n + Math.imul(n ^ (n >>> 7), n | 61);
    return ((n ^ (n >>> 14)) >>> 0) / 4294967296;
  };
}

function updateStatus(message) {
  if (statusEl) statusEl.textContent = message;
}

function commit() {
  if (!doc) return;
  history.push(clone(doc));
  if (history.length > 100) history.shift();
  future = [];
  undoBtn.disabled = false;
  redoBtn.disabled = true;
}

/** Check if bounding box is strictly within the selected geometric shape */
function inside(shape, x, y, hw, hh, W, H) {
  const left = (shape.cx / 100) * W - (shape.w / 200) * W;
  const top = (shape.cy / 100) * H - (shape.h / 200) * H;
  const sw = (shape.w / 100) * W;
  const sh = (shape.h / 100) * H;

  // Bounding box within shape envelope
  if (x - hw < left || x + hw > left + sw || y - hh < top || y + hh > top + sh) {
    return false;
  }

  // Ellipse: test all four corners of bounding box
  if (shape.type === "ellipse") {
    const rx = sw / 2;
    const ry = sh / 2;
    const cx = (shape.cx / 100) * W;
    const cy = (shape.cy / 100) * H;
    for (const [px, py] of [
      [x - hw, y - hh],
      [x + hw, y - hh],
      [x - hw, y + hh],
      [x + hw, y + hh],
    ]) {
      if (((px - cx) / rx) ** 2 + ((py - cy) / ry) ** 2 > 1) {
        return false;
      }
    }
  }

  // Triangle: test all four corners against barycentric coordinates
  if (shape.type === "triangle") {
    const points = [
      [(shape.cx / 100) * W, top],
      [left + sw, top + sh],
      [left, top + sh],
    ];
    for (const [px, py] of [
      [x - hw, y - hh],
      [x + hw, y - hh],
      [x - hw, y + hh],
      [x + hw, y + hh],
    ]) {
      const [a, b, c] = points;
      const d = (py - b[1]) * (c[0] - b[0]) - (px - b[0]) * (c[1] - b[1]);
      const e = (py - c[1]) * (a[0] - c[0]) - (px - c[0]) * (a[1] - c[1]);
      const f = (py - a[1]) * (b[0] - a[0]) - (px - a[0]) * (b[1] - a[1]);
      if (!((d >= 0 && e >= 0 && f >= 0) || (d <= 0 && e <= 0 && f <= 0))) {
        return false;
      }
    }
  }

  return true;
}

/** Chunks indices into groups of 1 to 3 words */
function chunkAuto(run, seed = null) {
  const rr = rand(seed ?? Math.floor(Math.random() * 2 ** 31));
  const chunks = [];
  for (let i = 0; i < run.length; ) {
    const remaining = run.length - i;
    const n = 1 + Math.floor(rr() * Math.min(3, remaining));
    chunks.push(run.slice(i, i + n));
    i += n;
  }
  return chunks;
}

/** Determines candidate phrase boundaries based on timing gaps and section breaks */
function ranges() {
  const out = [];
  let run = [];
  for (let i = 0; i < source.rows.length; i++) {
    const row = source.rows[i];
    const prev = source.rows[i - 1];
    if (
      run.length &&
      (String(row.section_index ?? row.section_label ?? "") !==
        String(prev.section_index ?? prev.section_label ?? "") ||
        row.start - prev.end >= 0.75)
    ) {
      out.push(...chunkAuto(run, (doc?.randomSeed ?? 0) + i));
      run = [];
    }
    run.push(i);
  }
  if (run.length) out.push(...chunkAuto(run, (doc?.randomSeed ?? 0) + 999));
  return out;
}

function groupRecords(indexGroups, prior = []) {
  return indexGroups.map((ixs) => {
    const refs = ixs.map((i) => Number(source.rows[i].index));
    const old = prior.find(
      (g) => !g.manual && g.wordRefs.length === refs.length && g.wordRefs.every((r, i) => r === refs[i])
    );
    return old
      ? clone(old)
      : {
          wordRefs: refs,
          manual: false,
          locked: false,
          needsReview: false,
          seed: Math.floor(Math.random() * 2 ** 31),
          placements: {},
          unresolved: false,
          end: 0,
        };
  });
}

/** Calculate layout placements for a single word group */
function makeLayout(g) {
  const [W, H] = dims();
  const rows = g.wordRefs.map((ref) => rowByIndex.get(Number(ref))).filter(Boolean);
  g.end = Math.max(...rows.map((r) => Number(r.end)));

  // If locked, validate whether existing placements still fit within the shape
  if (g.locked) {
    const boxes = [];
    let valid = true;
    for (const row of rows) {
      const p = g.placements?.[String(row.index)];
      if (!p) {
        valid = false;
        break;
      }
      const text = doc.uppercase ? row.word.toLocaleUpperCase() : row.word;
      ctx.font = `${p.size}px "${doc.font}"`;
      const m = ctx.measureText(text);
      const hw = m.width / 2 + 4;
      const hh = p.size * 0.62;
      if (
        !inside(doc.shape, p.x, p.y, hw, hh, W, H) ||
        boxes.some((b) => Math.abs(p.x - b.x) < hw + b.hw + 10 && Math.abs(p.y - b.y) < hh + b.hh + 6)
      ) {
        valid = false;
        break;
      }
      boxes.push({ x: p.x, y: p.y, hw, hh });
    }
    g.unresolved = !valid;
    return valid;
  }

  const rng = rand(g.seed);
  const min = Number(doc.minSize);
  const max = Number(doc.maxSize);
  const centerX = (doc.shape.cx / 100) * W;
  const centerY = (doc.shape.cy / 100) * H;
  const sw = (doc.shape.w / 100) * W;
  const sh = (doc.shape.h / 100) * H;

  // Pattern points and size weight presets
  const sizePresets =
    rows.length === 1
      ? [[1]]
      : rows.length === 2
      ? [
          [1, 0.72],
          [0.72, 1],
          [1, 1],
          [1, 0.82],
        ]
      : [
          [1, 0.65, 0.65],
          [0.65, 1, 0.65],
          [0.65, 0.65, 1],
          [1, 0.8, 0.65],
          [1, 1, 1],
        ];

  const getPoints = (patternIdx) => {
    if (rows.length === 1) {
      const offsets = [[0.5, 0.5], [0.5, 0.46], [0.5, 0.54]];
      return [offsets[patternIdx % offsets.length]];
    }
    if (rows.length === 2) {
      const patterns = [
        [[0.5, 0.38], [0.5, 0.64]], // Vertical stack
        [[0.34, 0.5], [0.68, 0.5]], // Horizontal
        [[0.38, 0.4], [0.64, 0.64]], // Diagonal down
        [[0.38, 0.64], [0.64, 0.4]], // Diagonal up
        [[0.44, 0.38], [0.58, 0.65]], // Staggered
      ];
      return patterns[patternIdx % patterns.length];
    }
    // 3 words
    const patterns = [
      [[0.5, 0.28], [0.5, 0.5], [0.5, 0.72]], // Vertical column stack
      [[0.34, 0.5], [0.69, 0.35], [0.69, 0.67]], // Lead left, stack right
      [[0.5, 0.32], [0.34, 0.68], [0.68, 0.68]], // Triangle top peak
      [[0.34, 0.34], [0.68, 0.34], [0.5, 0.7]], // Inverted triangle
      [[0.32, 0.33], [0.32, 0.67], [0.68, 0.5]], // Stack left, lead right
      [[0.32, 0.32], [0.5, 0.5], [0.68, 0.68]], // Diagonal cascade
      [[0.5, 0.5], [0.28, 0.34], [0.72, 0.68]], // Center with accents
    ];
    return patterns[patternIdx % patterns.length];
  };

  for (let base = max; base >= min; base -= 4) {
    for (let attempt = 0; attempt < 48; attempt++) {
      const points = getPoints(attempt);
      const sizes = sizePresets[attempt % sizePresets.length];
      const cand = {};
      const boxes = [];
      let ok = true;

      for (let i = 0; i < rows.length; i++) {
        const size = Math.max(min, base * sizes[i] * (0.9 + rng() * 0.2));
        const text = doc.uppercase ? rows[i].word.toLocaleUpperCase() : rows[i].word;
        ctx.font = `${size}px "${doc.font}"`;
        const m = ctx.measureText(text);
        const hw = m.width / 2 + 4;
        const hh = size * 0.62;

        const jitter = (rng() - 0.5) * 0.08;
        const x = centerX + (points[i][0] - 0.5) * sw + jitter * sw;
        const y = centerY + (points[i][1] - 0.5) * sh + jitter * sh;

        if (
          !inside(doc.shape, x, y, hw, hh, W, H) ||
          boxes.some((b) => Math.abs(x - b.x) < hw + b.hw + 10 && Math.abs(y - b.y) < hh + b.hh + 6)
        ) {
          ok = false;
          break;
        }

        cand[String(rows[i].index)] = { x, y, size };
        boxes.push({ x, y, hw, hh });
      }

      if (ok) {
        g.placements = cand;
        g.unresolved = false;
        return true;
      }
    }
  }

  // Fallback: centered clean layout at minimum size before marking unresolved
  const fallbackPoints = rows.length === 1 ? [[0.5, 0.5]] : rows.length === 2 ? [[0.5, 0.4], [0.5, 0.62]] : [[0.5, 0.3], [0.5, 0.5], [0.5, 0.7]];
  const cand = {};
  for (let i = 0; i < rows.length; i++) {
    cand[String(rows[i].index)] = {
      x: centerX + (fallbackPoints[i][0] - 0.5) * sw,
      y: centerY + (fallbackPoints[i][1] - 0.5) * sh,
      size: min,
    };
  }
  g.placements = cand;
  g.unresolved = true;
  return false;
}

/** Recalculate layout for all groups */
async function layoutAll() {
  await document.fonts.ready;
  let unresolved = 0;
  for (const g of doc.groups) {
    if (!makeLayout(g)) unresolved++;
  }
  refresh();
  const review = doc.groups.filter((g) => g.needsReview).length;
  if (unresolved) {
    updateStatus(`${unresolved} group(s) do not fit inside the shape. Enlarge the shape or change those groups.`);
  } else if (review) {
    updateStatus(`${review} changed lyric group(s) need layout review before export.`);
  } else {
    updateStatus("All lyric layouts fit inside the selected shape.");
  }
}

/** Efficiently scale rendered words when stage container size changes */
function updateWordScales() {
  const [W] = dims();
  const stageWidth = stage.clientWidth;
  for (const el of wordsLayer.children) {
    const size = Number(el.dataset.size);
    if (size) el.style.fontSize = `${(size / W) * stageWidth}px`;
  }
}

function refresh() {
  if (doc) localStorage.setItem(storageKey(), JSON.stringify(doc));
  const shape = doc.shape;
  $("#compose-count").textContent = `${source.rows.length} words`;
  $("#compose-source").textContent = `${source.title || "Timing review"} · ${source.options.format} · ${source.options.fps} fps`;

  shapeWidthInput.value = shape.w;
  shapeHeightInput.value = shape.h;
  shapeXInput.value = shape.cx;
  shapeYInput.value = shape.cy;

  fontSelect.value = doc.font;
  if (colorSelect) colorSelect.value = doc.color || "white";
  minSizeInput.value = doc.minSize;
  maxSizeInput.value = doc.maxSize;
  uppercaseCheckbox.checked = Boolean(doc.uppercase);

  const shapeRadio = document.querySelector(`input[name="shape"][value="${shape.type}"]`);
  if (shapeRadio) shapeRadio.checked = true;

  const [W, H] = dims();
  stage.dataset.format = source.options.format;
  guide.dataset.shape = shape.type;
  guide.style.left = `${shape.cx}%`;
  guide.style.top = `${shape.cy}%`;
  guide.style.width = `${shape.w}%`;
  guide.style.height = `${shape.h}%`;

  // Render stage words
  wordsLayer.replaceChildren();
  const stageWidth = stage.clientWidth;
  const isDarkText = (doc.color || "white").toLowerCase() === "black";

  for (const group of doc.groups) {
    const isGroupSelected = group.wordRefs.some((r) => selected.has(rowPosByIndex.get(Number(r))));
    for (const ref of group.wordRefs) {
      const p = group.placements[String(ref)];
      if (!p) continue;
      const row = rowByIndex.get(Number(ref));
      if (!row) continue;

      const el = document.createElement("span");
      el.className = "composition-word";
      el.textContent = doc.uppercase ? row.word.toLocaleUpperCase() : row.word;
      el.style.left = `${(p.x / W) * 100}%`;
      el.style.top = `${(p.y / H) * 100}%`;
      el.style.fontFamily = `"${doc.font}", sans-serif`;
      el.style.fontSize = `${(p.size / W) * stageWidth}px`;
      if (isDarkText) el.dataset.color = "black";
      if (isGroupSelected) el.dataset.selected = "true";

      el.dataset.index = ref;
      el.dataset.size = p.size;
      el.dataset.start = row.start;
      el.dataset.end = group.end;

      el.addEventListener("click", () => {
        // Toggle selection of this group
        const groupPos = group.wordRefs.map((r) => rowPosByIndex.get(Number(r))).filter((x) => x !== undefined);
        const allSelected = groupPos.every((pos) => selected.has(pos));
        if (allSelected) {
          groupPos.forEach((pos) => selected.delete(pos));
        } else {
          selected.clear();
          groupPos.forEach((pos) => selected.add(pos));
        }
        refresh();
      });

      wordsLayer.append(el);
    }
  }

  // Render lyric tokens list
  const grouped = new Map();
  for (const g of doc.groups) {
    for (const ref of g.wordRefs) grouped.set(Number(ref), g);
  }

  lyricsList.replaceChildren(
    ...source.rows.map((row, i) => {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = row.word;
      b.dataset.index = row.index;
      b.dataset.start = row.start;
      b.dataset.end = row.end;

      const g = grouped.get(Number(row.index));
      b.dataset.manual = g?.manual ? "true" : "false";
      b.dataset.locked = g?.locked ? "true" : "false";
      b.dataset.review = g?.needsReview ? "true" : "false";
      b.dataset.unresolved = g?.unresolved ? "true" : "false";
      b.setAttribute("aria-pressed", String(selected.has(i)));

      b.addEventListener("click", () => {
        if (selected.has(i)) selected.delete(i);
        else selected.add(i);
        refresh();
      });
      return b;
    })
  );

  // Update lock button text based on selection
  const chosen = doc.groups.filter((g) =>
    g.wordRefs.some((r) => selected.has(rowPosByIndex.get(Number(r))))
  );
  if (chosen.length && chosen.every((g) => g.locked)) {
    lockBtn.textContent = "Unlock selected layout";
  } else {
    lockBtn.textContent = "Lock favorite layout";
  }

  undoBtn.disabled = !history.length;
  redoBtn.disabled = !future.length;

  // Sync playback visibility with current seek position
  setTime(Number(seekEl.value || 0));
}

function updateShape() {
  const checkedShape = document.querySelector('input[name="shape"]:checked');
  if (checkedShape) doc.shape.type = checkedShape.value;

  doc.shape.w = Math.min(100, Math.max(20, Number(shapeWidthInput.value)));
  doc.shape.h = Math.min(100, Math.max(20, Number(shapeHeightInput.value)));
  doc.shape.cx = Math.min(100 - doc.shape.w / 2, Math.max(doc.shape.w / 2, Number(shapeXInput.value)));
  doc.shape.cy = Math.min(100 - doc.shape.h / 2, Math.max(doc.shape.h / 2, Number(shapeYInput.value)));

  for (const g of doc.groups) {
    if (!g.locked) g.seed++;
  }
  layoutAll();
}

// Shape guide dragging & resizing
guide.addEventListener("pointerdown", (e) => {
  commit();
  drag = {
    x: e.clientX,
    y: e.clientY,
    cx: doc.shape.cx,
    cy: doc.shape.cy,
    w: doc.shape.w,
    h: doc.shape.h,
    resize: e.target.classList.contains("shape-handle"),
  };
  guide.setPointerCapture(e.pointerId);
  e.preventDefault();
});

guide.addEventListener("pointermove", (e) => {
  if (!drag) return;
  const r = stage.getBoundingClientRect();
  if (drag.resize) {
    doc.shape.w = Math.min(100, Math.max(20, drag.w + ((e.clientX - drag.x) / r.width) * 100));
    doc.shape.h = Math.min(100, Math.max(20, drag.h + ((e.clientY - drag.y) / r.height) * 100));
  } else {
    doc.shape.cx = Math.min(100 - doc.shape.w / 2, Math.max(doc.shape.w / 2, drag.cx + ((e.clientX - drag.x) / r.width) * 100));
    doc.shape.cy = Math.min(100 - doc.shape.h / 2, Math.max(doc.shape.h / 2, drag.cy + ((e.clientY - drag.y) / r.height) * 100));
  }
  // Lightweight visual update during drag without rebuilding DOM
  guide.style.left = `${doc.shape.cx}%`;
  guide.style.top = `${doc.shape.cy}%`;
  guide.style.width = `${doc.shape.w}%`;
  guide.style.height = `${doc.shape.h}%`;
  shapeWidthInput.value = Math.round(doc.shape.w);
  shapeHeightInput.value = Math.round(doc.shape.h);
  shapeXInput.value = Math.round(doc.shape.cx);
  shapeYInput.value = Math.round(doc.shape.cy);
});

guide.addEventListener("pointerup", () => {
  if (drag) {
    drag = null;
    updateShape();
  }
});

// Controls event listeners
for (const id of ["shape-width", "shape-height", "shape-x", "shape-y"]) {
  $("#" + id).addEventListener("change", () => {
    commit();
    updateShape();
  });
}

document.querySelectorAll('input[name="shape"]').forEach((el) =>
  el.addEventListener("change", () => {
    commit();
    updateShape();
  })
);

for (const id of ["compose-font", "min-size", "max-size"]) {
  $("#" + id).addEventListener("change", () => {
    commit();
    doc.font = fontSelect.value;
    doc.minSize = Number(minSizeInput.value);
    doc.maxSize = Number(maxSizeInput.value);
    // Only bump unlocked groups
    doc.groups.forEach((g) => {
      if (!g.locked) g.seed++;
    });
    layoutAll();
  });
}

if (colorSelect) {
  colorSelect.addEventListener("change", () => {
    commit();
    doc.color = colorSelect.value;
    refresh();
  });
}

uppercaseCheckbox.addEventListener("change", () => {
  commit();
  doc.uppercase = uppercaseCheckbox.checked;
  doc.groups.forEach((g) => {
    if (!g.locked) g.seed++;
  });
  layoutAll();
});

// Grouping actions
$("#group-words").addEventListener("click", () => {
  const ix = [...selected].sort((a, b) => a - b);
  if (ix.length < 2 || ix.length > 3 || ix.some((v, i) => i && v !== ix[i - 1] + 1)) {
    updateStatus("Select two or three adjacent words to group.");
    return;
  }
  commit();
  const picked = new Set(ix.map((i) => Number(source.rows[i].index)));
  const keep = [];
  for (const g of doc.groups) {
    const remaining = g.wordRefs.filter((r) => !picked.has(Number(r)));
    if (remaining.length === g.wordRefs.length) {
      keep.push(g);
    } else {
      for (const ref of remaining) {
        keep.push({
          wordRefs: [Number(ref)],
          manual: false,
          locked: false,
          needsReview: false,
          seed: g.seed + Number(ref),
          placements: {},
        });
      }
    }
  }
  keep.push({
    wordRefs: ix.map((i) => Number(source.rows[i].index)),
    manual: true,
    locked: false,
    needsReview: false,
    seed: Math.floor(Math.random() * 2 ** 31),
    placements: {},
  });
  keep.sort((a, b) => a.wordRefs[0] - b.wordRefs[0]);
  doc.groups = keep;
  selected.clear();
  layoutAll();
});

$("#ungroup-words").addEventListener("click", () => {
  if (!selected.size) {
    updateStatus("Select words in a group to ungroup them.");
    return;
  }
  commit();
  const picks = new Set([...selected].map((i) => Number(source.rows[i].index)));
  const out = [];
  for (const g of doc.groups) {
    if (g.wordRefs.some((r) => picks.has(Number(r)))) {
      for (const ref of g.wordRefs) {
        out.push({
          wordRefs: [Number(ref)],
          manual: false,
          locked: false,
          needsReview: false,
          seed: g.seed + Number(ref),
          placements: {},
        });
      }
    } else {
      out.push(g);
    }
  }
  doc.groups = out.sort((a, b) => a.wordRefs[0] - b.wordRefs[0]);
  selected.clear();
  layoutAll();
});

$("#shuffle-selected").addEventListener("click", async () => {
  const gs = doc.groups.filter((g) =>
    g.wordRefs.some((r) => selected.has(rowPosByIndex.get(Number(r))))
  );
  if (!gs.length) {
    updateStatus("Select a word in the group you want to shuffle.");
    return;
  }
  if (gs.every((g) => g.locked)) {
    updateStatus("Unlock the selected favorite layout before shuffling it.");
    return;
  }
  commit();
  for (const g of gs) {
    if (g.locked) continue;
    g.needsReview = false;
    g.seed = (g.seed + Math.floor(Math.random() * 1e9)) >>> 0;
  }
  await layoutAll();
});

$("#shuffle-all").addEventListener("click", async () => {
  if (doc.groups.every((g) => g.locked)) {
    updateStatus("All layouts are locked. Unlock a favorite to shuffle it.");
    return;
  }
  commit();
  for (const g of doc.groups) {
    if (!g.locked) {
      g.needsReview = false;
      g.seed = (g.seed + Math.floor(Math.random() * 1e9)) >>> 0;
    }
  }
  await layoutAll();
});

$("#regroup").addEventListener("click", () => {
  commit();
  doc.randomSeed = (doc.randomSeed + 1013904223) >>> 0;
  const preserved = doc.groups.filter((g) => g.manual || g.locked);
  const reserved = new Set(
    preserved.flatMap((g) => g.wordRefs.map((r) => rowPosByIndex.get(Number(r))))
  );
  const parts = [];
  let run = [];
  for (let i = 0; i < source.rows.length; i++) {
    if (reserved.has(i)) {
      if (run.length) parts.push(...chunkAuto(run, doc.randomSeed + i));
      run = [];
      continue;
    }
    if (run.length) {
      const prev = source.rows[run.at(-1)];
      const row = source.rows[i];
      if (
        String(prev.section_index ?? prev.section_label ?? "") !==
          String(row.section_index ?? row.section_label ?? "") ||
        row.start - prev.end >= 0.75
      ) {
        parts.push(...chunkAuto(run, doc.randomSeed + i));
        run = [];
      }
    }
    run.push(i);
  }
  if (run.length) parts.push(...chunkAuto(run, doc.randomSeed + 9999));

  const all = groupRecords(parts, []);
  for (const g of preserved) {
    const pos = rowPosByIndex.get(Number(g.wordRefs[0]));
    const k = all.findIndex((x) => rowPosByIndex.get(Number(x.wordRefs[0])) > pos);
    all.splice(k < 0 ? all.length : k, 0, g);
  }
  doc.groups = all.sort((a, b) => a.wordRefs[0] - b.wordRefs[0]);
  doc.wordTexts = Object.fromEntries(source.rows.map((r) => [String(r.index), r.word]));
  layoutAll();
});

lockBtn.addEventListener("click", () => {
  const chosen = doc.groups.filter((g) =>
    g.wordRefs.some((r) => selected.has(rowPosByIndex.get(Number(r))))
  );
  if (!chosen.length) {
    updateStatus("Select a group in the lyric list or stage to lock its layout.");
    return;
  }
  commit();
  const willLock = !chosen.every((g) => g.locked);
  chosen.forEach((g) => {
    g.locked = willLock;
    if (willLock) g.needsReview = false; // Locking approves the layout
  });
  lockBtn.textContent = willLock ? "Unlock selected layout" : "Lock favorite layout";
  refresh();
  updateStatus(willLock ? "Locked selected layout." : "Unlocked selected layout.");
});

if (approveBtn) {
  approveBtn.addEventListener("click", () => {
    commit();
    const chosen = doc.groups.filter((g) =>
      g.wordRefs.some((r) => selected.has(rowPosByIndex.get(Number(r))))
    );
    const targetGroups = chosen.length ? chosen : doc.groups;
    let count = 0;
    targetGroups.forEach((g) => {
      if (g.needsReview) {
        g.needsReview = false;
        count++;
      }
    });
    refresh();
    updateStatus(count ? `Approved ${count} group layout(s).` : "All layouts are already approved.");
  });
}

// History actions
undoBtn.addEventListener("click", () => {
  if (!history.length) return;
  future.push(clone(doc));
  doc = history.pop();
  refresh();
  updateStatus("Undid composition change.");
});

redoBtn.addEventListener("click", () => {
  if (!future.length) return;
  history.push(clone(doc));
  doc = future.pop();
  refresh();
  updateStatus("Redid composition change.");
});

// Import and Export
function download(name, body, type) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([body], { type }));
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

$("#save-json").addEventListener("click", () =>
  download("lyric-composition.json", JSON.stringify(doc, null, 2), "application/json")
);

$("#load-json").addEventListener("change", async (e) => {
  try {
    const file = e.target.files[0];
    if (!file) return;
    const d = JSON.parse(await file.text());
    const refs = source.rows.map((r) => Number(r.index));
    const wordTexts = Object.fromEntries(source.rows.map((r) => [String(r.index), r.word]));

    if (d.version !== 1) throw new Error("Unsupported composition version.");
    if (JSON.stringify(d.wordRefs) !== JSON.stringify(refs)) {
      throw new Error("This composition belongs to different lyrics.");
    }
    if (
      !Array.isArray(d.groups) ||
      JSON.stringify(d.groups.flatMap((g) => g.wordRefs || [])) !== JSON.stringify(refs) ||
      d.groups.some((g) => !Array.isArray(g.wordRefs) || g.wordRefs.length < 1 || g.wordRefs.length > 3)
    ) {
      throw new Error("Composition groups are invalid.");
    }

    if (d.videoFormat !== source.options.format) {
      const [newW, newH] = dims();
      for (const g of d.groups) {
        for (const p of Object.values(g.placements || {})) {
          p.x = (p.x / d.width) * newW;
          p.y = (p.y / d.height) * newH;
        }
      }
      d.videoFormat = source.options.format;
      d.width = newW;
      d.height = newH;
    }

    for (const g of d.groups) {
      if (g.wordRefs.some((ref) => d.wordTexts?.[String(ref)] !== wordTexts[String(ref)])) {
        g.needsReview = true;
        g.seed = (g.seed + 1) >>> 0;
      }
    }

    d.wordTexts = wordTexts;
    doc = d;
    history = [];
    future = [];
    await layoutAll();
    refresh();
    updateStatus("Composition loaded successfully.");
  } catch (err) {
    updateStatus(err.message);
  }
  e.target.value = "";
});

$("#export-fcpxml").addEventListener("click", async () => {
  try {
    if (doc.groups.some((g) => g.unresolved)) {
      throw new Error("Resolve every group layout before export.");
    }
    if (doc.groups.some((g) => g.needsReview)) {
      throw new Error("Review changed lyric groups before export, or click 'Approve layout'.");
    }
    const res = await fetch("/api/compose/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        csv_text: source.csvText,
        options: { ...source.options, uppercase: doc.uppercase },
        composition: doc,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error);
    download(data.output_name, data.fcpxml, "application/xml");
    updateStatus("Editable composed FCPXML downloaded.");
  } catch (err) {
    updateStatus(err.message);
  }
});

/** Synchronize playback cursor and visibility */
function setTime(t) {
  const numT = Number(t);
  seekEl.value = numT;
  timeEl.value = `${numT.toFixed(3)} s`;

  // Words layer on stage
  for (const el of wordsLayer.children) {
    el.style.visibility =
      numT >= Number(el.dataset.start) && numT < Number(el.dataset.end) ? "visible" : "hidden";
  }

  // Lyric tokens list (O(1) dataset check)
  for (const b of lyricsList.children) {
    const isVisible = numT >= Number(b.dataset.start) && numT < Number(b.dataset.end);
    b.dataset.visible = String(isVisible);
  }
}

// Audio reference and playback timer
if (source?.audio_url) {
  audioEl.src = source.audio_url;
  audioEl.addEventListener("loadedmetadata", () => {
    seekEl.max = Math.max(audioEl.duration, Number(seekEl.max));
  });
  audioEl.addEventListener("timeupdate", () => setTime(audioEl.currentTime));
  audioEl.addEventListener("ended", () => {
    playBtn.textContent = "Play preview";
    setTime(0);
  });
  audioEl.addEventListener("error", () =>
    updateStatus("Reference audio could not be carried into Compose. Silent preview remains available.")
  );
  audioEl.load();
}

seekEl.addEventListener("input", (e) => {
  const val = Number(e.target.value);
  if (audioEl.readyState) audioEl.currentTime = val;
  setTime(val);
});

async function togglePlay() {
  if (playTimer) {
    clearInterval(playTimer);
    playTimer = null;
    audioEl.pause();
    playBtn.textContent = "Play preview";
    return;
  }
  if (audioEl.readyState) {
    try {
      audioEl.currentTime = Number(seekEl.value);
      await audioEl.play();
      playBtn.textContent = "Pause preview";
      return;
    } catch {
      updateStatus("Reference audio could not play. Showing silent timing preview.");
    }
  }
  playBtn.textContent = "Pause preview";
  playTimer = setInterval(() => {
    let t = Number(seekEl.value) + 0.033;
    if (t >= Number(seekEl.max)) {
      clearInterval(playTimer);
      playTimer = null;
      playBtn.textContent = "Play preview";
      t = 0;
    }
    setTime(t);
  }, 33);
}

playBtn.addEventListener("click", togglePlay);

// Keyboard shortcuts (Cmd/Ctrl+Z, Cmd/Ctrl+Shift+Z, Space to play/pause)
window.addEventListener("keydown", (e) => {
  const tag = e.target.tagName;
  if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;

  if (e.code === "Space") {
    e.preventDefault();
    togglePlay();
  } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "z") {
    e.preventDefault();
    if (e.shiftKey) {
      if (future.length) redoBtn.click();
    } else {
      if (history.length) undoBtn.click();
    }
  } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "y") {
    e.preventDefault();
    if (future.length) redoBtn.click();
  } else if (e.code === "Escape") {
    if (selected.size) {
      selected.clear();
      refresh();
    }
  }
});

// Resize observer to keep word scales synchronized
const resizeObserver = new ResizeObserver(() => {
  if (stage && doc) updateWordScales();
});
resizeObserver.observe(stage);

// Initialization
if (!source?.rows?.length) {
  updateStatus("Return to timing review and load a timing CSV first.");
} else {
  const width = source.options.format === "horizontal" ? 1920 : 1080;
  const height = source.options.format === "horizontal" ? 1080 : 1920;
  const refs = source.rows.map((r) => Number(r.index));
  const wordTexts = Object.fromEntries(source.rows.map((r) => [String(r.index), r.word]));

  const fresh = () => ({
    version: 1,
    wordRefs: refs,
    wordTexts,
    groups: groupRecords(ranges()),
    shape: { type: "rectangle", cx: 50, cy: 50, w: 80, h: 80 },
    font: "Helvetica Neue",
    color: "white",
    minSize: 28,
    maxSize: 112,
    uppercase: Boolean(source.options.uppercase),
    randomSeed: Date.now(),
    videoFormat: source.options.format,
    width,
    height,
  });

  const saved = localStorage.getItem(storageKey());
  doc = saved ? JSON.parse(saved) : fresh();

  if (JSON.stringify(doc.wordRefs) !== JSON.stringify(refs)) {
    doc = fresh();
    doc.groups.forEach((g) => (g.needsReview = true));
  } else {
    if (doc.videoFormat !== source.options.format) {
      const oldW = Number(doc.width);
      const oldH = Number(doc.height);
      for (const g of doc.groups) {
        for (const p of Object.values(g.placements || {})) {
          p.x = (p.x / oldW) * width;
          p.y = (p.y / oldH) * height;
        }
      }
      doc.videoFormat = source.options.format;
      doc.width = width;
      doc.height = height;
    }
    for (const g of doc.groups) {
      if (g.wordRefs.some((ref) => doc.wordTexts?.[String(ref)] !== wordTexts[String(ref)])) {
        g.needsReview = true;
        g.seed = (g.seed + 1) >>> 0;
      }
    }
    doc.wordTexts = wordTexts;
  }

  seekEl.max = Math.max(...source.rows.map((r) => Number(r.end)));
  refresh();
  layoutAll();
}
