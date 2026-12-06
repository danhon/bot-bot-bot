"use strict";

const statusMessage = document.getElementById("sign-in-status");
const ticket = new URLSearchParams(window.location.hash.slice(1)).get("ticket");
window.history.replaceState(null, "", window.location.pathname);

async function finish() {
  if (!ticket) {
    statusMessage.textContent = "This sign-in link is incomplete.";
    return;
  }
  try {
    const response = await fetch("/sign-in/finish", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Bot-Console": "1"},
      credentials: "same-origin",
      redirect: "error",
      body: JSON.stringify({ticket}),
    });
    if (response.ok) {
      window.location.replace("/");
      return;
    }
  } catch {
    // The restart link also handles an unavailable console.
  }
  statusMessage.textContent = "Sign-in could not be completed. Start again.";
}

finish();
