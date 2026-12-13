// Cloudflare Worker that asks GitHub to redraw the Kindle dashboard.
//
// GitHub's own `schedule` trigger proved unreliable for this repo (hours
// without a run), while Cloudflare cron triggers fire on time. On each cron
// tick this calls the workflow_dispatch API for render.yml.
//
// Secret: GITHUB_TOKEN — a fine-grained token limited to the kindle-fridge
// repository with "Actions: Read and write" only. Set it with:
//   npx wrangler secret put GITHUB_TOKEN

const REPO = "nottsaifuture/kindle-fridge";
const WORKFLOW = "render.yml";

// Draw once a day, just after midnight London time, so the new day's page
// is ready when the Kindle wakes at 00:30: at 00:10, and again at 00:15 in
// case the first run fails. (The Kindle's 06:30 wake-up reuses it.)
// Cron runs in UTC, so London summer/winter time is worked out here: the
// cron fires at both 23:xx and 00:xx UTC and only the London-midnight one
// draws.
const FIRST = 5; // 00:05
const LAST = 20; // up to 00:20

export function londonMinutes(date) {
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Europe/London",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(date);
  const get = (type) => Number(parts.find((p) => p.type === type).value);
  return get("hour") * 60 + get("minute");
}

export default {
  async scheduled(event, env, ctx) {
    const minutes = londonMinutes(new Date(event.scheduledTime));
    if (minutes < FIRST || minutes >= LAST) return; // not London's midnight hour

    const response = await fetch(
      `https://api.github.com/repos/${REPO}/actions/workflows/${WORKFLOW}/dispatches`,
      {
        method: "POST",
        headers: {
          Authorization: `Bearer ${env.GITHUB_TOKEN}`,
          Accept: "application/vnd.github+json",
          "X-GitHub-Api-Version": "2022-11-28",
          "User-Agent": "kindle-fridge-trigger",
        },
        body: JSON.stringify({ ref: "main" }),
      },
    );
    if (!response.ok) {
      // Shows up as a failed invocation in the Cloudflare dashboard.
      throw new Error(`GitHub answered ${response.status}: ${await response.text()}`);
    }
  },

  // No public endpoint: the Worker only runs on its timer.
  async fetch() {
    return new Response("Not found", { status: 404 });
  },
};
