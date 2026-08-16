// Devpost thumbnail — 1920x1280 (3:2). Must read at ~400px wide in a submission gallery,
// so: one idea, huge type, and the single number that carries the whole pitch.
import { chromium } from '@playwright/test';

const HTML = `<html><head><style>
  *{margin:0;padding:0;box-sizing:border-box}
  body{width:1920px;height:1280px;background:
       radial-gradient(1100px 700px at 78% 30%, #1a1230 0%, transparent 60%),
       radial-gradient(900px 600px at 12% 85%, #06222b 0%, transparent 60%), #0b0e14;
       color:#e6e9ef;font-family:'Space Grotesk','Helvetica Neue',sans-serif;
       display:flex;flex-direction:column;justify-content:center;padding:0 120px;position:relative}
  .badge{display:inline-flex;align-items:center;gap:14px;align-self:flex-start;
         font-family:'JetBrains Mono',monospace;font-size:25px;color:#22d3ee;
         border:1px solid #22d3ee44;border-radius:999px;padding:13px 28px;margin-bottom:44px}
  h1{font-size:158px;font-weight:700;letter-spacing:-.035em;line-height:.96}
  .tag{font-size:46px;color:#a9b2c7;margin-top:8px;line-height:1.34;max-width:1080px}
  .rule{width:132px;height:6px;background:#a78bfa;border-radius:3px;margin:40px 0 36px}
  .foot{display:flex;gap:56px;margin-top:52px;padding-top:34px;border-top:1px solid #1e2536;font-family:'JetBrains Mono',monospace;font-size:26px;color:#7C86A0}
  .foot b{color:#e6e9ef;font-weight:500}
  .card{position:absolute;right:120px;top:50%;transform:translateY(-50%);
        width:420px;background:#141824;border:1px solid #2b3550;border-radius:22px;
        padding:36px 38px;box-shadow:0 30px 80px rgba(0,0,0,.55)}
  .card .lbl{font-family:'JetBrains Mono',monospace;font-size:19px;color:#a78bfa;
             letter-spacing:.13em;margin-bottom:20px}
  .pct{font-size:132px;font-weight:700;line-height:1;letter-spacing:-.03em}
  .pctsub{font-size:25px;color:#8a95b1;margin-top:10px}
  .bar{height:7px;background:#232938;border-radius:4px;margin-top:26px;overflow:hidden}
  .bar i{display:block;height:100%;width:97%;background:linear-gradient(90deg,#7c5cf0,#a78bfa)}
  .fix{margin-top:26px;font-size:22px;color:#34d399;font-family:'JetBrains Mono',monospace}
  .fixtext{margin-top:12px;font-size:22px;color:#c3cad9;line-height:1.5}
</style></head><body>
  <span class="badge">CockroachDB × AWS — Agentic Memory</span>
  <h1>DejaView</h1>
  <div class="rule"></div>
  <div class="tag">The on-call agent that remembers<br/>what actually fixed it last time.</div>
  <div class="foot">
    <span>memory <b>CockroachDB vector index</b></span>
    <span>recall <b>2.5&thinsp;ms</b></span>
    <span>survives <b>being killed mid-run</b></span>
  </div>
  <div class="card">
    <div class="lbl">RECALLED MEMORY</div>
    <div class="pct">97%</div>
    <div class="pctsub">match · 9 days ago</div>
    <div class="bar"><i></i></div>
    <div class="fix">✓ What fixed it last time</div>
    <div class="fixtext">Raised max_connections 100 → 400 and added a circuit breaker.</div>
  </div>
</body></html>`;

const b = await chromium.launch();
const p = await b.newPage({ viewport: { width: 1920, height: 1280 }, deviceScaleFactor: 1 });
await p.setContent(HTML, { waitUntil: 'load' });
await p.screenshot({ path: '/tmp/dejaview-video/devpost-thumbnail.png' });
await b.close();
console.log('thumbnail written');
