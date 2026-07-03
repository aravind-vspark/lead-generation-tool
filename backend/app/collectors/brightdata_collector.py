"""Bright Data LinkedIn collector placeholder.

The provider is intentionally present so Pipeline 3 can be configured for a
future Bright Data implementation without changing the runner contract.
"""

import os
from typing import Dict, List

from .linkedin_collector import LinkedInCollector


class BrightDataLinkedInCollector(LinkedInCollector):
    provider_name = "brightdata"

    def __init__(self):
        self.api_key = os.getenv("BRIGHT_DATA_API_KEY")
        self.dataset_id = os.getenv("BRIGHT_DATA_DATASET_ID")

    def is_configured(self) -> bool:
        return False

    def collect_posts(self, queries: List[str], icp_inputs: Dict = None) -> List[Dict]:
        raise NotImplementedError("Bright Data LinkedIn collector is configured but not implemented yet.")
