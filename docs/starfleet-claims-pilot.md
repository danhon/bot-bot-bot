# Starfleet Jobs reply and claim pilot

The pilot serves explicitly configured, consenting account DIDs. A tester mentions
Starfleet Jobs with one of these requests.

- `@joinstarfleet.bsky.social claim <job-code>` grants the selected fictional job to the author.
- `@joinstarfleet.bsky.social switch <job-code>` replaces the author's current job.
- `@joinstarfleet.bsky.social remove` clears it.
- `@joinstarfleet.bsky.social posting <posting-code>` sets or changes the current duty station.
- `@joinstarfleet.bsky.social posting remove` clears the duty station.
- An ordinary mention gets a generated Starfleet Jobs vacancy.

Use a code from the current approved job or Posting catalog. The pilot validates the bot's
DID in the mention facet and uses the post author's DID as the label subject.
Requests and replies are public posts, and the labeler distributes the signed job
and Posting labels to its subscribers. Tell each tester this before adding their DID. Replies
carry no hashtags.

## Process boundaries

`listen` uses Jetstream v2 with the consenting DIDs as the author filter. It
persists the inbox entry and inclusive resume cursor together in SQLite.
Duplicate post URIs, replayed events and self-mentions are ignored. An edit or
deletion cancels a request that is still queued.

`work` re-reads the eligible post via authenticated AppView and checks its author,
CID, mention and reply permissions. It then uses the private Unix assignment
socket and the existing fleet publisher. The publisher session lock and
per-inbox worker lock keep refreshes and requests serialized. Keep the scheduled
publisher's session directory shared with this worker. Queue entries retain
post references and generated reply text for reconciliation. The SQLite file is
owner-only.

A new post can take a short time to index. The worker retries a temporarily
missing view for up to 30 seconds and expires queued requests after 15 minutes.
Label assignment retries apply the same value and stay ahead of later requests.
Keep manual label writes for a pilot account paused while its claim is queued.
An interrupted reply enters reconciliation. If the exact direct reply is
visible in its thread, the worker records the reply URI. Other uncertain replies
are parked as `unknown` for operator inspection instead of being sent again.

## Transport trial

On December 3, 2026, Dan confirmed `@dev.danhon.com` as the consenting tester
for a two-hour Jetstream v2 trial. Watch for missed mentions, repeat replies,
reconnects that fail to resume, and the time from mention to response. Stop or
restart the trial before changing the allowlist.

If Jetstream is difficult to operate, replace the listener with authenticated
`app.bsky.notification.listNotifications` polling on the bot account. The
hourly interaction report already uses that API. The polling adapter should
use a separate notification watermark, filter to consenting authors and
explicit mention facets, and enqueue the post AT-URI and CID into the same
inbox. Keep the existing AppView recheck, assignment path and replay
deduplication by post URI. Stop the Jetstream listener before switching
transports.

### Notification polling for self-service

The `poll` command reads Bluesky notifications once, then processes the queued
requests. Use a dedicated private inbox so its notification watermark and the
Jetstream cursor can be managed independently. The first successful start
sets the activation time. On later runs, requests newer than that time enter the
queue before the watermark advances. The worker rechecks the live post's CID,
author and mention before changing either slot.

Start testing with `--allow-did` for a consenting account. `--public-claims`
accepts the Job and Posting commands listed above for any author. It replies only
to explicit commands with approved codes or to removal commands. Enable that
mode after a live allowlisted check of claim, switch, removal and restart recovery.

```sh
uv run --locked python starfleet_claims.py \
  --bot-did "$BOT_DID" --allow-did "$TEST_DID" --inbox "$CLAIMS_INBOX" \
  poll --socket "$LABELER_SOCKET" --policy "$LABELER_POLICY" --session-dir "$BOT_STATE"
```

Use the same command on each polling interval. The worker can resume requests
from its inbox after a restart. Keep the signed labeler data and its private
write socket on the same deployment used for Jetstream testing.

### Live results

At 3:53 p.m. Pacific on December 3, 2026, Jetstream delivered the first
allowlisted claim. The worker issued the Captain Picard Day job label and
posted one direct reply about 1.5 seconds after the stream event. The
labeler returned the signed assignment, and Bluesky AppView returned it
when queried with the labeler selected.

At 4:12–4:13 p.m. Pacific, the same tester switched to the Painter job
and then cleared it. The labeler negated the old job and granted the
new one at the same timestamp. Removal negated the new job, after
which the subscriber profile view showed no job label. Each command
got exactly one direct reply, about one to one and a half seconds
after its Jetstream event.

A separate Jetstream connection resumed at the completed removal's
cursor and received the same event again. Ingesting it into a snapshot
of the pilot inbox preserved its sent status and reply URI. The live
listener and worker stayed running throughout this replay check.

At 5:10 p.m. Pacific, an ordinary mention produced one hashtag-free
vacancy reply about 1.4 seconds after its Jetstream event. The signed
label history and subscriber profile still showed no active job.

At 5:22 p.m. Pacific, Bluesky AppView returned the existing 47 jobs and
all 47 approved duty stations. The Posting-aware worker took over for
the same tester through the original 5:49 p.m. cutoff. The listener
continued from its existing Jetstream cursor.

At 5:26 p.m. Pacific, the tester claimed the Captain Picard Day job
and set their Posting to Tranquility Base. Bluesky AppView returned
both active labels together for a viewer with the labeler selected.
The bot sent one direct reply to each command, 1.76 and 0.96 seconds
after their Jetstream events, respectively.

The listener and worker stopped at 5:49 p.m. Pacific as scheduled.
The tester posted a Posting removal at 5:52 p.m. Pacific. A one-time
Jetstream replay used the saved cursor to recover that exact post.
The worker treated the trailing period as punctuation for this request
and sent one confirmation. The labeler signed a removal for Tranquility
Base, and Bluesky continued to show the existing Captain Picard Day
job to subscribers. The replay preserved the cursor and the pilot
stayed closed.

## Offline verification

Run the tests with an isolated checkout and synthetic records.

```sh
uv run --locked python -m unittest discover -s tests -p 'test_starfleet_claims*.py' -v
```

For a separate fixture, supply a JSON object with a Jetstream `events` array and
a `threads` object keyed by post AT-URI. Each value in `threads` is an AppView
`getPostThread` response. Set the optional `now` to an ISO UTC timestamp matching
the synthetic event times. The dry run prints JSON lines for would-be assignments
and replies and uses a temporary inbox.

```sh
uv run --locked python starfleet_claims.py \
  --bot-did "$bot_did" --allow-did "$tester_did" \
  dry-run --policy "$label_policy" fixture.json
```

## Before live activation

Use the running labeler's policy file so both processes agree on the published
Job and Posting codes. The default assignment socket lives in the container's
private tmpfs. Run the worker with a bind-mounted private runtime directory
and matching owner UIDs, or run it in the container that owns the socket. Keep the
socket mode at `0600`. The signer and bot password remain in their existing
separate services. A host bind mount should use a dedicated owner-only
directory. If the labeler exits uncleanly, check that no process is listening
before removing a stale socket in that directory.

For the Ubuntuplex trial, deploy the labeler with
`LABELER_PILOT_RUNTIME` pointing to the owner-only directory and
`make deploy CLAIMS_PILOT=1`. The optional Compose overlay mounts that
directory at `/run/starfleet-claims`. Run the listener and worker in
transient user services with a two-hour runtime limit and keep them disabled
at startup. Stop both pilot units to pause intake and processing.
Deploying the labeler without the pilot overlay returns the socket to its
container-private directory.

After verifying the private socket, current bot identity, policy path and
consent list, give both processes the same inbox and Jetstream origin. Only the
worker needs the existing bot account environment.

```sh
uv run --locked python starfleet_claims.py \
  --bot-did "$bot_did" --allow-did "$tester_did" --inbox "$pilot_inbox" listen

uv run --locked python starfleet_claims.py \
  --bot-did "$bot_did" --allow-did "$tester_did" --inbox "$pilot_inbox" \
  work --follow --socket "$assignment_socket" --policy "$label_policy" \
  --session-dir "$publisher_state"
```

The tester should claim a job and set a Posting in separate mentions. Check that
both labels appear for a subscribed viewer in Bluesky Web and mobile. Switch the
job and verify the Posting stays visible. Clear the Posting and verify the new
job stays visible. Complete the test by removing the job and making an ordinary
mention.
Stop and restart the listener and worker between test requests and check that
each request produces one reply. Review any `unknown` rows and their threads
before widening the allowlist. If a disconnect exceeds Jetstream's bounded
replay window, preserve the inbox and inspect the gap before returning to live
intake. [Jetstream resume rules](https://bsky.network/docs/jetstream/#resuming-where-you-left-off)
