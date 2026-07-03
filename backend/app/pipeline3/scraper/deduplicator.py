def deduplicate_leads(leads):
    seen = set()
    unique = []

    for l in leads:
        url = l.get("linkedin_url")
        if url and url not in seen:
            seen.add(url)
            unique.append(l)

    return unique