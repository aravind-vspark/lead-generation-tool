"""Local JSON-backed Unified Lead Graph store for development."""

import json
from pathlib import Path
from typing import Dict, Iterable, List


class LeadGraphStore:
    def __init__(self, path: str = None):
        default_path = Path(__file__).resolve().parents[3] / "unified_lead_graph.json"
        self.path = Path(path) if path else default_path

    def load(self) -> Dict[str, Dict]:
        if not self.path.exists():
            return {}
        try:
            records = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(records, list):
                return {item["id"]: item for item in records if item.get("id")}
            if isinstance(records, dict):
                return records
        except Exception:
            return {}
        return {}

    def upsert_many(self, leads: Iterable[Dict]) -> List[Dict]:
        graph = self.load()
        saved = []
        for lead in leads:
            lead_id = lead.get("id")
            if not lead_id:
                continue
            graph[lead_id] = lead
            saved.append(lead)
        self.path.write_text(json.dumps(graph, indent=2), encoding="utf-8")
        return saved
