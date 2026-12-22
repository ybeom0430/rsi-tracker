// Cloudflare Worker: presses GitHub's "Run workflow" button for rsi-tracker on time
// (GitHub's own scheduled runs are often hours late or skipped).
// Needs one secret on the Worker: GH_TOKEN = a GitHub fine-grained token for ybeom0430/rsi-tracker with Actions: Read and write.
// Cron triggers (UTC, set on the Worker's Settings > Triggers):
//   7 1-6 * * MON-FRI    장중 신호   10:07~15:07 KST
//   55 6 * * MON-FRI     매일 갱신   15:55 KST (코스피 마감 직후)
//   10 11 * * MON-FRI    매일 갱신   20:10 KST (한 번 더 확인)
//   43 22 * * MON-FRI    매일 갱신   다음 날 07:43 KST (미국 마감 후, 토요일 아침엔 종목 차트도)
const REPO = 'ybeom0430/rsi-tracker';

async function dispatch(env, workflow) {
  const r = await fetch(`https://api.github.com/repos/${REPO}/actions/workflows/${workflow}/dispatches`, {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${env.GH_TOKEN}`,
      Accept: 'application/vnd.github+json',
      'X-GitHub-Api-Version': '2022-11-28',
      'User-Agent': 'rsi-tracker-cron',
    },
    body: JSON.stringify({ ref: 'main' }),
  });
  const text = r.status === 204 ? 'ok' : await r.text();
  console.log(workflow, r.status, text);
  return [r.status, text];
}

export default {
  async scheduled(event, env, ctx) {
    const t = new Date(event.scheduledTime), h = t.getUTCHours(), m = t.getUTCMinutes();
    const workflow = m === 7 && h >= 1 && h <= 6 ? 'intraday.yml' : 'daily.yml';
    ctx.waitUntil(dispatch(env, workflow));
  },
  async fetch() {
    return new Response('rsi-tracker cron worker: runs on a schedule only.', { headers: { 'content-type': 'text/plain; charset=utf-8' } });
  },
};
