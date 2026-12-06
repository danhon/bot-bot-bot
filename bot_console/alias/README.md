# Bot Test Console browser address

[Bot Test Console](https://bot-console.experiments.verylittlegravitas.com/)
uses Tailscale approval for the operator's sign-in. After approval, the
console returns to the same browser address and keeps bot account state
shared with the [Tailscale service](../README.md).

## Fleet setup

Use the primary service's private configuration and shared `data/`
directory. The alias mounts that subdirectory while the primary holds the
Tailscale socket in its parent directory. For an existing console, migrate
application data into `data/` with the primary stopped. Keep the host socket
path in the existing Serve configuration.

Create a 32-byte signing key owned by the console UID with mode 600. The
default path is shown below. Use the configured data directory if it differs.

```sh
install -d -m 700 "$HOME/.local/state/bot-console" "$HOME/.local/state/bot-console/data"
(umask 077; set -C; head -c 32 /dev/urandom > "$HOME/.local/state/bot-console/data/alias-signing.key")
```

Add
`BOT_CONSOLE_ALIAS_ORIGIN=https://bot-console.experiments.verylittlegravitas.com`
to its private Compose environment file and deploy the primary so it can
issue sign-in handoffs. The alias uses a separate container on the Traefik
Docker network. It accepts the browser session established by the handoff.

The public route requires the fleet approval on
[#9](https://github.com/danhon/bot-bot-bot/issues/9) and an external fleet
manifest in the private fleet repo at `fleet/alias/fleet.yml`. Name the
service `bot-console-alias` and set `dir` to the `bot_console/alias`
directory of the deployed checkout. Use the browser hostname in `host`
and declare it as a public web service.

```sh
make -C bot_console/alias check
make -C bot_console/alias preflight
make -C bot_console/alias deploy
```

Verify the alias health endpoint and complete a sign-in from a device on
Tailscale. The alias should reject a forged Tailscale identity header and
require its own session on account and composing routes. Access logs are
disabled on both Traefik routers so sign-in query parameters stay out of
the journal.
