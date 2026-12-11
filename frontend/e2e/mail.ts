import type { APIRequestContext } from "@playwright/test";

const MAILPIT = process.env.MAILPIT_URL ?? "http://localhost:8026";

/** Polls Mailpit for the newest email to `to` and returns the first link matching `pattern`. */
export async function linkFromEmail(request: APIRequestContext, to: string, pattern: RegExp): Promise<string> {
  for (let i = 0; i < 30; i++) {
    const search = await request.get(`${MAILPIT}/api/v1/search`, { params: { query: `to:"${to}"` } });
    const messages = (await search.json()).messages ?? [];
    if (messages.length) {
      const message = await (await request.get(`${MAILPIT}/api/v1/message/${messages[0].ID}`)).json();
      const match = String(message.Text ?? "").match(pattern);
      if (match) return match[0];
    }
    await new Promise((r) => setTimeout(r, 1000));
  }
  throw new Error(`No email matching ${pattern} for ${to}`);
}
