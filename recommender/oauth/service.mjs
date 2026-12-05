import { AUTH_PATH, PICKER_PATH } from "./client.mjs";
import { LabelChanged } from "./labeler.mjs";
import { FLOW_SECONDS, SESSION_SECONDS, digest, secret } from "./state.mjs";

const FLOW = "__Host-starfleet-signin";
const SESSION = "__Host-starfleet-picker";
const DID = /^did:(?:plc:[a-z2-7]{24}|web:[a-zA-Z0-9._:%-]+)$/;
const HANDLE = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]*$/;
const ID = /^[a-zA-Z0-9_-]{43}$/;

function cookie(request, name) {
  const values = (request.headers.cookie ?? "").split(";").map(value => value.trim())
    .filter(value => value.startsWith(name + "=")).map(value => value.slice(name.length + 1));
  return values.length === 1 && ID.test(values[0]) ? values[0] : null;
}

function setCookie(name, value, age) {
  return `${name}=${value}; Path=/; Max-Age=${age}; Secure; HttpOnly; SameSite=Lax`;
}

async function jsonBody(request) {
  if (request.headers["content-type"]?.split(";", 1)[0].trim() !== "application/json") return null;
  // Leave the request stream open so an oversized body still gets an HTTP error.
  let raw = "";
  for await (const chunk of request.iterator({ destroyOnReturn: false })) {
    raw += chunk;
    if (raw.length > 2048) return null;
  }
  try { return JSON.parse(raw); } catch { return null; }
}

function json(response, status, value) {
  response.writeHead(status, { "Content-Type": "application/json" });
  return response.end(JSON.stringify(value));
}

function redirect(response, status, cookies = []) {
  if (cookies.length) response.setHeader("Set-Cookie", cookies);
  const location = status ? `${PICKER_PATH}?signin=${status}` : PICKER_PATH;
  response.writeHead(303, { Location: location }).end();
}

export function pickerHandler({ origin, oauth, state, labeler, approved }) {
  const callbacks = new Set();

  return async (request, response) => {
    response.setHeader("Cache-Control", "no-store");
    response.setHeader("Referrer-Policy", "no-referrer");
    response.setHeader("X-Content-Type-Options", "nosniff");
    const url = new URL(request.url, origin);
    const path = url.pathname;
    const method = request.method;
    const sessionId = cookie(request, SESSION);

    if (method === "GET" && path === "/healthz") {
      return json(response, 200, { status: "ok", build_sha: process.env.GIT_SHA, build_time: process.env.BUILD_TIME });
    }
    if (method === "GET" && path === AUTH_PATH + "client-metadata.json") return json(response, 200, oauth.clientMetadata);
    if (method === "GET" && path === AUTH_PATH + "jwks.json") return json(response, 200, oauth.jwks);

    if (method === "GET" && path === AUTH_PATH + "callback") {
      const flowId = cookie(request, FLOW);
      const oauthState = url.searchParams.get("state");
      const saved = oauthState && state.flows.get(oauthState);
      if (!flowId || !saved || callbacks.has(oauthState)) return redirect(response, "expired");
      const binding = JSON.parse(saved.appState);
      if (binding.flow !== digest(flowId)) return redirect(response, "expired");
      const clearedFlow = setCookie(FLOW, "", 0);
      callbacks.add(oauthState);
      try {
        const { session } = await oauth.callback(url.searchParams);
        if (session.did !== binding.did || !DID.test(session.did)) return redirect(response, "account", [clearedFlow]);
        if (sessionId) state.sessions.del(sessionId);
        const id = secret();
        state.sessions.set(id, { did: session.did, handle: binding.handle });
        return redirect(response, "", [clearedFlow, setCookie(SESSION, id, SESSION_SECONDS)]);
      } catch {
        return redirect(response, url.searchParams.has("error") ? "cancelled" : "failed", [clearedFlow]);
      } finally {
        callbacks.delete(oauthState);
      }
    }

    if (method !== "GET" && request.headers.origin !== origin) return json(response, 403, { error: "Origin" });
    if (method === "POST" && path === AUTH_PATH + "start") {
      const body = await jsonBody(request);
      const handle = typeof body?.handle === "string" ? body.handle.trim().replace(/^@/, "").toLowerCase() : "";
      if (handle.length > 253 || !HANDLE.test(handle)) return json(response, 400, { error: "Handle" });
      const id = secret();
      const signal = AbortSignal.timeout(8000);
      try {
        const identity = await oauth.identityResolver.resolve(handle, { signal });
        if (identity.handle !== handle || !DID.test(identity.did)) return json(response, 400, { error: "Handle" });
        const target = await oauth.authorize(handle, { signal, state: JSON.stringify({
          flow: digest(id), did: identity.did, handle,
        }) });
        if (target.protocol !== "https:" || target.username || target.password) throw new Error("Invalid authorization URL");
        response.setHeader("Set-Cookie", setCookie(FLOW, id, FLOW_SECONDS));
        return json(response, 200, { url: target.href });
      } catch {
        return json(response, 422, { error: "SignIn" });
      }
    }

    const account = sessionId && state.sessions.get(sessionId);
    if (path === AUTH_PATH + "session") {
      if (method === "DELETE") {
        if (sessionId) state.sessions.del(sessionId);
        response.setHeader("Set-Cookie", setCookie(SESSION, "", 0));
        return json(response, 200, { signedIn: false });
      }
      if (method === "GET") {
        if (!account) return json(response, 200, { signedIn: false });
        const identity = { signedIn: true, handle: account.handle, did: account.did };
        try {
          return json(response, 200, { ...identity, labels: await labeler.read(account.did) });
        } catch {
          return json(response, 503, { ...identity, error: "LabelerUnavailable" });
        }
      }
    }
    const slot = path === AUTH_PATH + "job" ? "job" : path === AUTH_PATH + "posting" ? "posting" : null;
    if (method === "PUT" && slot) {
      if (!account) return json(response, 401, { error: "SignIn" });
      const body = await jsonBody(request);
      if (!body || Object.keys(body).length !== 3 || typeof body.did !== "string" ||
          (body.expected !== null && typeof body.expected !== "string") ||
          (body.value !== null && !approved[slot].has(body.value))) return json(response, 400, { error: "Label" });
      if (body.did !== account.did) return json(response, 409, { error: "AccountChanged" });
      try {
        const value = await labeler.write(account.did, slot, body.value, body.expected);
        return json(response, 200, { value });
      } catch (error) {
        if (error instanceof LabelChanged) return json(response, 409, { error: "LabelChanged", value: error.value });
        return json(response, 503, { error: "LabelerUnavailable" });
      }
    }
    return json(response, 404, { error: "NotFound" });
  };
}
