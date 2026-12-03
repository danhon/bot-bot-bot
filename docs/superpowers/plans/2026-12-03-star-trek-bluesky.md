# Star Trek Bluesky revival implementation plan

The [revival assessment](../../revival-assessment.md) and [account setup](../../platform-research.md) set the scope. Implement a credential-free preview and a one-shot Bluesky publisher for Starfleet Jobs and Star Trek: Grand Designs. Use Python, the existing JSON5 and Tracery assets, the fleet's tagged `atproto-post` tarball, SQLite and systemd user timers.

## Runner and generation

- [x] Write CLI tests for anonymous preview, Grand Designs corpora and authored replies, impossible lengths, and rejection of unconfigured bot IDs. Run them against the old entry point.
- [x] Use `bot.py` as the entry point for `preview BOT`, `whoami BOT`, and `publish BOT`. Read bot definitions from `bots.json`. Put JSON5 and fresh Tracery expansion in `utils/tracery.py`. Keep a whole draft for Jobs and split a single episode into lines for Grand Designs. Bound candidate attempts.
- [x] Replace the lock with the direct dependencies and the release tarball. Run previews for both shipped grammars with the clean environment.

## Publishing and deployment

- [x] Test the real library with a fake PDS for account mismatch, UTF-8 facets, reply references, repeat calls on the same day, and a 503 after a root post. Verify that no second thread starts and the status is recorded as unknown.
- [x] Keep authentication, facets and posting in `utils/bluesky.py`. Require an explicitly configured DID for writes. In `utils/ledger.py`, claim one UTC slot per account and bot before posting and store each confirmed part. Use private environment variables for credentials and output sanitized failures.
- [x] Set up opt-in, daily systemd user timers with journal logging and independent accounts. Update README and environment examples. Replace or remove the legacy paths that have embedded credentials or log them. Verify the test suite, locked installation, unit syntax and current-tree credential cleanup.

Live authentication, moderation, revocation and rollout depend on access to the two accounts. Cross-run refresh belongs in the shared library before restoring a higher cadence.
