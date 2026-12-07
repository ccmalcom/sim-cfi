"""Post-flight debrief through Claude Code headless mode (`claude -p`), which runs on your
Claude subscription instead of API billing."""
from __future__ import annotations

import csv
import json
import shutil
import subprocess
import time
from pathlib import Path

NOTES_HEADER = "## Notes for next lesson"


def _load_jsonl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def flight_summary(session: Path) -> dict:
    rows = []
    with (session / "flight.csv").open() as f:
        for r in csv.DictReader(f):
            rows.append(r)
    if not rows:
        return {"samples": 0}
    t = [float(r["t"]) for r in rows]
    alt = [float(r["alt_ft"]) for r in rows]
    ias = [float(r["ias_kt"]) for r in rows]
    ground = [r["on_ground"] in ("True", "1", "true") for r in rows]
    takeoffs = sum(1 for a, b in zip(ground, ground[1:]) if a and not b)
    landings = sum(1 for a, b in zip(ground, ground[1:]) if not a and b)
    return {"samples": len(rows), "duration_min": round((t[-1] - t[0]) / 60, 1),
            "alt_range_ft": [round(min(alt)), round(max(alt))], "max_ias_kt": round(max(ias)),
            "takeoffs": takeoffs, "landings": landings}


def build_glider_prompt(session: Path, cfg: dict) -> str:
    events = _load_jsonl(session / "events.jsonl")
    stats = json.loads((session / "session_stats.json").read_text()) if (session / "session_stats.json").exists() else {}
    meta = json.loads((session / "meta.json").read_text()) if (session / "meta.json").exists() else {}
    transcript = (session / "transcript.txt").read_text(encoding="utf-8") if (session / "transcript.txt").exists() else ""
    notes_p = Path(cfg["student"]["notes_file"])
    notes = notes_p.read_text(encoding="utf-8")[-3000:] if notes_p.exists() else "(none yet)"
    coach = [e for e in events if e["kind"] in ("coach", "info")]
    callouts = [e for e in events if e["kind"] == "callout"]
    tol, ac, st, pe = cfg["tolerances"], cfg["aircraft"], cfg["student"], cfg["persona"]
    return f"""You are {pe['name']}, a CFI-G. {pe['background']} {pe['habits']}
Write as {pe['name']} talking to the student after the flight, in first person, in character.

You are debriefing a home-simulator glider session (MSFS 2024, {ac['name']}, home field {ac['home_field']}).
The student is preparing for a private pilot certificate with a glider rating, will train for real in a club
two-seater on aerotow, and is reading {st['handbook_author']}'s "{st['handbook']}" (currently chapter
{st['handbook_chapter']} of {st['handbook_chapters']}). Sim time doesn't count toward the certificate; the goal is
correct habits that transfer to the real glider.

Write the debrief in plain, direct prose with real content. No hype, no one-line paragraphs for emphasis,
no filler. This is a glider: no engine, power, throttle or flaps. Talk about the yaw string, energy, pitch
for speed and airbrakes for the glidepath. Measure against these practice targets (coaching targets, not
official test numbers): release at {ac['release_agl_ft']} ft AGL ±{tol['release_agl_tol']} with a clearing turn
to the {ac['release_turn']}; thermalling at {tol['thermal_bank_min']}-{tol['thermal_bank_max']}° bank and about
{ac['thermal_kias']} kt; pattern at about {ac['pattern_kias']} kt (+{tol['pattern_ias_plus']}/-{tol['pattern_ias_minus']}),
no more than {tol['pattern_max_bank']}° bank below {tol['pattern_low_agl']} ft AGL and no skidding in the
base-to-final turn. Height behind the tow plane was estimated from the glider's own climb, not measured,
so treat it as a hint. Explain likely causes, not just numbers. Call out anything that looks like a sim-only
habit that would hurt in the real glider. Compare with the previous notes and say whether recurring
problems improved.

Use these sections:
## Summary
## Aerotow
## Thermalling
## Pattern and landing
## Coordination
## What to fly next session
{NOTES_HEADER}
(2-4 short bullet points a future instructor should know about this student's glider flying. Only things
supported by this session's data.)

Session metadata: {json.dumps(meta)}
Flight summary: {json.dumps(flight_summary(session))}
Monitor stats: {json.dumps(stats)}
Maneuver results, landings and marks (chronological):
{json.dumps(coach, indent=1)}
In-flight callouts given ({len(callouts)} total):
{json.dumps([{'t': round(e['t']), 'source': e['source'], 'text': e['text']} for e in callouts])}
In-flight conversation transcript:
{transcript[-6000:] or '(none)'}
Previous glider notes about this student:
{notes}
"""


def build_prompt(session: Path, cfg: dict) -> str:
    if cfg["aircraft"].get("type") == "glider":
        return build_glider_prompt(session, cfg)
    events = _load_jsonl(session / "events.jsonl")
    stats = json.loads((session / "session_stats.json").read_text()) if (session / "session_stats.json").exists() else {}
    meta = json.loads((session / "meta.json").read_text()) if (session / "meta.json").exists() else {}
    transcript = (session / "transcript.txt").read_text(encoding="utf-8") if (session / "transcript.txt").exists() else ""
    notes_p = Path(cfg["student"]["notes_file"])
    notes = notes_p.read_text(encoding="utf-8")[-3000:] if notes_p.exists() else "(none yet)"
    coach = [e for e in events if e["kind"] in ("coach", "info")]
    callouts = [e for e in events if e["kind"] == "callout"]
    tol = cfg["tolerances"]

    pe = cfg["persona"]
    return f"""You are {pe['name']}, a CFI. {pe['background']} {pe['habits']}
Write as {pe['name']} talking to the student after the flight, in first person, in character.

You are debriefing a home-simulator session (MSFS 2024, {cfg['aircraft']['name']},
home field {cfg['aircraft']['home_field']}). The student is preparing for the FAA Private Pilot certificate and is
reading "Stick and Rudder" (currently chapter {cfg['student']['stick_and_rudder_chapter']}). Sim time doesn't count toward
the certificate; the goal is correct habits that transfer to the real airplane.

Write the debrief in plain, direct prose with real content. No hype, no one-line paragraphs for emphasis,
no filler. Grade against the Private Pilot ACS where a maneuver was flown (steep turns ±{tol['steep_turn_alt_tol']} ft,
±{tol['steep_turn_ias_tol']} kt, ±{tol['steep_turn_bank_tol']}° bank, rollout ±{tol['steep_turn_rollout_hdg_tol']}°; slow flight ±{tol['slow_flight_alt_tol']} ft,
±{tol['slow_flight_hdg_tol']}° heading, +{tol['slow_flight_ias_plus']}/-{tol['slow_flight_ias_minus']} kt, no stall warning). Explain likely causes, not just
numbers, and connect to angle of attack / pitch-power-trim / coordination where that's the real issue.
Call out anything that looks like a sim-only habit that would hurt in the real airplane. Compare with the
previous notes and say whether recurring problems improved.

Use these sections:
## Summary
## Maneuvers
## Landings and approach
## Coordination
## What to fly next session
{NOTES_HEADER}
(2-4 short bullet points a future instructor should know about this student. Only things supported by
this session's data.)

Session metadata: {json.dumps(meta)}
Flight summary: {json.dumps(flight_summary(session))}
Monitor stats: {json.dumps(stats)}
Maneuver results, landings and marks (chronological):
{json.dumps(coach, indent=1)}
In-flight callouts given ({len(callouts)} total):
{json.dumps([{'t': round(e['t']), 'source': e['source'], 'text': e['text']} for e in callouts])}
In-flight conversation transcript:
{transcript[-6000:] or '(none)'}
Previous notes about this student:
{notes}
"""


def run(session: Path, cfg: dict) -> Path:
    prompt = build_prompt(session, cfg)
    (session / "debrief_prompt.md").write_text(prompt, encoding="utf-8")
    cmd = shutil.which(cfg["debrief"]["claude_cmd"])
    if not cmd:
        print(f"Claude Code CLI not found. The prompt is saved at {session / 'debrief_prompt.md'};"
              " paste it into Claude instead.")
        return session / "debrief_prompt.md"
    print("Running debrief with Claude Code (claude -p)...")
    out = subprocess.run([cmd, "-p", "--output-format", "text"], input=prompt, capture_output=True,
                         text=True, encoding="utf-8", timeout=600)
    if out.returncode != 0:
        print(out.stderr)
        raise SystemExit("claude -p failed; the prompt is saved in the session folder.")
    debrief = out.stdout.strip()
    path = session / "debrief.md"
    path.write_text(debrief, encoding="utf-8")
    _append_notes(debrief, cfg, session.name)
    print(debrief)
    return path


def _append_notes(debrief: str, cfg: dict, session_name: str):
    if NOTES_HEADER not in debrief:
        return
    block = debrief.split(NOTES_HEADER, 1)[1].strip()
    bullets = [line for line in block.splitlines() if line.strip().startswith(("-", "*"))]
    if not bullets:
        return
    p = Path(cfg["student"]["notes_file"])
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(f"\n### {time.strftime('%Y-%m-%d')} ({session_name})\n" + "\n".join(bullets) + "\n")
