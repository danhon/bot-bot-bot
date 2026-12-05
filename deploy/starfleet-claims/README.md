# Starfleet random Job replies

Post `@joinstarfleet.bsky.social` on its own to request a random Job from the approved catalog. The bot assigns it to the author if the account has no Job. If the author already has a Job, the bot replies with the existing assignment. Sign in with Bluesky on the [Starfleet label picker](https://bots.experiments.verylittlegravitas.com/starfleetjobs/labels/) to select a specific Job or Posting or clear either label. Subscribe to the [Starfleet Jobs Labeler](https://bsky.app/profile/labeler.verylittlegravitas.com) to see the labels in Bluesky.

The listener queues direct mentions through Jetstream. The worker checks the exact post, author, and mention in AppView. Its conditional write through the private labeler socket protects Jobs set in the picker while a mention is queued. The reply links to the picker. General vacancy replies require a separate allowlist.

## Deploy on ubuntuplex

Use a clean, published checkout at `~/dev/bot-bot-bot-claims`. Keep the labeler's owner-only write socket and combined Job and Posting policy mounted as described in the [pilot runbook](../../docs/starfleet-claims-pilot.md). The worker uses the publisher's existing account environment and session directory.

On an upgrade, deploy the labeler with its existing write-socket overlay first. Check that both conditional assignment routes return `409` for this nonmutating request. Then restart the two public units before publishing the picker update. The restart uses the existing inbox and cursor.

```sh
for slot in assignment assignment/posting; do
  status=$(curl --silent --show-error --max-time 5 --output /dev/null --write-out '%{http_code}' \
    --unix-socket "$HOME/.local/share/starfleet-labeler/claims-runtime/write.sock" \
    --request PUT --header 'Content-Type: application/json' \
    --data '{"did":"did:web:conditional-check.example","value":null,"expected":"sf-verification-sentinel"}' \
    "http://labeler/$slot/conditional")
  test "$status" = 409 || exit 1
done
```

```sh
cd ~/dev/bot-bot-bot-claims/deploy/starfleet-claims
git pull --ff-only
make deploy
make install-units
systemctl --user enable starfleet-claims-public-listen.service starfleet-claims-public-work.service
systemctl --user restart starfleet-claims-public-listen.service starfleet-claims-public-work.service
```

Stop the allowlisted pilot units before turning on the public services. The public inbox is separate from the pilot inbox. Its first connection starts at the live tip. Subsequent connections resume from the last durable cursor, and queued requests expire after 15 minutes. If Jetstream rejects an old resume cursor, retain the database and inspect queued requests and the gap before resuming from a new inbox.

```sh
journalctl --user -u starfleet-claims-public-listen.service -u starfleet-claims-public-work.service
```

To pause claims, stop both public units. A pause keeps existing labels and their signed history available through the labeler.
