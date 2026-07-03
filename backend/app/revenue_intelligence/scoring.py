"""Revenue scoring for normalized leads."""

from typing import Dict


def score_revenue_lead(lead: Dict) -> Dict:
    intent_score = int(lead.get("intent_score") or 0)
    person = lead.get("person", {})
    account = lead.get("account", {})

    fit_score = 35
    title = (person.get("title") or "").lower()
    if any(term in title for term in ["founder", "ceo", "chief", "vp", "head", "director"]):
        fit_score += 35
    elif any(term in title for term in ["manager", "lead", "operations"]):
        fit_score += 20

    if account.get("industry"):
        fit_score += 10
    if account.get("domain"):
        fit_score += 10
    fit_score = min(fit_score, 100)

    contact_score = 20
    if person.get("email"):
        contact_score += 45
    if person.get("linkedin_url"):
        contact_score += 25
    if person.get("phone"):
        contact_score += 10
    contact_score = min(contact_score, 100)

    revenue_score = round(intent_score * 0.45 + fit_score * 0.30 + contact_score * 0.25)
    meeting_probability = round(revenue_score * 0.72)

    lead["fit_score"] = fit_score
    lead["revenue_score"] = revenue_score
    lead["meeting_probability"] = meeting_probability
    return lead
