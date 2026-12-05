import { readFileSync } from "node:fs";
import { createServer } from "node:http";
import { runInNewContext } from "node:vm";
import { createOAuth } from "./client.mjs";
import { labelerAccess } from "./labeler.mjs";
import { pickerHandler } from "./service.mjs";
import { openState } from "./state.mjs";

const {
  PICKER_ORIGIN = "https://bots.experiments.verylittlegravitas.com",
  PICKER_STATE = "/data/picker.sqlite3",
  LABELER_ORIGIN = "https://labeler.bsky.verylittlegravitas.com",
  LABELER_SOCKET = "/run/starfleet-labeler/write.sock",
} = process.env;
if (new URL(PICKER_ORIGIN).origin !== PICKER_ORIGIN || !PICKER_ORIGIN.startsWith("https://")) {
  throw new Error("PICKER_ORIGIN must be an HTTPS origin");
}
if (new URL(LABELER_ORIGIN).origin !== LABELER_ORIGIN || !LABELER_ORIGIN.startsWith("https://")) {
  throw new Error("LABELER_ORIGIN must be an HTTPS origin");
}
process.umask(0o077);
const state = openState(PICKER_STATE);
const oauth = await createOAuth(PICKER_ORIGIN, state);
const catalog = readFileSync(new URL("../public/labels/catalog.js", import.meta.url), "utf8");
const choices = runInNewContext(catalog + "\nSTARFLEET_LABEL_CHOICES", {}, { timeout: 1000 });
const codes = groups => new Set(groups.flatMap(([, options]) => options.map(([code]) => code)));
const approved = { job: codes(choices.jobs), posting: codes(choices.postings) };
const handler = pickerHandler({ origin: PICKER_ORIGIN, oauth, state, approved,
  labeler: labelerAccess({ origin: LABELER_ORIGIN, socketPath: LABELER_SOCKET }),
});
const server = createServer({ requestTimeout: 10_000 }, (request, response) => {
  handler(request, response).catch(() => {
    console.error("Picker request failed");
    if (!response.headersSent) response.writeHead(500, { "Content-Type": "application/json", "Cache-Control": "no-store" });
    response.end('{"error":"Unavailable"}');
  });
});
server.listen(3001, "0.0.0.0");
process.once("SIGTERM", () => server.close(() => state.close()));
