"use strict";

(() => {
  const byId = id => document.getElementById(id);
  const signIn = byId("picker-signin");
  const signOut = byId("picker-signout");
  const handle = byId("picker-handle");
  const status = byId("picker-status");
  const slots = [["job", "Job"], ["posting", "Posting"]].map(([name, title]) => ({
    name, title, active: undefined, pending: false,
    select: byId(name + "-label"), current: byId(name + "-current"),
    save: byId(name + "-save"), clear: byId(name + "-remove"),
    direct: byId(name + "-direct"), mention: byId(name + "-mention"),
  }));

  async function api(path, method = "GET", value) {
    const options = { method, credentials: "same-origin", cache: "no-store" };
    if (value !== undefined) {
      options.headers = { "Content-Type": "application/json" };
      options.body = JSON.stringify(value);
    }
    const response = await fetch("auth/" + path, options);
    return { ok: response.ok, status: response.status, data: await response.json() };
  }

  function optionName(slot, value) {
    return [...slot.select.options].find(option => option.value === value)?.textContent.trim();
  }

  function update(slot) {
    const ready = slot.active !== undefined && !slot.pending;
    slot.save.disabled = !ready || !slot.select.value || slot.select.value === slot.active;
    slot.clear.disabled = !ready || slot.active === null;
    const choice = slot.active ? optionName(slot, slot.active) ?? "a label from an older catalog" : "none";
    slot.current.textContent = slot.active === undefined ? "Current " + slot.title + " unavailable"
      : "Current " + slot.title + " · " + choice;
  }

  function loadSession(data) {
    const signedIn = data.signedIn;
    signIn.hidden = signedIn;
    byId("picker-auth-help").hidden = signedIn;
    byId("picker-account").hidden = !signedIn;
    byId("picker-account-handle").textContent = signedIn ? "@" + data.handle : "";
    byId("claim-help").hidden = signedIn;
    for (const slot of slots) {
      slot.active = data.labels?.[slot.name];
      if (signedIn && data.labels) {
        slot.select.value = optionName(slot, slot.active) ? slot.active : "";
        slot.select.dispatchEvent(new Event("change"));
      }
      slot.current.hidden = !signedIn;
      slot.direct.hidden = !signedIn;
      slot.mention.hidden = signedIn;
      update(slot);
    }
    if (data.error) status.textContent = "Could not load your labels. Reload the page to try again.";
  }

  async function save(slot, value) {
    slot.pending = true;
    update(slot);
    status.textContent = value === null ? `Clearing ${slot.title}…` : `Saving ${slot.title}…`;
    try {
      const result = await api(slot.name, "PUT", { value });
      if (result.status === 401) {
        loadSession({ signedIn: false });
        status.textContent = "Your sign-in expired. Sign in again to save labels.";
      } else if (result.ok) {
        slot.active = result.data.value;
        if (slot.active === null) {
          slot.select.value = "";
          slot.select.dispatchEvent(new Event("change"));
        }
        status.textContent = slot.active ? `${slot.title} saved.` : `${slot.title} cleared.`;
      } else {
        status.textContent = `Could not update ${slot.title}. Try again or reload to check your current label.`;
      }
    } catch {
      status.textContent = `Could not update ${slot.title}. Reload to check your current label.`;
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
    button.disabled = true;
    status.textContent = "Opening Bluesky sign-in…";
    try {
      const result = await api("start", "POST", { handle: handle.value });
      if (result.ok) {
        location.assign(result.data.url);
        return;
      }
      status.textContent = result.status === 400 ? "Enter your full Bluesky handle."
        : "Could not start Bluesky sign-in. Check your handle and try again.";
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
      loadSession({ signedIn: false });
      for (const slot of slots) {
        slot.select.value = "";
        slot.select.dispatchEvent(new Event("change"));
      }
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
      if (typeof result.data.signedIn !== "boolean") return;
      byId("picker-auth").hidden = false;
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
      // The mention picker is available when the sign-in service is offline.
      byId("picker-auth").hidden = true;
    }
  }
  showSignIn();
  window.addEventListener("pageshow", event => { if (event.persisted) showSignIn(); });
})();
