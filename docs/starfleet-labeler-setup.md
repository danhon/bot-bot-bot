# Starfleet labeler setup

Use `@labeler.verylittlegravitas.com` for the Bluesky labeler account and `https://labeler.bsky.verylittlegravitas.com` for the label service. The handle and the service endpoint serve different protocol functions. The atcute/SQLite prototype is the starting point for the service. [Labeler service identity](https://atproto.com/specs/label#labeler-service-identity) · [Local benchmark](starfleet-interactions-infrastructure.md#atcute-with-sqlite-on-ubuntuplex)

## Account and DNS

The dedicated account `@vlg-labeler.bsky.social` resolves to `did:plc:cdoit3uhk7o3arr2e63u7np4`. Add the following records in the Very Little Gravitas Gandi account. The fleet's existing DNS credential covers `rayandhon.com`, so the records in this table are entered through the VLG account. [Fleet public DNS](https://github.com/danhon/reverse-proxy/blob/main/docs-site/docs/public-domains.md) · [AT Protocol handle verification](https://atproto.com/specs/handle#dns-txt-method)

| Name relative to `verylittlegravitas.com` | Type | Value |
| --- | --- | --- |
| `_atproto.labeler` | TXT | `did=did:plc:cdoit3uhk7o3arr2e63u7np4` |
| `labeler.bsky` | CNAME | `wan.rayandhon.com.` |
| `_acme-challenge.labeler.bsky` | CNAME | `_acme-challenge-starfleet-labeler.rayandhon.com.` |

After the TXT record resolves, change the account handle in Bluesky and verify that both the handle lookup and the DID document agree. Put the service behind the fleet proxy with public label queries and WebSocket subscriptions, and keep the administrative writer private. The public route needs a service issue and the fleet's `fleet-ok: internet` approval. Verify certificate issuance and a WebSocket upgrade before adding the service endpoint to the DID. [Fleet public route requirements](https://github.com/danhon/reverse-proxy/blob/main/docs-site/docs/services/conventions.md#net-5) · [Handle resolution](https://atproto.com/specs/handle)

Gandi's three authoritative nameservers and Cloudflare returned all three records on December 3, 2026. Bluesky's entryway returned the expected DID for the custom handle. In the Bluesky account, use Settings → Account → Handle → I have my own domain, enter `labeler.verylittlegravitas.com`, and choose **Verify DNS Record**. [Bluesky's domain-handle guide](https://bsky.social/about/blog/4-28-2023-domain-handle-tutorial)

## Private service

The Compose file in `labeler/` stages the atcute service with a 256 MiB memory cap and no host port. It reads the DID and file locations from the local environment. Its SQLite database persists in the `label-data` volume. The generated policies and signing key are mounted read-only. The public listener serves label queries and WebSocket subscriptions. The opt-in assignment writer accepts `PUT /assignment` over a mode-600 Unix socket only. Its JSON body is `{"did":"<subject DID>","value":"<label identifier>"}`. Set `value` to `null` to remove the assignment. The service validates values against the policy and commits both events of a rank switch together. A repeated assignment is idempotent.

The localhost smoke test used a throwaway key and synthetic accounts. It verified that the public listener denies a write, the private socket has mode 600, simultaneous identical requests create a single assignment, rank switching negates the old value, and removal works after restart. Public ingress and AppView ingestion are separate deployment checks.

## Declare the pilot labels

Generate the pilot policy from the shipped grammar with `uv run --locked python prototype/refresh_tracery_examples.py --label-policies`. It emits the five job titles and six rank-and-job values in the preview. The labels use informational severity and no blurring. The final copy and rendering can be checked with a subscriber before opening self-service. [Bluesky label declaration](https://github.com/bluesky-social/bsky-docs/blob/main/docs/advanced-guides/moderation.md#labeler-declarations)

Generate a dedicated signing key on the host and back it up with the durable SQLite label history through the fleet backup workflow. Add the public verification key and the HTTPS service to the account's DID document in a one-time update. The account owner completes full sign-in and the emailed identity confirmation in a local setup prompt. Publish the generated policy in the account's `app.bsky.labeler.service/self` record. Use one opt-in test account to verify a grant, a rank change, and a removal through the Bluesky app. [Bluesky PDS identity confirmation](https://github.com/bluesky-social/atproto/blob/main/packages/pds/src/api/com/atproto/identity/signPlcOperation.ts) · [Label signatures](https://atproto.com/specs/label#signatures)
