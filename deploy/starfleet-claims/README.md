# Public Starfleet label claims

Choose a Job or Posting on the [Starfleet label picker](https://bots.experiments.verylittlegravitas.com/starfleetjobs/labels/), then send the prefilled Bluesky post. The label applies to the account that sends the post. Selecting another label in the same slot replaces it. The Clear Job and Clear Posting buttons remove the respective labels. Subscribe to the [Starfleet Jobs Labeler](https://bsky.app/profile/labeler.verylittlegravitas.com) to see the labels in Bluesky.

The listener receives post commits through Jetstream. It queues only explicit commands that mention the bot and match an approved code or clear action. The worker rechecks the exact post and author through AppView before writing through the private labeler socket. The bot confirms the assignment with a direct reply. General vacancy replies require a separate allowlist.

## Deploy on ubuntuplex

Use a clean, published checkout at `~/dev/bot-bot-bot-claims`. Keep the labeler's owner-only write socket and combined Job and Posting policy mounted as described in the [pilot runbook](../../docs/starfleet-claims-pilot.md). The worker uses the publisher's existing account environment and session directory.

```sh
cd ~/dev/bot-bot-bot-claims/deploy/starfleet-claims
make deploy
make install-units
systemctl --user enable --now starfleet-claims-public-listen.service starfleet-claims-public-work.service
```

Stop the allowlisted pilot units before turning on the public services. The public inbox is separate from the pilot inbox. Its first connection starts at the live tip. Subsequent connections resume from the last durable cursor, and queued requests expire after 15 minutes. If Jetstream rejects an old resume cursor, retain the database and inspect queued requests and the gap before resuming from a new inbox.

```sh
journalctl --user -u starfleet-claims-public-listen.service -u starfleet-claims-public-work.service
```

To pause claims, stop both public units. A pause keeps existing labels and their signed history available through the labeler.
