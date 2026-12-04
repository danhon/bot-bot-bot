"use strict";

const APPVIEW = "https://public.api.bsky.app";
const PROFILE_ENDPOINT = "app.bsky.actor.getProfile";
const SEARCH_DELAY = 280;
const LOOKUP_TIMEOUT = 6000;
const FEED_TIMEOUT = 12000;
const FEED_PAGE_SIZE = 100;
const BATCH_SIZE = 5;
const RANKING_SLICE_MS = 12;
const DID_PATTERN = /^did:[a-z]+:(?:[A-Za-z0-9._:-]|%[0-9A-Fa-f]{2})*(?:[A-Za-z0-9._-]|%[0-9A-Fa-f]{2})$/;
const HANDLE_PATTERN = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?$/i;

const isDid = value => typeof value === "string" && value.length <= 2048 && DID_PATTERN.test(value);
const isHandle = value => typeof value === "string" && value.length <= 253 && HANDLE_PATTERN.test(value);

function normalizeActor(input) {
  const actor = input.trim().replace(/^@/, "");
  if (isDid(actor)) return actor;
  return isHandle(actor) ? actor.toLowerCase() : "";
}

function isRestricted(labels, now = Date.now()) {
  // Unknown labels can carry warnings. The two allowed labels only tag bots or mark media.
  return Array.isArray(labels) && labels.some(label => label && !label.neg &&
    !(Date.parse(label.exp) <= now) && label.val !== "bot" && label.val !== "nudity");
}

class AppViewError extends Error {
  constructor(endpoint, response) {
    super("Bluesky AppView request failed");
    this.endpoint = endpoint;
    this.status = response.status;
    this.retryAfter = response.headers.get("Retry-After");
  }
}

async function readAppView(endpoint, params, signal) {
  const url = new URL("/xrpc/" + endpoint, APPVIEW);
  url.search = new URLSearchParams(params);
  const response = await fetch(url, {
    credentials: "omit",
    cache: "no-store",
    referrerPolicy: "no-referrer",
    redirect: "error",
    signal
  });
  if (!response.ok) throw new AppViewError(endpoint, response);
  return response.json();
}

function sixMonthsBefore(now) {
  const date = new Date(now);
  const day = date.getUTCDate();
  const lastDay = new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth() - 5, 0)).getUTCDate();
  date.setUTCMonth(date.getUTCMonth() - 6, Math.min(day, lastDay));
  return date.getTime();
}

async function readFeedPage(params, signal) {
  const pageTimeout = new AbortController();
  const timeout = setTimeout(() => pageTimeout.abort(new DOMException("Bluesky timed out", "TimeoutError")), FEED_TIMEOUT);
  try {
    return await readAppView(
      "app.bsky.feed.getAuthorFeed", params, AbortSignal.any([signal, pageTimeout.signal])
    );
  } finally {
    clearTimeout(timeout);
  }
}

async function scanPublicPosts(actor, signal, evidence, onProgress) {
  const now = Date.now();
  const cutoff = sixMonthsBefore(now);
  const profile = await readAppView(PROFILE_ENDPOINT, { actor },
    AbortSignal.any([signal, AbortSignal.timeout(LOOKUP_TIMEOUT)]));
  if (!isDid(profile?.did) || (isDid(actor) && actor !== profile.did) || isRestricted(profile.labels, now)) {
    return { unavailable: true };
  }

  const seenPosts = new Set();
  const seenCursors = new Set();
  let count = 0;
  let latestIndex = Infinity;
  let descending = true;
  const params = {
    actor: profile.did, filter: "posts_and_replies_only", includePins: "false", limit: String(FEED_PAGE_SIZE)
  };
  while (true) {
    let page;
    try {
      page = await readFeedPage(params, signal);
      if (!Array.isArray(page?.feed)) throw new Error("Invalid Bluesky author feed");
    } catch (error) {
      return { count, error };
    }

    let datedPosts = 0;
    let pastCutoff = true;
    for (const row of page.feed) {
      const post = row?.post;
      if (!post || row.reason || post.author?.did !== profile.did || typeof post.uri !== "string" ||
          !post.uri || seenPosts.has(post.uri)) continue;
      seenPosts.add(post.uri);
      if (isRestricted(post.author.labels, now)) return { unavailable: true };

      const record = post.record;
      if (record?.$type !== "app.bsky.feed.post") continue;
      const created = typeof record.createdAt === "string" ? Date.parse(record.createdAt) : NaN;
      const indexed = typeof post.indexedAt === "string" ? Date.parse(post.indexedAt) : NaN;

      // A backdated record alone is weak evidence that the feed reached the cutoff.
      // Wait for a whole older page on both clocks, or resume paging to exhaustion.
      if (!Number.isFinite(indexed) || indexed > latestIndex) descending = false;
      latestIndex = indexed;
      datedPosts++;
      if (!(created < cutoff && indexed < cutoff)) pastCutoff = false;

      const recordLabels = record.labels?.$type === "com.atproto.label.defs#selfLabels" ? record.labels.values : [];
      if (!(created >= cutoff && created <= now) || typeof record.text !== "string" || !record.text.trim() ||
          isRestricted(post.labels, now) || isRestricted(recordLabels, now)) continue;
      scorePost(evidence, record.text, count);
      count++;
    }

    onProgress(count);
    const cursor = page.cursor;
    if (cursor == null || cursor === "" || (datedPosts && pastCutoff && descending)) return { count };
    if (typeof cursor !== "string") return { count, error: new Error("Invalid Bluesky cursor") };
    if (seenCursors.has(cursor)) return { count, repeatedCursor: true };
    seenCursors.add(cursor);
    params.cursor = cursor;
  }
}

function normalizeWords(text) {
  return text.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();
}

// Role and specialty pools can share arrays. Index each topic only once and scan
// each post for catalog words and phrases, keeping just the matching evidence.
const catalogTerms = new Map();
const signalWords = new Map();
const catalogTopics = new Set(CATALOG.families.flatMap(family => [...family.roles, ...family.specialties]));
for (const topic of catalogTopics) {
  for (const term of topic.terms) {
    const normalized = normalizeWords(term);
    if (!normalized) continue;
    let cue = catalogTerms.get(normalized);
    if (!cue) {
      cue = { term, topics: [] };
      catalogTerms.set(normalized, cue);

      const words = normalized.split(" ");
      const last = words.pop();
      let prefix = signalWords;
      for (const word of words) {
        if (!prefix.has(word)) prefix.set(word, { next: new Map(), cues: [] });
        prefix = prefix.get(word).next;
      }
      for (const suffix of ["", "s", "es", "ed", "ing"]) {
        const word = last + suffix;
        if (!prefix.has(word)) prefix.set(word, { next: new Map(), cues: [] });
        prefix.get(word).cues.push(cue);
      }
    }
    cue.topics.push(topic);
  }
}

function scorePost(evidence, text, postNumber) {
  const words = normalizeWords(text
    .replace(/\b(?:https?:\/\/|at:\/\/|mailto:|www\.)\S+|[\w.%+-]*@[\w.-]+/gi, " ")
    .replace(/\b(?:[a-z0-9-]+\.)+[a-z][a-z0-9-]*(?:[/:?#]\S*)?/gi, " ")).split(" ");
  const matches = new Set();
  for (let start = 0; start < words.length; start++) {
    let node = signalWords.get(words[start]);
    for (let end = start; node; end++) {
      for (const cue of node.cues) matches.add(cue);
      node = node.next.get(words[end + 1]);
    }
  }
  for (const { term, topics } of matches) {
    for (const topic of topics) {
      if (!evidence.has(topic)) evidence.set(topic, { posts: new Set(), terms: new Set() });
      const score = evidence.get(topic);
      score.posts.add(postNumber);
      score.terms.add(term);
    }
  }
}

function sharedPosts(left, right) {
  if (!left || !right) return 0;
  const [smaller, larger] = left.size <= right.size ? [left, right] : [right, left];
  let count = 0;
  for (const post of smaller) {
    if (larger.has(post)) count++;
  }
  return count;
}

function compareJobs(left, right) {
  return right.matchingParts - left.matchingParts || right.overlap - left.overlap ||
    right.matchedPosts - left.matchedPosts || right.topics.length - left.topics.length ||
    left.position - right.position;
}

const nextTask = () => new Promise(resolve => setTimeout(resolve, 0));

async function rankJobs(evidence, signal) {
  const bestJobs = new Map();
  const specialtiesByPool = new Map();
  let sliceStart = performance.now();
  for (const [familyIndex, { id: familyId, roles, specialties, vacancies }] of CATALOG.families.entries()) {
    if (!specialtiesByPool.has(specialties)) {
      const matched = specialties.filter(specialty => evidence.has(specialty));
      matched.sort((left, right) => evidence.get(right).posts.size - evidence.get(left).posts.size ||
        evidence.get(right).terms.size - evidence.get(left).terms.size);
      specialtiesByPool.set(specialties, matched);
    }
    const matchedSpecialties = specialtiesByPool.get(specialties);
    for (const [position, role] of roles.entries()) {
      const roleScore = evidence.get(role);
      const choices = roleScore && matchedSpecialties.length ? matchedSpecialties :
        [matchedSpecialties[0] || specialties[(position + familyIndex) % specialties.length]];
      let best = bestJobs.get(role.name);
      // Every role keeps its strongest specialty among the vacancy families that offer it.
      // Vary equally supported specialties across roles without changing their scores.
      const firstChoice = (position + familyIndex) % choices.length;
      for (let offset = 0; offset < choices.length; offset++) {
        if (signal && offset % 32 === 0 && performance.now() - sliceStart >= RANKING_SLICE_MS) {
          // Let the browser animate the progress bar and handle input between batches.
          await nextTask();
          if (signal.aborted) return [];
          sliceStart = performance.now();
        }
        const specialty = choices[(firstChoice + offset) % choices.length];
        const specialtyScore = evidence.get(specialty);
        const matchingParts = Number(Boolean(roleScore)) + Number(Boolean(specialtyScore));
        const overlap = sharedPosts(roleScore?.posts, specialtyScore?.posts);
        const matchedPosts = (roleScore?.posts.size || 0) + (specialtyScore?.posts.size || 0) - overlap;
        const topics = [...new Set([...(specialtyScore?.terms || []), ...(roleScore?.terms || [])])];
        const candidate = { familyId, role, specialty, vacancies, position, matchingParts, overlap, matchedPosts, topics };
        if (!best || compareJobs(candidate, best) < 0) best = candidate;
      }
      bestJobs.set(role.name, best);
    }
  }

  const { ranks, postings } = CATALOG;
  const postingStart = Math.floor(Math.random() * postings.length);
  return [...bestJobs.values()].sort(compareJobs).map(({ familyId, role, specialty, vacancies, topics }, index) => ({
    familyId,
    role: role.name,
    specialty: specialty.name,
    rank: ranks[Math.floor(Math.random() * ranks.length)].name,
    posting: postings[(postingStart + index) % postings.length].name,
    topics: topics.slice(0, 3),
    template: vacancies[Math.floor(Math.random() * vacancies.length)]
  }));
}

const byId = id => document.getElementById(id);
const field = byId("account");
const listbox = byId("accounts");
const searchStatus = byId("search-status");
const lookupStatus = byId("lookup-status");
const lookupProgress = byId("lookup-progress");
const submit = byId("submit");
const more = byId("more");

let searchTimer;
let searchRequest;
let suggestions = [];
let activeIndex = -1;
let selectedAccount;
let lookupRequest;
let lookupPaused = false;
let ranked = [];
let offset = 0;

function cancelSearch() {
  clearTimeout(searchTimer);
  searchRequest?.abort();
  searchRequest = undefined;
}

function setActiveOption(index) {
  activeIndex = index;
  for (const [position, item] of [...listbox.children].entries()) {
    item.setAttribute("aria-selected", String(position === index));
  }
  if (index < 0) {
    field.removeAttribute("aria-activedescendant");
    return;
  }
  const item = listbox.children[index];
  field.setAttribute("aria-activedescendant", item.id);
  item.scrollIntoView({ block: "nearest" });
}

function closeSuggestions() {
  field.setAttribute("aria-expanded", "false");
  listbox.hidden = true;
  setActiveOption(-1);
}

function openSuggestions() {
  listbox.hidden = false;
  field.setAttribute("aria-expanded", "true");
}

function chooseAccount(index) {
  selectedAccount = suggestions[index];
  field.value = "@" + selectedAccount.handle;
  field.removeAttribute("aria-invalid");
  suggestions = [];
  cancelSearch();
  closeSuggestions();
  field.focus();
  searchStatus.textContent = "Selected " + field.value + ".";
}

function renderSuggestions() {
  listbox.replaceChildren(...suggestions.map(({ displayName, handle }, index) => {
    const option = document.createElement("li");
    option.id = "account-option-" + index;
    option.setAttribute("role", "option");
    option.setAttribute("aria-selected", "false");
    if (displayName?.trim()) {
      const name = document.createElement("strong");
      name.textContent = displayName.trim();
      option.append(name);
    }
    const text = document.createElement("span");
    text.className = "handle";
    text.textContent = "@" + handle;
    option.append(text);
    option.addEventListener("mousedown", event => event.preventDefault());
    option.addEventListener("click", () => chooseAccount(index));
    return option;
  }));

  if (suggestions.length) {
    openSuggestions();
    searchStatus.textContent = suggestions.length === 1 ? "1 account found." : suggestions.length + " accounts found.";
  } else {
    searchStatus.textContent = "No account matches. You can enter a full handle.";
  }
}

async function searchAccounts(query) {
  if (lookupPaused) {
    searchStatus.textContent = "Bluesky is receiving too many requests. Try again shortly.";
    return;
  }
  const request = new AbortController();
  searchRequest = request;
  const timeout = setTimeout(() => request.abort(), LOOKUP_TIMEOUT);
  searchStatus.textContent = "Searching Bluesky…";
  try {
    const { actors } = await readAppView("app.bsky.actor.searchActorsTypeahead", { q: query, limit: "6" }, request.signal);
    if (searchRequest !== request || request.signal.aborted) return;
    const seenDids = new Set();
    suggestions = [];
    for (const actor of actors) {
      if (!isDid(actor?.did) || !isHandle(actor.handle) || isRestricted(actor.labels) || seenDids.has(actor.did)) continue;
      seenDids.add(actor.did);
      const displayName = typeof actor.displayName === "string" ? actor.displayName : "";
      suggestions.push({ did: actor.did, handle: actor.handle, displayName });
    }
    renderSuggestions();
  } catch (error) {
    if (searchRequest !== request) return;
    if (error.status === 429) {
      pauseLookup(error.retryAfter);
      searchStatus.textContent = "Bluesky is receiving too many requests. Try again shortly.";
    } else {
      searchStatus.textContent = "Account search is unavailable. You can enter a full handle.";
    }
  } finally {
    clearTimeout(timeout);
    if (searchRequest === request) searchRequest = undefined;
  }
}

function cancelLookup() {
  if (!lookupRequest) return;
  lookupRequest.abort();
  lookupRequest = undefined;
  submit.disabled = lookupPaused;
  lookupStatus.textContent = "";
  lookupProgress.hidden = true;
}

function handleInput() {
  cancelLookup();
  cancelSearch();
  closeSuggestions();
  searchStatus.textContent = "";
  suggestions = [];
  selectedAccount = undefined;
  field.removeAttribute("aria-invalid");
  lookupStatus.textContent = "";
  const query = field.value.trim().replace(/^@/, "");
  if (query.length >= 2 && query.length <= 64 && !query.startsWith("did:")) {
    searchTimer = setTimeout(() => searchAccounts(query), SEARCH_DELAY);
  }
}

field.addEventListener("input", event => {
  if (!event.isComposing) handleInput();
});
field.addEventListener("compositionend", handleInput);
field.addEventListener("blur", () => {
  if (searchRequest) searchStatus.textContent = "";
  cancelSearch();
  closeSuggestions();
});
field.addEventListener("keydown", event => {
  if (event.isComposing) return;
  if (event.key === "Escape") {
    cancelSearch();
    closeSuggestions();
    searchStatus.textContent = "";
  }
  if ((event.key === "ArrowDown" || event.key === "ArrowUp") && suggestions.length) {
    event.preventDefault();
    openSuggestions();
    const direction = event.key === "ArrowDown" ? 1 : -1;
    const next = activeIndex < 0 && direction < 0 ? suggestions.length - 1 :
      (activeIndex + direction + suggestions.length) % suggestions.length;
    setActiveOption(next);
  }
  if (event.key === "Enter" && !listbox.hidden && activeIndex >= 0) {
    event.preventDefault();
    chooseAccount(activeIndex);
  }
});

const SHARE_FIELDS = ["role", "specialty", "rank", "posting", "template"];
const SHARE_PREFIX = "#job.v1.";
const SHARE_KEY = /^[0-9a-z]{1,7}$/;
const POST_SEGMENTER = new Intl.Segmenter("en", { granularity: "grapheme" });

// Use the catalog values, rather than array positions, so reordering keeps links valid.
function shareKey(value) {
  let hash = 2166136261;
  for (let index = 0; index < value.length; index++) {
    hash = Math.imul(hash ^ value.charCodeAt(index), 16777619);
  }
  return (hash >>> 0).toString(36);
}

function vacancyShareUrl(assignment) {
  const url = new URL(location.pathname, location.origin);
  const keys = SHARE_FIELDS.map(field => shareKey(assignment[field]));
  url.hash = SHARE_PREFIX + [assignment.familyId, ...keys].join(".");
  return url.href;
}

function findSharedValue(options, key) {
  const matches = new Set(options.filter(value => shareKey(value) === key));
  return matches.size === 1 ? matches.values().next().value : undefined;
}

function sharedVacancy(hash) {
  if (!hash.startsWith(SHARE_PREFIX) || hash.length > 100) return null;
  const [familyId, ...keys] = hash.slice(SHARE_PREFIX.length).split(".");
  if (keys.length !== SHARE_FIELDS.length || keys.some(key => !SHARE_KEY.test(key))) return null;
  const family = CATALOG.families.find(candidate => candidate.id === familyId);
  if (!family) return null;

  const values = [family.roles.map(role => role.name), family.specialties.map(specialty => specialty.name),
    CATALOG.ranks.map(rank => rank.name), CATALOG.postings.map(posting => posting.name), family.vacancies];
  const [role, specialty, rank, posting, template] = values.map((options, index) => findSharedValue(options, keys[index]));
  if (!(role && specialty && rank && posting && template)) return null;
  return { familyId, role, specialty, rank, posting, template, topics: [] };
}

function blueskyDraft(assignment, shareUrl) {
  const { rank, role, specialty, posting } = assignment;
  const summary = `My Starfleet assignment\n${rank} · ${role}\n${specialty} · ${posting}`;
  const parts = Array.from(POST_SEGMENTER.segment(summary), ({ segment }) => segment);
  const available = 300 - shareUrl.length - 2;
  const text = parts.length <= available ? summary : parts.slice(0, available - 1).join("") + "…";
  const draft = new URL("https://bsky.app/intent/compose");
  draft.searchParams.set("text", text + "\n\n" + shareUrl);
  return draft.href;
}

function vacancyShareActions(assignment) {
  const url = vacancyShareUrl(assignment);
  const actions = document.createElement("div");
  actions.className = "actions share-actions";
  const bluesky = document.createElement("a");
  bluesky.className = "compose-link";
  bluesky.textContent = "Share on Bluesky";
  bluesky.href = blueskyDraft(assignment, url);
  bluesky.target = "_blank";
  bluesky.rel = "noopener noreferrer";

  const copy = document.createElement("button");
  copy.type = "button";
  copy.className = "secondary";
  copy.textContent = "Copy share link";
  const status = document.createElement("p");
  status.className = "help share-status";
  status.setAttribute("role", "status");
  const fallback = document.createElement("input");
  fallback.value = url;
  fallback.readOnly = true;
  fallback.hidden = true;
  fallback.setAttribute("aria-label", "Vacancy share link");
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(url);
      fallback.hidden = true;
      status.textContent = "Vacancy link copied.";
    } catch {
      fallback.hidden = false;
      fallback.focus();
      fallback.select();
      status.textContent = "Copy the selected link to share this vacancy.";
    }
  });
  actions.append(bluesky, copy, fallback, status);
  return actions;
}

function renderJobs(shared = false) {
  const batch = ranked.slice(offset, offset + BATCH_SIZE);
  byId("jobs").replaceChildren(...batch.map(assignment => {
    const { role, specialty, rank, posting, topics, template } = assignment;
    const item = document.createElement("li");
    const title = document.createElement("h3");
    title.textContent = role;
    const fields = document.createElement("dl");
    fields.className = "assignment";
    for (const [key, value] of [["Rank", rank], ["Specialty", specialty], ["Posting", posting]]) {
      const pair = document.createElement("div");
      const label = document.createElement("dt");
      label.textContent = key;
      const content = document.createElement("dd");
      content.textContent = value;
      pair.append(label, content);
      fields.append(pair);
    }
    item.append(title, fields);
    if (topics.length) {
      const topic = document.createElement("p");
      topic.className = "topic";
      topic.textContent = "Matched topics: " + topics.join(", ");
      item.append(topic);
    }
    const disclosure = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = "Read full vacancy";
    summary.setAttribute("aria-label", "Read full vacancy for " + role + ", " + specialty);
    const notice = document.createElement("div");
    notice.className = "vacancy-copy";
    notice.textContent = template.replace(/\{\{(role|specialty|rank|posting)\}\}/g, (_, field) => assignment[field]);
    disclosure.open = shared;
    disclosure.append(summary, notice, vacancyShareActions(assignment));
    item.append(disclosure);
    return item;
  }));
  byId("batch-status").textContent = shared ? "" : "Showing " + (offset + 1) + "–" + (offset + batch.length) + " of " + ranked.length + " jobs";
  more.hidden = shared || offset + BATCH_SIZE >= ranked.length;
  byId("result-title").focus();
}

async function showResults(evidence, message, request) {
  const jobs = await rankJobs(evidence, request?.signal);
  if (lookupRequest !== request) return;
  ranked = jobs;
  offset = 0;
  if (location.hash.startsWith("#job.")) history.replaceState(null, "", location.pathname + location.search);
  byId("result-title").textContent = "Job suggestions";
  byId("result-status").textContent = message;
  byId("results").hidden = false;
  renderJobs();
}

function scanMessage(scan, evidence) {
  const { count, error, repeatedCursor } = scan;
  if (scan.unavailable) return "Public posts are unavailable for this account. Showing general suggestions.";
  const notices = [];
  if (error?.status === 429) {
    pauseLookup(error.retryAfter);
    notices.push("Partial scan. Bluesky is receiving too many requests. Try again shortly.");
  } else if (error?.name === "TimeoutError") {
    notices.push("Partial scan. Bluesky took too long to return the next page.");
  } else if (error) {
    notices.push("Partial scan. Bluesky couldn’t return the rest of the feed.");
  } else if (repeatedCursor) {
    notices.push("Partial scan. Bluesky repeated a page cursor.");
  }
  if (count) {
    notices.push(count === 1 ? "Read 1 eligible public post from the past six months." :
      "Read " + count + " eligible public posts and replies from the past six months.");
  } else if (!notices.length) {
    notices.push("No eligible public posts or replies from the past six months.");
  }
  if (count && !evidence.size) notices.push("No catalog topics matched.");
  if (!evidence.size) notices.push("Showing general suggestions.");
  return notices.join(" ");
}

function pauseLookup(retryAfter) {
  const numeric = /^\d+$/.test(retryAfter || "");
  const retryMs = numeric ? Number(retryAfter) * 1000 : Date.parse(retryAfter) - Date.now();
  const delay = Number.isFinite(retryMs) ? Math.min(Math.max(retryMs, 1000), 120000) : 15000;
  lookupPaused = true;
  submit.disabled = true;
  setTimeout(() => {
    lookupPaused = false;
    if (!lookupRequest) submit.disabled = false;
  }, delay);
}

byId("account-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (lookupRequest || lookupPaused) return;
  const actor = selectedAccount?.did || normalizeActor(field.value);
  if (!actor) {
    field.setAttribute("aria-invalid", "true");
    lookupStatus.textContent = "Select an account or enter a full Bluesky handle or DID.";
    field.focus();
    return;
  }

  cancelSearch();
  closeSuggestions();
  searchStatus.textContent = "";
  const request = new AbortController();
  const evidence = new Map();
  lookupRequest = request;
  submit.disabled = true;
  lookupStatus.textContent = "Checking the account’s public feed…";
  lookupProgress.hidden = false;
  byId("results").hidden = true;

  try {
    const scan = await scanPublicPosts(actor, request.signal, evidence, count => {
      if (lookupRequest === request) {
        const status = count === 1 ? "1 eligible post or reply read" : count + " eligible posts and replies read";
        lookupStatus.textContent = "Scanning six months of public posts. " + status + "…";
      }
    });
    if (lookupRequest !== request) return;
    if (scan.unavailable) evidence.clear();
    lookupStatus.textContent = "Ranking vacancies…";
    await nextTask();
    if (lookupRequest !== request) return;
    await showResults(evidence, scanMessage(scan, evidence), request);
  } catch (error) {
    if (lookupRequest !== request) return;
    let message = error.name === "TimeoutError" ? "The account lookup timed out. Try again." :
      "Bluesky couldn’t load this account. Try again.";
    if (error.status === 429) {
      pauseLookup(error.retryAfter);
      message = "Bluesky is receiving too many requests. Try again shortly.";
    } else if (error.endpoint === PROFILE_ENDPOINT && [400, 401, 403, 404].includes(error.status)) {
      message = "Public posts are unavailable for this account.";
    }
    await showResults(new Map(), message + " Showing general suggestions.", request);
  } finally {
    if (lookupRequest === request) cancelLookup();
  }
});

byId("general").addEventListener("click", async () => {
  cancelSearch();
  closeSuggestions();
  searchStatus.textContent = "";
  cancelLookup();
  lookupStatus.textContent = "";
  await showResults(new Map(), "General suggestions. No posts used.");
});

more.addEventListener("click", () => {
  offset += BATCH_SIZE;
  renderJobs();
});

function showSharedVacancy() {
  if (!location.hash.startsWith("#job.")) return;
  const vacancy = sharedVacancy(location.hash);
  cancelLookup();
  ranked = vacancy ? [vacancy] : [];
  offset = 0;
  byId("result-title").textContent = "Shared vacancy";
  byId("result-status").textContent = vacancy ? "" : "This vacancy link is invalid or its catalog entry has changed. Try finding a new assignment.";
  byId("results").hidden = false;
  renderJobs(true);
}

window.addEventListener("hashchange", showSharedVacancy);
showSharedVacancy();
