"use strict";

function addLabelOptions(select, groups) {
  const labels = new Map();
  for (const [category, entries] of groups) {
    const group = document.createElement("optgroup");
    group.label = category;
    for (const [code, choice, publishedName] of entries) {
      group.append(new Option(choice, code));
      labels.set(code, publishedName);
    }
    select.append(group);
  }
  return labels;
}

function makeLabelPill(slot, name) {
  const pill = document.createElement("li");
  pill.textContent = name;
  pill.className = "profile-label " + slot;
  return pill;
}

function showAccountAvatar(container, profile) {
  container.replaceChildren();
  const url = publicAvatar(profile);
  if (!url) return;
  const image = document.createElement("img");
  image.alt = "";
  image.referrerPolicy = "no-referrer";
  image.addEventListener("error", () => image.remove(), { once: true });
  image.src = url;
  container.append(image);
}

function connectAccountSearch(input, listbox, status, onAccount) {
  let timer;
  let request;
  let matches = [];
  let active = -1;
  let retryAt = 0;

  function close() {
    clearTimeout(timer);
    timer = undefined;
    request?.abort();
    request = undefined;
    matches = [];
    active = -1;
    listbox.replaceChildren();
    listbox.hidden = true;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
    status.textContent = "";
  }

  function choose(index) {
    const profile = matches[index];
    close();
    input.value = "@" + profile.handle;
    onAccount(profile);
    input.focus();
    status.textContent = `Selected @${profile.handle}.`;
  }

  function renderOption(profile, index) {
    const option = document.createElement("li");
    option.id = listbox.id + "-" + index;
    option.setAttribute("role", "option");
    option.setAttribute("aria-selected", "false");
    const avatar = document.createElement("span");
    avatar.className = "account-avatar";
    avatar.setAttribute("aria-hidden", "true");
    showAccountAvatar(avatar, profile);
    const identity = document.createElement("span");
    identity.className = "match-identity";
    if (profile.displayName) {
      const name = document.createElement("strong");
      name.textContent = profile.displayName;
      identity.append(name);
    }
    const handle = document.createElement("span");
    handle.className = "handle";
    handle.textContent = "@" + profile.handle;
    identity.append(handle);
    option.append(avatar, identity);
    option.addEventListener("mousedown", event => event.preventDefault());
    option.addEventListener("click", () => choose(index));
    return option;
  }

  async function search(query) {
    timer = undefined;
    if (Date.now() < retryAt) {
      status.textContent = "Bluesky is receiving too many requests. You can enter a full handle.";
      return;
    }
    const current = new AbortController();
    request = current;
    const deadline = setTimeout(() => current.abort(), 6000);
    try {
      const profiles = await searchPublicAccounts(query, current.signal);
      if (request !== current) return;
      matches = profiles;
      listbox.replaceChildren(...profiles.map(renderOption));
      listbox.hidden = !profiles.length;
      input.setAttribute("aria-expanded", String(!listbox.hidden));
      status.textContent = profiles.length ? (profiles.length === 1 ? "One account found." : `${profiles.length} accounts found.`)
        : "No matches. You can enter a full handle.";
    } catch (error) {
      if (request !== current) return;
      if (error.status === 429) retryAt = Date.now() + 15000;
      status.textContent = "Account search is unavailable. You can enter a full handle.";
    } finally {
      clearTimeout(deadline);
      if (request === current) request = undefined;
    }
  }

  function onInput() {
    close();
    onAccount(null);
    const query = input.value.trim().replace(/^@/, "");
    if (query.length >= 2 && query.length <= 64) timer = setTimeout(() => search(query), 280);
  }

  input.addEventListener("input", event => { if (!event.isComposing) onInput(); });
  input.addEventListener("compositionend", onInput);
  input.addEventListener("blur", close);
  input.addEventListener("keydown", event => {
    if (event.key === "Escape" && (matches.length || request || timer !== undefined)) {
      event.preventDefault();
      close();
      return;
    }
    if (event.isComposing || !matches.length) return;
    if (event.key === "Enter" && active >= 0) {
      event.preventDefault();
      choose(active);
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const next = event.key === "ArrowDown" ? active + 1 : (active < 0 ? -1 : active - 1);
      active = (next + matches.length) % matches.length;
      for (const [index, option] of Array.from(listbox.children).entries()) {
        option.setAttribute("aria-selected", String(index === active));
      }
      const selected = listbox.children[active];
      input.setAttribute("aria-activedescendant", selected.id);
      selected.scrollIntoView({ block: "nearest" });
    }
  });
  return close;
}
