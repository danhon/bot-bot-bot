import assert from "node:assert/strict";
import { once } from "node:events";
import { spawn } from "node:child_process";
import { mkdtemp, rm, stat, writeFile } from "node:fs/promises";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { preparePrivateSocket } from "../private-socket.mjs";

async function fixture(t) {
  const directory = await mkdtemp(join(tmpdir(), "labeler-socket-"));
  t.after(() => rm(directory, { recursive: true, force: true }));
  return join(directory, "write.sock");
}

test("a private socket can be created and reopened after an unclean exit", async t => {
  const path = await fixture(t);
  await preparePrivateSocket(path);
  const child = spawn(process.execPath, [
    "-e", 'require("node:net").createServer().listen(process.argv[1], () => console.log("ready"))', path,
  ], { stdio: ["ignore", "pipe", "inherit"] });
  t.after(() => child.kill("SIGKILL"));
  await once(child.stdout, "data");
  const stopped = once(child, "exit");
  child.kill("SIGKILL");
  await stopped;
  assert.ok((await stat(path)).isSocket());
  await preparePrivateSocket(path);
  await assert.rejects(stat(path), { code: "ENOENT" });
});

test("a private socket preparation preserves a live listener", async t => {
  const path = await fixture(t);
  const server = createServer(socket => socket.end());
  t.after(() => server.close());
  server.listen(path);
  await once(server, "listening");
  await assert.rejects(preparePrivateSocket(path), /already listening/);
  assert.ok((await stat(path)).isSocket());
});

test("a private socket preparation preserves a different file", async t => {
  const path = await fixture(t);
  await writeFile(path, "keep this file");
  await assert.rejects(preparePrivateSocket(path), /owned socket/);
  assert.ok((await stat(path)).isFile());
});
