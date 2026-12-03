"""Cited, honest answers for natural-language search.

Adapted from the police-investigation-platform assistant ("every statement cites the records it
came from; say what could not be answered"). Our search returns database rows, not LLM prose, so
the risk is different: the parser can silently DROP part of a question. "Falls this morning" used
to return every fall ever, because the alerts path has no time filter, with nothing telling the
user the time part was ignored.

This module:
  * gives every result a citation id: A<alert id> for alerts, E<n> for zone events;
  * builds a one-line deterministic answer that cites the records it counts;
  * lists the parts of the question that were NOT applied as filters (time, colour, ...),
    so the UI can say "results are not filtered by time of day" instead of implying they are.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Dict, List

# question words -> the filter key that would have to be present for them to be honoured
_TIME_WORDS = re.compile(
    r"\b(today|yesterday|tonight|morning|afternoon|evening|night|noon|midnight|last\s+(hour|week|night)|"
    r"this\s+(morning|afternoon|evening|week)|\d{1,2}\s*(am|pm)|\d{1,2}:\d{2}|before|after|between)\b",
    re.IGNORECASE)
_COLOUR_WORDS = re.compile(
    r"\b(red|blue|green|black|white|yellow|grey|gray|brown|pink|purple|orange)\b", re.IGNORECASE)


def assign_citations(results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    n = 0
    for r in results:
        if r.get("alert_type") and r.get("id") is not None:
            r["cite_id"] = f"A{r['id']}"
        else:
            n += 1
            r["cite_id"] = f"E{n}"
    return results


def not_applied(query: str, intent: Dict[str, Any], results_from_alerts_only: bool) -> List[str]:
    """Parts of the question that did not become a filter on the results."""
    q = query or ""
    gaps = []
    time_applied = bool(intent.get("time") or intent.get("time_range")) and not results_from_alerts_only
    if _TIME_WORDS.search(q) and not time_applied:
        gaps.append("time of day / date")
    if _COLOUR_WORDS.search(q) and not intent.get("color"):
        gaps.append("colour")
    return gaps


def _label(r: Dict[str, Any]) -> str:
    return str(r.get("alert_type") or r.get("event_type") or "event").replace("_", " ")


def build_answer(query: str, intent: Dict[str, Any], results: List[Dict[str, Any]], max_cites: int = 5) -> Dict:
    alerts_only = bool(results) and all(r.get("alert_type") for r in results)
    gaps = not_applied(query, intent, alerts_only)
    if not results:
        text = "No matching records."
    else:
        by_type = Counter(_label(r) for r in results)
        cams = sorted({r.get("camera_id") for r in results if r.get("camera_id") is not None})
        parts = ", ".join(f"{c} {t}" for t, c in by_type.most_common())
        cites = " ".join(f"[{r['cite_id']}]" for r in results[:max_cites])
        more = f" (+{len(results) - max_cites} more)" if len(results) > max_cites else ""
        cam_txt = f" on camera{'s' if len(cams) > 1 else ''} {', '.join(map(str, cams))}" if cams else ""
        text = f"{len(results)} matching record{'s' if len(results) != 1 else ''}{cam_txt}: {parts}. {cites}{more}"
    if gaps:
        text += f" Note: not filtered by {' or '.join(gaps)}; check the times on each result."
    return {"text": text, "not_applied": gaps, "method": "deterministic count of returned records"}
