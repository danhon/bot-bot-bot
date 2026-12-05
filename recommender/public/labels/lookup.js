"use strict";

(() => {
  const labeler = "did:plc:cdoit3uhk7o3arr2e63u7np4";
  const form = document.getElementById("public-label-lookup");
  const input = document.getElementById("public-label-handle");
  const status = document.getElementById("public-label-status");
  const result = document.getElementById("public-label-result");
  const list = result.querySelector("ul");
  const profileLink = result.querySelector("a");
  const groups = [...STARFLEET_LABEL_CHOICES.jobs, ...STARFLEET_LABEL_CHOICES.postings];
  const names = new Map(groups.flatMap(([, entries]) => entries.map(([code, , name]) => [code, name])));
  let selected;
  let request;

  function clear() {
    request?.abort();
    request = undefined;
    status.textContent = "";
    result.hidden = true;
  }

  const closeSearch = connectAccountSearch(input, document.getElementById("public-label-matches"),
    document.getElementById("public-label-search-status"), profile => {
      selected = profile;
      clear();
    });

  form.addEventListener("submit", async event => {
    event.preventDefault();
    closeSearch();
    clear();
    const handle = input.value.trim().replace(/^@/, "").toLowerCase();
    if (!isHandle(handle)) {
      status.textContent = "Choose an account or enter a full Bluesky handle.";
      input.focus();
      return;
    }

    const current = new AbortController();
    request = current;
    const timeout = setTimeout(() => current.abort(), 6000);
    status.textContent = "Looking up Starfleet labels…";
    try {
      const profile = await readAppView("app.bsky.actor.getProfile", { actor: selected?.did ?? handle },
        current.signal, labeler);
      if (request !== current) return;
      const labels = profile.labels ?? [];
      if (!isHandle(profile.handle) || !isDid(profile.did) ||
          isRestricted(labels.filter(label => label.src !== labeler))) {
        status.textContent = "This Bluesky profile is unavailable.";
        return;
      }
      const now = Date.now();
      const active = new Set(labels.filter(label => label.src === labeler && label.uri === profile.did &&
        typeof label.val === "string" && label.val.startsWith("sf-") &&
        !label.neg && !(Date.parse(label.exp) <= now)).map(label => label.val));
      const pills = Array.from(active).sort().map(code => {
        const posting = code.startsWith("sf-posting-");
        const name = names.get(code) ?? (posting ? "Posting from an older catalog" : "Job from an older catalog");
        return makeLabelPill(posting ? "posting" : "job", name);
      });
      list.replaceChildren(...pills);
      status.textContent = list.childElementCount
        ? `Starfleet labels for @${profile.handle}`
        : `Bluesky didn’t return any Starfleet labels for @${profile.handle}.`;
      profileLink.href = "https://bsky.app/profile/" + profile.did;
      result.hidden = false;
    } catch {
      if (request === current) status.textContent = "Couldn’t look up labels. Check the handle or try again.";
    } finally {
      clearTimeout(timeout);
      if (request === current) request = undefined;
    }
  });
})();
