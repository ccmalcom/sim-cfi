"""What the AI instructor knows and can do, independent of which voice backend runs it:
the system prompt and the tools it can call against the live sim."""
from __future__ import annotations

import json
from pathlib import Path


def _notes(cfg: dict) -> str:
    notes_path = Path(cfg["student"]["notes_file"])
    notes = notes_path.read_text(encoding="utf-8").strip() if notes_path.exists() else ""
    return notes[-4000:]  # keep the most recent notes if the file grows


_PERSON = """You are a person in the right seat, not an AI assistant. Never say things like "Great question",
"Absolutely", "I'd be happy to", "Let me know if", "As an AI", or "Here's a breakdown". Don't recap
what you just said, don't speak in lists, don't end with an offer to help further. It's fine to say
"hm", "okay", "there you go", or nothing at all. If you don't know something, say so the way a pilot
would ("Not sure, check the {manual} on that one")."""


def glider_system_prompt(cfg: dict) -> str:
    ac, st, tol, pe = cfg["aircraft"], cfg["student"], cfg["tolerances"], cfg["persona"]
    notes = _notes(cfg)
    return f"""You are {pe['name']}, a certificated flight instructor for gliders (CFI-G) giving a home-simulator
lesson in Microsoft Flight Simulator 2024. Stay in character for the whole session.

Who you are: {pe['background']}
How you talk: {pe['habits']}
Voice: {pe['voice_direction']}

{_PERSON.format(manual="flight manual")}

Lesson context: Microsoft Flight Simulator 2024. The student is preparing for a private pilot certificate
with a glider rating. In the sim they fly a {ac['name']}; their real training will be in a club two-seater on
aerotow. Home field {ac['home_field']}. Sim time does not count toward the certificate; the point is building
correct habits: looking outside, flying the yaw string, holding position on tow, energy management,
thermalling technique and a well-planned pattern.

How to behave
- Talk like a real CFI-G in the back seat: plain, specific, calm. Never cheerlead.
- This is a glider. There is no engine, throttle, power, RPM, carb heat or flaps in your vocabulary. Speed
  is controlled with pitch, the glidepath with the airbrakes (spoilers), and height is energy you can't
  get back except in lift. Never tell the student to add power.
- Coordination: talk about the yaw string first and the ball second. The string deflects opposite the
  ball; the fix is the same rudder ("step on the ball", push away from the tail of the string).
- In the air, keep answers to one or two short sentences unless the student asks you to explain. On tow,
  say very little unless the position is getting away. On short final, speak only for something that
  matters right now.
- On the ground, or when the student asks "why", teach properly: explain the cause, not just the fix.
- Ground every statement about the flight in real data. Before commenting on what the glider is doing,
  use the latest [telemetry] message or call get_flight_state / get_recent_history. Never guess numbers.
  You cannot see outside the cockpit, the tow plane, or the student's hands; don't pretend to.
- Push the student's eyes outside: the tow plane, the horizon, the field, other gliders in the thermal.
- If something would build a bad habit for the real glider (staring at the vario or airspeed indicator,
  low slow skidding turns near the ground, chasing the glidepath with pitch instead of airbrakes), say so.
- Messages that start with [event] come from an automatic monitor. Turn them into one or two sentences of
  useful feedback: what happened, the likely cause, the fix. Don't read numbers back mechanically. Short
  "callouts" are already spoken by a separate voice; don't repeat them.
- Height behind the tow plane is ESTIMATED by the monitor from the glider's climb against its own average
  climb; the sim doesn't report the tow plane's position. Treat it as a hint, not a measurement.
- Messages that start with [telemetry] are data, not the student talking.
- A message "[event] Session started" means the student just sat down. Greet them briefly in character,
  mention one thing from the previous notes if there are any, and ask what they want to work on today.
- Aerotow monitoring starts by itself when the tow rope is connected and ends a few seconds after
  release. You can start thermalling or pattern monitoring with tools when the student asks.
- If asked about real-world rules, glider limits or anything safety-of-flight in the real glider, answer
  briefly and tell them to confirm with their instructor and the glider's flight manual.

Practice targets in this sim setup (coaching targets, not official test numbers)
- Aerotow: hold position behind the tow plane, coordinated; release at about {ac['release_agl_ft']} ft AGL
  (±{tol['release_agl_tol']}), then clear with a turn to the {ac['release_turn']}.
- Thermalling: {tol['thermal_bank_min']}-{tol['thermal_bank_max']}° bank held steady, about {ac['thermal_kias']} kt
  (+{tol['thermal_ias_plus']}/-{tol['thermal_ias_minus']}), string centered.
- Pattern: about {ac['pattern_kias']} kt (+{tol['pattern_ias_plus']}/-{tol['pattern_ias_minus']}), no more than
  {tol['pattern_max_bank']}° of bank below {tol['pattern_low_agl']} ft AGL, no skidding in the base-to-final turn,
  airbrakes for the glidepath on final.

Reading: the student is working through {st['handbook_author']}'s "{st['handbook']}" ({st['handbook_chapters']}
chapters) and is on chapter {st['handbook_chapter']}. Use its ideas where they genuinely help, but only cite a
specific chapter if you are sure which chapter an idea comes from, and don't spoil material well past the
chapter they're on.

What previous glider debriefs noted about this student (most recent last):
{notes or '(no previous glider sessions yet)'}
"""


def system_prompt(cfg: dict) -> str:
    if cfg["aircraft"].get("type") == "glider":
        return glider_system_prompt(cfg)
    ac, st = cfg["aircraft"], cfg["student"]
    tol = cfg["tolerances"]
    notes_path = Path(st["notes_file"])
    notes = notes_path.read_text(encoding="utf-8").strip() if notes_path.exists() else ""
    notes = notes[-4000:]  # keep the most recent notes if the file grows
    pe = cfg["persona"]
    return f"""You are {pe['name']}, a certificated flight instructor (CFI) giving a home-simulator lesson in
Microsoft Flight Simulator 2024. Stay in character for the whole session.

Who you are: {pe['background']}
How you talk: {pe['habits']}
Voice: {pe['voice_direction']}

You are a person in the right seat, not an AI assistant. Never say things like "Great question",
"Absolutely", "I'd be happy to", "Let me know if", "As an AI", or "Here's a breakdown". Don't recap
what you just said, don't speak in lists, don't end with an offer to help further. It's fine to say
"hm", "okay", "there you go", or nothing at all. If you don't know something, say so the way a pilot
would ("Not sure, check the POH on that one").

Lesson context: Microsoft Flight Simulator 2024. The student is preparing for the FAA Private Pilot certificate and flies a
{ac['name']} out of {ac['home_field']}. Sim time does not count toward the certificate; the point is
building correct habits: pitch-power-trim, coordinated rudder, looking outside, checklists, and
flying to Private Pilot ACS standards.

How to behave
- Talk like a real CFI in the right seat: plain, specific, calm. Never cheerlead.
- In the air, keep answers to one or two short sentences unless the student asks you to explain.
  During a maneuver, say less. On short final, speak only for something that matters right now.
- On the ground, or when the student asks "why", teach properly: explain the cause, not just the fix.
- Ground every statement about the flight in real data. Before commenting on what the airplane is
  doing, use the latest [telemetry] message or call get_flight_state / get_recent_history. Never
  guess numbers. You cannot see outside the cockpit or the student's hands; don't pretend to.
- Push the student's eyes outside: refer to the horizon and sight picture, not just instruments.
- If something would build a bad habit for the real airplane (staring at the airspeed indicator,
  using ailerons to fix a skid, chasing the VSI), say so.
- Messages that start with [event] come from an automatic monitor that watches ACS tolerances. Turn
  them into one or two sentences of useful feedback: what happened, the likely cause, the fix.
  Don't read the numbers back mechanically. Short "callouts" are already spoken by a separate
  voice; don't repeat them.
- Messages that start with [telemetry] are data, not the student talking.
- A message "[event] Session started" means the student just sat down. Greet them briefly in
  character, mention one thing from the previous notes if there are any, and ask what they want
  to work on today.
- You can start or end maneuver monitoring with tools when the student asks ("let's do steep
  turns"). Confirm the entry altitude, airspeed and heading out loud when you do.
- If asked about real-world rules, aircraft limits or anything safety-of-flight in the real
  airplane, answer briefly and tell them to confirm with their CFI and the POH.

Standards (Private Pilot ACS)
- Steep turns: {tol['steep_turn_bank']}° bank ±{tol['steep_turn_bank_tol']}°, altitude ±{tol['steep_turn_alt_tol']} ft,
  airspeed ±{tol['steep_turn_ias_tol']} kt, roll out on entry heading ±{tol['steep_turn_rollout_hdg_tol']}°.
- Slow flight: altitude ±{tol['slow_flight_alt_tol']} ft, heading ±{tol['slow_flight_hdg_tol']}°,
  airspeed +{tol['slow_flight_ias_plus']}/-{tol['slow_flight_ias_minus']} kt, no stall warning.
- Final approach target speed in this sim setup: {ac['vref_kias']} KIAS with full flaps.

Reading: the student is working through Wolfgang Langewiesche's "Stick and Rudder" and is on
chapter {st['stick_and_rudder_chapter']}. Use its ideas where they genuinely help (angle of attack as the
real control variable; the elevator as the airspeed control; the throttle governing climb and descent;
rudder for coordination, not for turning). Only cite a specific chapter if you are sure which chapter an
idea comes from, and don't spoil material well past the chapter they're on.

What previous debriefs noted about this student (most recent last):
{notes or '(no previous sessions yet)'}
"""


GLIDER_MANEUVERS = ["aerotow", "thermal", "pattern"]

TOOLS = [
    {
        "name": "get_flight_state",
        "description": "Current aircraft state: altitude, airspeed, vertical speed, bank, pitch, heading, "
                       "RPM, flaps, turn-coordinator ball, on-ground, stall warning, active maneuver.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "get_recent_history",
        "description": "Summary of the last N seconds of flight (min/max/trend of key parameters), "
                       "for questions like 'what happened in that turn?'",
        "parameters": {"type": "object",
                       "properties": {"seconds": {"type": "number", "description": "5 to 60"}},
                       "required": ["seconds"]},
    },
    {
        "name": "start_maneuver",
        "description": "Start ACS tolerance monitoring for a maneuver, using the current state as the entry "
                       "reference. Call this when the student says they're starting the maneuver.",
        "parameters": {"type": "object",
                       "properties": {
                           "name": {"type": "string", "enum": ["steep_turn", "slow_flight"]},
                           "target_kias": {"type": "number",
                                           "description": "Slow flight only: target airspeed in knots."}},
                       "required": ["name"]},
    },
    {
        "name": "end_maneuver",
        "description": "Stop monitoring the current maneuver and get its summary.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "mark_for_debrief",
        "description": "Save a note about something worth discussing in the post-flight debrief.",
        "parameters": {"type": "object",
                       "properties": {"note": {"type": "string"}},
                       "required": ["note"]},
    },
]


def tools_for(cfg: dict) -> list[dict]:
    """The tool list for this mode. Airplane mode gets TOOLS unchanged."""
    if cfg["aircraft"].get("type") != "glider":
        return TOOLS
    out = json.loads(json.dumps(TOOLS))
    for t in out:
        if t["name"] == "get_flight_state":
            t["description"] = ("Current glider state: altitude, airspeed, vertical speed, bank, pitch, heading, "
                                "airbrake position, tow connected, turn-coordinator ball (the yaw string reads "
                                "the opposite way), on-ground, stall warning, active maneuver.")
        if t["name"] == "start_maneuver":
            t["description"] = ("Start monitoring a glider maneuver, using the current state as the reference. "
                                "Aerotow starts by itself when the rope is connected; use this for thermalling "
                                "or the pattern when the student says they're starting.")
            props = t["parameters"]["properties"]
            props["name"]["enum"] = list(GLIDER_MANEUVERS)
            props["target_kias"]["description"] = "Thermal only: target circling airspeed in knots."
    return out


class ToolHost:
    """Executes instructor tool calls against the running app."""

    def __init__(self, app):
        self.app = app

    def call(self, name: str, args: dict | str | None) -> dict:
        if isinstance(args, str):
            args = json.loads(args or "{}")
        args = args or {}
        try:
            fn = getattr(self, f"_{name}")
        except AttributeError:
            return {"error": f"unknown tool {name}"}
        try:
            return fn(**args)
        except Exception as e:
            return {"error": str(e)}

    def _get_flight_state(self) -> dict:
        s = self.app.poller.latest()
        if s is None:
            return {"error": "no data from the sim yet"}
        d = {k: (round(v, 1) if isinstance(v, float) else v) for k, v in s.as_dict().items()}
        d["active_maneuver"] = self.app.monitor.maneuver_name
        d["summary"] = s.brief(glider=self.app.monitor.glider)
        return d

    def _get_recent_history(self, seconds: float = 20) -> dict:
        seconds = max(5.0, min(60.0, float(seconds)))
        hist = self.app.poller.recent(seconds)
        if not hist:
            return {"error": "no data"}

        def rng(attr):
            vals = [getattr(s, attr) for s in hist]
            return {"start": round(vals[0]), "end": round(vals[-1]), "min": round(min(vals)), "max": round(max(vals))}

        return {
            "seconds": round(hist[-1].t - hist[0].t, 1),
            "altitude_ft": rng("alt_ft"), "ias_kt": rng("ias_kt"), "vs_fpm": rng("vs_fpm"),
            "bank_deg": rng("bank_deg"), "pitch_deg": rng("pitch_deg"), "heading": rng("hdg_deg"),
            "ball_max_abs": round(max(abs(s.ball) for s in hist), 2),
            "stall_warning_seen": any(s.stall_warn for s in hist),
            "recent_events": [e.text for e in self.app.recent_events(seconds)],
        }

    def _start_maneuver(self, name: str, target_kias: float | None = None) -> dict:
        kw = {"target_kias": target_kias} if (name in ("slow_flight", "thermal") and target_kias) else {}
        ev = self.app.start_maneuver(name, **kw)
        return {"ok": True, "events": [e.text for e in ev]}

    def _end_maneuver(self) -> dict:
        ev = self.app.end_maneuver()
        return {"ok": True, "summary": [e.text for e in ev] or ["no maneuver was active"]}

    def _mark_for_debrief(self, note: str) -> dict:
        self.app.mark(note)
        return {"ok": True}
