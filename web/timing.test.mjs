import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const source = await readFile(new URL("./timing.js", import.meta.url), "utf8");

// Run the actual controller with deterministic media and DOM events.
function setup() {
  let animationId = 0;
  const animations = new Map();
  class Element {
    constructor(tagName = "DIV") {
      this.tagName = tagName;
      this.listeners = {};
      this.dataset = {};
      this.style = {};
      this.children = [];
      this.replaceCount = 0;
      this.scrollCalls = [];
      this.classes = new Set();
      this.classList = { toggle: (name, enabled) => enabled ? this.classes.add(name) : this.classes.delete(name) };
      this.paused = true;
      this.currentTime = 0;
      this.duration = 30;
      this.scrollTop = 0;
      this.scrollHeight = 100;
      this.clientHeight = 100;
    }
    addEventListener(name, fn) { (this.listeners[name] ||= []).push(fn); }
    emit(name, event = {}) { for (const fn of this.listeners[name] || []) fn(event); }
    setAttribute() {}
    removeAttribute() {}
    replaceChildren(...children) { this.children = children; this.replaceCount += 1; }
    appendChild(child) { this.children.push(child); }
    getBoundingClientRect() { return { top: 0, height: 20 }; }
    scrollTo(options) { this.scrollTop = options.top; this.scrollCalls.push(options); }
    pause() { this.paused = true; this.emit("pause"); }
    async play() { this.paused = false; this.emit("play"); }
  }
  const nodes = new Map();
  const document = new Element();
  document.querySelector = (selector) => {
    if (!nodes.has(selector)) nodes.set(selector, new Element());
    return nodes.get(selector);
  };
  document.querySelectorAll = () => [];
  document.createElement = (tag) => new Element(tag.toUpperCase());
  document.createTextNode = () => new Element();
  const window = new Element();
  window.location = { search: "" };
  const context = vm.createContext({ document, window, HTMLElement: Element, URL, URLSearchParams,
    performance: { now: () => 0 },
    requestAnimationFrame: (callback) => { const id = ++animationId; animations.set(id, callback); return id; },
    cancelAnimationFrame: (id) => animations.delete(id),
    WaveSurfer: { create: () => ({ on() {} }) } });
  vm.runInContext(source.replace(/^import .*;\n/, "").replace(/loadSession\(\);\s*$/, "") +
    '\nglobalThis.api = { state, elements, startHold, finishHold, undoLastGroup, activeGroupIndex, switchGrouping, renderLyrics, updateLyricHighlight };', context);
  const api = context.api;
  api.state.session = {
    words: ["one", "two", "three"].map((word, index) => ({ word, index: index + 1 })),
    lyric_lines: ["one two", "three"].map((text, index) => ({ text, index: index + 1, word_indexes: index ? [2] : [0, 1] })),
  };
  api.state.modes.word.timings = [null, null, null];
  api.state.modes.line.timings = [null, null];
  const record = (start, end) => {
    api.elements.audio.paused = false;
    api.elements.audio.currentTime = start;
    api.startHold();
    api.elements.audio.currentTime = end;
    api.finishHold();
  };
  const key = (type, target, code = "Space", repeat = false) => {
    const event = { target, code, key: code === "Space" ? " " : "p", repeat,
      prevented: false, preventDefault() { this.prevented = true; } };
    document.emit(type, event);
    return event;
  };
  return { ...api, record, key, Element, animations };
}

test("undo keeps the recording target highlighted throughout pre-roll and gaps", () => {
  const app = setup();
  app.record(1, 1.3);
  app.record(1.5, 1.8);
  app.record(2, 2.3);
  app.undoLastGroup();
  assert.equal(app.elements.audio.currentTime, 1);
  assert.equal(app.elements.audio.paused, true);
  assert.equal(app.state.modes.word.selected, 2);
  for (const time of [1, 1.3, 1.5, 1.8, 2, 2.5]) {
    app.elements.audio.currentTime = time;
    app.elements.audio.emit("timeupdate");
    assert.equal(app.activeGroupIndex(), 2, `target at ${time}`);
  }
});

test("repeated undo removes one timing at a time, clamps at zero, and can record again", () => {
  const app = setup();
  app.record(.2, .4);
  app.record(.5, .8);
  app.undoLastGroup();
  assert.equal(app.state.modes.word.selected, 1);
  assert.equal(app.state.modes.word.timings[0].start, .2);
  app.undoLastGroup();
  app.undoLastGroup();
  assert.equal(app.state.modes.word.selected, 0);
  assert.equal(app.elements.audio.currentTime, 0);
  app.record(.3, .45);
  assert.equal(app.state.modes.word.selected, 1);
  assert.equal(app.state.modes.word.timings[0].start, .3);
  assert.equal(app.state.modes.word.timings[1], null);
});

test("Space on a focused Undo button records instead of activating Undo again; P plays", () => {
  const app = setup();
  app.record(1, 1.4);
  app.undoLastGroup();
  const button = new app.Element("BUTTON");
  assert.equal(app.key("keydown", button, "KeyP").prevented, true);
  assert.equal(app.elements.audio.paused, false);
  app.elements.audio.currentTime = 1.1;
  assert.equal(app.key("keydown", button).prevented, true);
  app.elements.audio.currentTime = 1.2;
  app.key("keydown", button, "Space", true);
  app.elements.audio.currentTime = 1.5;
  assert.equal(app.key("keyup", button).prevented, true);
  assert.equal(app.state.modes.word.selected, 0);
  app.key("keydown", button);
  assert.equal(app.state.modes.word.selected, 1);
  assert.equal(app.state.modes.word.timings[0].start, 1.1);
  assert.equal(app.state.modes.word.timings[0].end, 1.5);
  assert.equal(app.state.holding.index, 1);
  assert.equal(app.state.holding.start, 1.5);
});

test("taps only: interior words join and line endings take one extra tap", () => {
  const app = setup();
  app.state.session.words = ["one", "two", "three", "four", "five", "six"].map((word, index) => ({ word, index: index + 1 }));
  app.state.session.lyric_lines = [
    { index: 1, text: "one two three", word_indexes: [0, 1, 2] },
    { index: 2, text: "four five", word_indexes: [3, 4] },
    { index: 3, text: "six", word_indexes: [5] },
  ];
  app.state.modes.word.timings = Array(6).fill(null);
  const target = new app.Element();
  const tap = (time) => {
    app.elements.audio.currentTime = time;
    app.key("keydown", target);
    app.key("keyup", target);
  };
  app.elements.audio.paused = false;
  tap(1);
  assert.equal(app.state.holding.index, 0);
  tap(2);
  assert.equal(app.state.holding.index, 1);
  tap(3);
  app.key("keydown", target, "Space", true);
  assert.equal(app.state.holding.index, 2);
  tap(4);
  assert.equal(app.state.holding, null, "the end tap closes the line and waits");
  tap(5);
  assert.equal(app.state.holding.index, 3);
  tap(6);
  tap(7);
  tap(8);
  tap(9);
  assert.deepEqual(Array.from(app.state.modes.word.timings, (row) => [row.start, row.end]),
    [[1, 2], [2, 3], [3, 4], [5, 6], [6, 7], [8, 9]]);
  assert.equal(app.state.modes.word.selected, 6);
});

test("line grouping times each line with a start tap and an end tap", () => {
  const app = setup();
  app.switchGrouping("line");
  const target = new app.Element();
  const tap = (time) => { app.elements.audio.currentTime = time; app.key("keydown", target); };
  app.elements.audio.paused = false;
  tap(1); tap(2); tap(3); tap(4);
  assert.deepEqual(Array.from(app.state.modes.line.timings, (row) => [row.start, row.end]), [[1, 2], [3, 4]]);
});

test("pause and seek cancel a pending tapped word without saving its unfinished duration", () => {
  for (const interruption of ["pause", "seeking"]) {
    const app = setup();
    const target = new app.Element();
    app.elements.audio.paused = false;
    app.elements.audio.currentTime = 1;
    app.key("keydown", target);
    app.key("keyup", target);
    app.elements.audio.emit(interruption);
    assert.equal(app.state.holding, null);
    assert.equal(app.state.modes.word.timings[0], null);
    assert.equal(app.state.modes.word.selected, 0);
  }
});

test("undo during an open word cancels it so a late key cannot advance", () => {
  const app = setup();
  app.record(1, 1.4);
  app.elements.audio.currentTime = 2;
  app.startHold();
  app.undoLastGroup();
  app.elements.audio.currentTime = 3;
  app.key("keyup", new app.Element());
  assert.equal(app.state.holding, null);
  assert.equal(app.state.modes.word.selected, 0);
  assert.equal(app.state.modes.word.timings.filter(Boolean).length, 0);
});

test("line undo stays independent of word timing and invalidates exports", () => {
  const app = setup();
  app.record(1, 1.4);
  app.switchGrouping("line");
  app.record(1, 2);
  app.record(3, 4);
  app.state.modes.line.exported = true;
  app.undoLastGroup();
  assert.equal(app.state.modes.line.selected, 1);
  assert.equal(app.state.modes.line.timings[1], null);
  assert.equal(app.state.modes.line.exported, false);
  assert.equal(app.activeGroupIndex(), 1);
  assert.equal(app.state.modes.word.selected, 1);
  assert.equal(app.state.modes.word.timings[0].start, 1);
});

test("completed timing still highlights playback and form inputs retain native shortcuts", () => {
  const app = setup();
  app.record(1, 1.4);
  app.record(2, 2.4);
  app.record(3, 3.4);
  app.elements.audio.currentTime = 2.1;
  assert.equal(app.activeGroupIndex(), 1);
  assert.equal(app.key("keydown", new app.Element("INPUT")).prevented, false);
});

test("recording and Undo retain the mounted lyric nodes", () => {
  const app = setup();
  app.renderLyrics();
  const track = app.elements.lyricsTrack;
  const nodes = [...app.state.lyricNodes.groupNodes];
  const replacementCount = track.replaceCount;
  app.record(1, 1.4);
  app.undoLastGroup();
  assert.equal(track.replaceCount, replacementCount);
  assert.equal(app.state.lyricNodes.groupNodes.length, nodes.length);
  app.state.lyricNodes.groupNodes.forEach((node, index) => assert.equal(node, nodes[index]));
});

test("unchanged highlight indexes do not write classes again", () => {
  const app = setup();
  app.renderLyrics();
  let writes = 0;
  for (const node of [...app.state.lyricNodes.groupNodes, ...app.state.lyricNodes.lineNodes]) {
    node.classList.toggle = () => { writes += 1; };
  }
  app.updateLyricHighlight();
  assert.equal(writes, 0);
});

test("manual lyric interaction cancels the active scroll animation", () => {
  const app = setup();
  app.elements.lyrics.scrollHeight = 500;
  app.elements.lyrics.scrollTop = 100;
  app.renderLyrics();
  assert.ok(app.state.lyricNodes.scrollAnimation);
  app.elements.lyrics.emit("wheel");
  assert.equal(app.state.lyricNodes.scrollAnimation, 0);
  assert.equal(app.animations.size, 0);
});
