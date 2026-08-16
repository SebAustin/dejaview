# Demo video — how it was made, and how to remake it

Two cuts, both 1920×1080 H.264:

| File | Runtime | Audio | Use |
|---|---|---|---|
| `launch/dejaview-demo-narrated.mp4` | **2:49.4** | AAC, synthesized narration | **Submit this one.** Watchable as-is. |
| `launch/dejaview-demo.mp4` | **2:56.5** | silent | Record your own voice over it instead. |

The narration is macOS `say` (voice *Samantha*, 190 wpm), generated from
[`docs/VIDEO_SCRIPT.md`](../../docs/VIDEO_SCRIPT.md) by `narrate.py` — a synthetic voice, not a
human read. If you'd rather use your own voice, use the silent cut; the script carries per-beat
word budgets so a live read lands on the same beats.

`narrate.py` measures each beat's real audio length and stretches that beat's *visuals* to fit,
rather than squeezing speech into fixed slots — so nothing sounds rushed. It raises the speaking
rate in steps only if the natural read would breach the <3:00 limit (it did: 170 wpm ran to
3:00.4, so 190 wpm was selected automatically).

## Everything on screen is real

No mockups, no design-tool comps, no retyped terminal output.

- **Dashboard frames** are screenshots of the actual app built with `VITE_MOCK=0` and pointed
  at a real local API backed by a real CockroachDB. The similarity (**97%**, i.e. 0.9683), the
  **2.538 ms** recall latency, the incident ids and the cited resolution text are all read off
  a live run — not fixtures. This matters because the narration claims "not a mock"; an earlier
  capture pass used mock mode (which shows 92% / 240 ms) and was thrown away for exactly that
  reason.
- **Terminal frames** are the verbatim stdout of `make demo-video`, sliced by line number from
  a captured log and syntax-highlighted for legibility. The text is never edited — if a beat
  didn't produce its evidence, the frame would show that.

## Reproduce it

```bash
# 1. Real backend
cockroach start-single-node --insecure --store=/tmp/dv-video &
cockroach sql --insecure -e "CREATE DATABASE IF NOT EXISTS dejaview;"
export DATABASE_URL="postgresql://root@localhost:26257/dejaview?sslmode=disable" API_KEY=demo-key
make migrate

# 2. Terminal beats -> a log the renderer slices
make demo-video ARGS="--no-pause --json-out /tmp/dejaview-video/evidence.json" \
  > /tmp/dejaview-video/demo_video.log

# 3. Dashboard frames, against that same real backend (NOT mock mode)
make demo-local &                       # serves the real API on :8080
cd web && VITE_MOCK=0 VITE_API_BASE_URL=http://127.0.0.1:8080 VITE_API_KEY=demo-key \
  npx vite build --outDir /tmp/dejaview-video/dist-real
npx vite preview --outDir /tmp/dejaview-video/dist-real --port 4401 &
node capture_dashboard.mjs             # from launch/video/, needs @playwright/test from web/

# 4. Title cards + terminal frames
node render_frames.mjs

# 5. Assemble (durations in concat.txt match docs/VIDEO_SCRIPT.md's beats)
ffmpeg -y -f concat -safe 0 -i concat.txt \
  -vf "fps=25,format=yuv420p,fade=t=in:st=0:d=0.8,fade=t=out:st=175.5:d=1.2" -t 176.5 \
  -c:v libx264 -preset medium -crf 20 -movflags +faststart dejaview-demo.mp4
```

**The `-t 176.5` cap is load-bearing.** The hackathon requires under 3:00. ffmpeg's concat
demuxer holds the final image past the sum of the listed durations — the first encode came out
at 3:04 and would have been non-compliant. Always re-check with:

```bash
ffprobe -v error -show_entries format=duration -of csv=p=0 dejaview-demo.mp4
```

## Beat map

| # | Frame | Secs | What it proves |
|---|---|---|---|
| 1 | `card_open` | 10 | Thesis: CockroachDB *is* the memory |
| 2 | `term_b1` | 15 | A real seeded history exists in the database |
| 3 | `real_detail_hero` → `_diagnosis` → `_timeline` | 40 | **Hero.** Real recall at 97% in 2.538 ms, citing the fix that worked |
| 4 | `term_b2` | 20 | `EXPLAIN`: `vector search` on `memories_embedding_cos_idx`, no full scan |
| 5 | `term_b6` | 30 | Memory vs no-memory, `search_memory` genuinely withheld from the control |
| 6 | `term_b7` | 25 | Killed mid-run, resumed from checkpoints, zero duplicate side-effects |
| 7 | `card_tools` | 25 | Honest scope: 2 of 4 CockroachDB tools, Claude access pending |
| 8 | `real_board` → `card_close` | 13 | Close on the thesis |

Beat 7 is deliberate. The project's recurring failure mode through seven verification rounds
was claims outrunning implementation; stating plainly what wasn't used is what makes the rest
credible to a judge who checks.
