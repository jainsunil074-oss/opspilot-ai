"""Builds the OpsPilot demo video from the take-1 screencast frames, narration and title cards.

Pipeline: narration (macOS `say`, Samantha) -> per-scene clips cut from real recorded frames and retimed
to the narration -> concat -> MP4 (H.264/AAC, 1920x1080, 30 fps) with an embedded subtitle track.
FFmpeg runs in Docker (linuxserver/ffmpeg:7.1.1) so nothing is installed on the host.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

WORK = Path(__file__).resolve().parent
TAKE = WORK / "take1"
BUILD = WORK / "build"
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else WORK / "out"
VOICE, RATE = "Samantha", "165"
FPS = 30
LEAD_IN, TAIL = 0.6, 1.8  # silence before / after narration inside each scene

SCENES = [
    {
        "id": "01_intro",
        "title": "Introduction",
        "card": "title",
        "text": "Hi everyone. This is OpsPilot AI, a multi-agent DevOps incident analysis suite that automates "
        "incident investigation, remediation guidance and incident response.",
    },
    {
        "id": "02_dashboard",
        "title": "Dashboard",
        "ranges": [("dashboard_start", 0, "dashboard_end", 0)],
        "text": "This is the OpsPilot dashboard, running live in production on Render. DevOps and SRE teams see "
        "incidents by severity, incident trends, the most affected services, and execution statistics for "
        "every agent, all in one place.",
    },
    {
        "id": "03_upload",
        "title": "Upload incident logs",
        "ranges": [("upload_start", 0, "upload_end", 0)],
        "text": "Let's run a real scenario. Our payment service is hitting database connection timeouts, its "
        "connection pool is exhausted, and payments are failing. I upload the application log, give the "
        "incident a title, and start the analysis. OpsPilot returns an incident ID immediately and runs the "
        "workflow in the background.",
    },
    {
        "id": "04_agents",
        "title": "Multi-agent orchestration",
        "ranges": [("agents_start", 0, "agents_end", 0)],
        "text": "A LangGraph workflow orchestrates five specialised agents. The Log Reader parses and classifies the "
        "logs, the Remediation agent determines the probable root cause, and the Cookbook agent builds a "
        "runbook. These three have finished. The JIRA and Notification agents wait for a human decision.",
    },
    {
        "id": "05_analysis",
        "title": "Incident analysis",
        "ranges": [("analysis_start", 0, "rootcause_tab", 12.5)],
        "text": "Here is the completed incident: critical severity, a database connection failure in the payment "
        "service, also affecting checkout. Duplicate errors are grouped, with exact log lines and trace IDs "
        "as evidence. The root cause separates confirmed facts from hypotheses, with a confidence score. In "
        "this run, OpsPilot used its rule-based engine and curated remediation playbooks.",
    },
    {
        "id": "06_cookbook",
        "title": "Remediation cookbook",
        "ranges": [("cookbook_start", 0, "cookbook_end", 0)],
        "text": "The Cookbook agent turns the recommendations into a practical checklist, with expected results, "
        "validation checks and rollback guidance. Risky production changes are flagged for approval, and "
        "OpsPilot never runs commands itself.",
    },
    {
        "id": "07_approve",
        "title": "Human approval",
        "ranges": [
            ("approve_start", 0, "approve_end", 3.0),
            ("agents_all_start", 0, "agents_all_end", 0),
        ],
        "text": "Now an engineer reviews the analysis, adds a comment and approves. The decision is recorded in the "
        "audit log. Only then do the JIRA and Notification agents run, and the Agent Monitor shows all five "
        "agents completed successfully.",
    },
    {
        "id": "08_jira",
        "title": "Jira integration",
        "ranges": [("jira_start", 0, "jira_end", 0)],
        "crop": "crop=1920:815:0:140,pad=1920:1080:0:(oh-ih)/2:white",
        "text": "Here is the ticket the JIRA agent created for this incident, OPS-4, with highest priority, the "
        "incident summary, severity, affected services, the probable root cause, recommended actions and log "
        "references.",
    },
    {
        "id": "09_slack",
        "title": "Slack notification",
        "ranges": [("slack_start", 0, "slack_end", 0)],
        "crop": "crop=1315:600:515:165,scale=1920:-2,pad=1920:1080:0:(oh-ih)/2:white",
        "text": "The Notification agent posted this alert to our Slack incident channel: a critical incident in the "
        "payment service, the error summary, the probable root cause, the next steps, and a direct link to "
        "OPS-4.",
    },
    {
        "id": "10_closing",
        "title": "Closing",
        "card": "closing",
        "text": "From log upload to incident analysis, remediation guidance, a JIRA ticket and a Slack notification, "
        "OpsPilot AI brings incident response together in one platform. Thank you.",
    },
]


def run(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
    # Trusted, fixed commands (say / docker / node) with list args, no shell: S603 does not apply.
    return subprocess.run(cmd, check=True, text=True, capture_output=True, **kw)  # type: ignore[call-overload]  # noqa: S603


def ffmpeg(*args: str) -> None:
    run(
        [
            "docker",
            "run",
            "--rm",
            "-v",
            f"{WORK}:/w",
            "-w",
            "/w",
            "--entrypoint",
            "ffmpeg",
            "linuxserver/ffmpeg:7.1.1",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            *args,
        ]
    )


def probe_duration(rel: str) -> float:
    out = run(
        [
            "docker",
            "run",
            "--rm",
            "-v",
            f"{WORK}:/w",
            "-w",
            "/w",
            "--entrypoint",
            "ffprobe",
            "linuxserver/ffmpeg:7.1.1",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=nw=1:nk=1",
            rel,
        ]
    ).stdout
    return float(out.strip())


def rel(p: Path) -> str:
    return str(p.relative_to(WORK))


def main() -> None:
    if BUILD.exists():
        shutil.rmtree(BUILD)
    BUILD.mkdir()
    OUT.mkdir(parents=True, exist_ok=True)
    frames = [json.loads(line) for line in (TAKE / "frames.jsonl").read_text().splitlines()]
    marks = {m["name"]: m["t"] for m in json.loads((TAKE / "markers.json").read_text())}

    # ---------------- 1. narration
    for s in SCENES:
        aiff = BUILD / f"{s['id']}.aiff"
        run(["say", "-v", VOICE, "-r", RATE, "-o", str(aiff), s["text"]])
        ffmpeg("-i", rel(aiff), "-ar", "48000", "-ac", "1", rel(BUILD / f"{s['id']}_vo.wav"))
        s["vo"] = probe_duration(rel(BUILD / f"{s['id']}_vo.wav"))
        s["dur"] = round(LEAD_IN + s["vo"] + TAIL, 3)

    # ---------------- 2. cards
    run(["node", str(WORK / "cards.js"), str(BUILD)], cwd=WORK)

    # ---------------- 3. scene clips
    for s in SCENES:
        clip = BUILD / f"{s['id']}.mp4"
        fade = f"fade=t=in:st=0:d=0.35,fade=t=out:st={s['dur'] - 0.35:.3f}:d=0.35"
        if "card" in s:
            ffmpeg(
                "-loop",
                "1",
                "-framerate",
                str(FPS),
                "-t",
                f"{s['dur']}",
                "-i",
                rel(BUILD / f"{s['card']}.png"),
                "-vf",
                f"setsar=1,format=yuv420p,{fade}",
                "-r",
                str(FPS),
                "-c:v",
                "libx264",
                "-preset",
                "medium",
                "-crf",
                "18",
                "-pix_fmt",
                "yuv420p",
                rel(clip),
            )
            continue
        # concat list from real frames, each shown until the next frame arrived
        lines, source_len = [], 0.0
        for a, a_off, b, b_off in s["ranges"]:
            start, end = marks[a] + a_off, marks[b] + b_off
            inside = [f for f in frames if start <= f["t"] <= end]
            before = [f for f in frames if f["t"] < start]
            seq = ([before[-1]] if before else []) + inside
            for i, f in enumerate(seq):
                t0 = max(f["t"], start)
                t1 = seq[i + 1]["t"] if i + 1 < len(seq) else end
                d = max(t1 - t0, 1 / FPS)
                lines += [f"file '../take1/frames/{f['file']}'", f"duration {d:.4f}"]
            lines.append(f"file '../take1/frames/{seq[-1]['file']}'")
            source_len += end - start
        (BUILD / f"{s['id']}.txt").write_text("\n".join(lines) + "\n")
        # Retime to the narration: speed up long sources, slow (max 1.6x) short ones, then hold the last frame.
        factor = min(max(s["dur"] / source_len, 0.3), 1.6)
        vf = ",".join(
            filter(
                None,
                [
                    s.get("crop", "pad=1920:1080:0:(oh-ih)/2:white"),
                    "setsar=1",
                    f"setpts=PTS*{factor:.4f}",
                    f"fps={FPS}",
                    f"tpad=stop_mode=clone:stop_duration={s['dur']}",
                    f"trim=duration={s['dur']}",
                    "setpts=PTS-STARTPTS",
                    "format=yuv420p",
                    fade,
                ],
            )
        )
        ffmpeg(
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            rel(BUILD / f"{s['id']}.txt"),
            "-vf",
            vf,
            "-r",
            str(FPS),
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            rel(clip),
        )
        s["source_len"], s["factor"] = round(source_len, 2), round(factor, 3)

    # ---------------- 4. per-scene audio, aligned to clip length
    for s in SCENES:
        ffmpeg(
            "-i",
            rel(BUILD / f"{s['id']}_vo.wav"),
            "-af",
            f"adelay={int(LEAD_IN * 1000)},apad,atrim=0:{s['dur']},loudnorm=I=-16:TP=-1.5:LRA=11",
            "-ar",
            "48000",
            "-ac",
            "2",
            rel(BUILD / f"{s['id']}_a.wav"),
        )

    # ---------------- 5. concat + subtitles
    n = len(SCENES)
    inputs: list[str] = []
    for s in SCENES:
        inputs += ["-i", rel(BUILD / f"{s['id']}.mp4"), "-i", rel(BUILD / f"{s['id']}_a.wav")]
    graph = "".join(f"[{2 * i}:v][{2 * i + 1}:a]" for i in range(n)) + f"concat=n={n}:v=1:a=1[v][a]"
    write_subtitles()
    final = OUT / "OpsPilot_AI_Demo.mp4"
    voice = OUT / "OpsPilot_AI_Voiceover.wav"
    shutil.copy(OUT / "OpsPilot_AI_Subtitles.srt", BUILD / "subs.srt")
    ffmpeg(
        *inputs,
        "-filter_complex",
        graph,
        "-map",
        "[v]",
        "-map",
        "[a]",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(FPS),
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        rel(BUILD / "nosubs.mp4"),
    )
    ffmpeg(
        "-i",
        rel(BUILD / "nosubs.mp4"),
        "-i",
        rel(BUILD / "subs.srt"),
        "-map",
        "0",
        "-map",
        "1",
        "-c",
        "copy",
        "-c:s",
        "mov_text",
        "-metadata:s:s:0",
        "language=eng",
        "-metadata:s:s:0",
        "title=English",
        rel(BUILD / "final.mp4"),
    )
    shutil.copy(BUILD / "final.mp4", final)
    ffmpeg(
        "-i", rel(BUILD / "nosubs.mp4"), "-vn", "-ac", "1", "-ar", "48000", rel(BUILD / "voice.wav")
    )
    shutil.copy(BUILD / "voice.wav", voice)
    (OUT / "timeline.json").write_text(
        json.dumps(
            [
                {k: s[k] for k in ("id", "title", "dur", "vo") if k in s} | {"start": s["start"]}
                for s in SCENES
            ],
            indent=1,
        )
    )
    print(
        json.dumps(
            [
                {
                    "id": s["id"],
                    "start": s["start"],
                    "dur": s["dur"],
                    "vo": round(s["vo"], 2),
                    "source": s.get("source_len"),
                    "factor": s.get("factor"),
                }
                for s in SCENES
            ],
            indent=1,
        )
    )
    print("total", round(sum(s["dur"] for s in SCENES), 2))


def ts(sec: float) -> str:
    ms = round(sec * 1000)
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_subtitles() -> None:
    """Sentence-level cues, timed proportionally to text length inside each narration span."""
    cues, start = [], 0.0
    for s in SCENES:
        s["start"] = round(start, 3)
        sentences = [x.strip() for x in re.split(r"(?<=[.!?])\s+", s["text"]) if x.strip()]
        chunks: list[str] = []
        for sentence in sentences:  # keep each cue short enough for two lines
            words, cur = sentence.split(), ""
            for w in words:
                if len(cur) + len(w) + 1 > 84 and cur:
                    chunks.append(cur)
                    cur = w
                else:
                    cur = f"{cur} {w}".strip()
            chunks.append(cur)
        total_chars = sum(len(c) for c in chunks)
        t = start + LEAD_IN
        for c in chunks:
            d = s["vo"] * len(c) / total_chars
            cues.append((t, t + d - 0.05, c))
            t += d
        start += s["dur"]
    lines = []
    for i, (a, b, text) in enumerate(cues, 1):
        lines += [str(i), f"{ts(a)} --> {ts(b)}", text, ""]
    (OUT / "OpsPilot_AI_Subtitles.srt").write_text("\n".join(lines))


if __name__ == "__main__":
    main()
