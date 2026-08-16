// Captures full-resolution frames of the REAL dashboard (mock mode) for the demo video.
// Every frame is the actual running app. Waits on real rendered content, not fixed sleeps.
import { chromium } from '@playwright/test';
import { mkdirSync } from 'node:fs';

const OUT = '/tmp/dejaview-video/frames';
const BASE = process.env.BASE_URL ?? 'http://localhost:4400';
const W = 1920, H = 1080;
mkdirSync(OUT, { recursive: true });

const shot = (page, name) => page.screenshot({ path: `${OUT}/${name}.png` });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function until(page, label, fn, { timeoutMs = 90000, pollMs = 120 } = {}) {
  const t0 = Date.now();
  for (;;) {
    if (await page.evaluate(fn)) return Date.now() - t0;
    if (Date.now() - t0 > timeoutMs) throw new Error(`timed out waiting for: ${label}`);
    await sleep(pollMs);
  }
}

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: W, height: H }, deviceScaleFactor: 1 });

// --- Board, wide (establishing + closing shot)
await page.goto(`${BASE}/`, { waitUntil: 'networkidle' });
await until(page, 'incident rows', () => document.querySelectorAll('a[href^="/incidents/"]').length >= 3);
await sleep(900);
await shot(page, 'board_wide');

// --- Hero: the Recalled Memories panel populating.
await page.goto(`${BASE}/incidents/incident-b-checkout-pool-live`, { waitUntil: 'networkidle' });
await shot(page, 'detail_00_arrive');

// At >=1440px the rail is always open; the panel fills in ~9s as the mock agent run progresses.
// Poll fast so we catch the similarity count-up rather than only its settled state.
const ms = await until(page, 'similarity percentages rendered', () => /\d+%/.test(document.body.innerText), { pollMs: 80 });
console.log(`recall populated after ~${ms}ms`);

for (let i = 0; i < 14; i++) {
  await shot(page, `detail_recall_${String(i).padStart(2, '0')}`);
  await sleep(90);
}
await sleep(2000);
await shot(page, 'detail_recall_settled');

// Diagnosis + proposed remediation — "the fix that worked last time".
await until(page, 'proposed remediation', () => /proposed remediation/i.test(document.body.innerText));
await page.evaluate(() => {
  const el = [...document.querySelectorAll('*')].find(
    (e) => e.children.length === 0 && /PROPOSED REMEDIATION/i.test(e.textContent || ''),
  );
  if (el) el.scrollIntoView({ block: 'center' });
});
await sleep(800);
await shot(page, 'detail_diagnosis');

// Reasoning timeline — every step is a CockroachDB checkpoint.
await page.evaluate(() => {
  const h = [...document.querySelectorAll('h2')].find((e) => /reasoning timeline/i.test(e.textContent || ''));
  if (h) h.scrollIntoView({ block: 'start' });
});
await sleep(800);
await shot(page, 'detail_timeline');

// Honest counter-example: no precedent above threshold.
await page.goto(`${BASE}/incidents/incident-cert-novel`, { waitUntil: 'networkidle' });
await sleep(3000);
await shot(page, 'detail_first_encounter');

await browser.close();
console.log('captured dashboard frames ->', OUT);
