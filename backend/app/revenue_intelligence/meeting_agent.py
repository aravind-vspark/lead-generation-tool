"""Outreach recommendation helper for normalized leads."""

from typing import Dict


def recommend_outreach(lead: Dict) -> str:
    person = lead.get("person", {})
    signals = lead.get("signals", [])
    signal = signals[0] if signals else {}
    signal_desc = signal.get("description") or "their LinkedIn intent signal"
    name = person.get("name") or "this lead"

    if lead.get("intent_score", 0) >= 80:
        return f"Send warm LinkedIn/email follow-up to {name} referencing: {signal_desc}"
    if lead.get("intent_score", 0) >= 45:
        return f"Send light-touch follow-up to {name} and ask if solving this is a current priority: {signal_desc}"
    return "Do not send yet; monitor for stronger buying intent."
