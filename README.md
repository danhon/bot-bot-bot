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

## Hourly interaction report

The hourly job polls each bot's Bluesky notifications and emails a combined
report of likes, reposts, replies, quotes, mentions and follows through the
fleet mailer. The email includes all interactions in Sonde's HTML digest layout
and in plain text. It runs at :02, covers the preceding completed
hour and includes each bot even when it received zero interactions. The job
preserves the read state of the notifications in Bluesky. If the job misses a
run, the next report resumes at the last successful delivery.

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

## Pilot replies and job claims

The [Starfleet Jobs pilot guide](docs/starfleet-claims-pilot.md) covers the
allowlisted mention listener, private label writer, offline dry run and live
activation prerequisites.

## Starfleet grammar workbench

Run the private preview with `uv run --locked python -m prototype.starfleet_workbench`
and open `http://127.0.0.1:38480`. Use `--bind` with the host's Tailscale IPv4
address to review it from another device. The workbench loads the Starfleet
grammar and gives you seeded drafts, an expansion tree, highlighted source and
lint findings, and a per-format length report. It uses no account credentials.
Accept and Reject save decisions in the current browser, where they can be
reopened or exported.

The **Headline animation** view plays back a vacancy as Tracery fills its
template, resolves bindings, and narrows each branch to the chosen wording.
**Mad Libs** uses the same draft and lets you open or fill individual blanks.
Both modes can scroll through real alternatives before settling on the seeded
choice. The **Tree** view lets you search, navigate branches, and trace saved
values to their uses.
The [grammar optimization report](docs/starfleet-grammar-optimization.md)
covers the headline formats, the include layout, and options for long notices.
