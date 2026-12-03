# Star Trek Tracery bots

- **Starfleet Jobs** (`starfleet-jobs`) posts fictional Starfleet vacancy ads.
- **Star Trek: Grand Designs** (`grand-designs`) posts invented renovation episodes, with replies where the grammar marks a thread.

## Preview and test

Install with uv. A preview uses the same grammar and text limits as publishing and needs no account credentials.

```sh
uv sync --locked --python 3.13
uv run --locked python bot.py preview starfleet-jobs
uv run --locked python bot.py preview grand-designs
make test
```

The [generation research](docs/tracery-generation-research.md) describes the grammar and publishing boundaries and compares them with the other fleet bots.

## Set up each Bluesky account

Read the [Bluesky account guide](docs/platform-research.md) before choosing a handle or issuing an app password. The old checkout exposed credentials, so resolve [fleet issue #169](https://github.com/danhon/reverse-proxy/issues/169) before placing new secrets on the host.

Create a private `.env` from the example and set the handle and app password for the first eligible bot. The other account can be configured independently.

```sh
(umask 077; set -C; cat .env.example > .env)
```

Set the account variables, then verify the identity.

```sh
uv run --locked --env-file .env python bot.py whoami starfleet-jobs
```

For an existing `.env`, edit it in place and set its mode to 600. After checking the returned account, save the DID under that bot's `_DID` variable. Publishing requires a matching DID and handle. With the account ready for an attended test, run:

```sh
uv run --locked --env-file .env python bot.py publish starfleet-jobs
```

Use `grand-designs` for the other account. It can return several post links for one episode. Inspect the published text and reply order before scheduling it.

## Schedule on ubuntuplex

From the fleet checkout at `~/dev/bot-bot-bot`, run `make deploy` to sync the locked environment and `make install-units` to link the systemd user units. Enable each timer after its attended test.

```sh
systemctl --user enable --now bot-bot-bot@starfleet-jobs.timer
systemctl --user enable --now bot-bot-bot@grand-designs.timer
systemctl --user list-timers 'bot-bot-bot@*'
journalctl --user -u 'bot-bot-bot@*.service'
```

The timers run at 17:00 UTC. The runner claims one daily UTC slot per bot and account in `~/.local/state/bot-bot-bot/posts.sqlite3`. A failed or uncertain thread can leave confirmed replies in the ledger. Inspect the timeline after an ambiguous write. Subsequent invocations skip the claimed slot, including when an attended test already used it.

Keep the ledger with fleet state backups and preserve it between deploys. If it is lost, inspect today's timelines and wait for the next UTC slot before resuming. A higher cadence needs cross-run session reuse in the fleet library and a matching change to the slot calculation.
