import { JoseKey } from "@atproto/jwk-jose";
import { NodeOAuthClient } from "@atproto/oauth-client-node";
import { createSafeFetch } from "@atproto-labs/fetch-node";

export const PICKER_PATH = "/starfleetjobs/labels/";
export const AUTH_PATH = PICKER_PATH + "auth/";

export async function createOAuth(origin, state, {
  fetcher = createSafeFetch({ allowImplicitRedirect: true, allowIpHost: false }), handleResolver,
} = {}) {
  return new NodeOAuthClient({
    fetch: fetcher,
    handleResolver,
    clientMetadata: {
      client_id: origin + AUTH_PATH + "client-metadata.json",
      client_name: "Starfleet Jobs Label Picker",
      client_uri: origin + PICKER_PATH,
      redirect_uris: [origin + AUTH_PATH + "callback"],
      grant_types: ["authorization_code"],
      scope: "atproto",
      response_types: ["code"],
      application_type: "web",
      token_endpoint_auth_method: "private_key_jwt",
      token_endpoint_auth_signing_alg: "ES256",
      dpop_bound_access_tokens: true,
      jwks_uri: origin + AUTH_PATH + "jwks.json",
    },
    keyset: [await JoseKey.fromJWK(state.key)],
    stateStore: state.flows,
    // The OAuth exchange proves identity. The picker keeps its own short local
    // session and does not retain any PDS access or refresh token.
    sessionStore: {
      async set(_did, entry) {
        if (entry.tokenSet.scope !== "atproto") throw new Error("Expected identity-only authorization");
      },
      async get() {},
      async del() {},
    },
  });
}
