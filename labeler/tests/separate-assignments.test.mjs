import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { request } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

const subject = "did:plc:bbbbbbbbbbbbbbbbbbbbbbbb";
const initialJob = "sf-ens-artifact-curator";
const nextJob = "sf-lt-conference-administrator-captain-picard-day";
const initialPosting = "sf-posting-tranquility-base";
const nextPosting = "sf-posting-starbase-two-three-four";

function put(socketPath, path, value, expected) {
  const body = JSON.stringify({ did: subject, value, expected });
  return new Promise((resolve, reject) => {
    const req = request({
      socketPath, path, method: "PUT",
      headers: { "Content-Type": "application/json", "Content-Length": Buffer.byteLength(body) },
    }, response => {
      let data = "";
      response.setEncoding("utf8");
      response.on("data", chunk => { data += chunk; });
      response.on("end", () => resolve({ status: response.statusCode, ...JSON.parse(data) }));
    });
    req.on("error", reject);
    req.end(body);
  });
}

test("job and Posting assignments preserve each other, signed history and the cursor across restart", { timeout: 15000 }, async t => {
  const root = await mkdtemp(join(tmpdir(), "posting-slot-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const socket = join(root, "write.sock");
  await writeFile(join(root, "key"), "0".repeat(63) + "1", { mode: 0o600 });
  await writeFile(join(root, "policy.json"), JSON.stringify({
    labelValues: [initialJob, nextJob, initialPosting, nextPosting],
  }));
  const port = 37869;
  const env = {
    ...process.env, PORT: String(port), HOST: "127.0.0.1",
    LABELER_DID: "did:plc:aaaaaaaaaaaaaaaaaaaaaaaa",
    LABELER_KEY_FILE: join(root, "key"), LABELER_DB: join(root, "labels.db"),
    LABELER_WRITE_SOCKET: socket, LABELER_POLICIES: join(root, "policy.json"),
  };
  let child;
  t.after(() => child?.kill());
  async function start() {
    child = spawn(process.execPath, ["server.mjs"], { env, stdio: ["ignore", "pipe", "inherit"] });
    const ready = await Promise.race([
      once(child.stdout, "data").then(([data]) => String(data)),
      once(child, "exit").then(([code]) => `exited ${code}`),
    ]);
    assert.match(ready, /Label service started/);
  }
  async function labels(cursor = 0) {
    const url = new URL("/xrpc/com.atproto.label.queryLabels", `http://127.0.0.1:${port}`);
    url.searchParams.set("uriPatterns", subject);
    url.searchParams.set("cursor", cursor);
    const response = await fetch(url);
    assert.ok(response.ok);
    return response.json();
  }
  function active(events) {
    const latest = new Map(events.map(event => [event.val, event]));
    return [...latest.values()].filter(event => !event.neg).map(event => event.val).sort();
  }

  await start();
  assert.equal((await put(socket, "/assignment", initialJob)).status, 200);
  assert.equal((await put(socket, "/assignment/posting", initialPosting)).status, 200);
  assert.equal((await put(socket, "/assignment", initialPosting)).status, 400);
  assert.equal((await put(socket, "/assignment/posting", initialJob)).status, 400);
  assert.equal((await put(socket, "/assignment", null, initialJob)).status, 400);
  assert.equal((await put(socket, "/assignment/conditional", null)).status, 400);
  assert.deepEqual(active((await labels()).labels), [initialJob, initialPosting].sort());

  const [first, second] = await Promise.all([
    put(socket, "/assignment/conditional", nextJob, initialJob),
    put(socket, "/assignment/conditional", nextJob, initialJob),
  ]);
  assert.deepEqual([first.status, second.status].sort(), [200, 409]);
  assert.deepEqual([first, second].find(result => result.status === 409), {
    status: 409, error: "LabelChanged", value: nextJob,
  });
  assert.equal((await put(socket, "/assignment/posting", nextPosting)).status, 200);
  const before = await labels();
  assert.deepEqual(active(before.labels), [nextJob, nextPosting].sort());
  assert.equal(before.labels.length, 6);
  assert.ok(before.labels.every(event => event.sig));

  const stop = once(child, "exit");
  child.kill();
  await stop;
  await start();
  assert.deepEqual(await labels(), before);

  assert.equal((await put(socket, "/assignment", null)).status, 200);
  assert.deepEqual(active((await labels()).labels), [nextPosting]);
  assert.equal((await put(socket, "/assignment/posting/conditional", null, nextPosting)).status, 200);
  assert.deepEqual(active((await labels()).labels), []);
  assert.equal((await put(socket, "/assignment/posting", null)).changed, false);
  const replay = await labels(before.cursor);
  assert.deepEqual(replay.labels.map(event => [event.val, event.neg]), [[nextJob, true], [nextPosting, true]]);
});
