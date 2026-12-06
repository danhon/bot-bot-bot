"use strict";

const MAX_IMAGES = 4;
const MAX_IMAGE_BYTES = 1_000_000;
const IMAGE_TYPE = /^image\/(jpeg|png|webp)$/;
const PENDING_SEND_PREFIX = "bot-console-pending-send:";
const STORAGE_MESSAGE = "The browser could not save the send status. Allow site storage before sending.";
const REJECTED_WITHOUT_SEND = new Set([
  "account-changed", "account-missing", "denied", "expired", "invalid", "invalid_post", "pending-send",
  "post_rejected", "post_unavailable", "rate_limited", "request", "thread_changed", "wrong_account",
]);
const segmenter = new Intl.Segmenter(undefined, { granularity: "grapheme" });
const encoder = new TextEncoder();
const ACTIVITY_VIEWS = ["mentions", "posts", "history"];
const EVENT_NAMES = { like: "Liked a post", mention: "Mentioned this bot", reply: "Replied to this bot" };
const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
const AT_POST = /^at:\/\/(did:[a-z]+:[A-Za-z0-9.:%_-]+)\/app\.bsky\.feed\.post\/([A-Za-z0-9._~:-]{1,512})$/;
const byId = id => document.getElementById(id);
const accountPath = (account, operation) => "/api/accounts/" + encodeURIComponent(account.id) + "/" + operation;
const accountReadPath = (account, operation, query = {}) => accountPath(account, operation) + "?" + new URLSearchParams({
  did: account.did, generation: String(account.generation), ...query,
}).toString();
const blankDraft = () => ({ text: "", replyTo: null, images: [] });
const workspaces = new Map();
let accounts = [];
let activeId = null;
let activityRead;
let threadRead;
let accountsRead;

class ApiError extends Error {
  constructor(status, body) {
    super(typeof body?.message === "string" ? body.message : "The console could not complete that request.");
    this.status = status;
    this.code = body?.error;
    this.pendingSends = body?.pendingSends;
  }
}

async function api(path, { body, signal } = {}) {
  const options = { signal, cache: "no-store", credentials: "same-origin" };
  if (body !== undefined) {
    options.method = "POST";
    options.headers = { "Content-Type": "application/json", "X-Bot-Console": "1" };
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  const result = await response.json().catch(() => null);
  if (!response.ok || !result || result.error) throw new ApiError(response.status, result);
  return result;
}

function localPendingIds(did) {
  const ids = [];
  for (let index = 0; index < localStorage.length; index++) {
    const key = localStorage.key(index);
    if (key?.startsWith(PENDING_SEND_PREFIX) && localStorage.getItem(key) === did) {
      ids.push(key.slice(PENDING_SEND_PREFIX.length));
    }
  }
  return ids;
}

function readPending(workspace) {
  try {
    workspace.localPending = localPendingIds(workspace.did);
    workspace.storageUnavailable = false;
  } catch {
    workspace.storageUnavailable = true;
  }
  workspace.uncertain = workspace.localPending.length > 0 || workspace.serverPending.size > 0;
}

function updateServerPending(workspace, ids) {
  if (Array.isArray(ids)) {
    workspace.serverPending = new Set(ids.filter(id =>
      typeof id === "string" && !workspace.settledSends.has(id)));
  }
  readPending(workspace);
}

function rememberPending(request, workspace) {
  readPending(workspace);
  if (workspace.uncertain) throw new Error("Check recent posts before sending again.");
  if (workspace.storageUnavailable) throw new Error(STORAGE_MESSAGE);
  const key = PENDING_SEND_PREFIX + request.requestId;
  try {
    localStorage.setItem(key, request.did);
    if (localStorage.getItem(key) !== request.did) throw new Error();
    workspace.localPending.push(request.requestId);
  } catch {
    throw new Error(STORAGE_MESSAGE);
  }
}

function clearPending(request, workspace) {
  workspace.serverPending.delete(request.requestId);
  workspace.settledSends.add(request.requestId);
  const key = PENDING_SEND_PREFIX + request.requestId;
  try {
    if (localStorage.getItem(key) === request.did) localStorage.removeItem(key);
  } catch {
    // Keep the warning if the browser cannot clear its marker.
  }
}

function rejectedWithoutSend(error) {
  return error instanceof ApiError && error.status >= 400 && error.status < 500
    && REJECTED_WITHOUT_SEND.has(error.code);
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  node.textContent = text ?? "";
  if (className) node.className = className;
  return node;
}

function button(text, action, className) {
  const node = element("button", text, className);
  node.type = "button";
  node.addEventListener("click", action);
  return node;
}

function knownUrl(value, origin) {
  try {
    const url = new URL(value);
    if (url.origin === origin && !url.username && !url.password) return url.href;
  } catch {
    return null;
  }
  return null;
}

function avatar(node, author) {
  const name = author.name || author.handle || "";
  node.textContent = name.split(/\s+/u).slice(0, 2).map(word => Array.from(word)[0] || "").join("").toUpperCase();
  const url = knownUrl(author.avatar, "https://cdn.bsky.app");
  if (!url) return;
  const image = element("img");
  image.src = url;
  image.alt = "";
  image.referrerPolicy = "no-referrer";
  image.addEventListener("error", () => image.remove(), { once: true });
  node.append(image);
}

function avatarFor(author) {
  const node = element("span", "", "avatar");
  node.setAttribute("aria-hidden", "true");
  avatar(node, author);
  return node;
}

function blueskyLink(url, label) {
  const href = knownUrl(url, "https://bsky.app");
  if (!href) return null;
  const link = element("a", label);
  link.href = href;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

function currentAccount() {
  return accounts.find(account => account.id === activeId);
}

function releaseDraft(draft) {
  draft.images.forEach(image => URL.revokeObjectURL(image.preview));
}

function replaceAccounts(next) {
  const selected = new Set(next.map(account => account.id));
  for (const [id, workspace] of workspaces) {
    if (!selected.has(id)) {
      releaseDraft(workspace.draft);
      workspaces.delete(id);
    }
  }
  for (const account of next) {
    const workspace = workspaces.get(account.id);
    if (workspace?.did === account.did) {
      updateServerPending(workspace, account.pendingSends);
      continue;
    }
    if (workspace) releaseDraft(workspace.draft);
    const replacement = {
      did: account.did, draft: blankDraft(), view: "mentions", posts: [],
      historyKind: "all", historyEvents: [], historyCursor: null, historyLoading: false,
      activityMessage: "", thread: null, connecting: false, sending: false,
      refreshRequired: false, resolving: false,
      uncertain: false, storageUnavailable: false, result: null, imageMessage: "",
      localPending: [], serverPending: new Set(), settledSends: new Set(),
    };
    updateServerPending(replacement, account.pendingSends);
    workspaces.set(account.id, replacement);
  }
  accounts = next;
  if (!currentAccount()) activeId = accounts[0]?.id ?? null;
}

function renderAccountList() {
  const focusedId = document.activeElement?.dataset.accountId;
  const nodes = accounts.map(account => {
    const select = button("", () => selectAccount(account.id), "account");
    select.dataset.accountId = account.id;
    select.setAttribute("aria-pressed", String(account.id === activeId));
    const workspace = workspaces.get(account.id);
    const state = { connected: "Connected", expired: "Reconnect needed", disconnected: "Disconnected" };
    const identity = element("span");
    identity.append(element("strong", account.name || "@" + account.handle));
    if (account.name) identity.append(element("small", "@" + account.handle));
    identity.append(element("small", workspace.sending ? "Sending…" : state[account.status]));
    select.append(avatarFor(account), identity);
    return select;
  });
  byId("accounts").replaceChildren(...nodes);
  if (focusedId) nodes.find(node => node.dataset.accountId === focusedId)?.focus();
}

function renderConnection(account, workspace) {
  const controls = byId("connection-panel");
  controls.hidden = !account;
  if (!account) return;
  const disconnected = account.status !== "connected";
  const action = account.status === "expired" ? "Reconnect" : disconnected ? "Connect" : "Disconnect";
  const control = byId("connection");
  control.textContent = action + " @" + account.handle;
  control.disabled = workspace.connecting || workspace.sending || workspace.resolving
    || workspace.refreshRequired || (disconnected && !account.available);
  byId("connection-help").textContent = workspace.connecting ? "Updating connection…"
    : workspace.refreshRequired ? "Refresh this account’s status to connect."
    : disconnected && !account.available ? "Set up a dedicated console app password on the server to connect."
    : action === "Disconnect" ? "Disconnecting clears this console session." : "";
}

function postIdentity(post) {
  const handle = "@" + post.author.handle;
  return post.author.name ? post.author.name + " · " + handle : handle;
}

function formatActivityDate(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "Date unavailable" : dateFormat.format(date);
}

function renderHistoryEvent(event, account, workspace) {
  const card = element("article", "", "history-event");
  const actor = event.actor ?? {};
  const author = actor.handle ? "@" + actor.handle : actor.name || actor.did || "Unknown account";
  const heading = event.direction === "sent" ? "Sent a reply" : EVENT_NAMES[event.kind];
  const content = element("div");
  const time = element("time");
  time.dateTime = event.occurredAt;
  time.textContent = formatActivityDate(event.occurredAt);
  content.append(element("strong", heading), element("p", author), time);
  if (event.text) content.append(element("p", event.text, "post-copy"));
  const uri = AT_POST.exec(event.postUri);
  if (uri) {
    const actions = element("div", "", "history-actions");
    if (account.status === "connected") {
      const open = button(event.kind === "like" ? "Open liked post" : "Open thread",
        click => openThread(account, workspace, event.postUri, click.currentTarget));
      actions.append(open);
    }
    const url = "https://bsky.app/profile/" + encodeURIComponent(uri[1]) + "/post/" + encodeURIComponent(uri[2]);
    actions.append(blueskyLink(url, "View on Bluesky"));
    content.append(actions);
  }
  card.append(avatarFor(actor), content);
  return card;
}

function renderActivity(account, workspace) {
  const history = workspace.view === "history";
  for (const view of ACTIVITY_VIEWS) {
    byId(view).setAttribute("aria-pressed", String(workspace.view === view));
    byId(view).disabled = workspace.refreshRequired;
  }
  byId("refresh").disabled = workspace.refreshRequired || (!history && account.status !== "connected");
  byId("history-filter").hidden = !history;
  byId("history-kind").value = workspace.historyKind;
  byId("older-activity").hidden = !history || !workspace.historyCursor;
  byId("older-activity").disabled = workspace.historyLoading;
  byId("activity-status").textContent = workspace.activityMessage;
  const nodes = history ? workspace.historyEvents.map(event => renderHistoryEvent(event, account, workspace))
    : workspace.posts.map(post => {
    const open = button("", click => openThread(account, workspace, post.uri, click.currentTarget), "post");
    const summary = element("span");
    summary.append(element("strong", postIdentity(post)), element("small", post.text || "Post with no text"));
    open.append(avatarFor(post.author), summary);
    return open;
  });
  byId("activity").replaceChildren(...nodes);
}

function renderThread(account, workspace) {
  const thread = workspace.thread;
  byId("thread").hidden = !thread;
  if (!thread) return;
  byId("thread-status").textContent = thread.message;
  const nodes = thread.posts.map(post => {
    const row = element("li", "", "thread-post");
    if (post.uri === thread.selected) row.setAttribute("aria-current", "true");
    row.append(element("h3", postIdentity(post)));
    const time = new Date(post.createdAt);
    if (Number.isFinite(time.getTime())) {
      const timestamp = element("time", time.toLocaleString(), "muted");
      timestamp.dateTime = time.toISOString();
      row.append(timestamp);
    }
    row.append(element("p", post.text || "Post with no text", "post-copy"));
    const link = blueskyLink(post.url, "Open post on Bluesky");
    if (link) row.append(link);
    const reply = button("Reply as @" + account.handle, () => {
      if (workspace.sending || workspace.uncertain || workspace.resolving || workspace.refreshRequired) return;
      workspace.draft.replyTo = post;
      renderComposer(account, workspace);
      byId("post-text").focus();
    });
    reply.disabled = workspace.sending || workspace.uncertain || workspace.resolving
      || workspace.refreshRequired || account.status !== "connected";
    row.append(reply);
    return row;
  });
  byId("thread-posts").replaceChildren(...nodes);
}

function count(text) {
  return Array.from(segmenter.segment(text)).length;
}

function draftProblem(account, workspace) {
  const draft = workspace.draft;
  if (workspace.sending) return "Sending as @" + account.handle + "…";
  if (workspace.resolving) return "Checking the earlier send…";
  if (workspace.uncertain) return "Send outcome is unknown. Check recent posts before sending again.";
  if (workspace.storageUnavailable) return STORAGE_MESSAGE;
  if (workspace.refreshRequired) return "Refresh this account’s status before sending.";
  if (workspace.connecting) return "Updating this account’s connection…";
  if (account.status !== "connected") return "Connect this account to send.";
  if (count(draft.text) > 300 || encoder.encode(draft.text).length > 3000) {
    return "This post exceeds the Bluesky text limit.";
  }
  if (draft.images.some(image => !image.alt.trim())) return "Add alt text for every image.";
  if (draft.images.some(image => count(image.alt) > 1000 || encoder.encode(image.alt).length > 10000)) {
    return "Use up to 1,000 graphemes in each image description.";
  }
  if (!draft.text.trim() && !draft.images.length) return "Write a post or attach an image.";
  return "";
}

function renderComposerStatus(account, workspace) {
  const draft = workspace.draft;
  byId("text-size").textContent = count(draft.text) + " / 300 graphemes";
  const issue = draftProblem(account, workspace);
  byId("composer-status").textContent = [workspace.imageMessage, issue].filter(Boolean).join(" ");
  byId("send").disabled = Boolean(issue);
}

function renderComposer(account, workspace) {
  const draft = workspace.draft;
  const locked = workspace.sending || workspace.uncertain || workspace.resolving;
  avatar(byId("composer-avatar"), account);
  byId("sender").textContent = "Sending as @" + account.handle;
  byId("post-text").value = draft.text;
  byId("draft").disabled = locked;
  byId("images").value = "";
  byId("images").disabled = draft.images.length >= MAX_IMAGES;
  byId("reply-target").hidden = !draft.replyTo;
  byId("reply-context").textContent = draft.replyTo ? "Replying to @" + draft.replyTo.author.handle + " · " + (draft.replyTo.text || "Post with no text") : "";
  byId("clear-reply").disabled = locked;
  byId("send").textContent = "Send " + (draft.replyTo ? "reply" : "post") + " as @" + account.handle;
  byId("discard").hidden = !workspace.uncertain;
  byId("discard").disabled = workspace.resolving || workspace.sending;
  const attachments = draft.images.map((image, index) => {
    const item = element("div", "", "attachment");
    const preview = element("img");
    preview.src = image.preview;
    preview.alt = "";
    const label = element("label", "Alt text for image " + (index + 1));
    label.append(element("small", image.file.name));
    const input = element("input");
    input.type = "text";
    input.value = image.alt;
    input.addEventListener("input", () => {
      image.alt = input.value;
      renderComposerStatus(account, workspace);
    });
    label.append(input);
    const remove = button("Remove", () => {
      URL.revokeObjectURL(image.preview);
      draft.images.splice(index, 1);
      workspace.imageMessage = "";
      renderComposer(account, workspace);
      byId("images").focus();
    });
    remove.setAttribute("aria-label", "Remove image " + (index + 1));
    item.append(preview, label, remove);
    return item;
  });
  byId("attachments").replaceChildren(...attachments);
  byId("send-message").replaceChildren();
  if (workspace.result) {
    byId("send-message").append(element("p", workspace.result.message));
    const link = blueskyLink(workspace.result.url, "View on Bluesky");
    if (link) byId("send-message").append(link);
  }
  renderComposerStatus(account, workspace);
}

function renderWorkspace() {
  const account = currentAccount();
  const workspace = account && workspaces.get(account.id);
  renderAccountList();
  renderConnection(account, workspace);
  byId("workspace").hidden = !workspace;
  if (!workspace) return;
  renderActivity(account, workspace);
  renderThread(account, workspace);
  renderComposer(account, workspace);
}

function isActive(account, workspace) {
  const current = currentAccount();
  return current?.id === account.id && current.did === account.did
    && workspaces.get(account.id) === workspace;
}

function isCurrentRead(account, workspace, read, requireConnection = true) {
  return !read.signal.aborted && isActive(account, workspace) && !workspace.refreshRequired
    && currentAccount() === account && (!requireConnection || account.status === "connected");
}

function refreshAccountAfterError(error, account, workspace) {
  if (!(error.status === 409 || error.code === "expired") || !accounts.includes(account)) return false;
  if (error.code === "expired") account.status = "expired";
  workspace.refreshRequired = true;
  workspace.posts = [];
  workspace.historyEvents = [];
  workspace.historyCursor = null;
  workspace.thread = null;
  workspace.activityMessage = error.message;
  if (isActive(account, workspace)) renderWorkspace();
  loadAccounts({ preserveActivityFor: account.id });
  return true;
}

async function loadHistory(account, workspace, older) {
  if (!older) {
    workspace.historyEvents = [];
    workspace.historyCursor = null;
  }
  const cursor = workspace.historyCursor;
  if (older && !cursor) return;
  const read = new AbortController();
  activityRead = read;
  workspace.historyLoading = true;
  workspace.activityMessage = older ? "Loading older activity…" : "Loading saved activity…";
  renderActivity(account, workspace);
  try {
    const query = { kind: workspace.historyKind };
    if (cursor) query.cursor = cursor;
    const page = await api(accountReadPath(account, "history", query), { signal: read.signal });
    if (!isCurrentRead(account, workspace, read, false)) return;
    if (page.enrolled) workspace.historyEvents.push(...page.events);
    else workspace.historyEvents = [];
    workspace.historyCursor = page.nextCursor;
    if (!page.enrolled) workspace.activityMessage = "This account has no Sonde history.";
    else if (!workspace.historyEvents.length) workspace.activityMessage = page.lastSyncAt
      ? "No saved activity for this filter." : "Waiting for Sonde’s first collection for this account.";
    else workspace.activityMessage = page.lastSyncAt
      ? "Saved by Sonde · Last synced " + formatActivityDate(page.lastSyncAt)
      : "Saved by Sonde · First collection still incomplete";
  } catch (error) {
    if (!isCurrentRead(account, workspace, read, false) || refreshAccountAfterError(error, account, workspace)) return;
    if (error.code === "history-cursor") workspace.historyCursor = null;
    workspace.activityMessage = error.message;
  } finally {
    if (isCurrentRead(account, workspace, read, false)) {
      workspace.historyLoading = false;
      renderActivity(account, workspace);
    }
  }
}

async function loadActivity({ older = false } = {}) {
  activityRead?.abort();
  const account = currentAccount();
  if (!account) return;
  const workspace = workspaces.get(account.id);
  if (workspace.refreshRequired) return;
  if (workspace.view === "history") return loadHistory(account, workspace, older);
  workspace.posts = [];
  if (account.status !== "connected") {
    workspace.activityMessage = "Connect this account to see its activity.";
    renderActivity(account, workspace);
    return;
  }
  const view = workspace.view;
  const read = new AbortController();
  activityRead = read;
  workspace.activityMessage = "Loading activity…";
  renderActivity(account, workspace);
  try {
    const { posts } = await api(accountReadPath(account, view), { signal: read.signal });
    if (!isCurrentRead(account, workspace, read)) return;
    workspace.posts = posts;
    workspace.activityMessage = posts.length ? "" : view === "mentions" ? "No recent mentions." : "No recent posts.";
    renderActivity(account, workspace);
  } catch (error) {
    if (!isCurrentRead(account, workspace, read) || refreshAccountAfterError(error, account, workspace)) return;
    workspace.activityMessage = error.message;
    renderWorkspace();
  }
}

async function openThread(account, workspace, uri, invoker) {
  threadRead?.abort();
  const read = new AbortController();
  threadRead = read;
  workspace.thread = { selected: uri, posts: [], message: "Loading thread…", invoker };
  renderThread(account, workspace);
  byId("thread-title").focus();
  try {
    const thread = await api(accountReadPath(account, "thread", { uri }), { signal: read.signal });
    if (!isCurrentRead(account, workspace, read)) return;
    if (thread.selected !== uri) throw new Error("Bluesky returned a different thread. Open the thread again.");
    workspace.thread = { posts: thread.posts, selected: thread.selected, message: "", invoker };
    renderThread(account, workspace);
  } catch (error) {
    if (!isCurrentRead(account, workspace, read) || refreshAccountAfterError(error, account, workspace)) return;
    workspace.thread.message = error.message;
    renderThread(account, workspace);
  }
}

function selectAccount(id) {
  if (id === activeId) return;
  threadRead?.abort();
  activeId = id;
  byId("accounts-status").textContent = "";
  workspaces.get(id).thread = null;
  renderWorkspace();
  loadActivity();
}

async function loadAccounts({ preserveActivityFor } = {}) {
  accountsRead?.abort();
  const read = new AbortController();
  accountsRead = read;
  const beforeRead = new Map(accounts.map(account => [account.id, account]));
  byId("reload-accounts").hidden = true;
  byId("accounts-status").textContent = "Loading accounts…";
  try {
    const result = await api("/api/accounts", { signal: read.signal });
    if (read.signal.aborted) return;
    byId("browser-sign-out").hidden = result.browserSignOut !== true;
    // An account may have been connected while this list read was in flight.
    const current = new Map(accounts.map(account => [account.id, account]));
    replaceAccounts(result.accounts.map(account => {
      const newer = current.get(account.id);
      return newer && newer !== beforeRead.get(account.id) ? newer : account;
    }));
    for (const workspace of workspaces.values()) workspace.refreshRequired = false;
    byId("accounts-status").textContent = accounts.length ? "" : "No bot accounts are configured.";
    renderWorkspace();
    if (activeId !== preserveActivityFor) loadActivity();
  } catch (error) {
    if (read.signal.aborted) return;
    byId("accounts-status").textContent = error.message;
    byId("reload-accounts").hidden = false;
  }
}

function fileData(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.addEventListener("load", () => {
      const result = String(reader.result);
      resolve(result.slice(result.indexOf(",") + 1));
    }, { once: true });
    reader.addEventListener("error", () => reject(new Error("An image could not be read. Select it again.")), { once: true });
    reader.readAsDataURL(file);
  });
}

async function sendDraft(account, workspace) {
  if (draftProblem(account, workspace)) return;
  const draft = workspace.draft;
  const request = {
    did: account.did,
    generation: account.generation,
    requestId: crypto.randomUUID(),
    text: draft.text,
    replyTo: draft.replyTo?.uri ?? null,
    images: [],
  };
  workspace.sending = true;
  workspace.result = null;
  renderWorkspace();
  let started = false;
  try {
    request.images = await Promise.all(draft.images.map(async image => ({
      data: await fileData(image.file), alt: image.alt.trim(),
    })));
    rememberPending(request, workspace);
    started = true;
    draft.requestId = request.requestId;
    const receipt = await api(accountPath(account, "send"), { body: request, signal: AbortSignal.timeout(90_000) });
    if (receipt.account !== account.handle || !receipt.uri) throw new Error("The send could not be confirmed.");
    clearPending(request, workspace);
    workspace.result = { message: "Sent as @" + receipt.account + ".", url: receipt.url };
    releaseDraft(draft);
    workspace.draft = blankDraft();
    workspace.imageMessage = "";
    if (isActive(account, workspace) && workspace.view === "posts") loadActivity();
  } catch (error) {
    const uncertain = started && !rejectedWithoutSend(error);
    if (started && !uncertain) {
      clearPending(request, workspace);
      delete draft.requestId;
    }
    if (error.code === "pending-send") updateServerPending(workspace, error.pendingSends);
    workspace.result = { message: uncertain ? "Bluesky may have accepted this send." : error.message };
    if (!uncertain && !refreshAccountAfterError(error, account, workspace) && error.code === "pending-send") {
      loadAccounts({ preserveActivityFor: account.id });
    }
  } finally {
    workspace.sending = false;
    readPending(workspace);
    if (isActive(account, workspace)) renderWorkspace();
    else renderAccountList();
  }
}

async function resolveDraft(account, workspace) {
  if (!workspace.uncertain || workspace.sending || workspace.resolving) return;
  workspace.resolving = true;
  workspace.result = null;
  renderWorkspace();
  let receipt;
  try {
    readPending(workspace);
    const requestIds = new Set([...workspace.localPending, ...workspace.serverPending]);
    for (const requestId of requestIds) {
      const request = { did: account.did, requestId };
      const resolved = await api(accountPath(account, "resolve-send"), {
        body: request, signal: AbortSignal.timeout(90_000),
      });
      if (resolved.state === "confirmed") {
        const confirmed = resolved.receipt;
        if (typeof confirmed?.account !== "string"
            || typeof confirmed.uri !== "string"
            || !confirmed.uri.startsWith("at://" + account.did + "/app.bsky.feed.post/")) {
          throw new Error("The earlier send could not be confirmed.");
        }
        receipt = confirmed;
      } else if (resolved.state !== "unknown" && resolved.state !== "cancelled") {
        throw new Error("The console could not check the earlier send.");
      }
      clearPending(request, workspace);
      if (workspace.draft.requestId === requestId) {
        releaseDraft(workspace.draft);
        workspace.draft = blankDraft();
        workspace.imageMessage = "";
      }
    }
    readPending(workspace);
    if (receipt) workspace.result = { message: "Sent as @" + receipt.account + ".", url: receipt.url };
  } catch (error) {
    workspace.result = { message: error.message, url: receipt?.url };
  } finally {
    workspace.resolving = false;
    readPending(workspace);
    if (isActive(account, workspace)) {
      renderWorkspace();
      if (!workspace.uncertain) byId("post-text").focus();
      if (receipt && workspace.view === "posts") loadActivity();
    }
  }
}

byId("browser-sign-out").addEventListener("click", async event => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    await api("/sign-in/sign-out", { body: {} });
    location.replace("/sign-in/signed-out");
  } catch (error) {
    byId("accounts-status").textContent = error.message;
    button.disabled = false;
  }
});
byId("reload-accounts").addEventListener("click", () => loadAccounts());
byId("connection").addEventListener("click", async () => {
  const account = currentAccount();
  if (!account) return;
  const workspace = workspaces.get(account.id);
  if (workspace.sending || workspace.connecting || workspace.resolving || workspace.refreshRequired) return;
  const action = account.status === "connected" ? "disconnect" : "connect";
  if (action === "connect" && !account.available) return;
  workspace.connecting = true;
  renderConnection(account, workspace);
  renderComposerStatus(account, workspace);
  try {
    const next = await api(accountPath(account, action), { body: { did: account.did, generation: account.generation } });
    replaceAccounts(accounts.map(item => item.id === account.id ? next.account : item));
    if (currentAccount()?.id === account.id) {
      byId("accounts-status").textContent = "";
      threadRead?.abort();
      workspaces.get(account.id).thread = null;
      loadActivity();
    }
  } catch (error) {
    if (!refreshAccountAfterError(error, account, workspace) && currentAccount()?.id === account.id) {
      byId("accounts-status").textContent = error.message;
    }
  } finally {
    workspace.connecting = false;
    const current = currentAccount();
    if (current?.id === account.id) renderWorkspace();
    else renderAccountList();
  }
});

for (const view of ACTIVITY_VIEWS) {
  byId(view).addEventListener("click", () => {
    const workspace = workspaces.get(activeId);
    workspace.view = view;
    threadRead?.abort();
    workspace.thread = null;
    renderThread(currentAccount(), workspace);
    loadActivity();
  });
}
byId("refresh").addEventListener("click", loadActivity);
byId("older-activity").addEventListener("click", () => loadActivity({ older: true }));
byId("history-kind").addEventListener("change", event => {
  const workspace = workspaces.get(activeId);
  workspace.historyKind = event.target.value;
  threadRead?.abort();
  workspace.thread = null;
  renderThread(currentAccount(), workspace);
  loadActivity();
});
byId("close-thread").addEventListener("click", () => {
  const workspace = workspaces.get(activeId);
  threadRead?.abort();
  const invoker = workspace.thread.invoker;
  workspace.thread = null;
  renderThread(currentAccount(), workspace);
  (invoker?.isConnected ? invoker : byId(workspace.view)).focus();
});
byId("post-text").addEventListener("input", event => {
  const workspace = workspaces.get(activeId);
  workspace.draft.text = event.target.value;
  renderComposerStatus(currentAccount(), workspace);
});
byId("images").addEventListener("change", event => {
  const workspace = workspaces.get(activeId);
  const draft = workspace.draft;
  const choices = [...event.target.files];
  const available = MAX_IMAGES - draft.images.length;
  const valid = choices.filter(file => IMAGE_TYPE.test(file.type) && file.size > 0 && file.size <= MAX_IMAGE_BYTES);
  for (const file of valid.slice(0, available)) {
    draft.images.push({ file, alt: "", preview: URL.createObjectURL(file) });
  }
  const messages = [];
  if (choices.length !== valid.length) messages.push("Choose JPEG, PNG or WebP images up to 1 MB each.");
  if (valid.length > available) messages.push("A post can contain up to four images.");
  workspace.imageMessage = messages.join(" ");
  renderComposer(currentAccount(), workspace);
});
byId("clear-reply").addEventListener("click", () => {
  const workspace = workspaces.get(activeId);
  workspace.draft.replyTo = null;
  renderComposer(currentAccount(), workspace);
  byId("post-text").focus();
});
byId("discard").addEventListener("click", () => {
  const account = currentAccount();
  if (account) resolveDraft(account, workspaces.get(account.id));
});
byId("compose").addEventListener("submit", event => {
  event.preventDefault();
  const account = currentAccount();
  if (account) sendDraft(account, workspaces.get(account.id));
});

window.addEventListener("storage", event => {
  if (event.key !== null && !event.key.startsWith(PENDING_SEND_PREFIX)) return;
  for (const workspace of workspaces.values()) readPending(workspace);
  const account = currentAccount();
  const workspace = workspaces.get(activeId);
  if (account && !workspace.sending) {
    renderThread(account, workspace);
    renderComposer(account, workspace);
  }
});

loadAccounts();
