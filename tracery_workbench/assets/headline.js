const element = id => document.getElementById(id);
const parameters = new URLSearchParams(location.search);
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
const MAX_SEED = 2 ** 32 - 1;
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
  treeMode: element("tree-mode"),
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
  replayGrid: element("replay-grid"),
  choiceReel: element("choice-reel"),
};

let grammar;
let draft;
let model;
let frame = 0;
let timer;
let playing = false;
let busy = false;
let builtTree = [];
let mode = ["madlib", "tree"].includes(parameters.get("mode")) ? parameters.get("mode") : "animate";
let manual;
let manualTimer;
let treeNode;
let treeHistory = [];
const treeRows = new Map();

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
  const nodes = [];
  const scope = new Map();
  let maxDepth = 0;
  function trace(node, parent = null, depth = 0) {
    maxDepth = Math.max(maxDepth, depth);
    const item = {...node, appear: events.length, children: [], parent};
    nodes.push(item);
    let firstRule = 0;
    if (node.kind === "rule") {
      for (const child of node.children) {
        if (child.kind === "rule") break;
        item.children.push(trace(child, item, depth + 1));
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
    item.children.push(...node.children.slice(firstRule).map(child => trace(child, item, depth + 1)));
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
  return {top, events, saved, nodes, maxDepth, last: events.length - 1};
}

function reelChoices(node) {
  const options = grammar.source[node.name]?.choices;
  if (!options?.includes(node.selected)) return [];
  const others = Array.from(new Set(options)).filter(choice => choice !== node.selected);
  if (!others.length) return [];
  const offset = node.start % others.length;
  return others.slice(offset).concat(others.slice(0, offset)).slice(0, 4).concat(node.selected);
}

function makeReel(choices, duration) {
  const reel = document.createElement("span");
  reel.className = "reel-window";
  reel.setAttribute("aria-hidden", "true");
  const strip = document.createElement("span");
  strip.className = "reel-strip";
  strip.style.setProperty("--reel-duration", `${duration}ms`);
  strip.style.setProperty("--reel-stop", `${-2 * (choices.length - 1)}em`);
  strip.append(...choices.map(choice => {
    const line = document.createElement("span");
    line.textContent = readable(choice).replace(/\s+/g, " ").trim() || "(blank)";
    return line;
  }));
  reel.append(strip);
  return reel;
}

function choicesForSlot(node) {
  const startingNode = node.reuse || node;
  const choices = reelChoices(startingNode);
  if (choices.some(choice => !choice.includes("#"))) return choices;
  for (const child of startingNode.children) {
    if (child.reuse) continue;
    const nested = choicesForSlot(child);
    if (nested.length) return nested;
  }
  return choices;
}

function updateReel(event, advancing) {
  if (!advancing || event.kind === "finished" || reducedMotion.matches) {
    display.choiceReel.hidden = true;
    return;
  }
  if (event.kind !== "rule") return;
  const choices = reelChoices(event.item);
  if (!choices.length) return;
  const label = document.createElement("span");
  label.className = "choice-reel-label";
  label.textContent = `#${event.item.name}#`;
  const duration = Math.min(365, DEFER_MS * .78 / Number(controls.speed.value));
  display.choiceReel.replaceChildren(label, makeReel(choices, duration));
  display.choiceReel.hidden = false;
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

function cancelManualReel() {
  clearTimeout(manualTimer);
  manualTimer = null;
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
  const slotLabels = grammar.presentation.slot_labels || {};
  const label = Object.hasOwn(slotLabels, node.name) ? slotLabels[node.name] : node.name.replaceAll("_", " ");
  const button = document.createElement("button");
  button.type = "button";
  button.className = "slot";
  button.textContent = label;
  button.setAttribute("aria-label", `${open ? "Open" : "Fill"} ${label}`);
  button.dataset.shared = Boolean(node.reuse);
  button.disabled = busy;
  button.addEventListener("click", () => {
    if (manualTimer) return;
    const choices = !open && !reducedMotion.matches ? choicesForSlot(node) : [];
    if (open) manual.opened.add(node);
    else fillSlot(node);
    manual.last = {node, open};
    const finish = () => {
      manualTimer = null;
      renderManual();
      const slots = display.text.querySelectorAll("button.slot");
      const focus = slots[Math.min(index, slots.length - 1)] || controls.reset;
      focus.focus({preventScroll: true});
    };
    if (choices.length) {
      button.replaceWith(makeReel(choices, 420));
      manualTimer = setTimeout(finish, 530);
    } else finish();
  });
  return button;
}

function treeKind(node) {
  return {binding: "Saved value", reuse: "Reused value", action: "Action", rule: "Rule"}[node.visual];
}

function treeAncestors(node) {
  const path = [];
  for (let parent = node.parent; parent; parent = parent.parent) path.unshift(parent);
  return path;
}

function expandTreePath(node) {
  for (const parent of treeAncestors(node)) setTreeExpanded(parent, true);
}

function navigateTree(node, {reveal = true, track = true} = {}) {
  if (reveal) expandTreePath(node);
  if (node !== treeNode) {
    if (track) treeHistory.push(treeNode);
    treeRows.get(treeNode).select.removeAttribute("aria-current");
    treeNode = node;
    treeRows.get(node).select.setAttribute("aria-current", "true");
    renderTreeDetails();
  }
  if (reveal) treeRows.get(node).select.focus();
}

function setTreeExpanded(node, expanded) {
  const {children, toggle} = treeRows.get(node);
  if (expanded && !children.firstChild) {
    children.append(...node.children.map(createTreeRow));
  }
  children.hidden = !expanded;
  toggle.setAttribute("aria-expanded", expanded);
  toggle.setAttribute("aria-label", `${expanded ? "Collapse" : "Expand"} #${node.name}#`);
  if (!expanded && children.contains(treeRows.get(treeNode).select)) {
    navigateTree(node, {reveal: false});
  }
}

function createTreeRow(node) {
  const item = document.createElement("li");
  item.className = "tree-item";
  const row = document.createElement("div");
  row.className = "tree-row";
  const select = document.createElement("button");
  select.type = "button";
  select.className = `tree-select ${node.visual}`;
  const name = document.createElement("strong");
  name.textContent = `#${node.name}#`;
  const preview = document.createElement("small");
  preview.textContent = compactTreeValue(node);
  if (node.visual === "rule") {
    select.setAttribute("aria-label", name.textContent);
  } else {
    const kind = treeKind(node);
    select.setAttribute("aria-label", `${name.textContent} · ${kind}`);
    preview.textContent = `${kind} · ${preview.textContent}`;
  }
  select.append(name, preview);
  select.addEventListener("click", () => navigateTree(node, {reveal: false}));

  const entry = {select};
  treeRows.set(node, entry);
  item.append(row);
  if (node.children.length) {
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "tree-toggle";
    toggle.setAttribute("aria-label", `Expand #${node.name}#`);
    toggle.setAttribute("aria-expanded", "false");
    const children = document.createElement("ul");
    children.id = `tree-children-${node.start}`;
    children.className = "tree-children";
    children.setAttribute("role", "list");
    children.hidden = true;
    toggle.setAttribute("aria-controls", children.id);
    toggle.addEventListener("click", () => setTreeExpanded(node, children.hidden));
    entry.toggle = toggle;
    entry.children = children;
    row.append(toggle);
    item.append(children);
  }
  row.append(select);
  return item;
}

function resetTree(requestedNode) {
  treeNode = model.nodes.find(node => node.start === Number(requestedNode)) || model.top;
  treeHistory = [];
  treeRows.clear();
  const outline = element("tree-outline");
  outline.style.setProperty("--tree-depth", Math.max(1, model.maxDepth));
  outline.replaceChildren(createTreeRow(model.top));
  outline.scrollTop = 0;
  if (model.top.children.length) setTreeExpanded(model.top, true);
  expandTreePath(treeNode);
  treeRows.get(treeNode).select.setAttribute("aria-current", "true");
  element("tree-format").textContent = grammar.formats[draft.format] || grammar.title;
  element("tree-draft").textContent = draft.text;
  element("tree-search").value = "";
  searchTree();
}

function treeCard(node, title, description, label) {
  const row = document.createElement("li");
  const button = document.createElement("button");
  button.type = "button";
  button.className = `tree-card ${node.visual}`;
  button.setAttribute("aria-label", label);
  const name = document.createElement("strong");
  name.textContent = title;
  const detail = document.createElement("small");
  detail.textContent = description;
  button.append(name, detail);
  button.addEventListener("click", () => navigateTree(node));
  row.append(button);
  return row;
}

function compactTreeValue(node, limit = 110) {
  const value = readable(node.output).replace(/\s+/g, " ").trim();
  return value.length > limit ? `${value.slice(0, limit).trimEnd()}…` : value || "Paragraph break";
}

function searchTree() {
  const query = element("tree-search").value.trim().toLowerCase();
  const matches = [];
  if (query) {
    for (const node of model.nodes) {
      const name = node.name.toLowerCase();
      const value = readable(node.output).trim().toLowerCase();
      const rank = name === query ? 0 : value === query ? 1 : name.includes(query) ? 2 : 3;
      if (rank < 3 || value.includes(query)) matches.push({node, rank});
    }
    matches.sort((a, b) => a.rank - b.rank);
  }
  const list = element("tree-results");
  const status = element("tree-search-status");
  list.hidden = matches.length === 0;
  status.hidden = !query;
  status.textContent = matches.length ? `${matches.length} ${matches.length === 1 ? "match" : "matches"}` : "No rules or values match.";
  list.replaceChildren(...matches.map(({node}) => treeCard(node, node.name,
    `${treeKind(node)} · ${node.parent?.name || "entry"} · ${compactTreeValue(node)}`,
    `Go to ${node.name} · ${treeKind(node)}`)));
}

function treeBreadcrumb(node) {
  const nav = document.createElement("button");
  nav.type = "button";
  nav.textContent = node.name;
  nav.addEventListener("click", () => navigateTree(node));
  return nav;
}

function renderTreeDetails() {
  const node = treeNode;
  const current = document.createElement("span");
  current.textContent = node.name;
  current.setAttribute("aria-current", "location");
  element("tree-path").replaceChildren(...treeAncestors(node).flatMap(parent => {
    const divider = document.createElement("span");
    divider.textContent = "›";
    divider.setAttribute("aria-hidden", "true");
    return [treeBreadcrumb(parent), divider];
  }), current);
  element("tree-back").disabled = treeHistory.length === 0;

  const related = element("tree-related");
  const uses = node.kind === "binding" ? model.nodes.filter(item => item.reuse === node) : [];
  related.hidden = !(node.reuse || uses.length);
  related.replaceChildren();
  if (node.reuse) {
    const saved = document.createElement("button");
    saved.type = "button";
    saved.className = "callout";
    saved.textContent = "Go to saved value";
    saved.addEventListener("click", () => navigateTree(node.reuse));
    related.append(saved);
  }
  if (uses.length) {
    const heading = document.createElement("h3");
    heading.textContent = "Where this value is reused";
    const list = document.createElement("ul");
    list.setAttribute("aria-label", "Reuses of this value");
    list.append(...uses.map(item => treeCard(item, item.parent.name, compactTreeValue(item),
      `Go to ${item.name} in ${item.parent.name}`)));
    related.append(heading, list);
  }
  updateInspector({kind: node.reuse ? "reuse" : node.kind === "binding" ? "store" : node.kind, item: node}, true);
  updateLocation();
}

function renderManual() {
  const parts = manualParts(model.top);
  const count = parts.filter(part => part.slot).length;
  const complete = count === 0;
  display.heading.textContent = complete ? `Assembled ${draftWord()}` : `Fill in the ${draftWord()}`;
  display.length.textContent = complete ? draftLength() : "";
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
  const noun = draftWord();
  display.heading.textContent = finished ? `Assembled ${noun}` : `${noun[0].toUpperCase()}${noun.slice(1)} in progress`;
  display.length.textContent = finished ? draftLength() : "";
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

function draftWord() {
  return grammar.presentation.draft_name || "draft";
}

function draftLength() {
  const {limit, unit} = grammar.policy;
  const count = grammar.threaded ? `${draft.parts.length} parts · ` : "";
  const measure = limit ? `${draft.longest_part} / ${limit} · ${draft.fits ? "Fits" : "Over limit"}` :
    `${draft.longest_part} ${unit}`;
  return count + measure;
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

function updateInspector(event, showExpanded = false) {
  const item = event.item;
  display.rule.textContent = item ? `#${item.name}#` : "Grammar choice";
  display.patternLabel.textContent = event.kind === "finished" ? "Entry rule" : "Selected template";
  display.pattern.textContent = item ? item.selected : "#origin#";
  display.outputLabel.textContent = event.kind === "finished" ? "Result" : "Expansion";
  display.kind.textContent = {
    ready: "Entry rule",
    rule: "Rule selected",
    binding: "Resolving a saved value",
    action: "Action executed",
    store: "Value saved",
    reuse: "Saved value reused",
    finished: "Draft complete",
  }[event.kind];
  if (event.kind === "ready") display.output.textContent = "Play or step to follow the first rule.";
  else if (event.kind === "finished") display.output.textContent = draft.text;
  else if (event.kind === "binding") {
    display.output.textContent = `The nested rules will choose a value for ${item.name}.`;
  } else if (event.kind === "rule" && item.end > frame && !showExpanded) {
    display.output.textContent = frontier(item, frame).map(piece => piece.text).join("");
  } else {
    display.output.textContent = readable(item.output);
  }

  const entry = item ? grammar.source[item.name] : null;
  const notes = [];
  if (entry) {
    notes.push(`${entry.file} · line ${entry.line}`);
    if (entry.choices.length > 1) notes.push(`${entry.choices.length} alternatives`);
  }
  if (event.kind === "reuse") notes.push(`Uses the value saved as ${item.reuse.name}.`);
  if (item?.errors.length) notes.push(...item.errors);
  display.notes.textContent = notes.join(" · ");
  display.notes.hidden = notes.length === 0;
  display.link.hidden = !entry;
  if (entry) {
    const query = new URLSearchParams({view: "source", rule: item.name});
    if (grammar.project !== grammar.default_project) query.set("project", grammar.project);
    display.link.href = `/?${query}`;
  }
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
  const before = frame;
  frame = Math.max(0, Math.min(step, model.last));
  const event = model.events[frame];
  updateDraft(event);
  updateTrace(event);
  updateInspector(event);
  updateReel(event, frame > before);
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
  cancelManualReel();
  const interactive = mode === "madlib";
  const tree = mode === "tree";
  controls.animateMode.setAttribute("aria-pressed", mode === "animate");
  controls.madlibMode.setAttribute("aria-pressed", interactive);
  controls.treeMode.setAttribute("aria-pressed", tree);
  display.replay.dataset.mode = mode;
  display.replayGrid.hidden = tree;
  element("tree-explorer").hidden = !tree;
  display.transport.hidden = mode !== "animate";
  display.manualTools.hidden = !interactive;
  display.choiceReel.hidden = true;
  if (!model) return;
  if (tree) {
    element("tree-details").prepend(element("inspector"));
    renderTreeDetails();
    const outline = element("tree-outline");
    const bounds = outline.getBoundingClientRect();
    const selected = treeRows.get(treeNode).select.getBoundingClientRect();
    if (selected.top < bounds.top || selected.bottom > bounds.bottom) {
      outline.scrollTop += selected.top - bounds.top;
    }
    return;
  }
  display.replay.append(element("inspector"));
  if (interactive) renderManual();
  else render(frame);
  updateLocation();
}

function updateLocation() {
  const query = new URLSearchParams({seed: draft.seed, format: draft.requested});
  if (grammar.project !== grammar.default_project) query.set("project", grammar.project);
  if (mode !== "animate") query.set("mode", mode);
  if (mode === "tree" && treeNode !== model.top) query.set("node", treeNode.start);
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

async function loadDraft(seed, format, requestedNode) {
  stop();
  cancelManualReel();
  busy = true;
  updateControls();
  if (mode === "madlib" && model) renderManual();
  controls.newDraw.disabled = true;
  controls.useSeed.disabled = true;
  display.alert.textContent = "Generating a draft…";
  try {
    const query = new URLSearchParams({seed, format, fit: "0", project: grammar.project});
    draft = await getJSON(`/api/draft?${query}`);
    model = replayModel(draft.tree);
    resetTree(requestedNode);
    builtTree = [];
    display.trace.replaceChildren(createTrace([model.top]));
    display.trace.scrollTop = 0;
    display.format.textContent = grammar.formats[draft.format] || grammar.title;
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
controls.treeMode.addEventListener("click", () => showMode("tree"));
element("tree-search").addEventListener("input", searchTree);
element("tree-back").addEventListener("click", () => {
  if (treeHistory.length) navigateTree(treeHistory.pop(), {track: false});
});
controls.subrules.addEventListener("change", () => {
  cancelManualReel();
  renderManual();
});
controls.reset.addEventListener("click", () => {
  cancelManualReel();
  resetManual();
  renderManual();
});
controls.fillRemaining.addEventListener("click", () => {
  cancelManualReel();
  fillSlot(model.top);
  manual.last = {node: model.top, open: false};
  renderManual();
  controls.reset.focus({preventScroll: true});
});
reducedMotion.addEventListener("change", event => {
  if (!event.matches) return;
  stop();
  display.choiceReel.hidden = true;
  if (manualTimer) {
    cancelManualReel();
    renderManual();
  }
});

async function start() {
  try {
    grammar = await getJSON(`/api/grammar?${new URLSearchParams({project: parameters.get("project") || ""})}`);
    document.title = `Headline assembly · ${grammar.title}`;
    element("project-title").textContent = grammar.title;
    if (grammar.presentation.value_example) element("tree-search").placeholder = `e.g. ${grammar.presentation.value_example}`;
    element("project-field").hidden = Object.keys(grammar.projects).length < 2;
    const project = element("project");
    for (const [id, title] of Object.entries(grammar.projects)) project.append(new Option(title, id));
    project.value = grammar.project;
    project.addEventListener("change", () => {
      location.search = new URLSearchParams({project: project.value, mode});
    });
    if (grammar.project !== grammar.default_project) {
      for (const link of document.querySelectorAll("[data-project-link]")) {
        link.href = `/?${new URLSearchParams({project: grammar.project})}`;
      }
    }
    element("format-field").hidden = Object.keys(grammar.formats).length === 0;
    for (const [value, label] of Object.entries(grammar.formats)) controls.format.add(new Option(label, value));
    controls.format.disabled = false;
    controls.seed.disabled = false;
    const request = parameters.get("format");
    const format = request === "auto" || Object.hasOwn(grammar.formats, request) ? request : grammar.default_format;
    const requestSeed = parameters.get("seed");
    const seed = requestSeed !== null && /^\d+$/.test(requestSeed) && Number(requestSeed) <= MAX_SEED ?
      Number(requestSeed) : DEFAULT_SEED;
    await loadDraft(seed, format, parameters.get("node"));
  } catch (error) {
    display.alert.textContent = error.message;
  }
}

start();
