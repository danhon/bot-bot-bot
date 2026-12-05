import { once } from "node:events";
import { chmod, mkdir, readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { dirname } from "node:path";
import { assignmentSlot, startAtcute } from "./atcute-labeler-sqlite.mjs";
import { preparePrivateSocket } from "./private-socket.mjs";

const didPattern = /^did:(?:plc:[a-z2-7]{24}|web:[a-zA-Z0-9._:%-]+)$/;
const issuer = process.env.LABELER_DID;
const { LABELER_KEY_FILE, LABELER_DB, LABELER_WRITE_SOCKET, LABELER_POLICIES } = process.env;
const port = Number(process.env.PORT ?? 3000);
if (!didPattern.test(issuer ?? "") || !LABELER_KEY_FILE || !LABELER_DB || !LABELER_WRITE_SOCKET ||
    !LABELER_POLICIES || !Number.isInteger(port) || port < 1 || port > 65535) {
  throw new Error("Set LABELER_DID, LABELER_KEY_FILE, LABELER_DB, LABELER_WRITE_SOCKET, LABELER_POLICIES and a valid PORT");
}
const signingKey = (await readFile(LABELER_KEY_FILE, "utf8")).trim();
if (!/^[\da-f]{64}$/i.test(signingKey)) throw new Error("The label signing key must contain 32 hex-encoded bytes");
const policies = JSON.parse(await readFile(LABELER_POLICIES, "utf8"));
const values = new Set(policies.labelValues);
if (!values.size || ![...values].every(value => /^[a-z-]{1,100}$/.test(value))) {
  throw new Error("The label policy file must declare the pilot values");
}

await mkdir(dirname(LABELER_WRITE_SOCKET), { recursive: true, mode: 0o700 });
await preparePrivateSocket(LABELER_WRITE_SOCKET);

const labeler = await startAtcute({
  issuer, database: LABELER_DB, signingKey, port,
  host: process.env.HOST ?? "127.0.0.1",
  revision: process.env.GIT_SHA ?? "dev",
});
let pendingWrite = Promise.resolve();

async function assign(did, value, slot, expected) {
  const previous = labeler.store.lastLabel(did, slot);
  const current = previous && !previous.neg ? previous.val : null;
  if (expected !== undefined && current !== expected) return { error: "LabelChanged", value: current };
  if (value === current) return { changed: false, value };
  const lastTimestamp = previous ? Date.parse(previous.cts) : 0;
  const issuedAt = new Date(Math.max(Date.now(), lastTimestamp + 1)).toISOString();
  const operations = [];
  if (current) operations.push({ uri: did, value: current, negate: true, issuedAt });
  if (value) operations.push({ uri: did, value, issuedAt });
  await labeler.publish(operations);
  return { changed: true, value };
}

const slots = new Map([
  ["/assignment", "job"], ["/assignment/posting", "posting"],
  ["/assignment/conditional", "job"], ["/assignment/posting/conditional", "posting"],
]);
const control = createServer({ requestTimeout: 5_000 }, async (request, response) => {
  response.setHeader("Content-Type", "application/json");
  const slot = slots.get(request.url);
  if (request.method !== "PUT" || !slot) {
    response.writeHead(404).end('{"error":"NotFound"}');
    return;
  }
  let assignment;
  try {
    const chunks = [];
    let bytes = 0;
    for await (const chunk of request) {
      bytes += chunk.length;
      if (bytes > 2048) {
        response.writeHead(413).end('{"error":"PayloadTooLarge"}');
        return;
      }
      chunks.push(chunk);
    }
    assignment = JSON.parse(Buffer.concat(chunks).toString("utf8"));
  } catch {
    response.writeHead(400).end('{"error":"InvalidRequest"}');
    return;
  }
  const { did, value, expected } = assignment ?? {};
  const conditional = request.url.endsWith("/conditional");
  if (typeof did !== "string" || did.length > 256 || !didPattern.test(did) ||
      conditional !== (expected !== undefined) ||
      (expected !== undefined && expected !== null && typeof expected !== "string") ||
      (value !== null && (!values.has(value) || assignmentSlot(value) !== slot))) {
    response.writeHead(400).end('{"error":"InvalidAssignment"}');
    return;
  }
  const result = pendingWrite.then(() => assign(did, value, slot, expected));
  pendingWrite = result.catch(() => {});
  try {
    const outcome = await result;
    if (outcome.error === "LabelChanged") response.writeHead(409);
    response.end(JSON.stringify(outcome));
  } catch (error) {
    console.error("Could not persist an assignment", error.name);
    response.writeHead(500).end('{"error":"InternalServerError"}');
  }
});

try {
  const listening = once(control, "listening");
  control.listen(LABELER_WRITE_SOCKET);
  await listening;
  await chmod(LABELER_WRITE_SOCKET, 0o600);
} catch (error) {
  control.close();
  await labeler.close();
  throw error;
}
console.info(`Label service started on port ${port}`);

process.once("SIGTERM", async () => {
  const closed = once(control, "close");
  control.close();
  await closed;
  await labeler.close();
});
