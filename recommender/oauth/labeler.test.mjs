import assert from "node:assert/strict";
import { once } from "node:events";
import { mkdtemp, rm } from "node:fs/promises";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { labelerAccess } from "./labeler.mjs";
import { openState } from "./state.mjs";

const did = "did:plc:" + "a".repeat(24);
const job = "sf-lt-holophotographer";
const posting = "sf-posting-uss-voyager";

test("the read adapter follows historical pages and folds negations for each slot", async () => {
  const urls = [];
  const event = (val, neg) => ({ uri: did, val, neg });
  const filler = Array.from({ length: 248 }, () => event("sf-earlier-label", false));
  const access = labelerAccess({ origin: "https://labeler.example", async fetcher(url) {
    urls.push(String(url));
    if (url.searchParams.has("cursor")) {
      return Response.json({ labels: [event(posting, true)] });
    }
    return Response.json({ labels: [...filler, event(job, false), event(posting, false)], cursor: "251" });
  } });
  assert.deepEqual(await access.read(did), { job, posting: null });
  assert.equal(new URL(urls[0]).searchParams.get("uriPatterns"), did);
  assert.equal(new URL(urls[1]).searchParams.get("cursor"), "251");
});

test("the write adapter uses the existing owner-only socket protocol for set and clear", async t => {
  const root = await mkdtemp(join(tmpdir(), "picker-test-"));
  const socketPath = join(root, "labels.sock");
  const observed = [];
  const server = createServer(async (request, response) => {
    let body = "";
    for await (const chunk of request) body += chunk;
    const assignment = JSON.parse(body);
    observed.push([request.method, request.url, assignment]);
    response.end(JSON.stringify({ value: assignment.value }));
  });
  server.listen(socketPath);
  await once(server, "listening");
  t.after(async () => {
    await new Promise(resolve => server.close(resolve));
    await rm(root, { force: true, recursive: true });
  });
  const access = labelerAccess({ socketPath });
  assert.equal(await access.write(did, "job", job), job);
  assert.equal(await access.write(did, "posting", null), null);
  assert.deepEqual(observed, [
    ["PUT", "/assignment", { did, value: job }],
    ["PUT", "/assignment/posting", { did, value: null }],
  ]);
});

test("sessions expire and the signing key remains stable across a restart", async () => {
  const root = await mkdtemp(join(tmpdir(), "picker-state-"));
  const db = join(root, "oauth.db");
  let now = 100_000;
  const options = { now: () => now };
  let state = openState(db, options);
  try {
    const key = state.key;
    state.sessions.set("private-session-id", { did });
    state.flows.set("pending-flow", { appState: "fixture" });
    state.close();
    now += 15 * 60 * 1000;
    state = openState(db, options);
    assert.deepEqual(state.key, key);
    assert.equal(state.flows.get("pending-flow"), undefined);
    assert.deepEqual(state.sessions.get("private-session-id"), { did });
    now += 8 * 60 * 60 * 1000;
    assert.equal(state.sessions.get("private-session-id"), undefined);
  } finally {
    state.close();
    await rm(root, { force: true, recursive: true });
  }
});
