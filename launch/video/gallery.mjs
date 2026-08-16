// Devpost image gallery — 3:2 (1920x1280) cards wrapping the REAL captured screenshots.
// Each gets a caption bar so it stands alone when a judge scrolls the gallery without context.
import { chromium } from '@playwright/test';
import { readFileSync } from 'node:fs';

const FRAMES = '/tmp/dejaview-video/frames';
const OUT = '/tmp/dejaview-video/gallery';
const b64 = (p) => `data:image/png;base64,${readFileSync(p).toString('base64')}`;

const CARDS = [
  { file: 'real_detail_hero', title: 'The hero moment — recall with evidence',
    sub: 'A new incident recalls a 9-day-old precedent at 97% cosine similarity in 2.5&thinsp;ms, and proposes the fix that actually worked. Real run, real CockroachDB — not a mock.' },
  { file: 'term_b2', title: 'It is genuinely an index scan',
    sub: 'EXPLAIN on the recall query: <b>vector search</b> on <b>memories@memories_embedding_cos_idx</b>. No full table scan — the check a skeptical judge should ask for.' },
  { file: 'term_b6', title: 'Does memory actually help? A real control',
    sub: 'Same incident, same agent loop, twice — once with <b>search_memory</b> genuinely withheld from the model\'s toolConfig. Memory arm cites the precedent; control arm cites nothing.' },
  { file: 'term_b7', title: 'Killed mid-run, resumed from CockroachDB',
    sub: 'Crashed after step 2, resumed by a fresh holder reading only checkpoints. Zero duplicate side-effects, no replayed model calls.' },
  { file: 'real_board', title: 'The incident board',
    sub: 'Live triage across services, each incident carrying its own state machine and agent reasoning timeline.' },
  { file: 'detail_first_encounter', title: 'Honest when it has nothing',
    sub: 'No precedent above threshold? It says so, instead of inventing a match. The failure mode matters as much as the hit.' },
];

const css = `*{margin:0;padding:0;box-sizing:border-box}
 body{width:1920px;height:1280px;background:#0b0e14;color:#e6e9ef;
      font-family:'Space Grotesk','Helvetica Neue',sans-serif;display:flex;flex-direction:column}
 .shot{flex:1;overflow:hidden;position:relative;display:flex;align-items:flex-start;justify-content:center}
 .shot img{width:100%;display:block}
 .bar{padding:34px 66px 40px;border-top:1px solid #1e2536;background:#0d1119}
 h2{font-size:44px;font-weight:700;letter-spacing:-.02em}
 p{font-size:27px;color:#98a2ba;margin-top:12px;line-height:1.45;max-width:1640px}
 b{color:#a78bfa;font-weight:500}`;

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1920, height: 1280 }, deviceScaleFactor: 1 });
let n = 1;
for (const c of CARDS) {
  const html = `<html><head><style>${css}</style></head><body>
    <div class="shot"><img src="${b64(`${FRAMES}/${c.file}.png`)}"></div>
    <div class="bar"><h2>${c.title}</h2><p>${c.sub}</p></div></body></html>`;
  await page.setContent(html, { waitUntil: 'load' });
  await page.screenshot({ path: `${OUT}/${String(n).padStart(2, '0')}-${c.file}.png` });
  console.log('gallery', n, c.file);
  n++;
}
await browser.close();
