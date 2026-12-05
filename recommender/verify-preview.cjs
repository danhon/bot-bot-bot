const assert = require("node:assert/strict");
const { readFile } = require("node:fs/promises");
const path = require("node:path");
const { chromium, devices } = require(process.env.STARFLEET_PLAYWRIGHT_MODULE || "playwright");

const live = process.argv[2];
const preview = live || "https://starfleet-preview.example/";
const app = new URL(preview).origin;
const api = "https://public.api.bsky.app";
const did = "did:plc:fixture";
const now = "2026-08-31T12:00:00.000Z";
const recent = "2026-08-30T12:00:00.000Z";
const cutoff = "2026-02-28T12:00:00.000Z";
const beforeCutoff = "2026-02-28T11:59:59.999Z";
const profile = { handle: "visitor.example", displayName: "Visitor Test", did };
const restricted = { handle: "private.example", displayName: "Private Test", did: "did:plc:restricted",
  labels: [{ val: "!no-unauthenticated" }] };
const lookalike = { handle: "somebody.example", displayName: "Visitor Test", did: "did:plc:lookalike" };
const signalPost = (key, text, { createdAt = recent, indexedAt = createdAt, reply, ...post } = {}, row = {}) => ({
  ...row, post: { uri: "at://" + did + "/app.bsky.feed.post/" + key, author: profile, indexedAt,
    record: { $type: "app.bsky.feed.post", text, createdAt, reply }, ...post }
});

const term = (name, ...terms) => ({ name, terms });
const vacancies = ["STARFLEET VACANCY\n{{rank}} position for a {{role}} specializing in {{specialty}}.\nReport to {{posting}}."];
const fixtureCatalog = {
  families: [{
    id: "engineering",
    roles: [term("Engineer", "firmware"), term("Technician", "soldering", "repair", "antenna"),
      term("Inspector", "inspection"), term("Mechanic", "engine")],
    specialties: [term("Propulsion", "warp"), term("Radio Repair", "shortwave", "antenna"),
      term("Software Diagnostics", "firmware", "debugging"), term("Acoustics", "sonar")],
    vacancies
  }, {
    id: "arts",
    roles: ["Artist", "Curator", "Archivist", "Producer", "Musician", "Reporter", "Photographer"]
      .map(name => term(name, "watercolor")),
    specialties: [term("Arts Curation", "watercolor"), term("Performance", "theatre")],
    vacancies
  }],
  ranks: [
    { name: "Ensign", abbreviation: "Ens." },
    { name: "Lieutenant", abbreviation: "Lt." },
    { name: "Commander", abbreviation: "Cmdr." }
  ],
  postings: [
    { name: "Starbase 11", code: "sf-posting-starbase-11" },
    { name: "USS Enterprise (NCC-1701-D)", code: "sf-posting-uss-enterprise-ncc-1701-d" }
  ]
};

async function check(browser, mobile) {
  const page = await browser.newPage(mobile ? devices["Pixel 7"] : { viewport: { width: 1440, height: 960 } });
  if (!live) {
    await page.clock.install({ time: new Date(now) });
    await page.clock.setFixedTime(new Date(now));
  }
  if (!live && !mobile) {
    await page.context().grantPermissions(["clipboard-read", "clipboard-write"], { origin: app });
  }
  if (!live && mobile) {
    await page.addInitScript(() => Object.defineProperty(navigator, "clipboard", { value: undefined }));
  }

  const blueskyCalls = [];
  const apiStatuses = [];
  const failures = [];
  let scenario = "full";
  let releaseTimeout;
  page.on("pageerror", error => failures.push(error.message));
  page.on("response", response => {
    if (response.url().startsWith(api + "/")) apiStatuses.push(response.status());
  });
  await page.route("**/*", async route => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin === app) {
      if (live) return route.continue();
      const name = url.pathname === "/" ? "index.html" : path.basename(url.pathname);
      const types = { ".html": "text/html", ".css": "text/css", ".woff2": "font/woff2", ".js": "text/javascript" };
      const contentType = types[path.extname(name)] || "text/plain";
      const body = name === "catalog.js" && !process.env.STARFLEET_TEST_REAL_CATALOG
        ? "const CATALOG = " + JSON.stringify(fixtureCatalog) + ";"
        : await readFile(path.join(__dirname, "public", name)).catch(() => "");
      return route.fulfill({ contentType, body });
    }
    assert.equal(url.origin, api);
    assert.equal(req.method(), "GET");
    assert.equal(req.headers().authorization, undefined);
    assert.equal(req.headers().cookie, undefined);
    assert.equal(req.headers().referer, undefined);
    const endpoint = url.pathname.split(".").at(-1);
    blueskyCalls.push([endpoint, Object.fromEntries(url.searchParams)]);
    if (live) return route.continue();
    const cors = { "access-control-allow-origin": "*" };
    const send = json => route.fulfill({ json, headers: cors });
    if (endpoint === "searchActorsTypeahead") {
      assert.equal(url.searchParams.get("q"), "visitor");
      return send({ actors: [profile, restricted, lookalike] });
    }
    if (endpoint === "getProfile") {
      assert.equal(url.searchParams.get("actor"), scenario === "restricted" ? restricted.handle : did);
      return send(scenario === "restricted" ? restricted : profile);
    }
    assert.equal(endpoint, "getAuthorFeed");
    assert.equal(url.searchParams.get("actor"), did);
    assert.equal(url.searchParams.get("filter"), "posts_and_replies_only");
    assert.equal(url.searchParams.get("includePins"), "false");
    const cursor = url.searchParams.get("cursor");
    if (cursor === null) {
      return send({ cursor: "next/+?", feed: [
        signalPost("a", "I repaired a shortwave radio. SyntheticPrivacyCanary486"),
        ...Array.from({ length: 99 }, (_, index) => signalPost("neutral-" + index, "Fixture.")),
      ] });
    }
    if (cursor === "next/+?") {
      if (scenario === "rate-limit") return route.fulfill({
        status: 429, headers: { ...cors, "Retry-After": "1", "access-control-expose-headers": "Retry-After" }
      });
      if (scenario === "timeout") return new Promise(resolve => { releaseTimeout = resolve; });
      return send({ cursor: "third", feed: [
        signalPost("a", "Duplicate"),
        signalPost("b", "Soldering the antenna improved its signal.", { reply: { root: {}, parent: {} } }),
        signalPost("warn", "Watercolor.", { labels: [{ val: "!warn" }] }),
        signalPost("self-label", "Watercolor.", { record: {
          $type: "app.bsky.feed.post", text: "Watercolor.", createdAt: recent,
          labels: { $type: "com.atproto.label.defs#selfLabels", values: [{ val: "porn" }] }
        } }),
        signalPost("other-author", "Watercolor.", { author: lookalike }),
        signalPost("repost", "Watercolor.", {}, { reason: { $type: "app.bsky.feed.defs#reasonRepost" } }),
        signalPost("future", "Watercolor.", { createdAt: "2026-09-01T12:00:00Z", indexedAt: recent }),
        signalPost("backdated", "Watercolor.", { createdAt: "2024-01-01T00:00:00Z", indexedAt: recent })
      ] });
    }
    if (cursor === "third") {
      return send({ cursor: scenario === "repeat" ? "next/+?" : "boundary", feed: [
        signalPost("c", "I was debugging firmware.", { createdAt: cutoff }),
        signalPost("d", "Another shortwave antenna repair.", { createdAt: cutoff }),
        signalPost("e", "Watercolor.", { createdAt: beforeCutoff })
      ] });
    }
    if (cursor === "boundary") {
      return send({ cursor: "out-of-window", feed: [signalPost("older", "Watercolor.", { createdAt: beforeCutoff })] });
    }
    return send({ feed: [signalPost("oldest", "Watercolor.", { createdAt: beforeCutoff })] });
  });

  await page.goto(preview);
  assert.equal(await page.evaluate(async () => {
    const [font] = await document.fonts.load("700 48px Antonio");
    return font?.status;
  }), "loaded");
  const field = page.getByRole("combobox", { name: "Your Bluesky account" });
  const options = page.getByRole("option");
  const handle = live ? process.env.STARFLEET_TEST_HANDLE || "bsky.app" : "visitor.example";
  const query = live ? process.env.STARFLEET_TEST_QUERY || handle : "visitor";
  await field.fill(query, { timeout: 3000 });
  const match = options.filter({ has: page.getByText("@" + handle, { exact: true }) });
  await match.waitFor({ timeout: 10000 });
  const matchedIndex = (await options.locator(".handle").allTextContents()).indexOf("@" + handle);
  assert.ok(matchedIndex >= 0);
  if (!live) {
    assert.equal(await options.count(), 2);
    assert.match(await options.first().innerText(), /Visitor Test/);
    assert.deepEqual(blueskyCalls.map(([endpoint]) => endpoint), ["searchActorsTypeahead"]);
    await field.press("Escape");
    assert.equal(await options.count(), 0);
    await field.press("ArrowDown");
    await options.first().waitFor();
    await field.press("Escape");
    await field.fill("");
    await field.fill(query);
    await options.first().waitFor();
  }
  if (mobile) {
    await match.tap();
  } else {
    for (let n = 0; n <= matchedIndex; n++) await field.press("ArrowDown");
    await field.press("Enter");
  }
  assert.equal(await field.inputValue(), "@" + handle);
  assert.equal(await options.count(), 0);
  const feedCalls = () => blueskyCalls.filter(([endpoint]) => endpoint === "getAuthorFeed").map(([, params]) => params);
  assert.deepEqual(feedCalls(), []);
  const submit = page.getByRole("button", { name: "Use my public posts" });
  const progress = page.getByRole("progressbar", { name: "Finding Starfleet vacancies" });
  const jobs = page.getByRole("list", { name: "Job suggestions" }).getByRole("listitem");
  const titles = jobs.locator("h3");
  const resultStatus = page.locator("#result-status");
  async function waitForResults() {
    await titles.nth(4).waitFor({ timeout: live ? 60000 : 10000 }).catch(async error => {
      console.error(JSON.stringify({ failures, calls: blueskyCalls.map(([endpoint]) => endpoint), apiStatuses,
        lookup: await page.locator("#lookup-status").innerText(),
        result: await resultStatus.innerText(), resultTitles: await titles.count() }));
      throw error;
    });
  }

  if (!live) {
    await page.evaluate(() => {
      const status = document.getElementById("lookup-status");
      window.lookupMessages = [];
      new MutationObserver(() => window.lookupMessages.push(status.textContent))
        .observe(status, { childList: true });
    });
  }
  await submit.click();
  await waitForResults();
  const first = await titles.allTextContents();
  assert.equal(new Set(first).size, 5);
  const status = await resultStatus.innerText();
  if (!live) {
    assert.ok((await page.evaluate(() => window.lookupMessages)).some(message => /ranking vacancies/i.test(message)));
    assert.match(status, /103 eligible public posts and replies.*past six months/i);
    assert.deepEqual(feedCalls().map(call => [call.limit, call.cursor]), [
      ["100", undefined], ["100", "next/+?"], ["100", "third"], ["100", "boundary"]
    ]);
    if (!process.env.STARFLEET_TEST_REAL_CATALOG) {
      assert.equal(first[0], "Technician");
      assert.match(await jobs.nth(0).innerText(), /Radio Repair[\s\S]*Matched topics: (?:soldering|repair|antenna|shortwave)/);
      assert.match(await jobs.filter({ has: page.getByRole("heading", { name: "Engineer", exact: true }) }).innerText(),
        /Software Diagnostics[\s\S]*firmware/);
      assert.doesNotMatch((await jobs.allTextContents()).join(" "), /Matched topics: watercolor/i);
    }
  } else {
    assert.match(status, /[1-9]\d* eligible public posts and replies/);
    assert.ok(apiStatuses.length >= 3 && apiStatuses.every(code => code === 200));
  }

  const firstJob = jobs.first();
  const disclosure = firstJob.locator("summary");
  const notice = firstJob.locator(".vacancy-copy");
  assert.equal(await notice.isVisible(), false);
  if (mobile) await disclosure.tap();
  else await disclosure.press("Enter");
  await notice.waitFor({ state: "visible" });
  const text = await notice.innerText();
  const [rank, specialty, posting] = await firstJob.locator("dd").allTextContents();
  assert.ok([first[0], rank, specialty, posting].every(value => value && text.includes(value)), text);
  if (!live && !process.env.STARFLEET_TEST_REAL_CATALOG) {
    assert.ok(fixtureCatalog.ranks.some(value => value.name === rank), rank);
    assert.ok(fixtureCatalog.postings.some(value => value.name === posting), posting);
  }
  await disclosure.click();
  assert.equal(await notice.isVisible(), false);
  await disclosure.click();
  assert.equal(await notice.innerText(), text);

  const compose = new URL(await firstJob.getByRole("link", { name: "Share on Bluesky" }).getAttribute("href"));
  assert.equal(compose.origin + compose.pathname, "https://bsky.app/intent/compose");
  const draft = compose.searchParams.get("text");
  const shareUrl = new URL(draft.split("\n\n").at(-1));
  assert.equal(shareUrl.origin, app);
  assert.equal(shareUrl.search, "");
  const serverShare = new URL(preview).pathname.startsWith("/starfleetjobs/");
  if (serverShare) {
    assert.match(shareUrl.pathname, /^\/starfleetjobs\/v\/job\.v1\./);
    assert.equal(shareUrl.hash, "");
  } else {
    assert.match(shareUrl.hash, /^#job\.v1\./);
  }
  assert.ok([first[0], rank, specialty, posting].every(value => draft.includes(value)));
  assert.ok(Array.from(new Intl.Segmenter("en", { granularity: "grapheme" }).segment(draft)).length <= 300);
  assert.ok(!draft.includes(handle) && !draft.includes(did));
  if (!live) {
    await firstJob.getByRole("button", { name: "Copy share link" }).click();
    if (mobile) {
      const input = firstJob.getByRole("textbox", { name: "Vacancy share link" });
      await input.waitFor();
      assert.equal(await input.inputValue(), shareUrl.href);
    } else {
      await firstJob.getByText("Vacancy link copied.").waitFor();
      assert.equal(await page.evaluate(() => navigator.clipboard.readText()), shareUrl.href);
    }
  }

  const assignmentNames = () => jobs.evaluateAll(cards => cards.map(card =>
    [card.querySelector("h3").textContent, card.querySelectorAll("dd")[1].textContent].join(" / ")));
  const firstAssignments = await assignmentNames();
  const more = page.getByRole("button", { name: "Show five more" });
  await more.click();
  const second = await assignmentNames();
  assert.equal(second.length, 5);
  assert.equal(new Set([...firstAssignments, ...second]).size, 10);
  assert.ok(!(await page.content()).includes("SyntheticPrivacyCanary486"));
  assert.deepEqual(await page.evaluate(() => [localStorage.length, sessionStorage.length, document.cookie]), [0, 0, ""]);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));

  if (!live) {
    scenario = "timeout";
    const waiting = page.waitForRequest(request => new URL(request.url()).searchParams.get("cursor") === "next/+?");
    await submit.click();
    await waiting;
    await progress.waitFor({ state: "visible", timeout: 2000 });
    assert.equal(await progress.getAttribute("value"), null);
    assert.match(await page.locator("#lookup-status").innerText(), /scanning six months.*100 eligible posts and replies read/i);
    await page.clock.fastForward(13000);
    await waitForResults();
    await progress.waitFor({ state: "hidden" });
    releaseTimeout();
    assert.match(await resultStatus.innerText(), /partial scan.*too long.*100 eligible public posts and replies/i);
    for (const [state, expected, count] of [
      ["repeat", /partial scan.*repeated.*103 eligible public posts and replies/i, 3],
      ["rate-limit", /partial scan.*too many requests.*100 eligible public posts and replies/i, 2]
    ]) {
      const previous = feedCalls().length;
      scenario = state;
      await submit.click();
      await waitForResults();
      assert.match(await resultStatus.innerText(), expected);
      assert.equal(feedCalls().length - previous, count);
    }
    scenario = "restricted";
    await field.fill("@private.example");
    const beforeRestricted = feedCalls().length;
    await submit.click();
    await waitForResults();
    assert.match(await resultStatus.innerText(), /unavailable.*general suggestions/i);
    assert.equal(feedCalls().length, beforeRestricted);
    const previousCalls = blueskyCalls.length;
    await page.getByRole("button", { name: "Suggest jobs without posts" }).click();
    await waitForResults();
    assert.equal(blueskyCalls.length, previousCalls);
  }
  const callsBeforeShare = blueskyCalls.length;
  await page.goto(shareUrl.href);
  await page.reload();
  await page.getByRole("heading", { name: "Shared vacancy" }).waitFor();
  assert.equal(await jobs.count(), 1);
  assert.equal(await titles.first().innerText(), first[0]);
  assert.deepEqual(await jobs.first().locator("dd").allTextContents(), [rank, specialty, posting]);
  assert.equal(await jobs.first().locator(".vacancy-copy").innerText(), text);
  assert.equal(blueskyCalls.length, callsBeforeShare);

  if (serverShare) {
    const meta = property => page.locator('meta[property="' + property + '"]').getAttribute("content");
    assert.equal(await meta("og:title"), first[0] + " · Starfleet Jobs");
    assert.equal(await meta("og:description"), [rank, specialty, posting].join(" · "));
    assert.equal(await meta("og:url"), shareUrl.href);
    const imageUrl = await meta("og:image");
    assert.equal(imageUrl, shareUrl.href + "/card.png");
    const imageResponse = await page.request.get(imageUrl);
    assert.equal(imageResponse.status(), 200);
    assert.equal(imageResponse.headers()["content-type"], "image/png");
    const png = await imageResponse.body();
    assert.equal(png.readUInt32BE(16), 1200);
    assert.equal(png.readUInt32BE(20), 630);

    const code = shareUrl.pathname.split("/").at(-1);
    const legacy = new URL("/starfleetjobs/#" + code, app);
    await page.goto(legacy.href);
    assert.equal(await jobs.first().locator(".vacancy-copy").innerText(), text);
    assert.equal(await field.inputValue(), "");
    const invalid = await page.goto(new URL("/starfleetjobs/v/job.v1.unknown.1.1.1.1.1", app).href);
    assert.equal(invalid.status(), 404);
  } else {
    assert.equal(await field.inputValue(), "");
    shareUrl.hash = "job.v1.unknown.1.1.1.1.1";
    await page.goto(shareUrl.href);
    await page.getByText("This vacancy link is invalid", { exact: false }).waitFor();
  }
  assert.equal(await jobs.count(), 0);
  assert.equal(blueskyCalls.length, callsBeforeShare);

  assert.deepEqual(failures, []);
  console.log(JSON.stringify({ layout: mobile ? "mobile" : "desktop", status, apiStatuses, first: firstAssignments, second }));
  await page.close();
}

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.STARFLEET_CHROMIUM_PATH });
  try {
    await check(browser, false);
    await check(browser, true);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
