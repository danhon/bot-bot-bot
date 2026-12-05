# Starfleet Jobs browser preview

Serve the static assets from this directory with Python.

```sh
python3 -m http.server 8000 --bind 127.0.0.1 --directory public
```

Open [the local preview](http://127.0.0.1:8000/). Account suggestions and author feed reads use the [Bluesky public AppView](https://docs.bsky.app/docs/advanced-guides/rate-limits#bluesky-appview-limits). The page reads the public author feed in pages of 100 and uses the timestamp on each authored post or reply to determine whether it belongs in the six-calendar-month window. The lookup reports any interrupted scan and uses the evidence it obtained before the interruption.

The browser matches each post locally and retains only counts and catalog topic matches to rank role and specialty pairs. Each suggestion has a generated rank, an approved Posting, and a vacancy assembled from its grammar family. The Posting names and codes come from the labeler’s starter Posting policy.

From `recommender/`, regenerate the browser catalog with the bot’s Python dependencies installed.

```sh
python3 generate_catalog.py > public/catalog.js
```

With Playwright and Chromium installed, run `node verify-preview.cjs` for desktop and mobile checks with controlled Bluesky responses. Set `STARFLEET_TEST_REAL_CATALOG=1` to use the generated catalog with the same responses, or pass a running preview URL to exercise the public API.

The headings use a self-hosted Antonio Bold webfont from Google Fonts. Long
notices and controls use the system font. The distribution includes the
font’s [SIL Open Font License](public/antonio-OFL.txt).

## Label picker

The [label picker](https://bots.experiments.verylittlegravitas.com/starfleetjobs/labels/)
lets Bluesky users find their account by name or handle and save or clear one
Job and one Posting after signing in. The account list includes profile avatars
from Bluesky. The preview uses the labeler's published display names and shows
the selection beside the labels already saved. Sign-in requests the `atproto`
identity scope. The picker keeps an eight-hour local session and discards OAuth
tokens after verifying the account. Mention `@joinstarfleet.bsky.social` by
itself or with `random job` to be assigned an available Job at random. If you
already have a Job, the bot tells you which one. Subscribe to the
[Starfleet Jobs Labeler](https://bsky.app/profile/labeler.verylittlegravitas.com)
to see these labels in Bluesky.

When the approved policy changes, regenerate the picker catalog from the labeler policy with the bot's Python dependencies installed.

```sh
python3 generate_label_picker.py /path/to/label-policies.json > public/labels/catalog.js
```

## Fleet deployment

The public recommender lives at [Starfleet Jobs](https://bots.experiments.verylittlegravitas.com/starfleetjobs/).
Both forms of the path are routed, with `/starfleetjobs` redirecting to `/starfleetjobs/`.
A private Compose service renders shared vacancy pages and their PNG previews
from the same catalog used by the browser. Only the catalog code appears in
the URL. The static Python preview continues to use browser-only fragment links.

The picker proxies OAuth and signed-in label changes to a private Compose
service. Its `picker-state` volume holds the OAuth client key and expiring
sessions and should be preserved across deploys. The service shares the labeler's
owner-only socket directory via a read-only bind mount. Set
`STARFLEET_LABELER_RUNTIME` if the deployed socket lives elsewhere. The
OAuth callback has a dedicated route so the proxy excludes its query string
from access logs.

Run `npm --prefix oauth ci && npm --prefix oauth test` for the picker OAuth and
label API tests. They exercise the official OAuth SDK against a simulated
provider and leave the published labeler untouched.

Run `make deploy` from `recommender/` in the fleet checkout. The fleet gate
checks the approval and probes `/healthz` on the public host after the rollout.
[Public-route approval](https://github.com/danhon/bot-bot-bot/issues/8)
