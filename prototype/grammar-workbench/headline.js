const element = id => document.getElementById(id);
const parameters = new URLSearchParams(location.search);
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
const MAX_SEED = 2 ** 32 - 1;
const DEFAULT_FORMAT = "multiple_postings";
const DEFAULT_SEED = 8;
const DEFER_MS = 470;

const controls = {
  form: element("draw-form"),
  format: element("format"),
  seed: element("seed"),
  useSeed: element("use-seed"),
  newDraw: element("new-draw"),
  play: element("play"),
  previous: element("previous"),
  next: element("next"),
  finish: element("finish"),
  scrub: element("scrub"),
  speed: element("speed"),
  animateMode: element("animate-mode"),
  madlibMode: element("madlib-mode"),
  subrules: element("show-subrules"),
  reset: element("reset-blanks"),
  fillRemaining: element("fill-remaining"),
};

const display = {
  alert: element("alert"),
  replay: element("replay"),
  format: element("draft-format"),
  heading: element("assembly-heading"),
  length: element("draft-length"),
  text: element("draft-text"),
  signal: element("signal-bar"),
  trace: element("trace"),
  readout: element("readout"),
  binds: element("binds"),
  bindings: element("bindings"),
  kind: element("choice-kind"),
  rule: element("inspector-heading"),
  link: element("rule-link"),
  patternLabel: element("pattern-label"),
  pattern: element("pattern"),
  outputLabel: element("output-label"),
  output: element("expanded"),
  notes: element("rule-notes"),
  transport: element("transport"),
  manualTools: element("manual-tools"),
  manualProgress: element("manual-progress"),
};

let grammar;
let draft;
let model;
let frame = 0;
let timer;
let playing = false;
let busy = false;
let builtTree = [];
let mode = parameters.get("mode") === "madlib" ? "madlib" : "animate";
let manual;

function readable(text) {
  return text.replace(/\\([#\[\]\\ ])/g, "$1");
}

function closing(text, open, closingChar) {
  let brackets = closingChar === "]" ? 1 : 0;
  for (let index = open + 1; index < text.length; index += 1) {
    const character = text[index];
    if (character === "\\") index += 1;
    else if (character === "[") brackets += 1;
    else if (character === "]" && closingChar === "]" && brackets === 1) return index;
    else if (character === "]") brackets = Math.max(0, brackets - 1);
    else if (character === closingChar && brackets === 0) return index;
  }
  return -1;
}

function templateParts(text, children) {
  const parts = [];
  let literal = "";
  let childIndex = 0;
  for (let index = 0; index < text.length; index += 1) {
    const character = text[index];
    if (character === "\\" && index + 1 < text.length) {
      literal += readable(text.slice(index, index + 2));
      index += 1;
    } else if (character === "#" && children[childIndex]) {
      const end = closing(text, index, "#");
      const slot = text.slice(index + 1, end);
      const name = slot.slice(slot.lastIndexOf("]") + 1).split(".")[0];
      if (end > index && name === children[childIndex].name) {
        if (literal) parts.push({text: literal});
        literal = "";
        parts.push({node: children[childIndex], placeholder: slot.includes("]") ? `#${name}#` : `#${slot}#`});
        childIndex += 1;
        index = end;
      } else literal += character;
    } else if (character === "[" && /^\[[\w-]+:/.test(text.slice(index))) {
      const end = closing(text, index, "]");
      if (end > index) index = end;
      else literal += character;
    } else {
      literal += character;
    }
  }
  if (literal) parts.push({text: literal});
  return parts;
}

function replayModel(tree) {
  const events = [{kind: "ready"}];
  const saved = [];
  const scope = new Map();
  function trace(node) {
    const item = {...node, appear: events.length, children: []};
    let firstRule = 0;
    if (node.kind === "rule") {
      for (const child of node.children) {
        if (child.kind !== "binding") break;
        item.children.push(trace(child));
        firstRule += 1;
      }
    }
    const bound = scope.get(node.name);
    const reuse = node.kind === "rule" && bound &&
      (readable(node.selected) === readable(bound.output) || readable(node.output) === readable(bound.output));
    item.visual = reuse ? "reuse" : node.kind;
    item.start = events.length;
    item.reuse = reuse ? bound : null;
    events.push({kind: reuse ? "reuse" : node.kind, item});
    item.children.push(...node.children.slice(firstRule).map(trace));
    if (node.kind === "binding") {
      item.store = events.length;
      saved.push(item);
      events.push({kind: "store", item});
      scope.set(item.name, item);
    }
    item.end = events.length - 1;
    item.parts = templateParts(item.selected, item.children.filter(child => child.kind === "rule"));
    return item;
  }
  const top = trace(tree);
  events.push({kind: "finished"});
  return {top, events, saved, last: events.length - 1};
}

function frontier(node, step, placeholder = `#${node.name}#`) {
  if (node.start > step) return [{text: placeholder, owner: node, slot: true}];
  if (!node.children.length || !node.parts.length) return [{text: readable(node.output), owner: node}];
  const pieces = node.parts.flatMap(part => part.node ? frontier(part.node, step, part.placeholder) : [{...part, owner: node}]);
  if (node.end <= step && pieces.map(part => part.text).join("") !== readable(node.output)) {
    return [{text: readable(node.output), owner: node}];
  }
  return pieces;
}

const slotLabels = {
  this_location: "duty station", this_ship: "ship", wanted_type: "deployment notice",
  wanted_to_apply: "application instructions", wanted_to_apply_arts: "application instructions",
  vacancy_type: "vacancy type", engineering_product: "equipment", arts_jobs: "arts role",
  has_led_to: "cause", multiple_postings_specifically: "urgent role",
};

function resetManual() {
  manual = {opened: new Set(), filled: new Set(), saved: new Set(), last: null};
  let node = model.top;
  while (node) {
    manual.opened.add(node);
    const slots = node.parts.filter(part => part.node);
    if (slots.length !== 1 || node.parts.some(part => part.text?.trim())) break;
    node = slots[0].node;
  }
}

function fillSlot(node) {
  manual.filled.add(node);
  const pending = [node];
  while (pending.length) {
    const item = pending.pop();
    if (item.reuse) manual.saved.add(item.reuse);
    pending.push(...item.children);
  }
}

function manualParts(node) {
  const text = readable(node.output);
  if (manual.filled.has(node) || manual.saved.has(node.reuse) || !text.trim()) {
    return [{text, owner: node}];
  }
  if (!manual.opened.has(node)) return [{owner: node, slot: true}];
  const parts = node.parts.flatMap(part => part.node ? manualParts(part.node) : [part]);
  return parts.some(part => part.slot) ? parts : [{text, owner: node}];
}

function manualButton(node, index) {
  const open = controls.subrules.checked && node.parts.some(part => part.node?.output.trim());
  const label = Object.hasOwn(slotLabels, node.name) ? slotLabels[node.name] : node.name.replaceAll("_", " ");
  const button = document.createElement("button");
  button.type = "button";
  button.className = "slot";
  button.textContent = label;
  button.setAttribute("aria-label", `${open ? "Open" : "Fill"} ${label}`);
  button.dataset.shared = Boolean(node.reuse);
  button.disabled = busy;
  button.addEventListener("click", () => {
    if (open) manual.opened.add(node);
    else fillSlot(node);
    manual.last = {node, open};
    renderManual();
    const slots = display.text.querySelectorAll("button.slot");
    const focus = slots[Math.min(index, slots.length - 1)] || controls.reset;
    focus.focus({preventScroll: true});
  });
  return button;
}

function renderManual() {
  const parts = manualParts(model.top);
  const count = parts.filter(part => part.slot).length;
  const complete = count === 0;
  display.heading.textContent = complete ? "Assembled vacancy" : "Fill in the vacancy";
  display.length.textContent = complete ? `${draft.length} / 300 · ${draft.fits ? "Fits" : "Over limit"}` : "";
  display.length.classList.toggle("over", complete && !draft.fits);

  if (complete) {
    display.text.textContent = draft.text;
  } else {
    let slotIndex = 0;
    display.text.replaceChildren(...parts.map(part => {
      if (part.slot) return manualButton(part.owner, slotIndex++);
      if (!part.owner || (part.owner !== manual.last?.node && !manual.saved.has(part.owner.reuse))) {
        return document.createTextNode(part.text);
      }
      const filled = document.createElement("span");
      filled.textContent = part.text;
      filled.className = part.owner.reuse ? "filled-slot reuse" : "filled-slot";
      if (part.owner === manual.last?.node) filled.classList.add("recent");
      return filled;
    }));
  }
  display.manualProgress.textContent = complete ? "All blanks filled." : `${count} ${count === 1 ? "blank" : "blanks"} visible`;
  updateBindings(model.saved.filter(item => manual.saved.has(item)), manual.last?.node);

  if (manual.last) {
    const {node, open} = manual.last;
    updateInspector({kind: node.reuse ? "reuse" : "rule", item: node});
    display.kind.textContent = open ? "Subrules opened" : node.reuse ? "Shared value filled" : "Blank filled";
    display.output.textContent = manualParts(node).map(part => part.slot ? `#${part.owner.name}#` : part.text).join("");
  } else {
    updateInspector({kind: "ready"});
    display.output.textContent = "Pick a blank to see the grammar rule behind it.";
  }
  controls.fillRemaining.disabled = busy || complete;
  controls.reset.disabled = busy;
  controls.subrules.disabled = busy;
}

function updateBindings(saved, active) {
  display.binds.hidden = saved.length === 0;
  display.bindings.replaceChildren(...saved.map(item => {
    const chip = document.createElement("li");
    chip.textContent = `${item.name} = ${readable(item.output)}`;
    chip.classList.toggle("recent", item === active || item === active?.reuse);
    return chip;
  }));
}

function updateDraft(event) {
  const finished = event.kind === "finished";
  const pieces = finished ? [{text: draft.text}] : frontier(model.top, frame);
  display.heading.textContent = finished ? "Assembled vacancy" : "Vacancy in progress";
  display.length.textContent = finished ? `${draft.length} / 300 · ${draft.fits ? "Fits" : "Over limit"}` : "";
  display.length.classList.toggle("over", finished && !draft.fits);
  display.text.replaceChildren(...pieces.map(part => {
    if (!part.slot && (!part.owner || part.owner !== event.item)) return document.createTextNode(part.text);
    const span = document.createElement("span");
    span.textContent = part.text;
    span.classList.toggle("slot", Boolean(part.slot));
    if (part.owner === event.item) {
      span.classList.add("recent");
      if (event.kind === "reuse") span.classList.add("reuse");
    }
    return span;
  }));
  updateBindings(model.saved.filter(item => item.store <= frame), event.item);
  display.signal.style.width = `${frame / model.last * 100}%`;
}

function createTrace(items) {
  const list = document.createElement("ol");
  for (const item of items) {
    const row = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = item.visual;
    button.addEventListener("click", () => {
      stop();
      render(item.start);
    });
    const rule = document.createElement("span");
    rule.className = "rule-name";
    rule.textContent = item.name;
    const value = document.createElement("span");
    value.className = "value";
    button.append(rule, value);
    row.append(button);
    if (item.children.length) row.append(createTrace(item.children));
    list.append(row);
    builtTree.push({item, row, button, value});
  }
  return list;
}

function updateTrace(event) {
  let focused = null;
  for (const data of builtTree) {
    const {item, row, button, value} = data;
    const visible = item.appear <= frame || item === model.top;
    const active = event.item === item;
    row.classList.toggle("arrive", visible && row.hidden);
    row.hidden = !visible;
    if (visible) {
      const text = item.start > frame ? item === model.top ? "Waiting to expand" : "Resolving bindings" :
        item.end <= frame ? readable(item.output) : item.selected;
      if (value.textContent !== text) value.textContent = text;
    }
    button.classList.toggle("current", active);
    if (active) {
      button.setAttribute("aria-current", "step");
      focused = button;
    } else button.removeAttribute("aria-current");
  }
  if (focused) {
    const visible = display.trace.getBoundingClientRect();
    const now = focused.getBoundingClientRect();
    if (now.bottom > visible.bottom) display.trace.scrollTop += now.bottom - visible.bottom + 8;
    else if (now.top < visible.top) display.trace.scrollTop -= visible.top - now.top + 8;
  }
  display.readout.textContent = `${frame} / ${model.last} steps`;
}

function updateInspector(event) {
  const item = event.item;
  display.rule.textContent = item ? `#${item.name}#` : "Grammar choice";
  display.patternLabel.textContent = event.kind === "finished" ? "Entry rule" : "Selected template";
  display.pattern.textContent = item ? item.selected : "#origin#";
  display.outputLabel.textContent = event.kind === "finished" ? "Result" : "Expansion";
  display.kind.textContent = {
    ready: "Entry rule",
    rule: "Rule selected",
    binding: "Resolving a saved value",
    store: "Value saved",
    reuse: "Saved value reused",
    finished: "Draft complete",
  }[event.kind];
  if (event.kind === "ready") display.output.textContent = "Play or step to follow the first rule.";
  else if (event.kind === "finished") display.output.textContent = draft.text;
  else if (event.kind === "binding") {
    display.output.textContent = `The nested rules will choose a value for ${item.name}.`;
  } else if (event.kind === "rule" && item.end > frame) {
    display.output.textContent = frontier(item, frame).map(piece => piece.text).join("");
  } else {
    display.output.textContent = readable(item.output);
  }

  const entry = item ? grammar.source[item.name] : null;
  const notes = [];
  if (entry) {
    notes.push(`starfleetjobs.json · line ${entry.line}`);
    if (entry.choices.length > 1) notes.push(`${entry.choices.length} alternatives`);
  }
  if (event.kind === "reuse") notes.push(`Uses the value saved as ${item.reuse.name}.`);
  if (item?.errors.length) notes.push(...item.errors);
  display.notes.textContent = notes.join(" · ");
  display.notes.hidden = notes.length === 0;
  display.link.hidden = !entry;
  if (entry) display.link.href = `/?view=source&rule=${encodeURIComponent(item.name)}`;
}

function updateControls() {
  const available = Boolean(model) && !busy;
  controls.play.disabled = !available;
  controls.previous.disabled = !available || frame === 0;
  controls.next.disabled = !available || frame === model.last;
  controls.finish.disabled = !available || frame === model.last;
  controls.scrub.disabled = !available;
  const complete = model && frame === model.last;
  controls.play.textContent = playing ? "Pause" : complete ? "Replay" : "Play";
}

function render(step) {
  frame = Math.max(0, Math.min(step, model.last));
  const event = model.events[frame];
  updateDraft(event);
  updateTrace(event);
  updateInspector(event);
  controls.scrub.value = frame;
  controls.scrub.setAttribute("aria-valuetext", `Step ${frame} of ${model.last}`);
  updateControls();
}

function stop() {
  clearTimeout(timer);
  playing = false;
  updateControls();
}

function showMode(next) {
  mode = next;
  stop();
  const interactive = mode === "madlib";
  controls.animateMode.setAttribute("aria-pressed", !interactive);
  controls.madlibMode.setAttribute("aria-pressed", interactive);
  display.replay.dataset.mode = mode;
  display.transport.hidden = interactive;
  display.manualTools.hidden = !interactive;
  if (!model) return;
  if (interactive) renderManual();
  else render(frame);
  const query = new URLSearchParams({seed: draft.seed, format: draft.requested});
  if (interactive) query.set("mode", mode);
  history.replaceState(null, "", `?${query}`);
}

function play() {
  if (frame === model.last) render(0);
  playing = true;
  updateControls();
  const advance = () => {
    render(frame + 1);
    if (frame === model.last) stop();
    else timer = setTimeout(advance, DEFER_MS / Number(controls.speed.value));
  };
  timer = setTimeout(advance, DEFER_MS / Number(controls.speed.value));
}

function jump(step) {
  if (!model) return;
  stop();
  render(step);
}

async function getJSON(path) {
  const response = await fetch(path);
  const data = await response.json();
  if (!response.ok) throw Error(data.error || "The grammar workbench is unavailable.");
  return data;
}

async function loadDraft(seed, format) {
  stop();
  busy = true;
  updateControls();
  if (mode === "madlib" && model) renderManual();
  controls.newDraw.disabled = true;
  controls.useSeed.disabled = true;
  display.alert.textContent = "Drawing a vacancy…";
  try {
    const query = new URLSearchParams({seed, format, fit: "0"});
    draft = await getJSON(`/api/draft?${query}`);
    model = replayModel(draft.tree);
    builtTree = [];
    display.trace.replaceChildren(createTrace([model.top]));
    display.trace.scrollTop = 0;
    display.format.textContent = grammar.formats[draft.format] || draft.format;
    display.replay.hidden = false;
    controls.format.value = format;
    controls.seed.value = seed;
    controls.scrub.max = model.last;
    frame = 0;
    resetManual();
    display.alert.textContent = "";
    showMode(mode);
    if (mode === "animate" && !reducedMotion.matches) play();
  } catch (error) {
    display.alert.textContent = error.message;
  } finally {
    busy = false;
    controls.newDraw.disabled = false;
    controls.useSeed.disabled = false;
    updateControls();
    if (mode === "madlib" && model) renderManual();
  }
}

controls.form.addEventListener("submit", event => {
  event.preventDefault();
  if (!busy) loadDraft(controls.seed.valueAsNumber, controls.format.value);
});
controls.newDraw.addEventListener("click", () => {
  if (!busy) loadDraft(crypto.getRandomValues(new Uint32Array(1))[0], controls.format.value);
});
controls.play.addEventListener("click", () => playing ? stop() : play());
controls.previous.addEventListener("click", () => jump(frame - 1));
controls.next.addEventListener("click", () => jump(frame + 1));
controls.finish.addEventListener("click", () => jump(model.last));
controls.scrub.addEventListener("input", event => jump(Number(event.target.value)));
controls.animateMode.addEventListener("click", () => showMode("animate"));
controls.madlibMode.addEventListener("click", () => showMode("madlib"));
controls.subrules.addEventListener("change", () => renderManual());
controls.reset.addEventListener("click", () => {
  resetManual();
  renderManual();
});
controls.fillRemaining.addEventListener("click", () => {
  fillSlot(model.top);
  manual.last = {node: model.top, open: false};
  renderManual();
  controls.reset.focus({preventScroll: true});
});
reducedMotion.addEventListener("change", event => { if (event.matches) stop(); });

async function start() {
  try {
    grammar = await getJSON("/api/grammar");
    for (const [value, label] of Object.entries(grammar.formats)) controls.format.add(new Option(label, value));
    controls.format.disabled = false;
    controls.seed.disabled = false;
    const request = parameters.get("format");
    const format = request === "auto" || Object.hasOwn(grammar.formats, request) ? request : DEFAULT_FORMAT;
    const requestSeed = parameters.get("seed");
    const seed = requestSeed !== null && /^\d+$/.test(requestSeed) && Number(requestSeed) <= MAX_SEED ?
      Number(requestSeed) : DEFAULT_SEED;
    await loadDraft(seed, format);
  } catch (error) {
    display.alert.textContent = error.message;
  }
}

start();
