const assert = require("node:assert/strict");
const { readFile, writeFile } = require("node:fs/promises");
const { join } = require("node:path");
const { chromium } = require("playwright");

const width = 1080;
const height = 1350;
const series = "STARFLEET JOBS";

function escapeHTML(text) {
  return text.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
}

function noticeHTML({ notice, role, station }, css) {
  const paragraphs = notice.split("\n\n");
  assert.equal(paragraphs.length, 5, "Expected the five paragraphs of a priority transmission");
  const [headline, posting, requirements, contact, tags] = paragraphs.map(escapeHTML);
  const stationAndRole = escapeHTML(station + ": " + role);
  assert(posting.endsWith(stationAndRole), "Expected a posting, duty station, and role");
  const reason = posting.slice(0, -stationAndRole.length);
  const postingMarkup = reason + '<b class="posting-place">' + escapeHTML(station) +
    ':</b><span class="role"> ' + escapeHTML(role) + '</span>';
  const requirementsMarkup = requirements.replace(/^([^:]+:)/u, "<b>$1</b>");
  const contactMarkup = contact.replace(/(with code )([^ ]+)/u, '$1<b class="code">$2</b>');

  return `<!doctype html>
<html lang="en">
<meta charset="utf-8">
<title>Starfleet Jobs priority transmission</title>
<style>${css}</style>
<body>
<article class="notice">
  <div class="elbow" aria-hidden="true"></div>
  <div class="top-rail" aria-hidden="true"><span></span><span></span><span></span></div>
  <header>
    <p class="series">${series}</p>
    <h1 data-source>${headline}</h1>
  </header>
  <div class="side side--posting" aria-hidden="true"></div>
  <p class="panel posting" data-source>${postingMarkup}</p>
  <div class="side side--requirements" aria-hidden="true"></div>
  <p class="panel requirements" data-source>${requirementsMarkup}</p>
  <div class="side side--contact" aria-hidden="true"></div>
  <p class="panel contact" data-source>${contactMarkup}</p>
  <div class="side side--tags" aria-hidden="true"></div>
  <p class="panel tags" data-source>${tags}</p>
  <div class="bottom-rail" aria-hidden="true"><span></span><span></span><span></span></div>
</article>
</body>
</html>`;
}

async function renderCard(page, card, stylesheet) {
  const html = noticeHTML(card, stylesheet);
  await page.setContent(html);
  await page.evaluate(() => document.fonts.ready);
  assert(await page.evaluate(() => document.fonts.check("700 78px Antonio")), "The display font failed to load");
  const display = await page.evaluate(() => {
    const rows = Array.from(document.querySelectorAll("[data-source]"));
    const overflow = (element) => {
      const bounds = element.tagName === "H1" ? element.parentElement : element;
      const box = bounds.getBoundingClientRect();
      const range = document.createRange();
      range.selectNodeContents(element);
      return Array.from(range.getClientRects()).some(rect =>
        rect.right > box.right || rect.left < box.left ||
        rect.bottom > box.bottom || rect.top < box.top
      );
    };
    return {
      transcript: rows.map(row => row.textContent).join("\n\n"),
      overflow: rows.filter(overflow).map(row => row.className),
      exactViewport: document.documentElement.scrollWidth === innerWidth &&
        document.documentElement.scrollHeight === innerHeight,
    };
  });
  assert.equal(display.transcript, card.notice, "Rendered wording must match the generated notice");
  if (display.overflow.length || !display.exactViewport) return null;

  const image = await page.screenshot({ type: "png", animations: "disabled" });
  if (image.byteLength > 1_000_000) return null;
  assert.equal(image.readUInt32BE(16), width);
  assert.equal(image.readUInt32BE(20), height);

  return image;
}

async function render() {
  const [candidatePath, directory] = process.argv.slice(2);
  const [data, css, font] = await Promise.all([
    readFile(candidatePath, "utf8"),
    readFile(join(__dirname, "notice.css"), "utf8"),
    readFile(join(__dirname, "antonio-700.woff2")),
  ]);
  const candidates = JSON.parse(data);
  const stylesheet = css.replace("__ANTONIO_WOFF2__", "data:font/woff2;base64," + font.toString("base64"));
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width, height }, deviceScaleFactor: 1, offline: true });
    const picks = [];
    const seenJobs = new Set();
    const seenStations = new Set();
    for (const [index, candidate] of candidates.entries()) {
      if (seenJobs.has(candidate.job) || seenStations.has(candidate.station)) continue;
      const image = await renderCard(page, candidate, stylesheet);
      if (!image) continue;
      seenJobs.add(candidate.job);
      seenStations.add(candidate.station);
      picks.push(index);
      await writeFile(join(directory, `${picks.length}.png`), image);
      if (picks.length === 4) break;
    }
    assert.equal(picks.length, 4, "Fewer than four distinct LCARS notices fit on a card");
    await writeFile(join(directory, "picks.json"), JSON.stringify(picks));
  } finally {
    await browser.close();
  }
}

render().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
