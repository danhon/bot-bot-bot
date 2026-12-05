const assert = require("node:assert/strict");
const { readFile } = require("node:fs/promises");
const { join, extname } = require("node:path");
const { runInNewContext } = require("node:vm");
const { chromium, devices } = require(process.env.STARFLEET_PLAYWRIGHT_MODULE || "playwright");

const live = process.argv[2];
const base = new URL(live || "https://starfleet-picker.example/starfleetjobs/labels/");
const prefix = "/starfleetjobs/";
const appview = "https://public.api.bsky.app";
const labeledAppView = "https://api.bsky.app";
const starfleetLabeler = "did:plc:cdoit3uhk7o3arr2e63u7np4";
const avatar = "https://cdn.bsky.app/img/avatar/plain/did:plc:fixture/avatar@jpeg";
const account = { did: "did:plc:fixture", handle: "example-crew.bsky.social", displayName: "Example Crew", avatar };
const cors = { "access-control-allow-origin": "*" };
const testAssets = join(__dirname, "public");

async function verify(browser, mobile, choices) {
  const page = await browser.newPage(mobile ? devices["Pixel 7"] : { viewport: { width: 1440, height: 900 } });
  if (mobile) await page.addInitScript(() => { AbortSignal.timeout = undefined; });
  const [job] = choices.jobs[0][1];
  const [posting] = choices.postings[0][1];
  const errors = [];
  const writes = [];
  const active = { job: null, posting: null };
  let signedIn = false;
  let failLabelsOnce = true;
  page.on("pageerror", error => errors.push(error.message));

  await page.route("**/*", async route => {
    const request = route.request();
    const url = new URL(request.url());
    const json = body => route.fulfill({ json: body });
    if (url.origin === labeledAppView) {
      assert.equal(request.method(), "GET");
      assert.equal(request.headers().cookie, undefined);
      assert.equal(request.headers()["atproto-accept-labelers"], starfleetLabeler);
      assert.equal(url.pathname, "/xrpc/app.bsky.actor.getProfile");
      assert.equal(url.searchParams.get("actor"), account.did);
      return route.fulfill({ headers: cors, json: { ...account, labels: [
        { src: starfleetLabeler, uri: account.did, val: job[0] },
        { src: starfleetLabeler, uri: account.did, val: posting[0] },
        { src: starfleetLabeler, uri: account.did, val: choices.jobs[0][1][1][0], neg: true },
        { src: "did:plc:other", uri: account.did, val: "bot" },
      ] } });
    }
    if (url.origin === appview) {
      assert.equal(request.method(), "GET");
      assert.equal(request.headers().cookie, undefined);
      if (url.pathname.endsWith("searchActorsTypeahead")) {
        return route.fulfill({ json: { actors: [account, { ...account, did: "did:plc:blocked", labels: [{ val: "!warn" }] }] }, headers: cors });
      }
      assert.equal(url.searchParams.get("actor"), account.did);
      return route.fulfill({ json: account, headers: cors });
    }
    if (url.href === avatar) return route.fulfill({ contentType: "image/svg+xml",
      body: '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32"><rect width="32" height="32" fill="#a8c8e8"/></svg>' });
    if (url.origin !== base.origin) throw new Error(`Unexpected network destination ${url.origin}`);
    const endpoint = url.pathname.split("/").at(-1);
    if (url.pathname.includes("/auth/")) {
      if (endpoint === "start") {
        assert.deepEqual(request.postDataJSON(), { handle: account.handle });
        signedIn = true;
        return json({ url: base.href });
      }
      if (endpoint === "session") {
        if (request.method() === "DELETE") signedIn = false;
        if (signedIn && failLabelsOnce) {
          failLabelsOnce = false;
          return route.fulfill({ status: 503, json: { signedIn, ...account, error: "LabelerUnavailable" } });
        }
        return json(signedIn ? { signedIn, ...account, labels: active } : { signedIn });
      }
      assert(signedIn);
      assert.equal(request.method(), "PUT");
      const { did, expected, value } = request.postDataJSON();
      assert.equal(did, account.did);
      assert.equal(expected, active[endpoint]);
      writes.push([endpoint, value]);
      active[endpoint] = value;
      return json({ value });
    }
    if (live) return route.continue();
    const asset = url.pathname.slice(prefix.length) + (url.pathname.endsWith("/") ? "index.html" : "");
    const types = { ".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".woff2": "font/woff2" };
    const contentType = types[extname(asset)] ?? "text/plain";
    return route.fulfill({ contentType, body: await readFile(join(testAssets, asset)) });
  });

  try {
    await page.goto(base.href);
    const subscribe = page.getByRole("link", { name: "Subscribe in Bluesky" });
    assert.equal(await subscribe.count(), 1, "Expected a visible subscription shortcut");
    assert(await subscribe.isVisible());
    assert.equal(await subscribe.getAttribute("href"), "https://bsky.app/profile/labeler.verylittlegravitas.com");
    const guide = page.getByRole("region", { name: "Look up Starfleet labels" });
    assert.match(await guide.textContent(), /Subscribe to Labeler[\s\S]+Show badge[\s\S]+Labels on your account[\s\S]+other people’s labels/);
    await page.getByRole("link", { name: "Look up labels" }).click();
    const lookup = guide.getByRole("combobox", { name: "Find a Bluesky account" });
    await lookup.fill("Example Cre");
    await guide.getByRole("option", { name: /Example Crew/ }).click();
    await guide.getByRole("button", { name: "View labels" }).click();
    const publicLabels = guide.getByRole("list", { name: "Public Starfleet labels" });
    await publicLabels.getByText(job[2], { exact: true }).waitFor();
    assert.deepEqual(await publicLabels.locator("li").allTextContents(), [job[2], posting[2]]);
    const publicProfile = guide.getByRole("link", { name: "Open profile in Bluesky" });
    assert.equal(await publicProfile.getAttribute("href"), "https://bsky.app/profile/" + account.did);
    assert.equal(signedIn, false);
    const compose = page.locator('a[href*="bsky.app/intent/compose"]');
    assert.equal(await compose.count(), 1);
    assert.equal(new URL(await compose.getAttribute("href")).searchParams.get("text"),
      "@joinstarfleet.bsky.social random job");
    const field = page.getByRole("combobox", { name: "Bluesky account", exact: true });
    await field.fill("Example Cre");
    const listbox = page.getByRole("listbox", { name: "Bluesky account matches" });
    const option = listbox.getByRole("option");
    await option.waitFor();
    assert.equal(await option.count(), 1);
    assert.equal(await option.locator("img").getAttribute("src"), avatar);
    assert(await option.locator("img").evaluate(image => image.decode().then(() => image.naturalWidth > 0)));
    assert.match(await option.textContent(), /Example Crew@example-crew\.bsky\.social/);
    if (mobile) await option.tap();
    else {
      await field.press("ArrowDown");
      assert.equal(await field.getAttribute("aria-activedescendant"), await option.getAttribute("id"));
      await field.press("Enter");
    }
    assert.equal(await field.inputValue(), "@" + account.handle);
    assert(await listbox.isHidden());
    const [jobCode, jobName, jobBadge] = job;
    const [postingCode, postingName, postingBadge] = posting;
    const jobSelect = page.getByLabel("Job", { exact: true });
    const postingSelect = page.getByLabel("Posting", { exact: true });
    assert.equal(await jobSelect.locator("option").count(), 48);
    assert.equal(await postingSelect.locator("option").count(), 48);
    assert.equal(await jobSelect.locator(`option[value="${jobCode}"]`).textContent(), jobName);
    assert.equal(await postingSelect.locator(`option[value="${postingCode}"]`).textContent(), postingName);
    await jobSelect.selectOption(jobCode);
    await postingSelect.selectOption(postingCode);
    const draft = page.getByRole("list", { name: "Preview labels" });
    const saved = page.getByRole("list", { name: "Saved labels" });
    assert.deepEqual(await draft.locator("li").allTextContents(), [jobBadge, postingBadge]);
    assert(await saved.isHidden());
    await page.getByRole("button", { name: "Sign in with Bluesky" }).click();
    await page.getByText("Could not load your labels.", { exact: false }).waitFor();
    await page.reload();
    const saveJob = page.getByRole("button", { name: "Save Job" });
    await saveJob.waitFor();
    const ownProfile = page.getByRole("link", { name: "Open your profile in Bluesky" });
    assert.equal(await ownProfile.getAttribute("href"), "https://bsky.app/profile/" + account.did);
    assert.deepEqual(await draft.locator("li").allTextContents(), [jobBadge, postingBadge]);
    await page.getByText(account.displayName, { exact: true }).waitFor();
    await Promise.all([
      page.waitForResponse(response => new URL(response.url()).pathname.endsWith("app.bsky.actor.getProfile")),
      page.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }))),
    ]);
    assert.deepEqual(await draft.locator("li").allTextContents(), [jobBadge, postingBadge]);
    assert.equal(writes.length, 0);
    await saveJob.click();
    await saved.getByText(jobBadge, { exact: true }).waitFor();
    assert.deepEqual(await saved.locator("li").allTextContents(), [jobBadge]);
    await page.getByRole("button", { name: "Save Posting" }).click();
    await saved.getByText(postingBadge, { exact: true }).waitFor();
    assert(await draft.isHidden());
    await page.getByRole("button", { name: "Clear Job", exact: true }).click();
    await saved.getByText(jobBadge, { exact: true }).waitFor({ state: "hidden" });
    assert.deepEqual(await saved.locator("li").allTextContents(), [postingBadge]);
    assert.deepEqual(writes, [["job", jobCode], ["posting", postingCode], ["job", null]]);
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    assert.deepEqual(errors, []);
    console.log(`${mobile ? "mobile" : "desktop"}: subscription shortcut, public lookup, avatar search, saving and clearing`);
  } finally {
    await page.close();
  }
}

(async () => {
  const catalog = await readFile(join(testAssets, "labels", "catalog.js"), "utf8");
  const choices = runInNewContext(catalog + "\nSTARFLEET_LABEL_CHOICES", {});
  const browser = await chromium.launch();
  try {
    for (const mobile of [false, true]) await verify(browser, mobile, choices);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
