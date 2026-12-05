import { request } from "node:http";

export class LabelChanged extends Error {
  constructor(value) {
    super("Label changed since the selection was made");
    this.value = value;
  }
}

export function labelerAccess({ origin, socketPath, fetcher = fetch }) {
  async function read(did) {
    const url = new URL("/xrpc/com.atproto.label.queryLabels", origin);
    url.searchParams.set("uriPatterns", did);
    url.searchParams.set("limit", "250");
    const assignments = { job: null, posting: null };
    const signal = AbortSignal.timeout(5000);
    for (let page = 0; page < 128; page++) {
      const response = await fetcher(url, { redirect: "error", signal });
      if (!response.ok) throw new Error("Label read failed");
      const { labels, cursor } = await response.json();
      if (!Array.isArray(labels) || labels.length > 250) throw new Error("Invalid label page");
      // queryLabels returns historical changes in ascending sequence order.
      for (const label of labels) {
        if (label.uri !== did || typeof label.val !== "string" || !label.val.startsWith("sf-")) continue;
        const slot = label.val.startsWith("sf-posting-") ? "posting" : "job";
        if (!label.neg) assignments[slot] = label.val;
        else if (assignments[slot] === label.val) assignments[slot] = null;
      }
      if (labels.length < 250) return assignments;
      if (typeof cursor !== "string" || !/^[1-9][0-9]*$/.test(cursor) ||
          BigInt(cursor) <= BigInt(url.searchParams.get("cursor") ?? "0")) throw new Error("Invalid label cursor");
      url.searchParams.set("cursor", cursor);
    }
    throw new Error("Label history exceeded the read limit");
  }

  function write(did, slot, value, expected) {
    const body = JSON.stringify({ did, value, expected });
    const path = slot === "job" ? "/assignment/conditional" : "/assignment/posting/conditional";
    return new Promise((resolve, reject) => {
      const outgoing = request({ socketPath, path, method: "PUT", signal: AbortSignal.timeout(5000),
        headers: { "Content-Type": "application/json", "Content-Length": Buffer.byteLength(body) },
      }, async incoming => {
        try {
          if (![200, 409].includes(incoming.statusCode)) throw new Error("Label write failed");
          let result = "";
          for await (const chunk of incoming) {
            result += chunk;
            if (result.length > 2048) throw new Error("Invalid label response");
          }
          const confirmation = JSON.parse(result);
          if (incoming.statusCode === 409 && confirmation.error === "LabelChanged" &&
              (confirmation.value === null || typeof confirmation.value === "string")) {
            throw new LabelChanged(confirmation.value);
          }
          if (incoming.statusCode !== 200) throw new Error("Label write failed");
          if (confirmation.value !== value) throw new Error("Invalid label confirmation");
          resolve(confirmation.value);
        } catch (error) {
          incoming.destroy();
          reject(error);
        }
      });
      outgoing.once("error", reject);
      outgoing.end(body);
    });
  }
  return { read, write };
}
