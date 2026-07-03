import requests
import time

class TexAuClient:

    def __init__(self, api_key):
        self.api_key = api_key
        self.base_url = "https://api.texau.com/api/v1"

    def scrape_posts(self, query):
        payload = {
            "automation": "linkedin-post-search",
            "inputs": {"keyword": query}
        }

        response = requests.post(
            f"{self.base_url}/run",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json=payload
        )

        job_id = response.json().get("jobId")
        return self._wait_for_result(job_id)

    def get_commenters(self, post_url):
        payload = {
            "automation": "linkedin-post-commenters",
            "inputs": {"postUrl": post_url}
        }

        response = requests.post(
            f"{self.base_url}/run",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json=payload
        )

        job_id = response.json().get("jobId")
        return self._wait_for_result(job_id)

    def _wait_for_result(self, job_id):
        for _ in range(10):
            time.sleep(3)

            res = requests.get(
                f"{self.base_url}/job/{job_id}",
                headers={"Authorization": f"Bearer {self.api_key}"}
            )

            data = res.json()
            if data.get("status") == "completed":
                return data.get("result", [])

        return []