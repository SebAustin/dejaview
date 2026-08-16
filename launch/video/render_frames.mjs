// Renders the demo video's terminal beats and title cards to 1920x1080 PNGs.
// Terminal text is REAL captured output from `make demo-video` — never retyped or edited.
import { chromium } from '@playwright/test';
import { readFileSync, mkdirSync } from 'node:fs';

const OUT = '/tmp/dejaview-video/frames';
mkdirSync(OUT, { recursive: true });

const log = readFileSync('/tmp/dejaview-video/demo_video.log', 'utf8').split('\n');
/** Slice the captured log by 1-indexed line numbers, as `sed -n 'a,bp'` would. */
const slice = (a, b) => log.slice(a - 1, b).join('\n');

const esc = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

// Design tokens lifted from the app so the video is visually one piece with the product.
const CSS = `
  @font-face { font-family: 'JB'; src: local('JetBrains Mono'), local('Menlo'), local('monospace'); }
  * { margin:0; padding:0; box-sizing:border-box; }
  body { width:1920px; height:1080px; background:#0b0e14; color:#e6e9ef;
         font-family:'JetBrains Mono','Menlo',monospace; overflow:hidden; }
  .wrap { padding:56px 72px; height:100%; display:flex; flex-direction:column; }
  .chrome { display:flex; align-items:center; gap:10px; margin-bottom:26px; }
  .dot { width:13px; height:13px; border-radius:50%; }
  .kicker { margin-left:14px; color:#7C86A0; font-size:19px; letter-spacing:.06em; }
  pre { font-size:20px; line-height:1.48; white-space:pre-wrap; word-break:break-word; flex:1; }
  .hl  { color:#a78bfa; }               /* memory violet */
  .ok  { color:#34d399; }
  .dim { color:#7C86A0; }
  .card { height:100%; display:flex; flex-direction:column; justify-content:center;
          align-items:center; text-align:center; gap:26px; padding:0 200px; }
  .title { font-family:'Space Grotesk','Helvetica Neue',sans-serif; font-size:104px;
           font-weight:700; letter-spacing:-.02em; }
  .sub   { font-family:'Space Grotesk','Helvetica Neue',sans-serif; font-size:36px;
           color:#8a95b1; line-height:1.42; }
  .badge { font-size:20px; color:#22d3ee; border:1px solid #22d3ee55; border-radius:999px;
           padding:9px 20px; letter-spacing:.09em; }
  table { border-collapse:collapse; font-size:26px; margin-top:8px; }
  td { padding:11px 26px; border-bottom:1px solid #232938; text-align:left; }
  td.k { color:#8a95b1; } td.v { color:#e6e9ef; }
  td.no { color:#f87171; } td.yes { color:#34d399; }
`;

/** Colourise the real output: highlight the lines that carry the proof. */
function paint(text) {
  return esc(text)
    .replace(/(vector search|memories@memories_embedding_cos_idx)/g, '<span class="hl">$1</span>')
    .replace(/(yes|no dupes|0\.9683|97%|zero duplicate side-effects:\s+yes)/g, '<span class="ok">$1</span>')
    .replace(/^(\s*(?:full table scan|uses vector search index).*)$/gm, '<span class="ok">$1</span>');
}

const terminal = (kicker, body) => `<html><head><style>${CSS}</style></head><body><div class="wrap">
  <div class="chrome">
    <span class="dot" style="background:#ff5f57"></span>
    <span class="dot" style="background:#febc2e"></span>
    <span class="dot" style="background:#28c840"></span>
    <span class="kicker">${esc(kicker)}</span>
  </div><pre>${paint(body)}</pre></div></body></html>`;

const card = (title, sub, badge) => `<html><head><style>${CSS}</style></head><body><div class="card">
  ${badge ? `<div class="badge">${esc(badge)}</div>` : ''}
  <div class="title">${title}</div>
  <div class="sub">${sub}</div>
</div></body></html>`;

const FRAMES = {
  card_open: card(
    'DejaView',
    'An incident-response agent whose memory<br/>is CockroachDB itself.',
    'CockroachDB × AWS — Agentic Memory',
  ),
  term_b1: terminal('make demo-video  —  B1: the memory before', slice(10, 26)),
  term_b2: terminal('B2: the vector index is real', slice(29, 51)),
  term_b6: terminal('B6: memory vs no-memory — same incident, same loop', slice(105, 120)),
  term_b7: terminal('B7: killed mid-run, resumed from CockroachDB', slice(138, 158)),
  card_tools: card(
    'Honest scope',
    `<table>
      <tr><td class="k">Distributed Vector Indexing</td><td class="v yes">used — production path, EXPLAIN-verified</td></tr>
      <tr><td class="k">Agent Skills Repo</td><td class="v yes">used — reviewed this schema, 6 findings</td></tr>
      <tr><td class="k">ccloud CLI</td><td class="v no">not used</td></tr>
      <tr><td class="k">Managed MCP Server</td><td class="v no">not used</td></tr>
      <tr><td class="k">Bedrock Titan embeddings</td><td class="v yes">live-verified</td></tr>
      <tr><td class="k">Bedrock Claude reasoning</td><td class="v no">wired; model access pending</td></tr>
    </table>`,
    '2 of 4 CockroachDB tools — stated, not padded',
  ),
  card_close: card(
    'Memory that never goes down',
    'The vector index, the checkpoints, the resumability —<br/>one database, all of it verified on screen.',
    'DejaView',
  ),
};

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1 });
for (const [name, html] of Object.entries(FRAMES)) {
  await page.setContent(html, { waitUntil: 'load' });
  await page.screenshot({ path: `${OUT}/${name}.png` });
  console.log('rendered', name);
}
await browser.close();
