"""Deduplication helpers for lead graph records."""

import hashlib
from typing import Dict


def lead_identity(lead: Dict) -> str:
    person = lead.get("person", {})
    account = lead.get("account", {})
    key = (
        person.get("linkedin_url")
        or person.get("email")
        or f"{person.get('name','').lower()}|{account.get('name','').lower()}"
    )
    return hashlib.sha1(key.encode("utf-8")).hexdigest()
