import os
import unittest
from unittest.mock import patch

import requests

from src import thejobsapi, tools_facilities as facilities


ROW = {
    "title": "Counselor", "organization": "Example Clinic", "url": "https://example.org/jobs/1",
    "locations": [{"country": "US", "city": "Madison", "state": "WI"},
                  {"country": "US", "city": "Madison", "state": "CT"}],
    "salary": {"currency": "USD", "text": "$51,000 a year"},
    "employment_types": ["FULL_TIME"], "description_text": "Per diem opportunity",
}


class JobSourceTest(unittest.TestCase):
    def setUp(self):
        thejobsapi._cache.clear()
        self.addCleanup(thejobsapi._cache.clear)
        self.enterContext(patch.dict(os.environ, {"JOB_SOURCE": "thejobsapi-preview",
                                                  "THEJOBSAPI_KEY": "test-only", "SERPAPI_KEY": "unused"}))
        self.enterContext(patch.object(facilities, "shortlist_facilities", return_value=[]))
        self.get = self.enterContext(patch("src.thejobsapi.requests.get"))
        self.get.return_value.status_code = 200
        self.get.return_value.json.return_value = {"jobs": [ROW]}

    def test_structured_weekly_pay_and_missing_minimum(self):
        salary = {"min": 0, "max": 1500, "period": "WEEK", "currency": "USD"}
        self.get.return_value.json.return_value = {"jobs": [dict(ROW, salary=salary)]}
        listing, = facilities.hiring_candidates("counselor", "CT", practice_city="Madison")[0]["listings"]
        self.assertEqual(listing["pay"], "Up to $1,500 per week")
        self.assertIsNone(listing["pay_annual_min"])
        weekly = thejobsapi._pay(dict(salary, min=1200))
        self.assertEqual(weekly, "$1,200–$1,500 per week")
        self.assertEqual(facilities.prefs_mod.pay_annual_min(weekly), 62400)

    def test_preview_matches_locally_without_credentials(self):
        self.get.return_value.json.return_value = {"jobs": [
            ROW, ROW, None, dict(ROW, title="Counselor Assistant", url="https://example.org/assistant"),
            dict(ROW, url="javascript:alert(1)"), dict(ROW, locations=ROW["locations"][:1], url="https://example.org/wi"),
        ]}
        matches = facilities.hiring_candidates("counselor", "CT", practice_city="Madison", practice_zip="06443")
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["state"], "CT")
        listing, = matches[0]["listings"]
        self.assertEqual(listing["pay_annual_min"], 51000)
        self.assertEqual(listing["terms"], ["per-diem"])
        self.assertEqual(listing["link"], ROW["url"])
        self.get.assert_called_once_with("https://api.thejobsapi.com/v1/demo/jobs",
            params={"title": "counselor", "city": "Madison", "state": "CT", "limit": 50},
            headers={}, allow_redirects=False, timeout=15)

    def test_preview_cache_expires_at_midnight_and_never_supplies_account_results(self):
        with patch("src.thejobsapi.time.time", side_effect=[86398, 86399, 86400]):
            for _ in range(3):
                thejobsapi.listings("Madison", "CT", "counselor", [], preview=True)
        self.assertEqual(self.get.call_count, 2)
        os.environ["JOB_SOURCE"] = "thejobsapi"
        facilities.hiring_candidates("counselor", "CT", practice_city="Madison")
        self.assertEqual(self.get.call_args.args, ("https://api.thejobsapi.com/v1/jobs",))
        self.assertEqual(self.get.call_args.kwargs["headers"], {"Authorization": "Bearer test-only"})
        self.assertEqual(self.get.call_args.kwargs["params"]["country"], "US")

    def test_missing_account_key_does_not_use_another_provider(self):
        os.environ["JOB_SOURCE"] = "thejobsapi"
        del os.environ["THEJOBSAPI_KEY"]
        self.assertIsNone(facilities.hiring_candidates("counselor", "CT", practice_city="Madison"))
        self.get.assert_not_called()

    def test_empty_or_failed_search_uses_cms_without_logging_secrets(self):
        criteria = dict(profession="counselor", state="CT", practice_city="Madison")
        notes = []
        self.get.side_effect = requests.Timeout("test-only")
        self.assertEqual(facilities._candidates(criteria, notes), ([], False))
        self.assertNotIn("test-only", str(notes))
        self.get.side_effect = None
        self.get.return_value.json.return_value = {"jobs": []}
        self.assertEqual(facilities._candidates(criteria), ([], False))

    def test_default_still_uses_serpapi(self):
        del os.environ["JOB_SOURCE"]
        with patch.object(facilities, "city_listings", return_value=[]) as search:
            facilities.hiring_candidates("counselor", "CT", practice_city="Madison")
        search.assert_called_once()
        self.get.assert_not_called()
