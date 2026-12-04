"use strict";

const { readFileSync } = require("node:fs");
const { createServer } = require("node:http");
const { join } = require("node:path");
const { runInNewContext } = require("node:vm");
const vacancyShare = require("../public/share-code.js");
const { WIDTH, HEIGHT, renderCard } = require("./card.cjs");

const health = JSON.stringify({ status: "ok", build_sha: process.env.GIT_SHA, build_time: process.env.BUILD_TIME });
const SITE_URL = "https://bots.experiments.verylittlegravitas.com/starfleetjobs/";
const VACANCY_PATH = /^\/starfleetjobs\/v\/(job\.v1\.[a-z0-9.-]{1,93})(\/card\.png)?$/;
const catalogFile = join(__dirname, "../public/catalog.js");
// The published catalog is a generated, trusted build input. The URL is decoded separately.
const catalog = runInNewContext(readFileSync(catalogFile, "utf8") + "\nCATALOG", {}, { filename: catalogFile, timeout: 1000 });

function escapeHtml(value) {
  const entities = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  return value.replace(/[&<>"']/g, character => entities[character]);
}

function renderPage(code, assignment) {
  const { role, rank, specialty, posting } = assignment;
  const url = SITE_URL + "v/" + code;
  const title = escapeHtml(role + " · Starfleet Jobs");
  const description = escapeHtml(`${rank} · ${specialty} · ${posting}`);
  const alt = escapeHtml(`LCARS vacancy card. Role: ${role}. Rank: ${rank}. Specialty: ${specialty}. Posting: ${posting}.`);
  const fields = [["Rank", rank], ["Specialty", specialty], ["Posting", posting]]
    .map(([label, value]) => `<div><dt>${label}</dt><dd>${escapeHtml(value)}</dd></div>`).join("\n");
  return `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="referrer" content="no-referrer">
  <meta name="robots" content="noindex">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'self'; font-src 'self'; base-uri 'none'; form-action 'none'">
  <title>${title}</title>
  <link rel="canonical" href="${url}">
  <link rel="stylesheet" href="/starfleetjobs/styles.css">
  <meta name="description" content="${description}">
  <meta property="og:type" content="website">
  <meta property="og:title" content="${title}">
  <meta property="og:description" content="${description}">
  <meta property="og:url" content="${url}">
  <meta property="og:image" content="${url}/card.png">
  <meta property="og:image:type" content="image/png">
  <meta property="og:image:width" content="${WIDTH}">
  <meta property="og:image:height" content="${HEIGHT}">
  <meta property="og:image:alt" content="${alt}">
  <meta name="twitter:card" content="summary_large_image">
  <meta name="twitter:image:alt" content="${alt}">
</head>
<body>
  <main>
    <header class="intro">
      <div class="intro-copy">
        <h1>Starfleet Jobs</h1>
        <p>Find your fictional Starfleet assignment.</p>
      </div>
    </header>
    <section id="results" class="panel results" aria-labelledby="result-title">
      <h2 id="result-title">Shared vacancy</h2>
      <ol id="jobs" aria-label="Job suggestions">
        <li>
          <h3>${escapeHtml(role)}</h3>
          <dl class="assignment">${fields}</dl>
          <details open>
            <summary>Read full vacancy</summary>
            <div class="vacancy-copy">${escapeHtml(vacancyShare.notice(assignment))}</div>
          </details>
        </li>
      </ol>
      <div class="actions"><a class="compose-link" href="/starfleetjobs/">Find your own assignment</a></div>
    </section>
  </main>
</body>
</html>\n`;
}

function respond(response, status, type, body, cache = "no-store") {
  response.writeHead(status, {
    "Content-Type": type,
    "Content-Length": Buffer.byteLength(body),
    "Cache-Control": cache,
    "X-Content-Type-Options": "nosniff",
  });
  response.end(body);
}

function handle(request, response) {
  const path = request.url.split("?", 1)[0];
  if (request.method !== "GET" && request.method !== "HEAD") {
    response.setHeader("Allow", "GET, HEAD");
    return respond(response, 405, "text/plain; charset=utf-8", "Method not allowed.\n");
  }
  if (path === "/healthz") return respond(response, 200, "application/json", health + "\n");

  const match = VACANCY_PATH.exec(path);
  const assignment = match && vacancyShare.decode(match[1], catalog);
  if (!assignment) return respond(response, 404, "text/plain; charset=utf-8", "This vacancy is unavailable.\n");
  if (match[2]) {
    return respond(response, 200, "image/png", renderCard(assignment), "public, max-age=3600");
  }
  return respond(response, 200, "text/html; charset=utf-8", renderPage(match[1], assignment), "public, max-age=300");
}

const server = createServer((request, response) => {
  try {
    handle(request, response);
  } catch (error) {
    console.error("Vacancy preview failed:", error.message);
    respond(response, 500, "text/plain; charset=utf-8", "Vacancy preview unavailable.\n");
  }
});
server.listen(3000, "0.0.0.0");
process.on("SIGTERM", () => server.close());
