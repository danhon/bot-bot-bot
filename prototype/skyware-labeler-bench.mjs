// Disposable benchmark. Copy into a scratch directory with the dependencies
// listed in the infrastructure note, then run with Node.js on Linux.
import assert from "node:assert/strict";
import { fork } from "node:child_process";
import { createECDH, createPublicKey, verify } from "node:crypto";
import { once } from "node:events";
import { mkdtempSync, readFileSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { decode, decodeFirst, encode } from "@atcute/cbor";
import WebSocket from "ws";

const issuer = "did:web:starfleet-labeler.example";
const subject = "did:web:officer.example";
const lieutenant = "sf-lt-holophotographer";
const lieutenantCommander = "sf-ltcmdr-holophotographer";
const burstSubjects = Number(process.env.SKYWARE_BENCH_SUBJECTS ?? 100);
assert.ok(Number.isInteger(burstSubjects) && burstSubjects >= 1 && burstSubjects <= 500);
const burstEvents = burstSubjects * 4;
const finalSequence = 4 + burstEvents;

if (process.argv[2] === "service") {
  const { LabelerServer } = await import("@skyware/labeler");
  const [database, signingKey] = process.argv.slice(3);
  const labeler = new LabelerServer({ did: issuer, dbPath: database, signingKey });
  await labeler.dbInitLock;
  const address = await new Promise((resolve, reject) => {
    labeler.start({ host: "127.0.0.1", port: 0 }, (error, value) => {
      if (error) reject(error);
      else resolve(value);
    });
  });

  async function changeRole(uri, oldRole, newRole) {
    if (oldRole) await labeler.createLabel({ uri, val: oldRole, neg: true });
    if (newRole) await labeler.createLabel({ uri, val: newRole });
  }

  process.on("message", async (phase) => {
    const started = performance.now();
    const cpu = process.cpuUsage();
    if (phase === "idle") {
      await delay(12_000);
    } else if (phase === "grant") {
      await changeRole(subject, null, lieutenant);
    } else if (phase === "switch") {
      await changeRole(subject, lieutenant, lieutenantCommander);
    } else if (phase === "remove") {
      await changeRole(subject, lieutenantCommander, null);
    } else if (phase === "burst") {
      for (let i = 0; i < burstSubjects; i++) {
        const uri = `did:web:officer-${i}.example`;
        await changeRole(uri, null, lieutenant);
        await changeRole(uri, lieutenant, lieutenantCommander);
        await changeRole(uri, lieutenantCommander, null);
      }
    } else if (phase === "checkpoint") {
      await labeler.db.execute("PRAGMA wal_checkpoint(TRUNCATE)");
    } else if (phase === "stop") {
      await new Promise((resolve, reject) => labeler.close((error) => {
        if (error) reject(error);
        else resolve();
      }));
      labeler.db.close();
      process.disconnect();
      return;
    }
    const used = process.cpuUsage(cpu);
    process.send({
      elapsed_ms: performance.now() - started,
      cpu_ms: (used.user + used.system) / 1000,
    });
  });
  process.send(address);
} else {
  const directory = mkdtempSync(join(tmpdir(), "starfleet-labeler-db-"));
  const database = join(directory, "scratch-labels.db");
  const keys = createECDH("secp256k1");
  keys.generateKeys();
  const signingKey = keys.getPrivateKey().toString("hex").padStart(64, "0");
  const publicBytes = keys.getPublicKey();
  const publicKey = createPublicKey({
    format: "jwk",
    key: {
      kty: "EC",
      crv: "secp256k1",
      x: publicBytes.subarray(1, 33).toString("base64url"),
      y: publicBytes.subarray(33).toString("base64url"),
    },
  });
  const children = [];
  const sockets = [];
  function memoryMiB(pid, field) {
    const status = readFileSync(`/proc/${pid}/status`, "utf8");
    const line = status.split("\n").find((line) => line.startsWith(field + ":"));
    return Number(line.trim().split(/\s+/)[1]) / 1024;
  }
  const rss = (pid) => memoryMiB(pid, "VmRSS");

  function receive(child) {
    return new Promise((resolve, reject) => {
      const deadline = setTimeout(() => finish(new Error("Labeler child timed out")), 30_000);
      const message = (value) => finish(null, value);
      const exit = (code, signal) => finish(new Error(`Labeler child exited: ${code ?? signal}`));
      function finish(error, value) {
        clearTimeout(deadline);
        child.off("message", message);
        child.off("exit", exit);
        if (error) reject(error);
        else resolve(value);
      }
      child.once("message", message);
      child.once("exit", exit);
    });
  }

  async function start() {
    const child = fork(fileURLToPath(import.meta.url), ["service", database, signingKey]);
    children.push(child);
    const address = await receive(child);
    const health = await fetch(`${address}/xrpc/_health`);
    assert.equal(health.status, 200);
    return { child, address, startup_rss_mib: rss(child.pid) };
  }

  async function run({ child }, phase) {
    let peak = rss(child.pid);
    const sample = setInterval(() => { peak = Math.max(peak, rss(child.pid)); }, 50);
    try {
      const response = receive(child);
      child.send(phase);
      const result = await response;
      return { ...result, peak_rss_mib: Math.max(peak, rss(child.pid)) };
    } finally {
      clearInterval(sample);
    }
  }

  async function stop({ child }) {
    const exited = once(child, "exit");
    child.send("stop");
    assert.deepEqual(await exited, [0, null]);
  }

  async function subscribe({ address }, cursor = "") {
    const socket = new WebSocket(`${address.replace("http:", "ws:")}/xrpc/com.atproto.label.subscribeLabels${cursor}`);
    const frames = [];
    const binaryBytes = [];
    socket.on("message", (data) => {
      const [header, body] = decodeFirst(data);
      assert.deepEqual(header, { op: 1, t: "#labels" });
      frames.push(decode(body));
      binaryBytes.push(data.length);
    });
    sockets.push(socket);
    await once(socket, "open");
    return { socket, frames, binaryBytes };
  }

  async function waitFor(frames, count) {
    for (let attempts = 0; attempts < 300 && frames.length < count; attempts++) {
      await delay(10);
    }
    assert.equal(frames.length, count);
  }

  async function query({ address }, parameters) {
    const response = await fetch(`${address}/xrpc/com.atproto.label.queryLabels?${parameters}`);
    assert.equal(response.status, 200);
    return response.json();
  }

  function verifyLabel(label) {
    // Skyware's query adds its local row ID. The wire stream omits it.
    const { id, sig, ...unsigned } = label;
    assert.equal(label.src, issuer);
    assert.equal(label.ver, 1);
    const signature = Buffer.from(sig.$bytes, "base64");
    assert.equal(signature.length, 64);
    assert.ok(verify("sha256", encode(unsigned), {
      key: publicKey,
      dsaEncoding: "ieee-p1363",
    }, signature));
  }

  try {
    const service = await start();
    const live = await subscribe(service);
    const coldIdle = await run(service, "idle");
    const grant = await run(service, "grant");
    await waitFor(live.frames, 1);
    assert.deepEqual(live.frames[0].labels.map(({ val, neg }) => [val, neg]), [[lieutenant, false]]);
    const { socket, frames } = live;
    const closed = once(socket, "close");
    socket.close();
    await closed;

    await run(service, "switch");
    await run(service, "remove");
    const beforeRestart = await query(service, `uriPatterns=${encodeURIComponent(subject)}`);
    assert.equal(beforeRestart.cursor, "4");
    assert.deepEqual(beforeRestart.labels.map(({ val, neg }) => [val, neg]), [
      [lieutenant, false], [lieutenant, true], [lieutenantCommander, false], [lieutenantCommander, true],
    ]);
    beforeRestart.labels.forEach(verifyLabel);
    await stop(service);

    const restarted = await start();
    const resumed = await subscribe(restarted, `?cursor=${frames[0].seq}`);
    await waitFor(resumed.frames, 3);
    assert.deepEqual(resumed.frames.map(({ seq }) => seq), [2, 3, 4]);
    assert.ok(resumed.frames.flatMap(({ labels }) => labels).every(({ uri }) => uri === subject));
    resumed.frames.flatMap(({ labels }) => labels).forEach(verifyLabel);
    const denied = await fetch(`${restarted.address}/xrpc/tools.ozone.moderation.emitEvent`, { method: "POST" });
    assert.equal(denied.status, 401);

    const burst = await run(restarted, "burst");
    await waitFor(resumed.frames, 3 + burstEvents);
    const warmIdle = await run(restarted, "idle");
    const dbBytes = statSync(database).size;
    const walBytes = statSync(database + "-wal").size;
    await run(restarted, "checkpoint");
    const checkpointedDbBytes = statSync(database).size;
    const replayStarted = performance.now();
    const backfill = await subscribe(restarted, "?cursor=0");
    await waitFor(backfill.frames, finalSequence);
    const replayMs = performance.now() - replayStarted;
    const replayHighWater = memoryMiB(restarted.child.pid, "VmHWM");
    assert.equal(backfill.frames.at(-1).seq, finalSequence);
    const page = await query(restarted, `uriPatterns=*&cursor=${finalSequence - 5}&limit=10`);
    assert.equal(page.cursor, String(finalSequence));
    assert.equal(page.labels.length, 5);
    await Promise.all([resumed, backfill].map(({ socket }) => {
      const closed = once(socket, "close");
      socket.close();
      return closed;
    }));
    await stop(restarted);

    console.log(JSON.stringify({
      node: process.version,
      startup_rss_mib: service.startup_rss_mib,
      cold_idle: coldIdle,
      grant,
      warm_idle: warmIdle,
      burst: { events: burstEvents, ...burst },
      replay: {
        events: backfill.frames.length,
        elapsed_ms: replayMs,
        payload_bytes: backfill.binaryBytes.reduce((total, size) => total + size, 0),
        process_rss_high_water_mib: replayHighWater,
      },
      db_bytes_during_run: dbBytes,
      wal_bytes_during_run: walBytes,
      db_bytes_after_checkpoint: checkpointedDbBytes,
      checks: "signed user grant, rank switch, removal, public-write denial, query pagination, live stream, restart and cursor replay",
    }, null, 2));
  } finally {
    for (const socket of sockets) socket.terminate();
    for (const child of children) {
      if (child.exitCode === null && child.signalCode === null) {
        const exited = once(child, "exit");
        child.kill("SIGKILL");
        await exited;
      }
    }
    rmSync(directory, { recursive: true, force: true });
  }
}
