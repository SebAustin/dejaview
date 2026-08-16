#!/usr/bin/env python3
"""Generate per-beat narration with macOS `say`, then rebuild the cut to match the audio.

Rather than squeezing speech into pre-set slots (which makes narration sound rushed), this
measures each beat's real audio length and stretches that beat's visuals to fit. The hackathon's
hard <3:00 limit is enforced at the end: if the natural read overruns, the speaking rate is
raised in small steps and everything is regenerated, rather than silently clipping the audio.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "docs" / "VIDEO_SCRIPT.md"
WORK = Path("/tmp/dejaview-video")
AUDIO = WORK / "audio"
FRAMES = WORK / "frames"
VOICE = "Samantha"
LIMIT_S = 178.0  # hard ceiling; hackathon requires < 3:00
HEAD_PAD, TAIL_PAD = 0.45, 0.75  # breathing room around each beat's speech

# Which still(s) carry each beat, in script order.
BEAT_FRAMES: list[list[str]] = [
    ["card_open"],
    ["term_b1"],
    ["real_detail_hero", "real_detail_diagnosis", "real_detail_timeline"],
    ["term_b2"],
    ["term_b6"],
    ["term_b7"],
    ["card_tools"],
    ["real_board", "card_close"],
]


@dataclass(frozen=True)
class Beat:
    idx: int
    text: str
    frames: list[str]


def load_beats() -> list[Beat]:
    lines = SCRIPT.read_text().splitlines()
    rows = [ln for ln in lines if re.match(r"^\| \*\*[012]:", ln)]
    beats = []
    for i, row in enumerate(rows):
        cells = [c.strip() for c in row.strip().strip("|").split("|")]
        text = cells[2].strip().strip('"')
        # Strip markdown emphasis so the synth doesn't read asterisks aloud.
        text = re.sub(r"[*_`]", "", text)
        beats.append(Beat(i, text, BEAT_FRAMES[i]))
    return beats


def synth(beat: Beat, wpm: int) -> float:
    """Render one beat to wav; return its duration in seconds."""
    aiff, wav = AUDIO / f"b{beat.idx}.aiff", AUDIO / f"b{beat.idx}.wav"
    subprocess.run(["say", "-v", VOICE, "-r", str(wpm), "-o", str(aiff), beat.text], check=True)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(aiff), "-ar", "48000", "-ac", "2", str(wav)],
        check=True,
    )
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(wav)],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(out.stdout.strip())


def main() -> int:
    AUDIO.mkdir(parents=True, exist_ok=True)
    beats = load_beats()

    for wpm in (170, 180, 190, 200):
        durs = [synth(b, wpm) for b in beats]
        total = sum(d + HEAD_PAD + TAIL_PAD for d in durs)
        print(f"rate={wpm} wpm -> speech {sum(durs):.1f}s, with padding {total:.1f}s")
        if total <= LIMIT_S:
            break
    else:
        print("ERROR: cannot fit under the limit even at 200 wpm")
        return 1

    # Per-beat segment length = padded speech length, split evenly across that beat's stills.
    plan = []
    for beat, d in zip(beats, durs, strict=True):
        seg = d + HEAD_PAD + TAIL_PAD
        per = seg / len(beat.frames)
        plan.append(
            {
                "beat": beat.idx,
                "audio": round(d, 3),
                "segment": round(seg, 3),
                "frames": beat.frames,
                "per_frame": round(per, 3),
            }
        )

    (WORK / "narration_plan.json").write_text(json.dumps(plan, indent=2))

    # concat manifest for the visuals
    lines = []
    for p in plan:
        for f in p["frames"]:
            lines.append(f"file '{FRAMES}/{f}.png'")
            lines.append(f"duration {p['per_frame']:.3f}")
    lines.append(f"file '{FRAMES}/{plan[-1]['frames'][-1]}.png'")
    (WORK / "concat_narrated.txt").write_text("\n".join(lines) + "\n")

    # audio track: each beat = head silence + speech + tail silence, concatenated
    parts = []
    for p in plan:
        parts.append(f"file '{AUDIO}/sil_head.wav'")
        parts.append(f"file '{AUDIO}/b{p['beat']}.wav'")
        parts.append(f"file '{AUDIO}/sil_tail.wav'")
    (WORK / "concat_audio.txt").write_text("\n".join(parts) + "\n")

    for name, secs in (("sil_head", HEAD_PAD), ("sil_tail", TAIL_PAD)):
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=channel_layout=stereo:sample_rate=48000",
                "-t",
                str(secs),
                str(AUDIO / f"{name}.wav"),
            ],
            check=True,
        )

    print(f"\ntotal runtime: {sum(p['segment'] for p in plan):.1f}s")
    print("wrote concat_narrated.txt, concat_audio.txt, narration_plan.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
