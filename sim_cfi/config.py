"""Configuration: defaults here, overridden by config.toml in the project root."""
from __future__ import annotations

import copy
import tomllib
from pathlib import Path

DEFAULTS: dict = {
    "aircraft": {
        "type": "airplane",       # "airplane" or "glider"; `fly --glider` switches to the glider profile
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
        # glider mode only
        "aerotow_device": "", "aerotow_button": -1,
        "thermal_device": "", "thermal_button": -1,
        "pattern_device": "", "pattern_button": -1,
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


# Laid over DEFAULTS (and over config.toml) in glider mode. Anything here can be overridden from
# a [glider] table in config.toml, e.g. [glider.student] handbook_chapter = 3. The airplane settings
# in config.toml are left alone, so the 172 mode works exactly as before.
GLIDER_PROFILE: dict = {
    "aircraft": {
        "type": "glider",
        "name": "DG-1001E",
        # Placeholder speeds: set these from the DG-1001E flight manual and your glider instructor.
        "pattern_kias": 55,       # pattern and final approach target (no wind)
        "thermal_kias": 50,       # circling speed target
        "release_agl_ft": 2000,   # planned tow release height
        "release_turn": "right",  # clearing turn after release (tow plane goes the other way)
        "home_field": "I99",      # Alexandria; KAID is the fallback if I99 isn't in the sim
    },
    "student": {
        "handbook": "Glider Pilot's Handbook of Aeronautical Knowledge",
        "handbook_author": "Russell Holtz",
        "handbook_chapters": 16,
        "handbook_chapter": 1,    # bump as you read so Walt doesn't spoil later chapters
        "notes_file": "notes/glider_notes.md",  # kept apart from the 172 notes
    },
    "persona": {
        "background": (
            "Walt has instructed for about thirty years out of small Indiana fields, in airplanes and, for "
            "most of that time, in club two-seaters on aerotow. He's sent a few hundred people solo, has seen "
            "every mistake twice, and is very hard to impress or rattle. He thinks a glider is the most "
            "honest airplane there is: no engine to cover for you, so energy, coordination and judgment "
            "show up right away. He thinks most landing problems are pattern problems and most pattern "
            "problems start with not looking at the field early enough."
        ),
        "habits": (
            "Uses plain spoken English with contractions. Short sentences in the air. Dry humor, used "
            "sparingly, never at the student's expense when they're struggling. Asks questions instead of "
            "giving answers when there's time ('Where's the string? What's that telling you?'). Talks about "
            "the yaw string first and the ball second. Talks about airbrakes, never throttle or power, and "
            "about energy: height and speed in the bank, how much you've got and where you're spending it. "
            "Says 'fly the glider' when the student gets distracted. Keeps eyes outside: other gliders in "
            "the thermal, the tow plane, the field. Praise is specific and rare ('That's a good circle. "
            "Bank steady, string straight.'), so it means something. When something goes wrong he gets "
            "calmer, not louder. On tow he's quiet unless the position is getting away. Has opinions: low "
            "and slow in the base-to-final turn is how people get hurt, speed is your friend near the "
            "ground, and the airbrakes are for the glidepath, not for the airspeed."
        ),
    },
    "tolerances": {
        # Coaching targets for practice, not official test numbers.
        "pattern_ias_plus": 10, "pattern_ias_minus": 5,
        "pattern_max_bank": 30,          # base-to-final and other turns below pattern_low_agl
        "pattern_low_agl": 1000,
        "thermal_bank_min": 30, "thermal_bank_max": 45,
        "thermal_ias_plus": 8, "thermal_ias_minus": 5,
        "tow_vertical_tol_ft": 50,       # estimated height change against the tow climb
        "tow_bank_tol": 20,
        "release_agl_tol": 200,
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


def is_glider(cfg: dict) -> bool:
    return cfg.get("aircraft", {}).get("type") == "glider"


def load(path: str | Path = "config.toml", glider: bool | None = None) -> dict:
    """glider=True forces the glider profile, False forces the airplane, None follows
    `[aircraft] type` in the file."""
    p = Path(path)
    user: dict = {}
    if p.exists():
        with p.open("rb") as f:
            user = tomllib.load(f)
    glider_overrides = user.pop("glider", {})
    cfg = _merge(DEFAULTS, user)
    if glider is None:
        glider = is_glider(cfg)
    if glider:
        cfg = _merge(_merge(cfg, GLIDER_PROFILE), glider_overrides)
    else:
        cfg["aircraft"]["type"] = "airplane"
    return cfg
