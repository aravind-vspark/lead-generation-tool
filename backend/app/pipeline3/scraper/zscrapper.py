import requests
import os

class ZScraperClient:

    def __init__(self):
        self.api_key = os.getenv("ZSCRAPER_API_KEY")
        self.base_url = "https://z-scraper.p.rapidapi.com/v1/profile"

        self.headers = {
            "X-RapidAPI-Key": self.api_key,
            "X-RapidAPI-Host": "z-scraper.p.rapidapi.com"
        }

    def get_profile(self, linkedin_url):
        try:
            params = {"url": linkedin_url}

            res = requests.get(
                self.base_url,
                headers=self.headers,
                params=params,
                timeout=15
            )

            if res.status_code != 200:
                return {}

            data = res.json()

            return {
                "name": data.get("full_name", ""),
                "title": data.get("headline", ""),
                "location": data.get("location", ""),
                "company": data.get("company", "")
            }

        except Exception as e:
            print("Z-Scraper error:", e)
            return {}