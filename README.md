# sim-cfi: a talking flight instructor for MSFS 2024

Walt is a CFI who rides along in your MSFS 2024 sessions. He has three layers:

1. **Monitor (local, instant, free).** Reads the sim through SimConnect several times a second and
   checks you against the Private Pilot ACS during steep turns and slow flight. It also watches the
   turn-coordinator ball, your speed on final, and touchdowns. Out-of-tolerance callouts ("130 high",
   "ball right, right rudder") are spoken right away by the Windows voice. No AI is involved, so there's
   no lag.
2. **Walt (voice AI, conversational).** Hold push-to-talk and ask him anything. He can read the live
   flight state, start or stop maneuver monitoring when you say "let's do steep turns", and comment on
   rollouts and landings when the monitor flags them. The default backend is Gemini Live on the free
   tier. OpenAI Realtime is one config line away.
3. **Debrief (Claude Code, runs on your Claude subscription).** After the flight, the whole log goes to
   `claude -p`. Walt writes a graded debrief and saves 2–4 notes about you, which he reads before the
   next session.

None of this counts toward the certificate. The point is building habits your CFI won't have to undo.

## Setup (Windows, where MSFS runs)

Use 64-bit Python 3.11 or newer.

```powershell
cd sim-cfi
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy config.example.toml config.toml
python -m pytest -q          # offline tests, no sim needed
```

Get a free Gemini API key from Google AI Studio (aistudio.google.com, then "Get API key"). Any Google
account works, and you don't need the family plan for it. Then:

```powershell
setx GEMINI_API_KEY "your-key"     # open a new terminal afterwards
```

The free tier is rate-limited, and Google uses free-tier data to improve its products. That's fine for
sim chatter. To use OpenAI instead, set `OPENAI_API_KEY` and `backend = "openai"` in config.toml, and
set a monthly spend cap in the OpenAI dashboard first.

## First run, step by step

**1. Probe the sim connection.** Load into a 172 at KEYE, then run:

```powershell
python -m sim_cfi probe
```

You should see a live line of numbers. Check the signs:
- Bank right: bank should read **positive**. If it doesn't, flip `invert_bank` in `[sim]`.
- Pitch nose up: pitch should read **positive**. If it doesn't, flip `invert_pitch`.
- In level flight, push left rudder. The ball goes right and should read "right". If it doesn't,
  flip `ball_right_positive`. If the ball value never gets past about 0.1, the raw range isn't 127,
  so adjust `ball_full_scale`.

If probe can't connect or every value is zero, the 2020-era Python-SimConnect library isn't working on
your install. Send me the error and I'll swap the data source.

**2. Pick buttons.**

```powershell
python -m sim_cfi discover
```

Press the buttons you want to use and copy the device/button numbers into `[controls]`. Trigger stage 2
is unbound in your MSFS profile, which makes it a natural push-to-talk. Stage 1 is still bound to the
brakes, though, and pulling through to stage 2 also presses stage 1. That's harmless in the air, but on
the ground it brakes. Now that the pedals are here, moving the brakes to the toe brakes frees up both
stages. The maneuver buttons are optional, since you can just tell Walt.

**3. Dry run without the sim** (this tests your mic, speakers and API key):

```powershell
python -m sim_cfi fly --fake
```

The scripted flight flies a sloppy left steep turn at about t=10s. Type `s` and Enter before then to
start monitoring it. Hold push-to-talk and ask Walt how it went.

**4. Fly for real:**

```powershell
python -m sim_cfi fly
```

Console commands also work alongside the buttons: `s` starts steep turns, `f 50` starts slow flight at
50 kt, `e` ends the maneuver, `m forgot carb heat` marks a moment for the debrief, `? why does the nose
drop in a steep turn` asks Walt a typed question, and `q` quits. When you quit, it offers to run the
debrief. You can also run it later with `python -m sim_cfi debrief`.

Useful flags: `--no-voice` gives callouts only with no AI. `--silent` gives no in-flight feedback at
all, only logging and the debrief. Once you're consistently within tolerance, fly silent sometimes so
you're catching your own deviations instead of waiting for a voice.

## How a steep turn works

Roll in at your entry altitude and airspeed and start the maneuver, either with the button or by saying
"steep turns". Your entry altitude, airspeed and heading become the references. Altitude and airspeed
are checked for the whole turn. Bank is checked once you're established and away from roll-in and
roll-out. When you roll out after roughly 360°, the monitor scores the turn against the ACS (±100 ft,
±10 kt, ±5° bank, rollout ±10°) and hands the result to Walt, who tells you what went wrong and why. You
can fly the reversal right away. Each turn is scored separately against the original entry references.

## Glider mode

Put `--glider` before the command: `python -m sim_cfi --glider probe`, `python -m sim_cfi --glider fly`
(add `--fake` to try it without MSFS). Glider mode is set up for the DG-1001E out of Alexandria (I99; use
KAID if I99 isn't in the sim). The 172 setup is untouched: without `--glider` everything works as before.

What changes in glider mode:

- Walt is a glider instructor. He talks about the yaw string first and the ball second, airbrakes instead
  of throttle, and energy. Coordination callouts say "string left, right rudder" (the string deflects
  opposite the ball, and the fix is the same rudder).
- Engine and flap checks are off. Final approach is detected from height and descent instead of flaps,
  and the landing comment reports the airbrakes instead of a flap notch.
- Aerotow is watched automatically from hook-up to 15 seconds after release: an estimate of your height
  against the tow plane ("high on tow, ease forward"), a "release height" call at your planned release,
  and the clearing turn after release. MSFS doesn't give this app the tow plane's position, so height on
  tow is estimated from your climb against your own average climb. Treat it as a hint. Lateral position
  and boxing the wake need the tow plane's position and come later.
- Thermalling (`c`, or tell Walt you're circling): bank held between 30 and 45 degrees, circling speed,
  and skidding or slipping in the turn. The summary counts circles and your average climb.
- Pattern (`p`, or tell Walt you're entering the pattern): pattern speed, no more than 30 degrees of bank
  below 1000 ft AGL, skids in the base-to-final turn, and how you used the airbrakes on final. It ends at
  touchdown.
- Walt follows your reading in Russell Holtz's *Glider Pilot's Handbook of Aeronautical Knowledge*
  instead of *Stick and Rudder*. Set the chapter with `[glider.student] handbook_chapter`.
- Glider notes go to `notes/glider_notes.md`, separate from the 172 notes. `debrief` picks the right
  mode from the session itself.

The glider speeds (55 kt pattern, 50 kt thermalling) and the 2000 ft release are placeholders. Set
them from the DG-1001E flight manual and your instructor in a `[glider]` table in `config.toml` (see
`config.example.toml`). Run `--glider probe` once in the DG-1001E and check that the airbrakes read 0 to
100 and "on tow" shows while you're hooked up.

## Files

Each session gets its own folder in `sessions/` containing `flight.csv` (every sample), `events.jsonl`,
`transcript.txt`, `session_stats.json`, and after the debrief, `debrief.md`. Walt's running notes about
you are in `notes/student_notes.md` (172) and `notes/glider_notes.md` (glider). Edit or delete lines there
freely.

## Known gaps in v1

- Nothing here has run against real MSFS or the live voice APIs yet. The monitor logic and both voice
  backends are tested offline against a scripted flight and fake connections. Your first session is
  the real test.
- If Walt doesn't respond to monitor events on Gemini (the rollout and touchdown comments), that's the
  first thing to check: text injected mid-session behaves differently between Live models. Try
  `gemini_model = "gemini-3.8-live"`. That model may not be on the free tier, so check pricing first.
- Gemini Live connections are time-limited. The client resumes the session automatically, and you'll
  see "[voice] reconnected" in the console when it does.
- Only steep turns and slow flight are scored. Stalls, ground reference maneuvers and landings-by-ACS
  are the obvious next additions.
