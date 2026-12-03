"""Grounding check for LLM-written activity summaries.

Adapted from the police-investigation-platform assistant grounding verifier. The AI summary
(summary_manager.py) hands the LLM a list of recent alerts and gets free text back. An 8B model can
invent a time, a person ID, or an incident type that never happened, and a principal reading
"a fight broke out at 10:42" will act on it. This module checks the text against the alerts it was
given and rejects it if:

  1. it states a clock time that matches no supplied alert,
  2. it names a person/global ID (GID 12, ID #12) that is in no supplied alert,
  3. it asserts an incident type (fight, fall, weapon, ...) that no supplied alert supports,
  4. it uses guilt/intent language ("culprit", "deliberately") or asserts identity ("identified as").

Negated sentences ("no weapons were seen") don't count as claims for check 3.
These are deterministic pattern checks, not semantic proof; the result says so.
"""

from __future__ import annotations

import re
from typing import Dict, Iterable, List

_TIME = re.compile(r"\b(\d{1,2}:\d{2}(?::\d{2})?)(?:\s*([ap])\.?m\b\.?)?", re.IGNORECASE)
_GID = re.compile(r"\b(?:global\s*id|gid|person\s*id|track\s*id|id)\s*[:#]?\s*(\d+)\b", re.IGNORECASE)

# incident type -> words that assert it. Keys are matched against alert type + description too.
EVENT_VOCAB: Dict[str, tuple] = {
    "fall": ("fall", "fell", "fallen", "collapsed", "collapse"),
    "violence": ("fight", "fighting", "violence", "violent", "assault", "altercation", "attack", "punch", "brawl"),
    "running": ("running", " ran ", "sprint"),
    "intrusion": ("intrusion", "intruder", "restricted", "trespass", "unauthori", "breach"),
    "after_hours": ("after hours", "after-hours", "outside allowed hours", "non-school day", "holiday"),
    "weapon": ("weapon", "gun", "firearm", "knife", "pistol"),
    "fire": ("fire", "smoke", "flame"),
    "theft": ("theft", "stole", "stealing", "shoplift", "robbery"),
    "bullying": ("bully", "bullying", "harass"),
    "loitering": ("loiter", "lingering", "dwell"),
}
ALLEGATION = ("culprit", "guilty", "perpetrator", "criminal", "offender", "deliberately", "intentionally",
              "maliciously", "on purpose", "the suspect", "assailant", "committed")
IDENTITY = ("identified as", "was identified", "is the same person", "same individual", "his name", "her name",
            "named ")
NEGATION = ("no ", "not ", "never", "without", "none", "nothing", "n't", "absence")


def _to_24h(raw: str, ampm: str) -> str:
    """'5:59' + 'p' -> '17:59'; '9:05:10' -> '09:05:10'."""
    parts = raw.split(":")
    hour = int(parts[0])
    if ampm:
        hour = hour % 12 + (12 if ampm.lower() == "p" else 0)
    return ":".join([f"{hour:02d}"] + parts[1:])


def _types_in(text: str) -> set:
    s = f" {text.lower().replace('_', ' ')} "
    return {t for t, words in EVENT_VOCAB.items() if any(w in s for w in words)}


def _sentences(text: str) -> List[str]:
    return [s.strip(" -*\t") for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip(" -*\t")]


def verify_summary(text: str, incidents: Iterable[Dict]) -> Dict:
    """incidents: dicts with timestamp ('HH:MM:SS' or ISO), global_id, type, description."""
    incidents = list(incidents)
    times = {str(i.get("timestamp") or "").split("T")[-1].split(".")[0] for i in incidents}
    gids = {str(i.get("global_id")) for i in incidents if i.get("global_id") not in (None, "")}
    supported = set()
    for i in incidents:
        supported |= _types_in(f"{i.get('type', '')} {i.get('description', '')}")

    invented_times, unknown_ids, unsupported, allegation, identity = [], [], [], [], []
    for sent in _sentences(text):
        low = sent.lower()
        negated = any(n in f" {low} " for n in NEGATION)
        for raw, ampm in _TIME.findall(sent):
            t = _to_24h(raw, ampm)
            # "17:59" matches an alert at 17:59:06; "17:59:06" must match exactly.
            if not any(ts == t or ts.startswith(t + ":") for ts in times if ts):
                invented_times.append(raw + (f" {ampm.upper()}M" if ampm else ""))
        for g in _GID.findall(sent):
            if g not in gids:
                unknown_ids.append(g)
        if not negated:
            for t in _types_in(sent) - supported:
                unsupported.append({"type": t, "sentence": sent})
            if any(a in low for a in ALLEGATION):
                allegation.append(sent)
        if any(i in low for i in IDENTITY):
            identity.append(sent)

    passed = not (invented_times or unknown_ids or unsupported or allegation or identity)
    return {
        "passed": passed,
        "times_not_in_alerts": sorted(set(invented_times)),
        "ids_not_in_alerts": sorted(set(unknown_ids)),
        "unsupported_incident_types": unsupported,
        "allegation_language": allegation,
        "identity_assertions": identity,
        "method": "deterministic pattern checks (not semantic verification)",
    }
