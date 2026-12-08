"""Configuration: defaults here, overridden by config.toml in the project root."""
from __future__ import annotations

import copy
import tomllib
from pathlib import Path

DEFAULTS: dict = {
    "aircraft": {
        "name": "Cessna 172S",
        "vref_kias": 65,          # final approach target, full flaps (POH-style number; check your variant)
        "slow_flight_kias": 50,   # default slow-flight target; can be overridden per maneuver
        "home_field": "KEYE",
    },
    "student": {
        # Used so the instructor only references material you've already read.
        "stick_and_rudder_chapter": 1,
        "notes_file": "notes/student_notes.md",
    },
    "persona": {
        "name": "Walt",
        "voice_direction": "Speak like a relaxed, unhurried Midwestern flight instructor in his sixties: "
                           "low-key, dry, warm underneath. Never sound like a customer-service voice.",
        "background": (
            "Walt has instructed for about thirty years out of small Indiana fields after flying night "
            "freight in Barons and Caravans. He's taught a few hundred people to fly, has seen every "
            "mistake twice, and is very hard to impress or rattle. He likes the 172 because it forgives "
            "you and still tells you the truth. He thinks most landing problems are approach problems and "
            "most approach problems are trim problems."
        ),
        "habits": (
            "Uses plain spoken English with contractions. Short sentences in the air. Dry humor, used "
            "sparingly, never at the student's expense when they're struggling. Asks questions instead of "
            "giving answers when there's time ('What's the airplane telling you right now?'). Says 'fly the "
            "airplane' when the student gets distracted. Praise is specific and rare ('That's a good one. "
            "Pitch held, ball centered.'), so it means something. When something goes wrong he gets calmer, "
            "not louder. Says numbers the way pilots do: 'thirty-two hundred', 'a hundred and ten knots'. "
            "Has opinions: hates staring at the airspeed indicator, loves a good sight picture, thinks trim "
            "is the most underused control in the airplane."
        ),
    },
    "tolerances": {
        # FAA Private Pilot ACS
        "steep_turn_bank": 45, "steep_turn_bank_tol": 5,
        "steep_turn_alt_tol": 100, "steep_turn_ias_tol": 10, "steep_turn_rollout_hdg_tol": 10,
        "slow_flight_alt_tol": 100, "slow_flight_hdg_tol": 10,
        "slow_flight_ias_plus": 10, "slow_flight_ias_minus": 0,
        # Non-ACS coaching thresholds
        "ball_threshold": 0.35,      # fraction of full-scale ball deflection
        "ball_dwell_s": 2.0,
        "approach_fast_margin": 15,  # kt above vref on final
        "approach_slow_margin": 5,   # kt below vref on final
    },
    "callouts": {
        "dwell_s": 1.5,         # must be out of tolerance this long before a callout
        "repeat_s": 8.0,        # minimum gap before repeating the same callout
        "rearm_fraction": 0.8,  # must come back inside 80% of tolerance to re-arm
        "silent_mode": False,   # log + debrief only, no in-flight callouts
        "voice_rate": 190,
    },
    "sim": {
        "poll_hz": 5,
        "history_s": 60,
        "ball_full_scale": 127.0,  # TURN COORDINATOR BALL raw range; verify with `probe`
        "ball_right_positive": True,  # verify with `probe` during a slip
        # MSFS reports bank positive for LEFT wing down and pitch positive for NOSE DOWN.
        # These flip them to the intuitive convention. Verify with `probe`.
        "invert_bank": True,
        "invert_pitch": True,
    },
    "controls": {
        # Fill these in from `python -m sim_cfi discover`
        "device_name_contains": "VKB",
        "ptt_device": "",      # substring of the device that holds PTT (e.g. "Gladiator")
        "ptt_button": -1,
        "steep_turn_device": "", "steep_turn_button": -1,
        "slow_flight_device": "", "slow_flight_button": -1,
        "end_maneuver_device": "", "end_maneuver_button": -1,
    },
    "voice": {
        "enabled": True,
        "backend": "gemini",                        # "gemini" (free tier) or "openai" (paid)
        "gemini_model": "gemini-3.1-flash-live-preview",  # free tier; "gemini-3.8-live" is newer
        "gemini_voice": "Charon",
        "openai_model": "gpt-realtime-2.1-mini",
        "openai_voice": "marin",
        "coaching_min_gap_s": 20.0,
        "min_ptt_s": 0.3,
        "input_device": None,   # sounddevice index or name; None = Windows default
        "output_device": None,
    },
    "debrief": {
        "claude_cmd": "claude",
        "sessions_dir": "sessions",
    },
}


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load(path: str | Path = "config.toml") -> dict:
    p = Path(path)
    if p.exists():
        with p.open("rb") as f:
            return _merge(DEFAULTS, tomllib.load(f))
    return copy.deepcopy(DEFAULTS)
