import { lstat, unlink } from "node:fs/promises";
import { createConnection } from "node:net";
import { dirname } from "node:path";

function listening(path) {
  return new Promise((resolve, reject) => {
    const socket = createConnection(path);
    socket.setTimeout(1000, () => socket.destroy(new Error("Private socket probe timed out")));
    socket.once("connect", () => {
      socket.destroy();
      resolve(true);
    });
    socket.once("error", error => {
      if (error.code === "ECONNREFUSED" || error.code === "ENOENT") resolve(false);
      else reject(error);
    });
  });
}

function statIfPresent(path) {
  return lstat(path).catch(error => {
    if (error.code === "ENOENT") return null;
    throw error;
  });
}

export async function preparePrivateSocket(path) {
  const directory = await lstat(dirname(path));
  const uid = process.getuid();
  if (!directory.isDirectory() || directory.uid !== uid || (directory.mode & 0o777) !== 0o700) {
    throw new Error("The assignment socket needs an owner-only directory");
  }
  const previous = await statIfPresent(path);
  if (!previous) return;
  if (!previous.isSocket() || previous.uid !== uid) {
    throw new Error("The assignment path must contain an owned socket");
  }
  if (await listening(path)) throw new Error("The assignment socket is already listening");
  const current = await statIfPresent(path);
  if (!current) return;
  if (current.dev !== previous.dev || current.ino !== previous.ino) {
    throw new Error("The assignment socket changed during the stale-socket check");
  }
  await unlink(path);
}
