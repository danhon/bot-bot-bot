const byId = id => document.getElementById(id);
const views = ["draft", "report", "source", "review"];
const format = byId("format");
const seed = byId("seed");
const fitOnly = byId("fit-only");
const start = new URLSearchParams(location.search);
let grammar;
let storageKey;
let active = "draft";
let current;
let selected;
let selectedNodeButton;
let trail = [];
let position = -1;
let reviews = {};
let sourceName = "origin";
let busy = false;
const cached = new Map();

function element(tag, text, className) {
  const item = document.createElement(tag);
  if (text !== undefined) item.textContent = text;
  if (className) item.className = className;
  return item;
}

function action(text, run) {
  const button = element("button", text);
  button.type = "button";
  button.addEventListener("click", run);
  return button;
}

function announce(message = "") {
  byId("notice").textContent = message;
}

function updateUrl() {
  const params = new URLSearchParams({view: active});
  if (grammar.project !== grammar.default_project) params.set("project", grammar.project);
  if (active === "source") params.set("rule", sourceName);
  if (current) {
    params.set("seed", current.seed);
    params.set("format", current.requested);
    if (current.fit_only) params.set("fit", "1");
  }
  history.replaceState(null, "", `?${params}`);
}

function showView(name) {
  active = name;
  for (const view of views) {
    byId(`${view}-view`).hidden = view !== name;
    document.querySelector(`[data-view="${view}"]`).setAttribute("aria-pressed", view === name);
  }
  if (name === "review") renderReviews();
  updateUrl();
}

async function getJSON(path) {
  const response = await fetch(path);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "The workbench could not load that view.");
  return data;
}

function settings(draft) {
  return {seed: draft.seed, format: draft.requested, fit: draft.fit_only ? 1 : 0};
}

function saveReview() {
  try {
    localStorage.setItem(storageKey, JSON.stringify({trail, position, reviews}));
  } catch {
    announce("This browser could not persist review changes.");
  }
}

function syncReviewControls() {
  byId("position").textContent = position >= 0 ? `${position + 1} / ${trail.length}` : "";
  byId("back").disabled = busy || position <= 0;
  byId("forward").disabled = busy || position + 1 >= trail.length;
  byId("generate").disabled = busy;
  document.querySelector("#draft-form button[type=submit]").disabled = busy;
  byId("accept").disabled = busy || !current;
  byId("reject").disabled = busy || !current;
  for (const decision of ["accept", "reject"]) {
    byId(decision).setAttribute("aria-pressed", Boolean(current && reviews[current.id]?.decision === decision));
  }
  byId("review-count").textContent = Object.keys(reviews).length;
}

function lengthLabel(size, fits) {
  const {limit, unit} = grammar.policy;
  if (!limit) return `${size} ${unit}`;
  return fits || size > limit ? `${size} / ${limit}` : `${size} / ${limit} · over byte limit`;
}

function formatName(key) {
  return grammar.formats[key] || (Object.keys(grammar.formats).length ? "Other draft" : "All drafts");
}

function renderDraft(draft) {
  current = draft;
  format.value = draft.requested;
  seed.value = draft.seed;
  fitOnly.checked = draft.fit_only;
  byId("draft-format").textContent = formatName(draft.format);
  byId("vacancy-text").textContent = draft.text;
  byId("vacancy-text").hidden = grammar.threaded;
  byId("draft-parts").hidden = !grammar.threaded;
  if (grammar.threaded) {
    byId("draft-parts").replaceChildren(...draft.parts.map((part, index) => {
      const item = element("li");
      item.append(element("p", part), element("small", lengthLabel(draft.part_lengths[index], true)));
      return item;
    }));
  }
  byId("fit-status").textContent = draft.fits ? `Fits ${grammar.policy.target}` : "Over limit";
  byId("fit-status").classList.toggle("over", !draft.fits);
  byId("draft-length").textContent = lengthLabel(draft.longest_part, draft.fits);
  if (grammar.policy.reply) byId("reply-length").textContent = lengthLabel(draft.reply_length, draft.reply_fits);
  byId("draw-count").textContent = draft.attempts;
  selectedNodeButton = null;
  const root = buildTree(draft.tree, 0);
  byId("tree").replaceChildren(root);
  byId("tree-toggle").textContent = "Expand all";
  selectNode(draft.tree, root.querySelector(".tree-node"));
  if (draft.fit_only && !draft.fits) announce("None of the 30 draws fit. Showing the final draw.");
  syncReviewControls();
  updateUrl();
}

async function getDraft(choice, revisit = null) {
  if (busy) return;
  busy = true;
  syncReviewControls();
  announce("Drawing from the grammar…");
  try {
    const query = new URLSearchParams({...choice, project: grammar.project}).toString();
    let draft = cached.get(query);
    if (!draft) {
      draft = await getJSON(`/api/draft?${query}`);
      if (cached.size >= 24) cached.delete(cached.keys().next().value);
      cached.set(query, draft);
    }
    if (revisit !== null) {
      position = revisit;
    } else {
      const prior = trail.findIndex(item => item.id === draft.id);
      if (prior >= 0) position = prior;
      else position = trail.push({id: draft.id, settings: settings(draft)}) - 1;
    }
    announce();
    renderDraft(draft);
    saveReview();
  } catch (error) {
    announce(error.message);
  } finally {
    busy = false;
    syncReviewControls();
  }
}

function generate(family = format.value) {
  const fresh = crypto.getRandomValues(new Uint32Array(1))[0];
  getDraft({seed: fresh, format: family, fit: fitOnly.checked ? 1 : 0});
}

function selectNode(node, button) {
  selectedNodeButton?.setAttribute("aria-pressed", "false");
  button?.setAttribute("aria-pressed", "true");
  selectedNodeButton = button;
  selected = node;
  byId("selected-rule").textContent = node.kind === "binding" ? `Bind ${node.name}` : node.name;
  byId("selected-template").replaceChildren(highlight(node.selected || ""));
  byId("selected-output").textContent = node.output;
  byId("selected-errors").textContent = node.errors.join(" · ");
  byId("open-source").disabled = !grammar.source[node.name] && !node.children.some(child => grammar.source[child.name]);
}

function buildTree(node, depth) {
  const hasChildren = node.children.length > 0;
  const branch = element(hasChildren ? "details" : "div", undefined, hasChildren ? "branch" : "leaf");
  const button = action("", event => {
    event.preventDefault();
    selectNode(node, button);
  });
  button.className = `tree-node ${node.kind}`;
  button.setAttribute("aria-pressed", "false");
  button.append(element("span", node.name, "node-name"), element("span", node.output, "node-result"));
  if (hasChildren) {
    branch.open = depth < 3;
    const summary = element("summary");
    summary.append(button);
    const children = element("div", undefined, "children");
    children.append(...node.children.map(child => buildTree(child, depth + 1)));
    branch.append(summary, children);
  } else {
    branch.append(button);
  }
  return branch;
}

function highlight(text) {
  const fragment = document.createDocumentFragment();
  const tokens = /(?<key>^\s*(?:"[^"]+"|'[^']+'|[\w$]+)\s*(?=:))|(?<comment>^\s*\/\/.*)|(?<escape>\\+#|\\n)|(?<action>\[[A-Za-z_]\w*:|\])|(?<tag>#[A-Za-z_]\w*(?:\.[\w()]+)*#|#(?=\[)|(?<=\])\w+#)/g;
  let end = 0;
  for (const match of text.matchAll(tokens)) {
    const type = Object.keys(match.groups).find(group => match.groups[group] !== undefined);
    fragment.append(text.slice(end, match.index), element("span", match[0], `tok-${type}`));
    end = match.index + match[0].length;
  }
  fragment.append(text.slice(end));
  return fragment;
}

function sourceFor(name, selectedTemplate) {
  const entry = grammar.source[name];
  if (!entry) return;
  sourceName = name;
  byId("rules").value = name;
  byId("source-title").textContent = `${entry.file} · line ${entry.line} · ${entry.choices.length} choices`;
  const match = selectedTemplate === undefined ? null : JSON.stringify(selectedTemplate);
  const lines = entry.source.split("\n").map((line, index) => {
    const block = element("span", undefined, "line");
    if (match && line.includes(match)) block.classList.add("matched");
    const content = element("span", undefined, "line-content");
    content.append(highlight(line));
    block.append(element("span", entry.line + index, "line-number"), content);
    return block;
  });
  const code = byId("source-code");
  code.replaceChildren(...lines);
  const chosen = code.querySelector(".matched");
  code.scrollTop = chosen ? chosen.offsetTop - code.offsetTop - code.clientHeight / 3 : 0;
  if (active === "source") updateUrl();
}

function ruleList(filter = "") {
  const normalized = filter.trim().toLowerCase();
  const names = Object.keys(grammar.source).filter(name => name.toLowerCase().includes(normalized)).sort();
  const field = byId("rules");
  field.size = Math.max(2, Math.min(7, names.length));
  field.replaceChildren(...names.map(name => new Option(name, name)));
  if (!names.length) field.append(new Option("No matching rules", ""));
  field.value = sourceName;
  return names;
}

function openRule(name, template) {
  byId("rule-search").value = "";
  sourceName = name;
  ruleList();
  showView("source");
  sourceFor(name, template);
}

function renderLint() {
  const headings = {error: "In reachable rules", dormant: "In dormant rules", weight: "Repeated choices", unused: "Outside the entry rule"};
  const issues = grammar.lint.filter(item => item.kind === "error").length;
  byId("lint-overview").textContent = issues ? `${issues} findings in reachable rules.` : "No errors found in reachable rules.";
  for (const [kind, title] of Object.entries(headings)) {
    const items = grammar.lint.filter(item => item.kind === kind);
    if (items.length === 0) continue;
    const disclosure = element("details", undefined, "lint-group");
    disclosure.open = kind === "error" || kind === "dormant";
    const list = element("ul");
    for (const issue of items) {
      const item = element("li");
      const button = action("", () => openRule(issue.rule));
      button.append(element("strong", issue.rule), issue.detail);
      item.append(button);
      list.append(item);
    }
    disclosure.append(element("summary", `${title} · ${items.length}`), list);
    byId("lint-groups").append(disclosure);
  }
}

function metric(name, value) {
  const item = element("div");
  item.append(element("dt", name), element("dd", value));
  return item;
}

function renderReport() {
  const report = grammar.report;
  const percent = (count, total) => total ? `${Math.round(100 * count / total)}%` : "—";
  const number = value => value.toLocaleString("en-US");
  const {limit, unit, reply} = grammar.policy;
  const basis = grammar.threaded ? "longest part of each draft" : "entire draft";
  const limitText = limit ? ` · ${limit} ${unit} per post` : ` · ${unit}`;
  byId("report-method").textContent = `${number(report.draws)} first draws · seed ${report.seed}${limitText} · ${basis}`;
  byId("report-note").textContent = report.error || (reply
    ? "Scheduled drafts include hashtags. Reply lengths omit them. Select a format to generate an example."
    : "Select a format to generate an example.");
  byId("scheduled-column").hidden = !limit;
  byId("reply-column").hidden = !reply;
  if (limit) {
    byId("report-summary").append(metric("Drafts that fit", `${percent(report.fits, report.draws)} · ${number(report.fits)}`));
    if (reply) byId("report-summary").append(
      metric("Replies that fit without hashtags", `${percent(report.reply_fits, report.draws)} · ${number(report.reply_fits)}`));
    byId("report-summary").append(metric("Formats with zero fits", report.rows.filter(row => row.draws && !row.fits).length));
  }
  for (const row of report.rows) {
    const tr = element("tr");
    const name = element("td");
    name.append(action(formatName(row.format), () => {
      fitOnly.checked = false;
      showView("draft");
      generate(Object.hasOwn(grammar.formats, row.format) ? row.format : "auto");
    }));
    const ratio = percent(row.fits, row.draws);
    const track = element("span", undefined, "bar");
    track.setAttribute("aria-hidden", "true");
    const bar = element("span");
    bar.style.width = row.draws ? ratio : "0%";
    track.append(bar);
    const display = element("div", undefined, "rate");
    display.append(track, element("span", `${ratio} · ${number(row.fits)}`, row.fits ? "" : "over"));
    const fitCell = element("td");
    fitCell.append(display);
    tr.append(name, element("td", number(row.draws)));
    if (limit) tr.append(fitCell);
    if (reply) tr.append(element("td", `${percent(row.reply_fits, row.draws)} · ${number(row.reply_fits)}`));
    tr.append(...[row.min, row.median, row.p95].map(value => element("td", value ?? "—")));
    byId("report-rows").append(tr);
  }
}

function decide(decision) {
  if (!current) return;
  if (reviews[current.id]?.decision === decision) delete reviews[current.id];
  else reviews[current.id] = {decision, settings: settings(current), text: current.text, format: formatName(current.format)};
  saveReview();
  syncReviewControls();
}

function renderReviews() {
  const list = byId("review-list");
  list.replaceChildren();
  const entries = Object.values(reviews);
  byId("export-review").disabled = entries.length === 0;
  if (!entries.length) {
    list.append(element("li", "Accept or reject a draft to save it here.", "quiet"));
    return;
  }
  for (const review of entries.reverse()) {
    const row = element("li");
    row.append(element("span", review.decision === "accept" ? "Accepted" : "Rejected", `decision ${review.decision}`),
      action(review.text, () => {
        showView("draft");
        getDraft(review.settings);
      }));
    list.append(row);
  }
}

function exportReview() {
  const result = new Blob([JSON.stringify({project: grammar.project, revision: grammar.revision, drafts: Object.values(reviews)}, null, 2)], {type: "application/json"});
  const url = URL.createObjectURL(result);
  const link = element("a");
  link.href = url;
  link.download = `${grammar.presentation.review_namespace || grammar.project}-grammar-review.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function bindControls() {
  for (const tab of document.querySelectorAll("[data-view]")) {
    tab.addEventListener("click", () => showView(tab.dataset.view));
  }
  byId("draft-form").addEventListener("submit", event => {
    event.preventDefault();
    getDraft({seed: Number(seed.value), format: format.value, fit: fitOnly.checked ? 1 : 0});
  });
  byId("generate").addEventListener("click", () => generate());
  for (const decision of ["accept", "reject"]) byId(decision).addEventListener("click", () => decide(decision));
  for (const [id, offset] of [["back", -1], ["forward", 1]]) {
    byId(id).addEventListener("click", () => {
      const next = position + offset;
      if (trail[next]) getDraft(trail[next].settings, next);
    });
  }
  byId("tree-toggle").addEventListener("click", event => {
    const expand = event.target.textContent === "Expand all";
    byId("tree").querySelectorAll("details").forEach((node, index) => { node.open = expand || index === 0; });
    event.target.textContent = expand ? "Collapse all" : "Expand all";
  });
  byId("open-source").addEventListener("click", () => {
    const node = grammar.source[selected.name] ? selected : selected.children.find(child => grammar.source[child.name]);
    if (node) openRule(node.name, node.selected);
  });
  byId("rule-search").addEventListener("input", event => {
    const names = ruleList(event.target.value);
    if (names.length && !names.includes(sourceName)) sourceFor(names[0]);
  });
  byId("rules").addEventListener("change", event => sourceFor(event.target.value));
  byId("export-review").addEventListener("click", exportReview);
}

async function boot() {
  try {
    grammar = await getJSON(`/api/grammar?${new URLSearchParams({project: start.get("project") || ""})}`);
    storageKey = `${grammar.presentation.review_namespace || grammar.project}-workbench-${grammar.revision}`;
    document.title = `Grammar workbench · ${grammar.title}`;
    byId("project-title").textContent = grammar.title;
    if (grammar.presentation.rule_example) byId("rule-search").placeholder = `e.g. ${grammar.presentation.rule_example}`;
    byId("project-field").hidden = Object.keys(grammar.projects).length < 2;
    const project = byId("project");
    for (const [id, title] of Object.entries(grammar.projects)) project.append(new Option(title, id));
    project.value = grammar.project;
    project.addEventListener("change", () => {
      location.search = new URLSearchParams({view: active, project: project.value});
    });
    if (grammar.project !== grammar.default_project) {
      for (const link of document.querySelectorAll("[data-project-link]")) {
        const url = new URL(link.href);
        url.searchParams.set("project", grammar.project);
        link.href = url;
      }
    }
    byId("format-field").hidden = Object.keys(grammar.formats).length === 0;
    const noun = grammar.presentation.draft_name || "draft";
    byId("draft-title").textContent = grammar.threaded ? "Thread draft" : noun[0].toUpperCase() + noun.slice(1);
    byId("draft-length-label").textContent = grammar.threaded ? "Longest part" : grammar.policy.limit ? "Scheduled post" : "Length";
    byId("fit-field").hidden = !grammar.policy.limit;
    byId("fit-status").hidden = !grammar.policy.limit;
    if (grammar.threaded) byId("fit-caption").textContent = "Try to fit every part";
    byId("reply-metric").hidden = !grammar.policy.reply;
    try {
      const saved = JSON.parse(localStorage.getItem(storageKey));
      trail = saved?.trail || [];
      position = saved?.position ?? -1;
      reviews = saved?.reviews || {};
    } catch {}
    format.append(new Option("All formats · scheduled mix", "auto"));
    for (const [key, label] of Object.entries(grammar.formats)) format.append(new Option(label, key));
    byId("rule-count").textContent = `${Object.keys(grammar.source).length} rules`;
    const requestedRule = start.get("rule");
    if (Object.hasOwn(grammar.source, requestedRule)) sourceName = requestedRule;
    ruleList();
    sourceFor(sourceName);
    renderReport();
    renderLint();
    bindControls();
    const requested = start.get("view");
    showView(views.includes(requested) ? requested : "draft");
    syncReviewControls();
    if (start.has("seed")) {
      await getDraft({seed: start.get("seed"), format: start.get("format") || "auto", fit: start.get("fit") || 0});
    } else if (trail[position]) {
      await getDraft(trail[position].settings, position);
    } else {
      await getDraft({seed: grammar.report.seed, format: "auto", fit: grammar.policy.limit ? 1 : 0});
    }
  } catch (error) {
    announce(error.message);
  }
}

boot();
