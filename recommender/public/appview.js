"use strict";

const APPVIEW = "https://public.api.bsky.app";
const DID_PATTERN = /^did:[a-z]+:(?:[A-Za-z0-9._:-]|%[0-9A-Fa-f]{2})*(?:[A-Za-z0-9._-]|%[0-9A-Fa-f]{2})$/;
const HANDLE_PATTERN = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?$/i;

const isDid = value => typeof value === "string" && value.length <= 2048 && DID_PATTERN.test(value);
const isHandle = value => typeof value === "string" && value.length <= 253 && HANDLE_PATTERN.test(value);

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

async function readAppView(endpoint, params, signal, labeler) {
  // The cached public endpoint does not consistently honor the labeler header.
  const url = new URL("/xrpc/" + endpoint, labeler ? "https://api.bsky.app" : APPVIEW);
  url.search = new URLSearchParams(params);
  const response = await fetch(url, {
    credentials: "omit",
    cache: "no-store",
    referrerPolicy: "no-referrer",
    redirect: "error",
    headers: labeler ? { "atproto-accept-labelers": labeler } : undefined,
    signal
  });
  if (!response.ok) throw new AppViewError(endpoint, response);
  return response.json();
}

async function searchPublicAccounts(query, signal) {
  const { actors } = await readAppView("app.bsky.actor.searchActorsTypeahead", { q: query, limit: "6" }, signal);
  const seen = new Set();
  return actors.filter(actor => {
    if (!isDid(actor?.did) || !isHandle(actor.handle) || isRestricted(actor.labels) || seen.has(actor.did)) return false;
    seen.add(actor.did);
    return true;
  }).map(actor => ({
    did: actor.did, handle: actor.handle,
    displayName: typeof actor.displayName === "string" ? actor.displayName.trim() : "",
    avatar: publicAvatar(actor),
  }));
}

function publicAvatar(actor) {
  if (isRestricted(actor.labels) || (Array.isArray(actor.labels) && actor.labels.some(label =>
    label?.val === "nudity" && !label.neg && !(Date.parse(label.exp) <= Date.now())))) return "";
  try {
    const url = new URL(actor.avatar);
    if (url.origin === "https://cdn.bsky.app" && !url.username && !url.password) return url.href;
  } catch {
    // Profiles can omit their avatar.
  }
  return "";
}
