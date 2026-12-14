export const FONT_MAP = {
  TikTokSans: {
    label: "TikTok Sans",
    family: '"TikTokSans", -apple-system, BlinkMacSystemFont, sans-serif',
    weight: 700,
  },
  Montserrat: {
    label: "Montserrat",
    family: '"Montserrat", -apple-system, BlinkMacSystemFont, sans-serif',
    weight: 800,
  },
  Anton: {
    label: "Anton",
    family: '"Anton", Impact, sans-serif',
    weight: 400,
  },
  BebasNeue: {
    label: "Bebas Neue",
    family: '"BebasNeue", Impact, sans-serif',
    weight: 400,
  },
  InstrumentSerif: {
    label: "Instrument Serif",
    family: '"InstrumentSerif", Georgia, serif',
    weight: 400,
  },
  CourierPrime: {
    label: "Courier Prime",
    family: '"CourierPrime", ui-monospace, monospace',
    weight: 700,
  },
  PoppinsLight: {
    label: "Poppins Light",
    family: '"PoppinsLight", "Helvetica Neue", sans-serif',
    weight: 300,
  },
};

// Side margin for left/right aligned lyrics, as a share of the frame width.
export const ALIGN_MARGIN = 0.07;
// Extra right-side margin for dynamic placement so lyrics clear TikTok/Reels buttons.
export const RIGHT_SAFE_MARGIN = 0.12;
// Stacked words step sideways in this fixed pattern (share of frame width).
export const STACK_STAGGER = [-0.05, 0.07, -0.03, 0.05, -0.06, 0.04, -0.02, 0.06];
// Curated safe-zone spots for Beat Hop ("bounce") positioning.
export const BOUNCE_SPOTS = [
  ["center", 0.00],
  ["left", -0.14],
  ["right", 0.12],
  ["left", 0.10],
  ["center", -0.15],
  ["right", -0.10],
];
export const ALTERNATE_Y_OFFSETS = [-0.05, 0.05];
export const CLIMB_Y_OFFSETS = [-0.10, -0.02, 0.06, -0.04];

export function resolveGroupPlacement(groupIndex, basePosY, baseAlign, positionMode) {
  const mode = String(positionMode || "fixed").trim().toLowerCase();
  if (mode === "bounce") {
    const [spotAlign, dy] = BOUNCE_SPOTS[groupIndex % BOUNCE_SPOTS.length];
    return {
      posY: clamp(basePosY + dy, 0.18, 0.74),
      align: spotAlign,
      rightMarginRatio: RIGHT_SAFE_MARGIN,
    };
  }
  if (mode === "alternate") {
    const spotAlign = groupIndex % 2 === 0 ? "left" : "right";
    const dy = ALTERNATE_Y_OFFSETS[groupIndex % ALTERNATE_Y_OFFSETS.length];
    return {
      posY: clamp(basePosY + dy, 0.18, 0.74),
      align: spotAlign,
      rightMarginRatio: RIGHT_SAFE_MARGIN,
    };
  }
  if (mode === "climb") {
    const dy = CLIMB_Y_OFFSETS[groupIndex % CLIMB_Y_OFFSETS.length];
    return {
      posY: clamp(basePosY + dy, 0.18, 0.74),
      align: baseAlign,
      rightMarginRatio: ALIGN_MARGIN,
    };
  }
  return { posY: basePosY, align: baseAlign, rightMarginRatio: ALIGN_MARGIN };
}

// Keys that change the footage itself. Text presets never touch these.
export const FOOTAGE_KEYS = [
  "color_grade",
  "texture_grain",
  "texture_vignette",
  "texture_dim",
  "video_zoom",
  "hook_text",
  "hook_duration",
  "hook_position_y",
];

export function letterCase(text, style) {
  if (style?.uppercase) return String(text).toUpperCase();
  if (style?.lowercase) return String(text).toLowerCase();
  return String(text);
}

export const DEFAULT_STYLE = {
  font: "TikTokSans",
  display_mode: "words",
  words_per_chunk: 3,
  lines_visible: 2,
  animation: "pop",
  text_color: "#FFFFFF",
  highlight_color: "#FFE600",
  stroke_width: 6,
  stroke_color: "#000000",
  shadow: true,
  glow: false,
  box_bg: "none",
  box_opacity: 0.65,
  position_y: 0.55,
  font_size: 72,
  uppercase: false,
  lowercase: false,
  text_align: "center",
  position_mode: "fixed",
  texture_grain: 0,
  texture_vignette: 0,
  texture_dim: 0,
  color_grade: "none",
  video_zoom: 1.0,
  hook_text: "",
  hook_duration: 0,
  hook_position_y: 0.19,
};

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

function easeOutCubic(t) {
  const p = clamp(t, 0, 1);
  return 1 - (1 - p) ** 3;
}

function easeOutBack(t) {
  const p = clamp(t, 0, 1);
  const c1 = 1.70158;
  const c3 = c1 + 1;
  return 1 + c3 * ((p - 1) ** 3) + c1 * ((p - 1) ** 2);
}

function hexToRgba(hex, alpha) {
  const clean = String(hex || "#000000").replace("#", "").trim();
  let r = 0;
  let g = 0;
  let b = 0;
  if (clean.length === 3) {
    r = parseInt(clean[0] + clean[0], 16);
    g = parseInt(clean[1] + clean[1], 16);
    b = parseInt(clean[2] + clean[2], 16);
  } else if (clean.length === 6) {
    r = parseInt(clean.slice(0, 2), 16);
    g = parseInt(clean.slice(2, 4), 16);
    b = parseInt(clean.slice(4, 6), 16);
  }
  if (!Number.isFinite(r) || !Number.isFinite(g) || !Number.isFinite(b)) {
    return `rgba(0, 0, 0, ${clamp(alpha, 0, 1)})`;
  }
  return `rgba(${r}, ${g}, ${b}, ${clamp(alpha, 0, 1)})`;
}

function normalizeWords(words, lyricLines) {
  const lineByWordIndex = new Map();
  if (Array.isArray(lyricLines)) {
    lyricLines.forEach((line, idx) => {
      const lineIdx = Number.isFinite(Number(line?.line_index))
        ? Number(line.line_index)
        : Number.isFinite(Number(line?.index))
          ? Number(line.index)
          : idx;
      if (Array.isArray(line?.word_indexes)) {
        line.word_indexes.forEach((wIdx) => lineByWordIndex.set(Number(wIdx), lineIdx));
      }
    });
  }

  const normalized = [];
  if (Array.isArray(words) && words.length > 0) {
    words.forEach((item, idx) => {
      const start = Number(item?.start);
      const end = Number(item?.end);
      const text = String(item?.word ?? item?.text ?? "").trim();
      if (!text || !Number.isFinite(start) || !Number.isFinite(end)) return;
      const explicitLine = item?.line_index ?? item?.line;
      const lineIndex = explicitLine !== undefined && explicitLine !== null && Number.isFinite(Number(explicitLine))
        ? Number(explicitLine)
        : (lineByWordIndex.get(idx) ?? 0);
      normalized.push({
        text,
        start,
        end: Math.max(end, start + 0.02),
        line_index: lineIndex,
      });
    });
  }

  if (normalized.length === 0 && Array.isArray(lyricLines) && lyricLines.length > 0) {
    lyricLines.forEach((line, idx) => {
      const start = Number(line?.start);
      const end = Number(line?.end);
      const text = String(line?.text ?? line?.word ?? "").trim();
      if (!text || !Number.isFinite(start) || !Number.isFinite(end)) return;
      normalized.push({
        text,
        start,
        end: Math.max(end, start + 0.02),
        line_index: idx,
      });
    });
  }

  return normalized;
}

export function buildDisplayGroups(words, lyricLines, style = DEFAULT_STYLE) {
  const cfg = { ...DEFAULT_STYLE, ...(style || {}) };
  const normalized = normalizeWords(words, lyricLines);
  if (!normalized.length) return [];

  // Group words into ordered lines preserving exact user line breaks
  const orderedLines = [];
  let currentLineKey = null;
  let currentLineWords = [];

  for (const word of normalized) {
    if (currentLineKey === null || word.line_index !== currentLineKey) {
      if (currentLineWords.length) orderedLines.push(currentLineWords);
      currentLineKey = word.line_index;
      currentLineWords = [word];
    } else {
      currentLineWords.push(word);
    }
  }
  if (currentLineWords.length) orderedLines.push(currentLineWords);

  const rawGroups = [];

  if (cfg.display_mode === "lines") {
    const perPage = clamp(Math.round(Number(cfg.lines_visible) || 2), 1, 4);
    for (let i = 0; i < orderedLines.length; i += perPage) {
      const pageLines = orderedLines.slice(i, i + perPage);
      const flat = pageLines.flat();
      rawGroups.push({
        lines: pageLines,
        words: flat,
        start: flat[0].start,
        end: Math.max(...flat.map((w) => w.end)),
      });
    }
  } else if (cfg.display_mode === "stack") {
    // One word per row; rows fill in as each word is sung.
    const perChunk = clamp(Math.round(Number(cfg.words_per_chunk) || 3), 1, 8);
    for (const lineWords of orderedLines) {
      for (let i = 0; i < lineWords.length; i += perChunk) {
        const chunk = lineWords.slice(i, i + perChunk);
        rawGroups.push({
          lines: chunk.map((w) => [w]),
          words: chunk,
          start: chunk[0].start,
          end: Math.max(...chunk.map((w) => w.end)),
          stacked: true,
        });
      }
    }
  } else if (cfg.display_mode === "scroll") {
    // Rolling 3-line focus window (previous / current / next) like Apple Music.
    for (let i = 0; i < orderedLines.length; i += 1) {
      const lineWords = orderedLines[i];
      rawGroups.push({
        lines: [lineWords],
        words: lineWords,
        prev_line: i > 0 ? orderedLines[i - 1] : null,
        next_line: i + 1 < orderedLines.length ? orderedLines[i + 1] : null,
        start: lineWords[0].start,
        end: Math.max(...lineWords.map((w) => w.end)),
        scroll: true,
      });
    }
  } else {
    const perChunk = clamp(Math.round(Number(cfg.words_per_chunk) || 3), 1, 8);
    for (const lineWords of orderedLines) {
      for (let i = 0; i < lineWords.length; i += perChunk) {
        const chunk = lineWords.slice(i, i + perChunk);
        rawGroups.push({
          lines: [chunk],
          words: chunk,
          start: chunk[0].start,
          end: Math.max(...chunk.map((w) => w.end)),
        });
      }
    }
  }

  // Tail extension without overlapping next group
  const tailExt = cfg.display_mode === "scroll" ? 0.35 : 0.15;
  return rawGroups.map((group, index) => {
    const next = rawGroups[index + 1];
    const extended = group.end + tailExt;
    const displayEnd = next
      ? Math.max(group.end, Math.min(extended, next.start))
      : extended;
    return {
      ...group,
      groupIndex: index,
      displayEnd,
    };
  });
}

export function videoCssFilter(style = DEFAULT_STYLE) {
  const grade = style?.color_grade || "none";
  switch (grade) {
    case "moody":
      return "contrast(1.12) saturate(0.76) brightness(0.92)";
    case "warm":
      return "sepia(0.22) saturate(1.18) contrast(1.04) brightness(1.02)";
    case "bw":
      return "grayscale(1) contrast(1.18) brightness(0.98)";
    case "contrast":
      return "contrast(1.26) saturate(1.14)";
    default:
      return "none";
  }
}

// Offscreen grain tile for fast 60fps preview
let grainCanvas = null;
let grainCtx = null;
let lastGrainSeed = -1;

function getGrainTile(seed) {
  const size = 128;
  if (!grainCanvas) {
    grainCanvas = document.createElement("canvas");
    grainCanvas.width = size;
    grainCanvas.height = size;
    grainCtx = grainCanvas.getContext("2d");
  }
  const quantized = Math.floor(seed) % 12;
  if (quantized !== lastGrainSeed && grainCtx) {
    lastGrainSeed = quantized;
    const img = grainCtx.createImageData(size, size);
    const data = img.data;
    let s = (quantized + 1) * 1664525 + 1013904223;
    for (let i = 0; i < data.length; i += 4) {
      s = (Math.imul(s, 1664525) + 1013904223) | 0;
      const v = (s >>> 24) & 255;
      data[i] = v;
      data[i + 1] = v;
      data[i + 2] = v;
      data[i + 3] = 255;
    }
    grainCtx.putImageData(img, 0, 0);
  }
  return grainCanvas;
}

export function drawVideoTexturesOverlay(ctx, width, height, style = DEFAULT_STYLE, frameSeed = 0) {
  if (!ctx || width <= 0 || height <= 0) return;
  const cfg = { ...DEFAULT_STYLE, ...(style || {}) };

  // 1. Dim video so text pops
  const dim = clamp(Number(cfg.texture_dim) || 0, 0, 100);
  if (dim > 0) {
    ctx.save();
    ctx.fillStyle = `rgba(0, 0, 0, ${(dim / 100) * 0.72})`;
    ctx.fillRect(0, 0, width, height);
    ctx.restore();
  }

  // 2. Vignette
  const vignette = clamp(Number(cfg.texture_vignette) || 0, 0, 100);
  if (vignette > 0) {
    ctx.save();
    const cx = width / 2;
    const cy = height / 2;
    const innerR = Math.min(width, height) * 0.26;
    const outerR = Math.hypot(width, height) * 0.56;
    const grad = ctx.createRadialGradient(cx, cy, innerR, cx, cy, outerR);
    grad.addColorStop(0, "rgba(0, 0, 0, 0)");
    grad.addColorStop(0.55, `rgba(0, 0, 0, ${(vignette / 100) * 0.22})`);
    grad.addColorStop(1, `rgba(0, 0, 0, ${(vignette / 100) * 0.82})`);
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, width, height);
    ctx.restore();
  }

  // 3. Film grain
  const grain = clamp(Number(cfg.texture_grain) || 0, 0, 100);
  if (grain > 0) {
    ctx.save();
    const tile = getGrainTile(frameSeed);
    ctx.globalAlpha = (grain / 100) * 0.22;
    ctx.globalCompositeOperation = "overlay";
    ctx.imageSmoothingEnabled = false;
    const pattern = ctx.createPattern(tile, "repeat");
    if (pattern) {
      ctx.fillStyle = pattern;
      ctx.fillRect(0, 0, width, height);
    }
    ctx.restore();
  }
}

function drawRoundedRect(ctx, x, y, w, h, r) {
  const radius = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + radius, y);
  ctx.arcTo(x + w, y, x + w, y + h, radius);
  ctx.arcTo(x + w, y + h, x, y + h, radius);
  ctx.arcTo(x, y + h, x, y, radius);
  ctx.arcTo(x, y, x + w, y, radius);
  ctx.closePath();
}

function hookAlpha(cfg, clipTime) {
  const text = String(cfg.hook_text || "").trim();
  if (!text) return 0;
  const dur = clamp(Number(cfg.hook_duration) || 0, 0, 60);
  if (dur <= 0 || clipTime === null || clipTime === undefined) return 1;
  if (clipTime < 0) return 0;
  if (clipTime <= dur) return 1;
  const over = clipTime - dur;
  if (over >= 0.25) return 0;
  return clamp(1 - over / 0.25, 0, 1);
}

function wrapHookLines(ctx, text, maxWidth, maxLines = 3) {
  const words = text.split(/\s+/).filter(Boolean);
  if (!words.length) return [];
  const lines = [];
  let current = words[0];
  for (let i = 1; i < words.length; i += 1) {
    const candidate = `${current} ${words[i]}`;
    if (ctx.measureText(candidate).width <= maxWidth) {
      current = candidate;
    } else {
      lines.push(current);
      current = words[i];
      if (lines.length >= maxLines - 1) {
        const rest = words.slice(i).join(" ");
        lines.push(rest);
        return lines.slice(0, maxLines);
      }
    }
  }
  if (current) lines.push(current);
  return lines.slice(0, maxLines);
}

export function drawHookBanner(ctx, width, height, style = DEFAULT_STYLE, clipTime = null) {
  if (!ctx || width <= 0 || height <= 0) return;
  const cfg = { ...DEFAULT_STYLE, ...(style || {}) };
  const text = String(cfg.hook_text || "").trim();
  const alpha = hookAlpha(cfg, clipTime);
  if (!text || alpha <= 0.005) return;

  const scale = width / 1080;
  const fontSpec = FONT_MAP.TikTokSans;
  let fontSize = Math.max(12, 44 * scale);

  ctx.save();
  ctx.font = `${fontSpec.weight} ${fontSize}px ${fontSpec.family}`;
  const maxTextW = width * 0.80;
  const lines = wrapHookLines(ctx, text, maxTextW, 3);
  if (!lines.length) {
    ctx.restore();
    return;
  }

  let widest = Math.max(...lines.map((line) => ctx.measureText(line).width));
  if (widest > maxTextW && widest > 0) {
    fontSize = Math.max(11, fontSize * (maxTextW / widest));
    ctx.font = `${fontSpec.weight} ${fontSize}px ${fontSpec.family}`;
    widest = Math.max(...lines.map((line) => ctx.measureText(line).width));
  }

  const lineH = fontSize * 1.28;
  const totalH = lineH * lines.length;
  const padX = Math.max(10, 28 * scale);
  const padY = Math.max(6, 16 * scale);
  const radius = Math.max(6, 22 * scale);

  const posY = clamp(Number(cfg.hook_position_y) || 0.19, 0.10, 0.45);
  const centerY = height * posY;
  const boxW = widest + padX * 2;
  const boxH = totalH + padY * 2;
  const x0 = (width - boxW) / 2;
  const y0 = centerY - boxH / 2;

  ctx.globalAlpha = alpha;
  drawRoundedRect(ctx, x0, y0, boxW, boxH, radius);
  ctx.fillStyle = "rgba(14, 15, 20, 0.70)";
  ctx.fill();
  ctx.lineWidth = Math.max(1, 1.5 * scale);
  ctx.strokeStyle = "rgba(255, 255, 255, 0.22)";
  ctx.stroke();

  ctx.fillStyle = "#FFFFFF";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  const topTextY = centerY - totalH / 2;
  lines.forEach((line, idx) => {
    ctx.fillText(line, width / 2, topTextY + (idx + 0.5) * lineH);
  });
  ctx.restore();
}

export function renderOverlayFrame(ctx, width, height, songTime, groups, style = DEFAULT_STYLE, clipTime = null) {
  if (!ctx || width <= 0 || height <= 0) return;
  const cfg = { ...DEFAULT_STYLE, ...(style || {}) };

  const activeGroup = Array.isArray(groups) && groups.length
    ? groups.find((g) => songTime >= g.start && songTime <= g.displayEnd)
    : null;
  if (!activeGroup) {
    drawHookBanner(ctx, width, height, cfg, clipTime);
    return;
  }

  const scale = width / 1080;
  const fontSpec = FONT_MAP[cfg.font] || FONT_MAP.TikTokSans;
  let fontSize = Math.max(14, clamp(Number(cfg.font_size) || 72, 28, 140) * scale);

  const transformText = (text) => letterCase(text, cfg);
  const stacked = Boolean(activeGroup.stacked) || cfg.display_mode === "stack";
  const isScroll = Boolean(activeGroup.scroll) || cfg.display_mode === "scroll";

  // Build visible text lines (typewriter may truncate tokens progressively)
  const anim = cfg.animation || "pop";
  const preparedLines = activeGroup.lines.map((lineWords) => {
    return lineWords.map((w) => {
      let display = transformText(w.text);
      if (stacked && songTime < w.start) {
        display = "";
      } else if (anim === "typewriter") {
        if (songTime < w.start) {
          display = "";
        } else if (songTime < w.end) {
          const frac = clamp((songTime - w.start) / Math.max(0.05, w.end - w.start), 0, 1);
          const chars = Math.max(1, Math.ceil(display.length * frac));
          display = display.slice(0, chars);
        }
      }
      const isActive = songTime >= w.start && songTime <= Math.max(w.end, w.start + 0.08);
      const isSpoken = songTime >= w.start;
      return {
        ...w,
        fullText: transformText(w.text),
        display,
        isActive,
        isSpoken,
      };
    });
  });

  // Measure full lines to auto-shrink within 88% width
  ctx.save();
  const setFont = (px) => {
    ctx.font = `${fontSpec.weight} ${px}px ${fontSpec.family}`;
  };
  setFont(fontSize);

  const baseAlign = ["left", "right"].includes(cfg.text_align) ? cfg.text_align : "center";
  const basePosY = clamp(Number(cfg.position_y) || 0.55, 0.12, 0.88);
  const placement = resolveGroupPlacement(
    Number(activeGroup.groupIndex) || 0,
    basePosY,
    baseAlign,
    cfg.position_mode
  );
  const align = placement.align;
  const margin = width * ALIGN_MARGIN;
  const rightMargin = width * placement.rightMarginRatio;

  const maxAllowedWidth = Math.min(width * 0.88, width - margin - rightMargin);
  let widestLine = 0;
  for (const line of preparedLines) {
    const fullLineText = line.map((w) => w.fullText).join(" ");
    const m = ctx.measureText(fullLineText).width;
    if (m > widestLine) widestLine = m;
  }
  if (isScroll) {
    for (const neighbor of [activeGroup.prev_line, activeGroup.next_line]) {
      if (!neighbor) continue;
      const fullLineText = neighbor.map((w) => transformText(w.text)).join(" ");
      const m = ctx.measureText(fullLineText).width;
      if (m > widestLine) widestLine = m;
    }
  }
  if (widestLine > maxAllowedWidth && widestLine > 0) {
    fontSize = Math.max(12, fontSize * (maxAllowedWidth / widestLine));
    setFont(fontSize);
  }

  // Group-level animation transform
  const elapsed = Math.max(0, songTime - activeGroup.start);
  const remaining = Math.max(0, activeGroup.displayEnd - songTime);
  let alpha = 1;
  let groupScale = 1;
  let offsetY = 0;

  if (isScroll) {
    const p = easeOutCubic(elapsed / 0.22);
    offsetY = (1 - p) * 28 * scale;
  } else if (anim === "pop") {
    const p = clamp(elapsed / 0.14, 0, 1);
    groupScale = 0.82 + 0.18 * easeOutBack(p);
    alpha = clamp(elapsed / 0.06, 0, 1);
  } else if (anim === "fade") {
    const fadeIn = clamp(elapsed / 0.18, 0, 1);
    const fadeOut = clamp(remaining / 0.14, 0, 1);
    alpha = Math.min(fadeIn, fadeOut);
  } else if (anim === "slide") {
    const p = easeOutCubic(elapsed / 0.18);
    offsetY = (1 - p) * 28 * scale;
    alpha = clamp(elapsed / 0.14, 0, 1);
  }

  const lineHeight = fontSize * 1.24;
  const totalHeight = lineHeight * preparedLines.length;
  const centerX = align === "left" ? margin : align === "right" ? width - rightMargin : width / 2;
  const centerY = height * placement.posY + offsetY;

  ctx.globalAlpha = clamp(alpha, 0, 1);
  ctx.translate(centerX, centerY);
  ctx.scale(groupScale, groupScale);
  ctx.textBaseline = "middle";
  ctx.textAlign = "left";

  // Measure actual rendered lines for background pill
  const spaceWidth = ctx.measureText(" ").width;
  const lineMetrics = preparedLines.map((line) => {
    const tokens = line.filter((t) => t.display.length > 0);
    const widths = tokens.map((t) => ctx.measureText(t.display).width);
    const totalW = widths.reduce((sum, w) => sum + w, 0) + Math.max(0, tokens.length - 1) * spaceWidth;
    return { tokens, widths, totalW };
  });

  const maxRenderedWidth = Math.max(0, ...lineMetrics.map((m) => m.totalW));

  // Optional rounded pill box
  if (cfg.box_bg && cfg.box_bg !== "none" && maxRenderedWidth > 0) {
    const padX = fontSize * 0.42;
    const padY = fontSize * 0.24;
    const boxW = maxRenderedWidth + padX * 2;
    const boxH = totalHeight + padY * 2;
    const radius = Math.min(20 * scale, boxH * 0.34);
    const boxX = align === "left" ? -padX : align === "right" ? -maxRenderedWidth - padX : -boxW / 2;
    ctx.save();
    ctx.fillStyle = hexToRgba(cfg.box_bg, Number(cfg.box_opacity ?? 0.65));
    drawRoundedRect(ctx, boxX, -boxH / 2, boxW, boxH, radius);
    ctx.fill();
    ctx.restore();
  }

  const strokePx = clamp(Number(cfg.stroke_width) || 0, 0, 16) * scale * 1.8;

  // Draw each line
  lineMetrics.forEach((metric, lineIdx) => {
    if (!metric.tokens.length) return;
    const y = -totalHeight / 2 + lineHeight * (lineIdx + 0.5);
    let cursorX = align === "left" ? 0 : align === "right" ? -metric.totalW : -metric.totalW / 2;
    if (stacked && align === "center") {
      // Step each row sideways, but keep it inside the frame margins.
      const step = STACK_STAGGER[lineIdx % STACK_STAGGER.length] * width;
      const limit = Math.max(0, (width - 2 * margin - metric.totalW) / 2);
      cursorX += clamp(step, -limit, limit);
    }

    metric.tokens.forEach((token, tokenIdx) => {
      const wWidth = metric.widths[tokenIdx];
      const useHighlight =
        (anim === "karaoke" && token.isSpoken) ||
        (anim === "pop" && token.isActive);
      const fillColor = useHighlight ? (cfg.highlight_color || "#FFE600") : (cfg.text_color || "#FFFFFF");

      const wordScale = (anim === "pop" && token.isActive) ? 1.07 : 1;

      ctx.save();
      ctx.translate(cursorX + wWidth / 2, y);
      if (wordScale !== 1) ctx.scale(wordScale, wordScale);

      // Shadow or Glow
      if (cfg.glow) {
        ctx.shadowColor = useHighlight ? fillColor : (cfg.highlight_color || fillColor);
        ctx.shadowBlur = 22 * scale;
        ctx.shadowOffsetX = 0;
        ctx.shadowOffsetY = 0;
      } else if (cfg.shadow) {
        ctx.shadowColor = "rgba(0, 0, 0, 0.72)";
        ctx.shadowBlur = 12 * scale;
        ctx.shadowOffsetX = 0;
        ctx.shadowOffsetY = 4 * scale;
      }

      if (strokePx > 0) {
        ctx.lineWidth = strokePx;
        ctx.strokeStyle = cfg.stroke_color || "#000000";
        ctx.lineJoin = "round";
        ctx.miterLimit = 2;
        ctx.strokeText(token.display, -wWidth / 2, 0);
      }

      // Draw fill crisply over stroke
      if (cfg.shadow && !cfg.glow && strokePx > 0) {
        ctx.shadowColor = "transparent";
        ctx.shadowBlur = 0;
        ctx.shadowOffsetY = 0;
      }
      ctx.fillStyle = fillColor;
      ctx.fillText(token.display, -wWidth / 2, 0);

      ctx.restore();
      cursorX += wWidth + spaceWidth;
    });
  });

  if (isScroll) {
    const neighborSize = Math.max(10, fontSize * 0.82);
    const rowGap = fontSize * 1.48;
    ctx.save();
    setFont(neighborSize);
    ctx.textAlign = align === "left" ? "left" : align === "right" ? "right" : "center";
    ctx.textBaseline = "middle";
    const neighbors = [
      { line: activeGroup.prev_line, dir: -1, opacity: 0.36 },
      { line: activeGroup.next_line, dir: 1, opacity: 0.42 },
    ];
    for (const { line, dir, opacity } of neighbors) {
      if (!line || !line.length) continue;
      const text = line.map((w) => transformText(w.text)).join(" ");
      if (!text) continue;
      ctx.save();
      ctx.globalAlpha = clamp(alpha * opacity, 0, 1);
      if (cfg.shadow) {
        ctx.shadowColor = "rgba(0, 0, 0, 0.55)";
        ctx.shadowBlur = 8 * scale;
        ctx.shadowOffsetX = 0;
        ctx.shadowOffsetY = 3 * scale;
      }
      ctx.fillStyle = cfg.text_color || "#FFFFFF";
      ctx.fillText(text, 0, dir * rowGap);
      ctx.restore();
    }
    ctx.restore();
  }

  ctx.restore();
  drawHookBanner(ctx, width, height, cfg, clipTime);
}
