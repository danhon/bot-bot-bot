"use strict";

function addOptionGroups(select, groups) {
  for (const [category, entries] of groups) {
    const group = document.createElement("optgroup");
    group.label = category;
    for (const [code, name] of entries) group.append(new Option(name, code));
    select.append(group);
  }
}

function connectClaim(select, link, command) {
  const preview = document.querySelector(`output[for="${select.id}"]`);

  function update() {
    const selected = select.selectedOptions[0];
    const code = selected?.value;
    preview.hidden = !code;
    preview.value = code ? selected.textContent : "";
    if (code) {
      const draft = new URL("https://bsky.app/intent/compose");
      draft.searchParams.set("text", `@joinstarfleet.bsky.social ${command} ${code}`);
      link.href = draft.href;
      link.removeAttribute("aria-disabled");
    } else {
      link.removeAttribute("href");
      link.setAttribute("aria-disabled", "true");
    }
  }

  select.addEventListener("change", update);
  window.addEventListener("pageshow", update);
  update();
}

const jobs = document.getElementById("job-label");
addOptionGroups(jobs, STARFLEET_LABEL_CHOICES.jobs);
connectClaim(jobs, document.getElementById("job-claim"), "claim");

const postings = document.getElementById("posting-label");
addOptionGroups(postings, STARFLEET_LABEL_CHOICES.postings);
connectClaim(postings, document.getElementById("posting-claim"), "posting");
