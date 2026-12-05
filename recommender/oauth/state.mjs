import { createHash, generateKeyPairSync, randomBytes } from "node:crypto";
import { DatabaseSync } from "node:sqlite";

export const FLOW_SECONDS = 600;
export const SESSION_SECONDS = 28_800;
export const secret = () => randomBytes(32).toString("base64url");
export const digest = value => createHash("sha256").update(value).digest("hex");

export function openState(path, { now = Date.now } = {}) {
  const db = new DatabaseSync(path);
  db.exec(`
    PRAGMA journal_mode = WAL;
    PRAGMA secure_delete = ON;
    CREATE TABLE IF NOT EXISTS client_key (id INTEGER PRIMARY KEY CHECK (id = 1), jwk TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS flows (key TEXT PRIMARY KEY, data TEXT NOT NULL, expires INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS sessions (key TEXT PRIMARY KEY, data TEXT NOT NULL, expires INTEGER NOT NULL);
  `);

  function expiring(table, seconds) {
    const set = db.prepare(`INSERT INTO ${table} VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET data = excluded.data, expires = excluded.expires`);
    const get = db.prepare(`SELECT data FROM ${table} WHERE key = ? AND expires > ?`);
    const del = db.prepare(`DELETE FROM ${table} WHERE key = ?`);
    const prune = db.prepare(`DELETE FROM ${table} WHERE expires <= ?`);
    return {
      set(key, data) {
        const time = now();
        prune.run(time);
        set.run(digest(key), JSON.stringify(data), time + seconds * 1000);
      },
      get(key) {
        const record = get.get(digest(key), now());
        return record ? JSON.parse(record.data) : undefined;
      },
      del(key) { del.run(digest(key)); },
      prune() { prune.run(now()); },
    };
  }

  const getKey = db.prepare("SELECT jwk FROM client_key WHERE id = 1");
  if (!getKey.get()) {
    const key = generateKeyPairSync("ec", { namedCurve: "P-256" }).privateKey.export({ format: "jwk" });
    db.prepare("INSERT OR IGNORE INTO client_key VALUES (1, ?)")
      .run(JSON.stringify({ ...key, kid: secret(), alg: "ES256" }));
  }
  const flows = expiring("flows", FLOW_SECONDS);
  const sessions = expiring("sessions", SESSION_SECONDS);
  const sweep = setInterval(() => { flows.prune(); sessions.prune(); }, 5 * 60 * 1000).unref();
  return {
    key: JSON.parse(getKey.get().jwk),
    flows, sessions,
    close() { clearInterval(sweep); db.close(); },
  };
}
