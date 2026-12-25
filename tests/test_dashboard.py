"""Exercise the local web dashboard in memory without opening a browser."""

import tempfile
import threading
import time
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

import gui_app
import mfa
from passport_check import Email, Settings, Store, Telegram

ORIGIN = "http://127.0.0.1:8765"
HEADERS = {"X-Tracker": "1", "Origin": ORIGIN}
TICKET = "test-session-ticket"
PASTED = "Статус\tДата\nЗаявку подано\t01.01.2025, 13:15:21"
# Equal final digits exercise the opaque profile references instead of display labels.
SECOND = "0020045"
THIRD = "0030045"
SAVED = Settings(
    passport_code="0012345",
    name="Test",
    email=Email(
        enabled=True,
        sender="sender@example.invalid",
        recipient="recipient@example.invalid",
        smtp_server="smtp.example.invalid",
        username="test-user",
        password="test-email-password",
    ),
    telegram=Telegram(enabled=True, bot_token="2:mock-token", chat_id="-42"),
)


class DashboardTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.store = Store(Path(folder))
        self.store.save(SAVED)
        self.check = self.enterContext(patch("gui_app.run_single_check", autospec=True))
        self.dashboard = gui_app.Dashboard(self.store)
        self.addCleanup(self.dashboard.close)
        self.app = gui_app.create_app(self.dashboard, TICKET)
        self.app.testing = True
        self.client = self.app.test_client()

    def post(self, path, body=None, headers=HEADERS):
        return self.client.post(path, base_url=ORIGIN, headers=headers, json=body or {})

    def authorize(self):
        response = self.post("/api/session", {"ticket": TICKET})
        self.assertIn(response.status_code, (200, 204))

    def state(self):
        response = self.client.get("/api/state", base_url=ORIGIN)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assert_private(response)
        return response.get_json()

    def assert_private(self, response):
        text = response.get_data(as_text=True)
        for private in (
            TICKET,
            SAVED.passport_code,
            SECOND,
            THIRD,
            SAVED.email.password,
            SAVED.telegram.bot_token,
        ):
            self.assertNotIn(private, text)

    def wait_until_idle(self):
        deadline = time.monotonic() + 3
        while self.dashboard.busy and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(self.dashboard.busy)

    def configure_queue(self):
        self.authorize()
        form = asdict(SAVED)
        form["additional_passports"] = [
            {"name": "Second", "passport_code": SECOND},
            {"name": "Third", "passport_code": THIRD},
        ]
        response = self.post("/api/settings", form)
        self.assertEqual(response.status_code, 200)
        self.assert_private(response)
        return response.json

    def test_manual_queue_runs_in_order_and_continues_after_one_failure(self):
        self.store.record(SECOND, [("Заявку подано", "01.01.2025")])
        initial = self.configure_queue()
        paused = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)

        def check(settings, store, *, manual, ordinal):
            if settings.passport_code == SECOND:
                paused.set()
                release.wait(5)
                raise mfa.CheckError("Unavailable")
            return store.record(
                settings.passport_code, [("Документ готовий", f"0{ordinal}.01.2025")]
            )

        self.check.side_effect = check
        # Clients cannot reclassify the manual route as a scheduled check.
        response = self.post("/api/check", {"manual": False})
        self.assertEqual(response.status_code, 202)
        self.assert_private(response)
        self.assertTrue(paused.wait(2))
        during = self.state()
        self.assertTrue(during["busy"])
        self.assertEqual(during["active_index"], 1)
        self.assertEqual(self.check.call_count, 2)
        self.assertIsNone(during["passports"][2]["attempt"])
        self.assertFalse(self.dashboard.start_check(manual=False))
        release.set()
        self.wait_until_idle()
        final = self.state()
        self.assertIsNone(final["active_index"])
        self.assertEqual(
            [call.args[0].passport_code for call in self.check.call_args_list],
            [SAVED.passport_code, SECOND, THIRD],
        )
        self.assertEqual(
            [call.kwargs for call in self.check.call_args_list],
            [{"manual": True, "ordinal": i} for i in (1, 2, 3)],
        )
        self.assertTrue(
            all(
                not call.args[0].additional_passports
                for call in self.check.call_args_list
            )
        )
        first, second, third = final["passports"]
        self.assertEqual(first["history"], final["history"])
        self.assertEqual(first["history"]["rows"][0][1], "01.01.2025")
        self.assertEqual(second["error"], "Unavailable")
        self.assertEqual(second["history"], initial["passports"][1]["history"])
        self.assertEqual(third["history"]["rows"][0][1], "03.01.2025")
        self.assertFalse(first["error"] or third["error"])

    def test_automatic_queue_sets_ordinals_and_respects_rate_limit(self):
        self.configure_queue()
        self.check.side_effect = [
            ({"rows": []}, "First check"),
            mfa.RateLimited("Slow down"),
        ]
        self.assertTrue(self.dashboard.start_check(manual=False))
        self.wait_until_idle()
        self.assertEqual(
            [call.kwargs for call in self.check.call_args_list],
            [{"manual": False, "ordinal": i} for i in (1, 2)],
        )
        primary, second, third = self.state()["passports"]
        self.assertEqual(primary["outcome"], "First check")
        self.assertEqual(second["error"], "Slow down")
        self.assertIn("skipped", third["error"])
        self.assertIsNone(third["attempt"])

    def test_masked_settings_keep_identity_after_reordering_and_removing(self):
        initial = self.configure_queue()
        primary, second, third = initial["passports"]
        self.assertEqual(
            [profile["code_tail"] for profile in initial["passports"]], ["45"] * 3
        )
        self.assertEqual(len({profile["ref"] for profile in initial["passports"]}), 3)
        form = initial["settings"]
        extras = form["additional_passports"]
        for item, profile in zip(extras, (second, third), strict=True):
            self.assertNotIn("passport_code", item)
            self.assertEqual(item["ref"], profile["ref"])
        extras.reverse()
        extras[0]["name"] = "Renamed"
        reordered = self.post("/api/settings", form)
        self.assertEqual(reordered.status_code, 200)
        self.assert_private(reordered)
        self.assertEqual(
            [row["ref"] for row in reordered.json["passports"]],
            [primary["ref"], third["ref"], second["ref"]],
        )
        self.assertEqual(
            [
                (p.name, p.passport_code)
                for p in self.store.settings().additional_passports
            ],
            [("Renamed", THIRD), ("Second", SECOND)],
        )
        extras.pop(0)
        saved = self.post("/api/settings", form)
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json["passports"][1]["ref"], second["ref"])
        self.assertEqual(
            self.store.settings().additional_passports[0].passport_code, SECOND
        )
        self.assertNotIn(third["ref"], str(self.state()))
        # An old tab cannot silently attach a removed passport to another row.
        stale = {**form, "additional_passports": [{"ref": third["ref"], "name": "Old"}]}
        self.assertEqual(self.post("/api/settings", stale).status_code, 400)
        self.assertEqual(
            self.post("/api/paste", {"ref": third["ref"], "text": PASTED}).status_code,
            400,
        )
        self.assertFalse(self.store.history(SECOND))
        # Legacy clients can omit the list. Only an explicit empty list clears it.
        form.pop("additional_passports")
        self.assertEqual(len(self.post("/api/settings", form).json["passports"]), 2)
        single = self.post("/api/settings", {**form, "additional_passports": []})
        self.assertEqual(
            [row["ref"] for row in single.json["passports"]], [primary["ref"]]
        )
        self.assertEqual(self.store.settings().additional_passports, ())

    def test_paste_only_updates_explicit_profile_even_when_tails_match(self):
        initial = self.configure_queue()
        second = initial["passports"][1]
        for data in ({"text": PASTED}, {"text": PASTED, "ref": "missing"}):
            self.assertEqual(self.post("/api/paste", data).status_code, 400)
        response = self.post("/api/paste", {"ref": second["ref"], "text": PASTED})
        self.assertEqual(response.status_code, 200)
        self.assert_private(response)
        self.assertEqual(
            response.json["passports"][1]["history"], self.store.history(SECOND)
        )
        self.assertEqual(self.store.history(SECOND)["source"], "pasted")
        self.assertFalse(self.store.history(SAVED.passport_code))
        self.assertFalse(self.store.history(THIRD))
        self.assertFalse(response.json["history"])
        self.check.assert_not_called()

    def test_reject_duplicate_or_expired_masked_entries_atomically(self):
        initial = self.configure_queue()
        saved = self.store.settings()
        extras = initial["settings"]["additional_passports"]
        for invalid in (
            [extras[0], extras[0]],
            [{"ref": "expired"}],
            [{"ref": initial["passports"][0]["ref"]}],
            [{"passport_code": SAVED.passport_code}],
        ):
            rejected = self.post(
                "/api/settings",
                {**initial["settings"], "additional_passports": invalid},
            )
            self.assertEqual(rejected.status_code, 400)
            self.assert_private(rejected)
            self.assertEqual(self.store.settings(), saved)
        self.assertEqual(self.state()["passports"], initial["passports"])

    def test_shell_displays_without_a_session_and_contains_no_secrets(self):
        shell = self.client.get("/", base_url=ORIGIN)
        self.assertEqual(shell.status_code, 200)
        self.assert_private(shell)

    def test_windows_probe_timeout_still_starts_server(self):
        with (
            patch("gui_app.HTTPConnection") as connection,
            patch("gui_app.Store", return_value=self.store),
            patch("gui_app.make_server") as server,
            patch("gui_app.webbrowser.open", return_value=True) as browser,
        ):
            connection.return_value.request.side_effect = TimeoutError
            gui_app.launch()
            server.return_value.serve_forever.assert_called_once()
            self.assertTrue(browser.call_args.args[0].startswith(ORIGIN + "/#"))
            server.return_value.server_close.assert_called_once()

    def test_private_routes_require_a_session(self):
        self.assertEqual(
            self.post("/api/session", {"ticket": "wrong"}).status_code, 403
        )
        self.assertEqual(
            self.client.get("/api/state", base_url=ORIGIN).status_code, 403
        )
        self.assertEqual(self.post("/api/check").status_code, 403)
        self.assertEqual(self.post("/api/settings", asdict(SAVED)).status_code, 403)
        self.check.assert_not_called()
        self.authorize()
        state = self.state()
        self.assertTrue(
            {"settings", "history", "busy", "error", "next_check"} <= state.keys()
        )
        self.assertEqual(state["settings"]["code_tail"], SAVED.passport_code[-2:])
        self.assertNotIn("passport_code", state["settings"])
        self.assertNotIn("password", state["settings"]["email"])
        self.assertNotIn("bot_token", state["settings"]["telegram"])
        self.assertFalse(state["busy"])
        # A different browser must authenticate independently.
        other = self.app.test_client()
        self.assertEqual(other.get("/api/state", base_url=ORIGIN).status_code, 403)

    def test_post_requires_matching_origin_and_custom_header(self):
        self.authorize()
        for headers in [
            {"Origin": ORIGIN},
            {"X-Tracker": "1"},
            {"Origin": "https://example.invalid", "X-Tracker": "1"},
            {"Origin": ORIGIN, "X-Tracker": "0"},
        ]:
            with self.subTest(headers=headers):
                self.assertEqual(
                    self.post("/api/check", headers=headers).status_code, 403
                )
        self.check.assert_not_called()

    def test_post_rejects_form_data_and_wrong_host(self):
        self.authorize()
        response = self.client.post(
            "/api/check", base_url=ORIGIN, headers=HEADERS, data={"check": "yes"}
        )
        self.assertEqual(response.status_code, 403)
        response = self.client.get("/", base_url="http://example.invalid:8765")
        self.assertEqual(response.status_code, 403)
        self.check.assert_not_called()

    def test_paste_requires_session_and_same_origin_headers(self):
        data = {"text": PASTED}
        self.assertEqual(self.post("/api/paste", data).status_code, 403)
        self.authorize()
        for headers in [
            {"Origin": ORIGIN},
            {"X-Tracker": "1"},
            {"Origin": "https://example.invalid", "X-Tracker": "1"},
        ]:
            with self.subTest(headers=headers):
                self.assertEqual(
                    self.post("/api/paste", data, headers).status_code, 403
                )
        self.assertFalse(self.store.history(SAVED.passport_code))

    @patch("passport_check.send_email", autospec=True)
    @patch("passport_check.send_telegram", autospec=True)
    def test_paste_accepts_ukrainian_and_us_dates_without_notifications(
        self, telegram, email
    ):
        self.authorize()
        response = self.post("/api/paste", {"text": PASTED})
        self.assertEqual(response.status_code, 200)
        self.assert_private(response)
        self.assertEqual(response.json["history"]["source"], "pasted")
        self.assertEqual(
            response.json["history"]["rows"],
            [["Заявку подано", "01.01.2025, 13:15:21"]],
        )

        us = (
            "Статус\tДата\r\n"
            "Заявку подано\t1/1/2025, 1:15:21 PM\r\n"
            "Документ готовий\t1/22/2025, 2:15:21 PM\r\n"
        )
        changed = self.post("/api/paste", {"text": us})
        self.assertEqual(changed.status_code, 200)
        history = changed.json["history"]
        self.assertEqual(history["source"], "pasted")
        self.assertEqual(
            history["rows"][0], ["Документ готовий", "1/22/2025, 2:15:21 PM"]
        )
        self.assertEqual(history, self.state()["history"])
        self.assertEqual(history, self.store.history(SAVED.passport_code))
        email.assert_not_called()
        telegram.assert_not_called()
        self.check.assert_not_called()

    def test_invalid_paste_cannot_replace_previous_history(self):
        self.authorize()
        response = self.post("/api/paste", {"text": PASTED})
        self.assertEqual(response.status_code, 200)
        saved = response.json["history"]
        for text in [
            None,
            [],
            "",
            "Статус\tДата",
            "Заявку подано",
            "Заявку подано\t30.12.2024",
            "Документ готовий\t31.02.2025",
            "Just a moment\t12.11.2025",
            "Помилка\t12.11.2025",
            f"Документ {SAVED.passport_code} видано\t12.11.2025",
            "Документ готовий https://example.invalid\t12.11.2025",
            PASTED + "\nДокумент готовий\t",
            "Номер телефону\t12.11.2025",
        ]:
            with self.subTest(text=text):
                rejected = self.post("/api/paste", {"text": text})
                self.assertEqual(rejected.status_code, 400)
                self.assert_private(rejected)
                self.assertEqual(self.state()["history"], saved)
                self.assertEqual(self.store.history(SAVED.passport_code), saved)
        self.check.assert_not_called()

    @patch("gui_app.available_update", autospec=True)
    def test_check_for_updates_requires_session_and_sanitizes_errors(self, update):
        self.assertEqual(self.post("/api/update").status_code, 403)
        update.assert_not_called()
        self.authorize()
        update.return_value = "2.1.0"
        self.assertEqual(self.post("/api/update").json["version"], "2.1.0")
        update.side_effect = OSError("private details")
        response = self.post("/api/update")
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("private details", response.json["error"])
        self.check.assert_not_called()

    def test_save_preserves_masked_secrets_and_validates_before_writing(self):
        self.authorize()
        form = asdict(SAVED)
        form.update(name="Updated", passport_code="", timeout=45, in_app=False)
        form["email"]["password"] = ""
        form["telegram"]["bot_token"] = ""
        saved = self.post("/api/settings", form)
        self.assertEqual(saved.status_code, 200)
        self.assert_private(saved)
        updated = self.store.settings()
        self.assertEqual(updated.name, "Updated")
        self.assertEqual(updated.timeout, 45)
        self.assertFalse(updated.in_app)
        self.assertEqual(updated.passport_code, SAVED.passport_code)
        self.assertEqual(updated.email, SAVED.email)
        self.assertEqual(updated.telegram, SAVED.telegram)
        self.assertEqual(self.state()["settings"]["name"], "Updated")
        for invalid in [{"passport_code": "bad"}, {"timeout": 0}]:
            response = self.post("/api/settings", {**form, **invalid})
            self.assertEqual(response.status_code, 400)
            self.assert_private(response)
            self.assertEqual(self.store.settings(), updated)

    def test_changing_mail_server_cannot_reuse_stored_password(self):
        self.authorize()
        form = asdict(SAVED)
        form["email"].update(password="", smtp_server="another.example.invalid")
        self.assertEqual(self.post("/api/settings", form).status_code, 400)
        self.assertEqual(self.store.settings(), SAVED)

    def test_remove_saved_notification_secrets(self):
        self.authorize()
        form = asdict(SAVED)
        form["email"].update(enabled=False, password="", forget=True)
        form["telegram"].update(enabled=False, bot_token="", forget=True)
        self.assertEqual(self.post("/api/settings", form).status_code, 200)
        current = self.store.settings()
        self.assertEqual(current.email.password, "")
        self.assertEqual(current.telegram.bot_token, "")

    def test_automatic_schedule_can_be_enabled_and_cancelled(self):
        self.authorize()
        form = {**asdict(SAVED), "automatic": True, "check_interval_seconds": 600}
        self.assertEqual(self.post("/api/settings", form).status_code, 200)
        self.assertTrue(self.state()["next_check"])
        form["automatic"] = False
        self.assertEqual(self.post("/api/settings", form).status_code, 200)
        self.assertIsNone(self.state()["next_check"])
        self.check.assert_not_called()

    def test_check_rejects_overlaps_and_settings_changes_until_worker_finishes(self):
        self.authorize()
        started = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)

        def perform_check(settings, store, **kwargs):
            started.set()
            release.wait(5)
            return store.record(
                settings.passport_code, [("Заявку подано", "01.01.2025")]
            )

        self.check.side_effect = perform_check
        self.assertEqual(self.post("/api/check").status_code, 202)
        self.assertTrue(started.wait(2))
        self.assertTrue(self.state()["busy"])
        self.assertEqual(self.post("/api/check").status_code, 409)
        self.assertEqual(self.post("/api/stop").status_code, 409)
        self.assertEqual(self.post("/api/paste", {"text": PASTED}).status_code, 409)
        form = {**asdict(SAVED), "name": "Blocked"}
        self.assertEqual(self.post("/api/settings", form).status_code, 409)
        self.assertEqual(self.store.settings(), SAVED)
        release.set()
        self.wait_until_idle()
        state = self.state()
        self.assertFalse(state["error"])
        self.assertIn("Заявку подано", str(state["history"]))
        self.check.assert_called_once()
        self.assertEqual(self.check.call_args.kwargs, {"manual": True, "ordinal": None})

    def test_failure_keeps_last_success_and_allows_retry(self):
        self.authorize()
        self.check.side_effect = lambda settings, store, **kwargs: store.record(
            settings.passport_code, [("Заявку подано", "01.01.2025")]
        )
        self.assertEqual(self.post("/api/check").status_code, 202)
        self.wait_until_idle()
        previous = self.state()["history"]
        self.assertIn("Заявку подано", str(previous))
        self.check.side_effect = mfa.CheckError("Site unavailable")
        self.assertEqual(self.post("/api/check").status_code, 202)
        self.wait_until_idle()
        state = self.state()
        self.assertTrue(state["error"])
        self.assertEqual(state["history"], previous)
        self.assertEqual(self.post("/api/check").status_code, 202)
        self.wait_until_idle()
        self.assertEqual(self.check.call_count, 3)

    def test_switching_numbers_does_not_show_another_applications_history(self):
        self.authorize()
        self.check.side_effect = lambda settings, store, **kwargs: store.record(
            settings.passport_code, [("Заявку подано", "01.01.2025")]
        )
        self.assertEqual(self.post("/api/check").status_code, 202)
        self.wait_until_idle()
        self.assertIn("Заявку подано", str(self.state()["history"]))
        other = "0000099"
        form = {**asdict(SAVED), "passport_code": other}
        self.assertEqual(self.post("/api/settings", form).status_code, 200)
        state = self.state()
        self.assertEqual(state["settings"]["code_tail"], other[-2:])
        self.assertNotIn(other, str(state))
        self.assertNotIn("Заявку подано", str(state["history"]))
