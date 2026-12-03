# Starfleet labeler setup

Use `@labeler.verylittlegravitas.com` for the Bluesky labeler account and `https://labeler.bsky.verylittlegravitas.com` for the label service. The handle and the service endpoint serve different protocol functions. The atcute/SQLite prototype is the starting point for the service. [Labeler service identity](https://atproto.com/specs/label#labeler-service-identity) · [Local benchmark](starfleet-interactions-infrastructure.md#atcute-with-sqlite-on-ubuntuplex)

## Account and DNS

Create a dedicated Bluesky account with a temporary `.bsky.social` handle and verify its email. Resolve the temporary handle to get its DID. Add the following records in the Very Little Gravitas Gandi account. The fleet's existing DNS credential covers `rayandhon.com`, so the records in this table are entered through the VLG account. [Fleet public DNS](https://github.com/danhon/reverse-proxy/blob/main/docs-site/docs/public-domains.md) · [AT Protocol handle verification](https://atproto.com/specs/handle#dns-txt-method)

| Name relative to `verylittlegravitas.com` | Type | Value |
| --- | --- | --- |
| `_atproto.labeler` | TXT | `did=<new account DID>` |
| `labeler.bsky` | CNAME | `wan.rayandhon.com.` |
| `_acme-challenge.labeler.bsky` | CNAME | `_acme-challenge-starfleet-labeler.rayandhon.com.` |

After the TXT record resolves, change the account handle in Bluesky and verify that both the handle lookup and the DID document agree. Put the service behind the fleet proxy with public label queries and WebSocket subscriptions, and keep the administrative writer private. The public route needs a service issue and the fleet's `fleet-ok: internet` approval. Verify certificate issuance and a WebSocket upgrade before adding the service endpoint to the DID. [Fleet public route requirements](https://github.com/danhon/reverse-proxy/blob/main/docs-site/docs/services/conventions.md#net-5) · [Handle resolution](https://atproto.com/specs/handle)

## Declare the pilot labels

Generate the pilot policy from the shipped grammar with `uv run --locked python prototype/refresh_tracery_examples.py --label-policies`. It emits the five job titles and six rank-and-job values in the preview. The labels use informational severity and no blurring. The final copy and rendering can be checked with a subscriber before opening self-service. [Bluesky label declaration](https://github.com/bluesky-social/bsky-docs/blob/main/docs/advanced-guides/moderation.md#labeler-declarations)

Generate a dedicated signing key on the host and back it up with the durable SQLite label history through the fleet backup workflow. Add the public verification key and the HTTPS service to the account's DID document in a one-time update. The account owner completes full sign-in and the emailed identity confirmation in a local setup prompt. Publish the generated policy in the account's `app.bsky.labeler.service/self` record. Use one opt-in test account to verify a grant, a rank change, and a removal through the Bluesky app. [Bluesky PDS identity confirmation](https://github.com/bluesky-social/atproto/blob/main/packages/pds/src/api/com/atproto/identity/signPlcOperation.ts) · [Label signatures](https://atproto.com/specs/label#signatures)
