"""Exercise the JSON endpoints in memory with a mocked passport service."""

import unittest
from unittest.mock import call, patch

import api_server
import mfa

CODE = "0000000"
OTHER = "0000001"


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.client = api_server.app.test_client()
        service = patch("api_server.mfa.check_status", autospec=True)
        self.check = service.start()
        self.addCleanup(service.stop)

    def test_health_and_status_do_not_check_or_expose_settings(self):
        for path, status in [("/health", "healthy"), ("/status", "running")]:
            response = self.client.get(path, headers={"Origin": "https://example.org"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json["status"], status)
            self.assertNotIn("Access-Control-Allow-Origin", response.headers)
            self.assertNotIn("config", response.json)
            self.assertNotIn("passportCode", response.json)
        self.check.assert_not_called()

    def test_check_preserves_leading_zeroes_and_only_reports_latest_status(self):
        self.check.return_value = [
            ("Документ видано", "02.01.2025"),
            ("Заявку подано", "01.01.2025"),
        ]
        response = self.client.post(
            "/check-passport", json={"passportCode": f" {CODE} "}
        )
        self.check.assert_called_once_with(CODE)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertTrue(response.json["success"])
        result = response.json["data"]
        self.assertEqual(result["passportCode"], CODE)
        self.assertEqual(result["status"], "VALID")
        self.assertEqual(result["statusText"], "Документ видано")
        self.assertEqual(result["details"]["date"], "02.01.2025")
        self.assertEqual(result["details"]["source"], "passport.mfa.gov.ua")

    def test_unknown_status_never_implies_readiness(self):
        self.check.return_value = [("Документ не видано", "01.01.2025")]
        response = self.client.post("/check-passport", json={"passportCode": CODE})
        self.assertEqual(response.json["data"]["status"], "UNKNOWN")

    def test_rejects_bad_request_before_starting_any_check(self):
        for value in [None, 123, " ", "１２３４５６７", "123", {}, []]:
            for path, payload in [
                ("/check-passport", {"passportCode": value}),
                ("/check-multiple", {"passportCodes": [CODE, value]}),
                ("/check-multiple", {"passportCodes": value}),
            ]:
                with self.subTest(path=path, payload=payload):
                    response = self.client.post(path, json=payload)
                    self.assertEqual(response.status_code, 400)
                    self.assertFalse(response.json["success"])
        for path in ["/check-passport", "/check-multiple"]:
            self.assertEqual(self.client.post(path, data="{").status_code, 400)
        self.check.assert_not_called()

    def test_error_cannot_disclose_browser_details_or_report_success(self):
        for error in [
            mfa.CheckError("Site unavailable"),
            RuntimeError("private details"),
        ]:
            self.check.side_effect = error
            response = self.client.post("/check-passport", json={"passportCode": CODE})
            self.assertEqual(response.status_code, 500)
            self.assertFalse(response.json["success"])
            self.assertNotIn("private details", response.json["error"])
            self.assertNotIn(CODE, response.get_data(as_text=True))

    @patch("api_server.time.sleep")
    def test_multiple_preserves_order_and_item_errors(self, sleep):
        self.check.side_effect = [
            [("Заявку подано", "01.01.2025")],
            mfa.CheckError("Site unavailable"),
        ]
        codes = [CODE, OTHER, CODE]
        response = self.client.post("/check-multiple", json={"passportCodes": codes})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json["success"])
        data = response.json["data"]
        self.assertEqual([row["passportCode"] for row in data], codes)
        self.assertEqual(
            [row["status"] for row in data], ["PROCESSING", "ERROR", "PROCESSING"]
        )
        self.assertEqual(data[1]["statusText"], "Site unavailable")
        self.assertEqual(self.check.call_args_list, [call(CODE), call(OTHER)])
        sleep.assert_called_once()
