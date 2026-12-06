/* Run with Playwright installed, or set BOT_CONSOLE_PLAYWRIGHT_MODULE. */
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { chromium } = require(process.env.BOT_CONSOLE_PLAYWRIGHT_MODULE || "playwright");

const jobs = {id:"jobs",handle:"jobs.example",did:"did:plc:jobs",name:"Starfleet Jobs",avatar:"",status:"connected",generation:4,available:true};
const designs = {id:"designs",handle:"designs.example",did:"did:plc:designs",name:"Trek Grand Designs",avatar:"",status:"connected",generation:8,available:true};
const mention = {uri:"at://did:plc:reader/app.bsky.feed.post/reply",cid:"reply",text:"How do I apply?",createdAt:"2026-12-05T18:10:00Z",url:"https://bsky.app/profile/reader.example/post/reply",author:{did:"did:plc:reader",handle:"reader.example",name:"Reader",avatar:""}};
const fixturePng = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jJD8AAAAASUVORK5CYII=", "base64");
const origin = "https://console.example.test";
const aliasOrigin = "https://console-alias.example.test";
const serverOnlyId = "379d7d14-4cdb-4e53-a4d0-068c9f139b20";
const concurrentId = "7ad6eaf1-b412-41eb-8a58-7c0b4e509a41";

(async () => {
  const browser = await chromium.launch();
  try {
    const context = await browser.newContext({viewport:{width:390,height:900}});
    const page = await context.newPage();
    const errors = [];
    const sends = [];
    const resolutions = [];
    const heldRequests = new Map();
    const accounts = {jobs:{...jobs,pendingSends:[]},designs:{...designs,pendingSends:[]}};
    let aliasAccountReads = 0;
    let expireDesigns = false;
    let changeDesigns = false;
    let holdDesignSend = null;
    let rejectDesignSend = false;
    let rejectResolution = false;
    page.on("pageerror", err => errors.push(err.message));
    await page.context().route("**/*", async route => {
      const request = route.request();
      const url = new URL(request.url());
      assert([origin,aliasOrigin].includes(url.origin));
      const match = url.pathname.match(/^\/api\/accounts\/([^/]+)\/(.+)$/);
      const json = (body, status = 200) => route.fulfill({json:body,status});
      if (url.pathname === "/api/accounts") {
        if (url.origin === aliasOrigin) aliasAccountReads++;
        return json({accounts:Object.values(accounts)});
      }
      if (match) {
        const [,id,action] = match;
        const account = accounts[id];
        assert(account);
        if (["posts","mentions","thread"].includes(action)) {
          assert.equal(url.searchParams.get("did"),account.did,"Reads must identify the displayed account");
          assert.equal(url.searchParams.get("generation"),String(account.generation));
        }
        if (action === "posts" || action === "mentions") {
          if (id === designs.id && expireDesigns) {
            expireDesigns = false;
            account.status = "expired";
            account.generation++;
            return json({error:"expired",message:"The session expired."},401);
          }
          if (id === designs.id && changeDesigns) {
            changeDesigns = false;
            account.generation++;
            return json({error:"account-changed",message:"That activity read used an older account state."},409);
          }
          return json({posts: action === "mentions" && id === jobs.id ? [mention] : []});
        }
        if (action === "history") {
          assert.equal(url.searchParams.get("did"), account.did);
          const kind = url.searchParams.get("kind");
          const cursor = url.searchParams.get("cursor");
          const old = cursor === "older_page";
          return json({
            enrolled: id === jobs.id,
            lastSyncAt: "2026-12-05T18:10:00Z",
            nextCursor: id === jobs.id && !old ? "older_page" : null,
            events: id !== jobs.id ? [] : [{
              kind: kind === "all" ? "mention" : kind,
              direction: "received", actor: {...mention.author, handle: old ? "older.example" : "reader.example"},
              occurredAt: old ? "2026-12-02T18:10:00Z" : "2026-12-03T18:10:00Z",
              postUri: mention.uri, text: null,
            }],
          });
        }
        if (action === "thread") {
          assert.equal(url.searchParams.get("uri"),mention.uri);
          const root = {...mention,uri:"at://did:plc:reader/app.bsky.feed.post/root",text:"Looking at a new career."};
          return json({posts:[root,mention],selected:mention.uri});
        }
        assert.equal(request.headers()["x-bot-console"],"1");
        assert.equal(request.headers().origin,url.origin);
        if (action === "disconnect" || action === "connect") {
          assert.deepEqual(request.postDataJSON(), {did:account.did,generation:account.generation});
          account.status = action === "disconnect" ? "disconnected" : "connected";
          account.generation++;
          return json({account});
        }
        if (action === "resolve-send") {
          const {did,requestId} = request.postDataJSON();
          assert.equal(did,account.did);
          assert(account.pendingSends.includes(requestId) || sends.some(send=>send.id === id && send.body.requestId === requestId));
          resolutions.push({id,did,requestId});
          if (rejectResolution) {
            rejectResolution = false;
            return json({error:"unavailable",message:"The send record is temporarily unavailable."},503);
          }
          account.pendingSends = account.pendingSends.filter(pendingId=>pendingId !== requestId);
          const held = heldRequests.get(requestId);
          if (held) {
            held.resolving();
            await held.release;
            return json({state:"confirmed",receipt:{uri:"at://did:plc:designs/app.bsky.feed.post/sent",url:"https://bsky.app/profile/designs.example/post/sent",account:account.handle}});
          }
          return json({state:"unknown"});
        }
        assert.equal(action,"send");
        sends.push({id,body:request.postDataJSON()});
        if (account.pendingSends.length) {
          return json({error:"pending-send",message:"Resolve the earlier send before posting.",pendingSends:account.pendingSends},409);
        }
        if (id === designs.id && holdDesignSend) {
          const hold = holdDesignSend;
          holdDesignSend = null;
          heldRequests.set(sends.at(-1).body.requestId,hold);
          hold.started();
          await hold.release;
          return route.abort().catch(() => {});
        }
        if (id === designs.id && rejectDesignSend) {
          rejectDesignSend = false;
          return json({error:"invalid",message:"Draft rejected before sending."},400);
        }
        if (id === designs.id) return json({error:"ambiguous",message:"Send unconfirmed"},502);
        return json({uri:"at://did:plc:jobs/app.bsky.feed.post/sent",url:"https://bsky.app/profile/jobs.example/post/sent",account:account.handle});
      }
      const assets = {"/":["index.html","text/html"],"/app.js":["app.js","text/javascript"],"/styles.css":["styles.css","text/css"]};
      const asset = assets[url.pathname];
      if (!asset) return route.fulfill({status:404,body:"Not found"});
      try {
        return route.fulfill({
          body:await fs.readFile(path.join(__dirname,"static",asset[0])),
          contentType:asset[1],
          headers: {
            "content-security-policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src blob: https://cdn.bsky.app",
            "referrer-policy": "same-origin",
          },
        });
      } catch (error) {
        if (error.code !== "ENOENT") throw error;
        return route.fulfill({status:404,body:"Missing frontend asset"});
      }
    });
    await page.goto(origin);
    const jobsSwitch = page.getByRole("button",{name:/Starfleet Jobs/});
    const designsSwitch = page.getByRole("button",{name:/Trek Grand Designs/});
    await jobsSwitch.waitFor({timeout:3000});
    const historyTab = page.getByRole("button", {name:"History", exact:true});
    await historyTab.click();
    await page.getByText("Mentioned this bot", {exact:true}).waitFor();
    await page.getByLabel("Saved activity").selectOption("like");
    await page.getByText("Liked a post", {exact:true}).waitFor();
    await page.getByRole("button", {name:"Load older activity"}).click();
    await page.getByText("@older.example", {exact:true}).waitFor();
    assert.equal(await page.getByText("Liked a post",{exact:true}).count(), 2);
    await page.getByRole("button", {name:"Open liked post"}).last().click();
    await page.getByText("How do I apply?", {exact:true}).waitFor();
    await page.getByRole("button", {name:"Close thread"}).click();
    assert.equal(await page.getByRole("button", {name:"Open liked post"}).last()
      .evaluate(node => node === document.activeElement), true);
    await designsSwitch.click();
    await historyTab.click();
    await page.getByText("This account has no Sonde history.", {exact:true}).waitFor();
    assert.equal(await page.getByText("@older.example", {exact:true}).count(), 0);
    await jobsSwitch.click();
    await page.getByRole("button",{name:"Mentions",exact:true}).click();
    await page.getByRole("button",{name:/How do I apply/}).click();
    await page.getByRole("button",{name:"Reply as @jobs.example",exact:true}).last().click();
    await page.getByRole("textbox",{name:"Post text"}).fill("Test reply from the Jobs bot.");
    await designsSwitch.click();
    assert.equal(await page.getByRole("textbox",{name:"Post text"}).inputValue(),"");
    await page.getByRole("textbox",{name:"Post text"}).fill("Designs draft");
    await jobsSwitch.click();
    assert.equal(await page.getByRole("textbox",{name:"Post text"}).inputValue(),"Test reply from the Jobs bot.");
    await page.getByLabel("Attach images").setInputFiles({name:"large.png",mimeType:"image/png",buffer:Buffer.alloc(1_000_001)});
    await page.getByText("Choose JPEG, PNG or WebP images up to 1 MB each.", {exact:true}).waitFor();
    assert.equal(await page.getByRole("textbox",{name:/Alt text for image/}).count(),0);
    await page.getByLabel("Attach images").setInputFiles([
      {name:"one.png",mimeType:"image/png",buffer:fixturePng},
      {name:"two.png",mimeType:"image/png",buffer:fixturePng},
    ]);
    const reply = page.getByRole("button",{name:"Send reply as @jobs.example"});
    assert(await reply.isDisabled());
    await page.getByRole("textbox",{name:/Alt text for image 1/}).fill("First card");
    assert(await reply.isDisabled());
    await page.getByRole("textbox",{name:/Alt text for image 2/}).fill("a".repeat(1001));
    assert(await reply.isDisabled());
    await page.getByRole("textbox",{name:/Alt text for image 2/}).fill("Second card");
    await reply.click();
    await page.getByRole("link",{name:"View on Bluesky"}).waitFor();
    assert.equal(sends[0].id,jobs.id);
    assert.deepEqual({...sends[0].body,requestId:"uuid"},{did:jobs.did,generation:4,requestId:"uuid",
      text:"Test reply from the Jobs bot.",replyTo:mention.uri,images:["First card","Second card"].map(alt=>({data:fixturePng.toString("base64"),alt}))});
    assert.match(sends[0].body.requestId,/^[a-f0-9-]{36}$/);
    await designsSwitch.click();
    assert.equal(await page.getByRole("textbox",{name:"Post text"}).inputValue(),"Designs draft");
    await page.getByRole("button",{name:"Send post as @designs.example"}).click();
    await page.getByText("Check recent posts before sending again.",{exact:false}).waitFor();
    assert(await page.getByRole("button",{name:"Send post as @designs.example"}).isDisabled());
    assert.equal(sends.length,2);
    await page.reload();
    await designsSwitch.click();
    await page.getByText("Check recent posts before sending again.",{exact:false}).waitFor({timeout:3000});
    assert(await page.getByRole("textbox",{name:"Post text"}).isDisabled());
    const saved = await page.evaluate(()=>JSON.stringify({...localStorage}));
    assert(saved.includes(sends[1].body.requestId) && saved.includes(designs.did));
    assert(!saved.includes(sends[0].body.requestId) && !saved.includes("Designs draft"));
    rejectResolution = true;
    const discard = page.getByRole("button",{name:"Discard uncertain draft"});
    await discard.click();
    await page.getByText("The send record is temporarily unavailable.",{exact:false}).waitFor();
    assert(await page.getByRole("textbox",{name:"Post text"}).isDisabled());
    await discard.click();
    await discard.waitFor({state:"hidden"});
    assert.deepEqual(resolutions.at(-1),{id:designs.id,did:designs.did,requestId:sends[1].body.requestId});
    assert.equal(await page.getByRole("textbox",{name:"Post text"}).inputValue(),"");
    rejectDesignSend = true;
    await page.getByRole("textbox",{name:"Post text"}).fill("Rejected draft");
    await page.getByRole("button",{name:"Send post as @designs.example"}).click();
    await page.getByText("Draft rejected before sending.",{exact:true}).waitFor();
    assert(!await page.evaluate(id=>JSON.stringify({...localStorage}).includes(id),sends[2].body.requestId));
    let start;
    let release;
    let resolveStarted;
    const started = new Promise(resolve=>{ start = resolve; });
    const resolving = new Promise(resolve=>{ resolveStarted = resolve; });
    holdDesignSend = {started:start,resolving:resolveStarted,release:new Promise(resolve=>{ release = resolve; })};
    await page.getByRole("textbox",{name:"Post text"}).fill("In-flight draft");
    await page.getByRole("button",{name:"Send post as @designs.example"}).click();
    await started;
    await page.reload();
    await designsSwitch.click();
    await page.getByText("Check recent posts before sending again.",{exact:false}).waitFor();
    assert(await page.getByRole("button",{name:"Send post as @designs.example"}).isDisabled());
    assert.equal(sends.length,4);
    const otherTab = await page.context().newPage();
    otherTab.on("pageerror",err=>errors.push(err.message));
    await otherTab.goto(origin);
    await otherTab.getByRole("button",{name:/Trek Grand Designs/}).click();
    await otherTab.getByRole("button",{name:"Discard uncertain draft"}).click();
    await resolving;
    assert(await otherTab.getByRole("textbox",{name:"Post text"}).isDisabled());
    assert(await page.getByRole("textbox",{name:"Post text"}).isDisabled());
    release();
    await otherTab.getByRole("link",{name:"View on Bluesky"}).waitFor();
    assert.deepEqual(resolutions.at(-1),{id:designs.id,did:designs.did,requestId:sends[3].body.requestId});
    await discard.waitFor({state:"hidden"});
    await otherTab.close();
    await page.evaluate(()=>{
      Storage.prototype.setItem = () => { throw new DOMException("Test blocked storage", "QuotaExceededError"); };
    });
    await page.getByRole("textbox",{name:"Post text"}).fill("Never issue this send");
    await page.getByRole("button",{name:"Send post as @designs.example"}).click();
    await page.getByText("The browser could not save the send status.",{exact:false}).waitFor();
    assert.equal(sends.length,4);
    changeDesigns = true;
    await page.getByRole("button",{name:"Refresh",exact:true}).click();
    await page.getByText("That activity read used an older account state.",{exact:true}).waitFor();
    const refreshed = page.waitForResponse(response=>response.url().includes("/designs/mentions?") && response.ok());
    await page.getByRole("button",{name:"Refresh",exact:true}).click();
    await refreshed;
    expireDesigns = true;
    await page.getByRole("button",{name:"Refresh",exact:true}).click();
    await page.getByRole("button",{name:"Reconnect @designs.example"}).click();
    assert.match(await jobsSwitch.innerText(),/Connected/);
    await page.getByRole("button",{name:"Disconnect @designs.example"}).click();
    await page.getByRole("button",{name:"Connect @designs.example"}).waitFor();
    assert.match(await jobsSwitch.innerText(),/Connected/);
    accounts.jobs.pendingSends = [serverOnlyId];
    const alias = await context.newPage();
    alias.on("pageerror",err=>errors.push(err.message));
    await alias.goto(aliasOrigin);
    assert.equal(await alias.evaluate(()=>localStorage.length),0);
    const aliasDiscard = alias.getByRole("button",{name:"Discard uncertain draft"});
    await aliasDiscard.waitFor({timeout:3000});
    assert(await alias.getByRole("textbox",{name:"Post text"}).isDisabled());
    await aliasDiscard.click();
    await aliasDiscard.waitFor({state:"hidden"});
    assert.deepEqual(resolutions.at(-1),{id:jobs.id,did:jobs.did,requestId:serverOnlyId});
    accounts.jobs.pendingSends = [concurrentId];
    const beforeConflict = aliasAccountReads;
    await alias.getByRole("textbox",{name:"Post text"}).fill("Race with a send from the other URL");
    await alias.getByRole("button",{name:"Send post as @jobs.example"}).click();
    await aliasDiscard.waitFor({timeout:3000});
    assert(!await alias.evaluate(id=>JSON.stringify({...localStorage}).includes(id),sends.at(-1).body.requestId));
    await aliasDiscard.click();
    await aliasDiscard.waitFor({state:"hidden"});
    assert(aliasAccountReads > beforeConflict);
    assert.deepEqual(resolutions.at(-1),{id:jobs.id,did:jobs.did,requestId:concurrentId});
    assert.equal(await alias.getByRole("textbox",{name:"Post text"}).inputValue(),
      "Race with a send from the other URL");
    await alias.close();
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth),true);
    assert.deepEqual(errors,[]);
    console.log("Browser flow verified: isolated drafts, reply/image payload and sender, uncertain send lock, selective disconnect, no page errors or horizontal overflow.");
  } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
