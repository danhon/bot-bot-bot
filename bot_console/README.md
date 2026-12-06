# Private Bluesky test console

The console keeps operator sessions for the bots separate from the scheduled
publishers. Select an account to see its recent posts and mentions or compose a
test post or reply. Each image needs its own alt text.
[Issue #9](https://github.com/danhon/bot-bot-bot/issues/9)

## Configure the private console

From the repository root on the fleet host, start with owner-only config and
state directories.

```sh
install -d -m 700 ~/.config/bot-console ~/.local/state/bot-console ~/.local/state/bot-console/data
test -e ~/.config/bot-console/compose.env ||
  install -m 600 bot_console/.env.example ~/.config/bot-console/compose.env
```

Set `BOT_CONSOLE_OPERATOR` to the exact Tailscale login allowed to use the
console. Set `BOT_CONSOLE_ORIGIN` to the HTTPS Serve origin including its port
and with no trailing slash. Set the UID and GID to the owner of these
directories. Compose mounts the config read-only and the console data
read-write.

Create `~/.config/bot-console/accounts.json` with mode 600. Each account has its
own confirmed handle, DID, HTTPS PDS origin, and dedicated console app
password issued in Bluesky. Leave the password blank to show an account as
unavailable. The values below are examples.

```json
{
  "example-bot": {
    "handle": "example.bsky.social",
    "did": "did:plc:aaaaaaaaaaaaaaaaaaaaaaaa",
    "pds": "https://bsky.social",
    "app_password": ""
  }
}
```

Keep scheduler credentials out of this file. The console `data/` directory
contains its own sessions and send receipts. It has no off-box backup by choice
because the app passwords can be replaced and the account timelines are held
in Bluesky. After losing the local state, check the account timeline before
repeating any send whose outcome was uncertain.

### Sonde history

The **History** view pages through Sonde’s saved replies, mentions and likes
for the selected bot. It uses Sonde’s last synchronization time, and it
can read saved activity while the console’s Bluesky session is disconnected.
Use **Open thread** to fetch the original thread for a saved interaction
through a connected Bluesky account.

To enable the view, create `~/.config/bot-console/sonde-history.json` with
mode 600. Supply `origin` (Sonde’s HTTPS origin without a trailing slash)
and `token` (the secret from Sonde’s dedicated `SONDE_BOT_HISTORY_TOKEN`
setting).
The private config mount provides the file to both console addresses.
The ubuntuplex Compose overlays prefer the existing fleet bridge for
outbound traffic so both console services reach Sonde’s private HTTPS API.

## Route and deployment

Gunicorn listens on `serve.sock` in the owner-only directory that contains
`data/`. The socket stays at its existing host path. The
private route uses a dedicated Tailscale Serve HTTPS listener on port `8443`.
Serve sends the verified `Tailscale-User-Login` identity to the app, which checks
the one configured operator. This requires MagicDNS and HTTPS certificates
enabled in the tailnet.
Enabling and obtaining the certificate can publish the machine's DNS name in
Certificate Transparency. [Tailscale Serve identity](https://tailscale.com/docs/features/tailscale-serve#identity-headers) ·
[Enabling HTTPS](https://tailscale.com/docs/how-to/set-up-https-certificates)

Once the private HTTPS route and its fleet manifest are ready, use these
commands for the dedicated route and the gated deployment.

```sh
sudo tailscale serve --bg --https=8443 "unix:$HOME/.local/state/bot-console/serve.sock"
make -C bot_console check
make -C bot_console preflight
make -C bot_console deploy
```

The production manifest belongs in the private fleet repository at
`fleet/bot_console/fleet.yml`. Set its `dir` to this service's checkout
directory and its `host` to the Serve hostname and port. The fleet checker
looks there when there is no app-side manifest. The deploy target uses its
standard fleet checks and health probe.

After deployment, check the local socket and tailnet HTTPS before signing in
as the operator. Verify a second identity receives a denial. Gunicorn lifecycle
and error messages go to journald.

```sh
curl --fail --unix-socket "$HOME/.local/state/bot-console/serve.sock" http://localhost/healthz
```
