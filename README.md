# Star Trek Tracery bots

- [**Starfleet Jobs**](https://bsky.app/profile/joinstarfleet.bsky.social) (`starfleet-jobs`) posts fictional Starfleet vacancy ads.
- [**Star Trek: Grand Designs**](https://bsky.app/profile/trekgranddesigns.bsky.social) (`grand-designs`) posts invented renovation episodes, with replies where the grammar marks a thread.

The two active grammars are registered in [`bots.json`](bots.json). The runner
uses the fleet's [`atproto-post`](https://github.com/danhon/atproto-post) library
for Bluesky publishing. This repository began as a fork of the
[Bluesky Python Bot starter](https://github.com/bluesky-hack/bot).

## Services on ubuntuplex

| Service | Deployment checkout | Guide |
| --- | --- | --- |
| Scheduled posts for both bots and the hourly interaction digest | `~/dev/bot-bot-bot-live` | [Timers](#schedule-on-ubuntuplex) and [digest](#hourly-interaction-report) |
| Morning and afternoon Starfleet LCARS cards | `~/dev/bot-bot-bot-cards` | [Card publishing](deploy/starfleet-cards/README.md) |
| Starfleet Jobs recommender, sharing, and label picker | `~/dev/bots-experiments-release/recommender` | [Site and OAuth deployment](recommender/README.md) |
| Public Starfleet labeler and private assignment socket | `~/dev/bot-bot-bot/labeler` | [Labeler setup](docs/starfleet-labeler-setup.md) |
| Jetstream listener and random Job replies | `~/dev/bot-bot-bot-claims` | [Reply worker](deploy/starfleet-claims/README.md) |

The general grammar editor, expansion visualizer, and linter live in
[Shmacery](https://github.com/danhon/shmacery). The private test client for
switching between fleet bot accounts is tracked in
[#9](https://github.com/danhon/bot-bot-bot/issues/9). Earlier grammars and
tutorials are in the [archive](archive/README.md).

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

The unit uses the dedicated deployment checkout at `~/dev/bot-bot-bot-live`.
Run `make deploy` there to sync the locked environment and
`make install-units` to link the systemd user units. Enable Starfleet Jobs
after its attended test.

```sh
systemctl --user enable --now bot-bot-bot@starfleet-jobs.timer
systemctl --user list-timers bot-bot-bot@starfleet-jobs.timer
journalctl --user -u bot-bot-bot@starfleet-jobs.service
```

The timer fires at :00 and :30 UTC. The runner claims one slot per bot and
account in `~/.local/state/bot-bot-bot/posts.sqlite3`. If a write is ambiguous,
inspect the timeline before acting. Subsequent invocations skip the claimed
slot and preserve any confirmed replies.

The fleet client reuses the account's session between runs and refreshes
expired access tokens. Session files under `~/.local/state/bot-bot-bot/sessions`
contain bearer credentials. Keep them private and include only the posting
ledger in fleet state backups. If the ledger is lost, inspect the current
slot on the timeline and wait for the next UTC slot before resuming.

## Starfleet Jobs labels

Mention `@joinstarfleet.bsky.social` on its own or with `random job` to be
assigned a random Job. If you already have one, the bot replies with the
existing assignment.

Use the [Starfleet label picker](https://bots.experiments.verylittlegravitas.com/starfleetjobs/labels/)
to look up public labels or sign in to choose and clear your own Job and
Posting. Subscribe to the [Starfleet Jobs Labeler](https://bsky.app/profile/labeler.verylittlegravitas.com)
to see the labels in Bluesky. The [reply worker guide](deploy/starfleet-claims/README.md)
covers Jetstream, the private writer, and deployment.

## Hourly interaction report

The hourly job polls each bot's Bluesky notifications and emails a combined
report of likes, reposts, replies, quotes, mentions and follows through the
fleet mailer. The email includes all interactions in Sonde's HTML digest layout
and in plain text. It runs at :02 and covers the preceding completed hour.
It emails only when at least one bot received an interaction. Every successful
check advances the checkpoint and preserves the read state of the notifications
in Bluesky. After a missed run, the next check starts at that checkpoint.

Use the normal unit installation before enabling the timer.

```sh
systemctl --user enable --now bot-bot-bot-interaction-report.timer
journalctl --user -u bot-bot-bot-interaction-report.service
```

To read a report without sending it, use the deployed account environment.

```sh
uv run --locked --env-file .env python interaction_report.py \
  --state-dir ~/.local/state/bot-bot-bot/interaction-report --preview
```

Use `--preview-html` in place of `--preview` to print the HTML body.
