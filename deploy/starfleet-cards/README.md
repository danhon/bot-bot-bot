# Scheduled Starfleet LCARS cards

Join Starfleet publishes one four-image vacancy post at 9 a.m. and 3 p.m.
Pacific. Each batch uses the priority-transmission Tracery rules and contains
four different jobs, each with the complete notice in its alt text. The
renderer skips notices that are too long for the card and verifies that the
remaining notices fit before the bot opens a Bluesky session.

Deploy from `~/dev/bot-bot-bot-cards/deploy/starfleet-cards` with `make deploy`
and `make install-units`. The service reads the existing bot account from
`~/dev/bot-bot-bot-live/.env`. If systemd's `PATH` finds an older Node, set
`STARFLEET_CARD_NODE` to the Node 22 or newer executable in
`~/.config/bot-bot-bot/starfleet-cards.env`.

Preview from the checkout root with:

```sh
.venv/bin/python bot.py --cards-out /tmp/starfleet-cards-preview preview-cards starfleet-jobs
```

Enable `bot-bot-bot-starfleet-cards.timer` after checking the preview. Inspect
it with `systemctl --user list-timers bot-bot-bot-starfleet-cards.timer` and
read its output with `journalctl --user -u bot-bot-bot-starfleet-cards.service`.

The job shares the text bot's session lock and posting ledger. The ledger
allows one card post per Pacific morning and afternoon. The timer skips slots
missed during downtime. If the journal reports an ambiguous write, inspect
Bluesky before retrying.
