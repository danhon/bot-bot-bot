// SQLite-backed label service and benchmark adapter. Runs on Node.js 22.
import { once } from "node:events";
import { createServer } from "node:http";
import { DatabaseSync } from "node:sqlite";
import { decode, encode } from "@atcute/cbor";
import { Secp256k1PrivateKey } from "@atcute/crypto";
import { ConsumerTooSlowError, FutureCursorError, Labeler } from "@atcute/labeler";
import { WebSocketServer } from "ws";

export function assignmentSlot(value) {
  return value.startsWith("sf-posting-") ? "posting" : "job";
}

class SqliteLabelStore {
  constructor(path) {
    this.db = new DatabaseSync(path);
    this.db.exec(`
      PRAGMA journal_mode = WAL;
      PRAGMA synchronous = FULL;
      CREATE TABLE IF NOT EXISTS labels (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        uri TEXT NOT NULL,
        payload BLOB NOT NULL
      );
      CREATE INDEX IF NOT EXISTS labels_by_uri ON labels (uri, seq);
    `);
    this.insert = this.db.prepare("INSERT INTO labels (uri, payload) VALUES (?, ?)");
    this.latest = this.db.prepare("SELECT MAX(seq) AS seq FROM labels");
    this.latestForSubject = this.db.prepare("SELECT payload FROM labels WHERE uri = ? ORDER BY seq DESC");
    this.events = this.db.prepare("SELECT seq, payload FROM labels WHERE seq > ? ORDER BY seq LIMIT ?");
  }

  async appendLabels(labels) {
    const events = [];
    this.db.exec("BEGIN IMMEDIATE");
    try {
      for (const label of labels) {
        const { lastInsertRowid } = this.insert.run(label.uri, encode(label));
        events.push({ seq: lastInsertRowid, labels: [label] });
      }
      this.db.exec("COMMIT");
    } catch (error) {
      this.db.exec("ROLLBACK");
      throw error;
    }
    return events;
  }

  async getLatestSeq() {
    return this.latest.get().seq;
  }

  async listLabelEvents({ after = 0, limit = -1 }) {
    return this.events.all(after, limit).map(({ seq, payload }) => ({
      seq,
      labels: [decode(payload)],
    }));
  }

  lastLabel(uri, slot) {
    for (const row of this.latestForSubject.iterate(uri)) {
      const label = decode(row.payload);
      if (assignmentSlot(label.val) === slot) return label;
    }
    return null;
  }

  query(uriPatterns, after, limit) {
    const bindings = [after];
    const filters = [];
    for (const pattern of uriPatterns.includes("*") ? [] : uriPatterns) {
      if (pattern.endsWith("*")) {
        const prefix = pattern.slice(0, -1).replace(/[\\%_]/g, "\\$&");
        filters.push("uri LIKE ? ESCAPE '\\'");
        bindings.push(prefix + "%");
      } else {
        filters.push("uri = ?");
        bindings.push(pattern);
      }
    }
    const predicate = filters.length ? ` AND (${filters.join(" OR ")})` : "";
    const rows = this.db.prepare(`
      SELECT seq, payload FROM labels WHERE seq > ?${predicate} ORDER BY seq LIMIT ?
    `).all(...bindings, limit);
    return { cursor: String(rows.at(-1)?.seq ?? 0), labels: rows.map(({ payload }) => decode(payload)) };
  }
}

function frame(header, body) {
  return Buffer.concat([encode(header), encode(body)]);
}

export async function startAtcute({ issuer, database, signingKey, host = "127.0.0.1", port = 0, revision = "dev" }) {
  const store = new SqliteLabelStore(database);
  const key = await Secp256k1PrivateKey.importRaw(Buffer.from(signingKey, "hex"));
  const labeler = new Labeler({ serviceDid: issuer, signingKey: key, store });
  const server = createServer((request, response) => {
    const url = new URL(request.url, "http://127.0.0.1");
    response.setHeader("Content-Type", "application/json");
    if (request.method === "GET" && ["/healthz", "/xrpc/_health"].includes(url.pathname)) {
      response.end(JSON.stringify({ status: "ok", build_sha: revision }));
    } else if (request.method === "GET" && url.pathname === "/xrpc/com.atproto.label.queryLabels") {
      const cursor = Number(url.searchParams.get("cursor") ?? 0);
      const limit = Number(url.searchParams.get("limit") ?? 50);
      const patterns = url.searchParams.getAll("uriPatterns");
      if (!Number.isSafeInteger(cursor) || cursor < 0 || !Number.isInteger(limit) || limit < 1 || limit > 250 ||
          patterns.length > 100 || patterns.some(pattern => pattern.slice(0, -1).includes("*"))) {
        response.writeHead(400).end('{"error":"InvalidRequest"}');
        return;
      }
      const sources = url.searchParams.getAll("sources");
      const result = sources.length && !sources.includes(issuer)
        ? { labels: [] }
        : store.query(patterns, cursor, limit);
      response.end(JSON.stringify(result));
    } else if (request.method === "POST" && url.pathname === "/xrpc/tools.ozone.moderation.emitEvent") {
      response.writeHead(401).end('{"error":"AuthRequired"}');
    } else {
      response.writeHead(404).end('{"error":"NotFound"}');
    }
  });
  const webSockets = new WebSocketServer({ server, path: "/xrpc/com.atproto.label.subscribeLabels", maxPayload: 1024 });
  webSockets.on("connection", async (socket, request) => {
    const query = new URL(request.url, "http://127.0.0.1").searchParams;
    const cursor = query.has("cursor") ? Number(query.get("cursor")) : undefined;
    const controller = new AbortController();
    socket.on("close", () => controller.abort());
    socket.on("error", () => controller.abort());
    try {
      if (cursor !== undefined && (!Number.isSafeInteger(cursor) || cursor < 0)) {
        socket.send(frame({ op: -1 }, { error: "InvalidRequest" }));
        socket.close();
        return;
      }
      for await (const event of labeler.subscribeLabels({ cursor, signal: controller.signal })) {
        await new Promise((resolve, reject) => {
          socket.send(frame({ op: 1, t: "#labels" }, event), (error) => error ? reject(error) : resolve());
        });
      }
    } catch (error) {
      if (controller.signal.aborted) return;
      const name = error instanceof FutureCursorError ? "FutureCursor" :
        error instanceof ConsumerTooSlowError ? "ConsumerTooSlow" : "InternalServerError";
      socket.send(frame({ op: -1 }, { error: name }));
      socket.close();
    }
  });
  const listening = once(server, "listening");
  server.listen(port, host);
  await listening;
  return {
    address: `http://${host}:${server.address().port}`,
    store,
    publish: (operations) => labeler.applyLabels(operations),
    checkpoint: () => store.db.exec("PRAGMA wal_checkpoint(TRUNCATE)"),
    close: async () => {
      const closed = once(server, "close");
      for (const socket of webSockets.clients) socket.terminate();
      webSockets.close();
      server.close();
      await closed;
      store.db.close();
    },
  };
}
