"use strict";

(() => {
  const byId = id => document.getElementById(id);
  const signIn = byId("picker-signin");
  const signOut = byId("picker-signout");
  const handle = byId("picker-handle");
  const status = byId("picker-status");
  const draftKey = "starfleet-label-draft";
  let account;
  let pickedProfile;
  let draft;
  try { draft = JSON.parse(sessionStorage.getItem(draftKey)); } catch { /* Storage is optional. */ }

  const slots = [["job", "Job", STARFLEET_LABEL_CHOICES.jobs],
    ["posting", "Posting", STARFLEET_LABEL_CHOICES.postings]].map(([name, title, groups]) => {
    const select = byId(name + "-label");
    return {
      name, title, select, labels: addLabelOptions(select, groups), active: undefined, pending: false,
      save: byId(name + "-save"), clear: byId(name + "-remove"), direct: byId(name + "-direct"),
    };
  });

  function labelPills(list, values) {
    list.replaceChildren(...values.flatMap(([slot, value]) => {
      if (!value) return [];
      return [makeLabelPill(slot.name, slot.labels.get(value) ?? `${slot.title} from an older catalog`)];
    }));
  }

  function showPreview() {
    const changed = slots.some(slot => slot.select.value && slot.select.value !== slot.active);
    const showSaved = Boolean(account?.labels);
    byId("picker-preview").hidden = !changed;
    byId("picker-saved").hidden = !showSaved;
    byId("picker-profile").hidden = !changed && !showSaved;
    labelPills(byId("picker-draft-labels"), slots.map(slot => [slot, slot.select.value || slot.active]));
    labelPills(byId("picker-saved-labels"), slots.map(slot => [slot, slot.active]));
    byId("picker-saved-empty").hidden = slots.some(slot => slot.active);
  }

  function showProfile(profile = {}) {
    const user = profile.handle || account?.handle;
    byId("picker-profile-name").textContent = profile.displayName?.trim() || (user ? "@" + user : "Your Bluesky profile");
    const nickname = byId("picker-profile-handle");
    nickname.textContent = user ? "@" + user : "";
    nickname.hidden = !user || !profile.displayName?.trim();
    showAccountAvatar(byId("picker-profile-avatar"), profile);
  }

  const closeSearch = connectAccountSearch(handle, byId("picker-matches"), byId("picker-search-status"), profile => {
    pickedProfile = profile;
    showProfile(profile ?? {});
  });

  async function api(path, method = "GET", value) {
    const options = { method, credentials: "same-origin", cache: "no-store" };
    if (method === "GET" && typeof globalThis.AbortSignal?.timeout === "function") {
      options.signal = AbortSignal.timeout(8000);
    }
    if (value !== undefined) {
      options.headers = { "Content-Type": "application/json" };
      options.body = JSON.stringify(value);
    }
    const response = await fetch("auth/" + path, options);
    return { ok: response.ok, status: response.status, data: await response.json() };
  }

  function update(slot) {
    const ready = slot.active !== undefined && !slot.pending;
    slot.save.disabled = !ready || !slot.select.value || slot.select.value === slot.active;
    slot.clear.disabled = !ready || slot.active === null;
    showPreview();
  }

  async function loadProfile(signedIn) {
    try {
      const profile = await readAppView("app.bsky.actor.getProfile", { actor: signedIn.did }, globalThis.AbortSignal?.timeout?.(6000));
      if (account === signedIn && profile.did === signedIn.did && !isRestricted(profile.labels)) {
        showProfile({ ...profile, displayName: typeof profile.displayName === "string" ? profile.displayName : "" });
      }
    } catch {
      // The verified handle is enough to show the labels when public profile data is unavailable.
    }
  }

  function loadSession(data) {
    const signedIn = data.signedIn;
    const sameAccount = signedIn && account?.did === data.did;
    account = signedIn ? data : undefined;
    signIn.hidden = signedIn;
    byId("picker-auth-help").hidden = signedIn;
    byId("picker-account").hidden = !signedIn;
    byId("picker-account-handle").textContent = signedIn ? "@" + data.handle : "";
    const profileLink = byId("picker-open-profile");
    if (signedIn && isDid(data.did)) profileLink.href = "https://bsky.app/profile/" + data.did;
    else profileLink.removeAttribute("href");
    const savedDraft = draft?.handle === data.handle ? draft.selections : null;
    for (const slot of slots) {
      const unsaved = sameAccount && slot.select.value !== slot.active ? slot.select.value : "";
      slot.active = data.labels?.[slot.name];
      if (signedIn && data.labels) {
        const desired = savedDraft?.[slot.name] || unsaved || slot.active;
        slot.select.value = slot.labels.has(desired) ? desired : "";
      }
      slot.direct.hidden = !signedIn;
      update(slot);
    }
    if (signedIn) {
      if (data.labels && savedDraft) {
        draft = null;
        try { sessionStorage.removeItem(draftKey); } catch { /* Storage is optional. */ }
      }
      showProfile();
      loadProfile(account);
    } else {
      showProfile(pickedProfile ?? {});
    }
    if (data.error) status.textContent = "Could not load your labels. Reload the page to try again.";
  }

  async function save(slot, value) {
    const session = account;
    if (!session || slot.pending || slot.active === undefined) return;
    const selection = slot.select.value;
    slot.pending = true;
    update(slot);
    status.textContent = value === null ? `Clearing ${slot.title}…` : `Saving ${slot.title}…`;
    try {
      const result = await api(slot.name, "PUT", { value, did: session.did, expected: slot.active });
      if (account !== session) return;
      if (result.status === 401) {
        loadSession({ signedIn: false });
        status.textContent = "Your sign-in expired. Sign in again to save labels.";
      } else if (result.data.error === "AccountChanged") {
        await showSignIn();
        status.textContent = "The signed-in account changed. Check your selection and try again.";
      } else if (result.data.error === "LabelChanged") {
        slot.active = result.data.value;
        status.textContent = `Your ${slot.title} changed since this page loaded. Review the saved label and try again.`;
      } else if (result.ok) {
        slot.active = result.data.value;
        if (slot.active === null && slot.select.value === selection) slot.select.value = "";
        status.textContent = slot.active ? `${slot.title} saved.` : `${slot.title} cleared.`;
      } else {
        status.textContent = `Could not update ${slot.title}. Try again or reload to check your current label.`;
      }
    } catch {
      if (account === session) status.textContent = `Could not update ${slot.title}. Reload to check your current label.`;
    } finally {
      slot.pending = false;
      update(slot);
    }
  }

  for (const slot of slots) {
    slot.select.addEventListener("change", () => update(slot));
    slot.save.addEventListener("click", () => save(slot, slot.select.value));
    slot.clear.addEventListener("click", () => save(slot, null));
  }

  signIn.addEventListener("submit", async event => {
    event.preventDefault();
    const button = signIn.querySelector("button");
    if (button.disabled) return;
    const entered = handle.value.trim().replace(/^@/, "").toLowerCase();
    if (!isHandle(entered)) {
      status.textContent = "Choose an account or enter your full Bluesky handle.";
      handle.focus();
      return;
    }
    closeSearch();
    button.disabled = true;
    status.textContent = "Opening Bluesky sign-in…";
    try {
      const result = await api("start", "POST", { handle: entered });
      if (result.ok) {
        const selections = Object.fromEntries(slots.map(slot => [slot.name, slot.select.value]));
        try { sessionStorage.setItem(draftKey, JSON.stringify({ handle: entered, selections })); }
        catch { /* Sign-in still works without storage. */ }
        location.assign(result.data.url);
        return;
      }
      status.textContent = "Could not start Bluesky sign-in. Check your handle and try again.";
    } catch {
      status.textContent = "Could not start Bluesky sign-in. Try again.";
    } finally {
      button.disabled = false;
    }
  });

  signOut.addEventListener("click", async () => {
    signOut.disabled = true;
    try {
      if (!(await api("session", "DELETE")).ok) throw new Error("Sign out unavailable");
      for (const slot of slots) slot.select.value = "";
      pickedProfile = undefined;
      loadSession({ signedIn: false });
      status.textContent = "Signed out.";
      handle.focus();
    } catch {
      status.textContent = "Could not sign out. Try again.";
    } finally {
      signOut.disabled = false;
    }
  });

  async function showSignIn() {
    try {
      const result = await api("session");
      if (typeof result.data.signedIn !== "boolean") throw new Error("Sign-in temporarily unavailable");
      loadSession(result.data);
      const here = new URL(location.href);
      if (here.searchParams.has("signin")) {
        const error = here.searchParams.get("signin");
        status.textContent = error === "cancelled" ? "Bluesky sign-in was cancelled."
          : error === "account" ? "Sign in with the same Bluesky account as the handle you entered."
          : "Could not finish signing in. Try again.";
        here.searchParams.delete("signin");
        history.replaceState(null, "", here);
      }
    } catch {
      status.textContent = "Could not check Bluesky sign-in. Reload to try again.";
    } finally {
      for (const slot of slots) slot.select.disabled = false;
    }
  }
  showSignIn();
  window.addEventListener("pageshow", event => { if (event.persisted) showSignIn(); });
})();
