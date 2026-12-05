import assert from "node:assert/strict";
import { once } from "node:events";
import { createServer } from "node:http";
import { test } from "node:test";
import { AUTH_PATH, createOAuth, PICKER_PATH } from "./client.mjs";
import { LabelChanged } from "./labeler.mjs";
import { pickerHandler } from "./service.mjs";
import { openState } from "./state.mjs";

const origin = "https://picker.example";
const pds = "https://pds.example";
const issuer = "https://auth.example";
const getDid = name => "did:plc:" + name.repeat(24);
const ada = { did: getDid("a"), handle: "ada.example" };
const bob = { did: getDid("b"), handle: "bob.example" };
const scopes = "atproto";
const job = "sf-lt-holophotographer";
const posting = "sf-posting-uss-voyager";
const response = (body, status = 200) => Response.json(body, { status });

function provider() {
  const pending = new Map();
  const issued = new Map();
  async function fetcher(input, options) {
    const request = new Request(input, options);
    const url = new URL(request.url);
    if (url.hostname === "plc.directory") {
      const actor = [ada, bob].find(({ did }) => `/${did}` === decodeURIComponent(url.pathname));
      assert(actor, `Unexpected DID lookup ${url.pathname}`);
      return response({ id: actor.did, alsoKnownAs: [`at://${actor.handle}`],
        service: [{ id: "#atproto_pds", type: "AtprotoPersonalDataServer", serviceEndpoint: pds }],
      });
    }
    if (request.url === `${pds}/.well-known/oauth-protected-resource`) {
      return response({ resource: pds, authorization_servers: [issuer], scopes_supported: [scopes] });
    }
    if (request.url === `${issuer}/.well-known/oauth-authorization-server`) {
      return response({ issuer, authorization_endpoint: `${issuer}/authorize`, token_endpoint: `${issuer}/token`,
        pushed_authorization_request_endpoint: `${issuer}/par`, revocation_endpoint: `${issuer}/revoke`,
        scopes_supported: [scopes], response_types_supported: ["code"], response_modes_supported: ["query"],
        grant_types_supported: ["authorization_code"], token_endpoint_auth_methods_supported: ["private_key_jwt"],
        code_challenge_methods_supported: ["S256"], dpop_signing_alg_values_supported: ["ES256"],
        token_endpoint_auth_signing_alg_values_supported: ["ES256"], authorization_response_iss_parameter_supported: true,
        client_id_metadata_document_supported: true, require_pushed_authorization_requests: true,
      });
    }
    assert.equal(request.method, "POST");
    const form = new URLSearchParams(await request.text());
    assert(request.headers.get("DPoP"));
    assert(form.get("client_assertion"));
    if (request.url === `${issuer}/par`) {
      assert.equal(form.get("scope"), scopes);
      assert.equal(form.get("code_challenge_method"), "S256");
      assert.equal(form.get("redirect_uri"), origin + AUTH_PATH + "callback");
      const requestUri = `urn:ietf:params:oauth:request_uri:test${pending.size}`;
      pending.set(requestUri, form);
      return response({ request_uri: requestUri, expires_in: 60 }, 201);
    }
    if (request.url === `${issuer}/token`) {
      const code = form.get("code");
      const original = issued.get(code);
      assert(original);
      const { createHash } = await import("node:crypto");
      assert.equal(createHash("sha256").update(form.get("code_verifier")).digest("base64url"), original.challenge);
      issued.delete(code);
      return response({ sub: original.did, scope: scopes, token_type: "DPoP", access_token: "ephemeral", expires_in: 60 });
    }
    assert.fail(`Unexpected OAuth endpoint ${request.url}`);
  }
  return {
    fetcher,
    handleResolver: { async resolve(handle) { return [ada, bob].find(actor => actor.handle === handle)?.did; } },
    callback(target, did) {
      const auth = pending.get(new URL(target).searchParams.get("request_uri"));
      const code = `code-${issued.size}`;
      issued.set(code, { did, challenge: auth.get("code_challenge") });
      return "callback?" + new URLSearchParams({ code, iss: issuer, state: auth.get("state") });
    },
  };
}

function firstCookie(raw) { return raw?.split(";", 1)[0]; }

async function fixture(t) {
  const state = openState(":memory:");
  const as = provider();
  const oauth = await createOAuth(origin, state, as);
  for (const [owner, method] of [[oauth, "authorize"], [oauth, "callback"], [oauth.identityResolver, "resolve"]]) {
    const invoke = owner[method].bind(owner);
    owner[method] = async (...args) => {
      try { return await invoke(...args); }
      catch (error) { t.diagnostic(error.stack); throw error; }
    };
  }
  const writes = [];
  const assignments = new Map();
  const labeler = {
    async read(did) { return assignments.get(did) ?? { job: null, posting: null }; },
    async write(did, slot, value, expected) {
      const current = await this.read(did);
      if (current[slot] !== expected) throw new LabelChanged(current[slot]);
      writes.push({ did, slot, value });
      assignments.set(did, { ...current, [slot]: value });
      return value;
    },
  };
  const handle = pickerHandler({ origin, oauth, state, labeler, approved: {
    job: new Set([job]), posting: new Set([posting]),
  } });
  const server = createServer((request, reply) => handle(request, reply).catch(error => {
    t.diagnostic(error.stack);
    reply.writeHead(500).end();
  }));
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  t.after(() => { server.close(); state.close(); });
  function api(path, { method = "GET", body, cookie, from = origin } = {}) {
    const headers = { Origin: from };
    if (cookie) headers.Cookie = cookie;
    if (body !== undefined) headers["Content-Type"] = "application/json";
    return fetch(`http://127.0.0.1:${server.address().port}${AUTH_PATH}${path}`, {
      method, headers, body: JSON.stringify(body), redirect: "manual",
    });
  }
  async function start(actor) {
    const begin = await api("start", { method: "POST", body: { handle: "@" + actor.handle } });
    assert.equal(begin.status, 200);
    const flow = begin.headers.get("Set-Cookie");
    assert.match(flow, /__Host-starfleet-signin=.*Path=\/; Max-Age=600; Secure; HttpOnly; SameSite=Lax/);
    return { flow: firstCookie(flow), target: (await begin.json()).url };
  }
  async function signIn(actor) {
    const { flow, target } = await start(actor);
    const callback = as.callback(target, actor.did);
    const result = await api(callback, { cookie: flow });
    assert.equal(result.status, 303);
    assert.equal(result.headers.get("Location"), PICKER_PATH);
    const raw = result.headers.getSetCookie().find(line => line.startsWith("__Host-starfleet-picker="));
    assert.match(raw, /Path=\/; Max-Age=28800; Secure; HttpOnly; SameSite=Lax/);
    return firstCookie(raw);
  }
  return { api, as, writes, start, signIn };
}

test("identity-only authorization code flow sets approved independent labels for the signed-in DID", async t => {
  const { api, writes, signIn } = await fixture(t);
  const aliceCookie = await signIn(ada);
  const bobCookie = await signIn(bob);
  const metadata = await (await api("client-metadata.json")).json();
  assert.equal(metadata.scope, scopes);
  assert.deepEqual(metadata.grant_types, ["authorization_code"]);
  assert.deepEqual((await (await api("jwks.json")).json()).keys.map(key => Object.hasOwn(key, "d")), [false]);
  const update = (path, value, expected = null, actor = ada, cookie = aliceCookie) => api(path, {
    method: "PUT", body: { value, expected, did: actor.did }, cookie,
  });
  assert.equal((await update("job", job)).status, 200);
  const stale = await update("job", null);
  assert.equal(stale.status, 409);
  assert.deepEqual(await stale.json(), { error: "LabelChanged", value: job });
  assert.equal((await update("posting", posting)).status, 200);
  assert.equal((await update("posting", posting, null, bob, bobCookie)).status, 200);
  assert.equal((await update("posting", null, posting)).status, 200);
  const session = await (await api("session", { cookie: aliceCookie })).json();
  assert.equal(session.did, ada.did);
  assert.deepEqual(session.labels, { job, posting: null });
  assert.deepEqual((await (await api("session", { cookie: bobCookie })).json()).labels, { job: null, posting });
  assert.deepEqual(writes, [
    { did: ada.did, slot: "job", value: job }, { did: ada.did, slot: "posting", value: posting },
    { did: bob.did, slot: "posting", value: posting }, { did: ada.did, slot: "posting", value: null },
  ]);
  assert.equal((await api("session", { method: "DELETE", cookie: aliceCookie })).status, 200);
  assert.equal((await update("job", null)).status, 401);
});

test("rejects login-session injection, changed account at consent, replay and cross-origin or cross-account writes", async t => {
  const { api, writes, start, as, signIn } = await fixture(t);
  const first = await start(ada);
  const second = await start(bob);
  const callback = as.callback(first.target, ada.did);
  assert.equal((await api(callback, { cookie: second.flow })).headers.get("Location"), PICKER_PATH + "?signin=expired");
  assert.equal((await api(callback, { cookie: first.flow })).headers.get("Location"), PICKER_PATH);
  assert.equal((await api(callback, { cookie: first.flow })).headers.get("Location"), PICKER_PATH + "?signin=expired");
  const mismatch = await start(ada);
  const otherAccount = await api(as.callback(mismatch.target, bob.did), { cookie: mismatch.flow });
  assert.equal(otherAccount.headers.get("Location"), PICKER_PATH + "?signin=account");
  assert.equal(otherAccount.headers.getSetCookie().length, 1);
  const cookie = await signIn(ada);
  const mutate = (body, from, cookieValue = cookie) => api("job", { method: "PUT", cookie: cookieValue, body, from });
  assert.equal((await mutate({ value: job }, "https://untrusted.invalid")).status, 403);
  assert.equal((await mutate({ value: job }, origin, "")).status, 401);
  const wrongAccount = await mutate({ value: job, expected: null, did: bob.did }, origin);
  assert.equal(wrongAccount.status, 409);
  assert.deepEqual(await wrongAccount.json(), { error: "AccountChanged" });
  assert.equal((await mutate({ value: posting, expected: null, did: ada.did }, origin)).status, 400);
  assert.equal(writes.length, 0);
});
