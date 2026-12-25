"""Test local storage and the check lifecycle without a site or a mail server."""

import io
import os
import smtplib
import tempfile
import unittest
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs

import mfa
import passport_check as tracker

CODE = "0000000"
OTHER = "0000001"
SENT = ("Заявку подано", "01.01.2025")
READY = ("Документ готовий", "02.01.2025")
EMAIL = tracker.Email(
    enabled=True,
    sender="sender@example.invalid",
    recipient="recipient@example.invalid",
    smtp_server="smtp.example.invalid",
    username="test-user",
    password="test-app-password",
)
TELEGRAM = tracker.Telegram(enabled=True, bot_token="1:mock-token", chat_id="-42")
SETTINGS = tracker.Settings(
    passport_code=CODE,
    name="Test profile",
    automatic=True,
    check_interval_seconds=600,
    timeout=15,
    visible=False,
    email=EMAIL,
)


class SettingsTests(unittest.TestCase):
    def test_multiple_tracking_numbers_require_unique_seven_digit_strings(self):
        for invalid in (
            None,
            "abc",
            [None],
            [{}],
            [{"passport_code": CODE}],
            [{"passport_code": OTHER}, {"passport_code": " " + OTHER}],
            [{"passport_code": "123"}],
            [{"passport_code": 1234567}],
            [{"passport_code": OTHER, "name": "a" * 43}],
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError) as caught:
                tracker.Settings.parse(
                    {"passport_code": CODE, "additional_passports": invalid}
                )
            self.assertNotIn(CODE, str(caught.exception))
            self.assertNotIn(OTHER, str(caught.exception))

    def test_additional_passports_keep_order_and_optional_names(self):
        self.assertEqual(tracker.Settings().passports, ())
        settings = tracker.Settings.parse(
            {
                "name": "Main",
                "passport_code": CODE,
                "additional_passports": [
                    {"passport_code": OTHER},
                    {"passport_code": "0000002", "name": " Third "},
                ],
            }
        )
        self.assertEqual(
            settings.passports,
            (
                tracker.Passport("Main", CODE),
                tracker.Passport("", OTHER),
                tracker.Passport("Third", "0000002"),
            ),
        )
        self.assertEqual(tracker.Settings.parse(asdict(settings)), settings)
        self.assertNotIn(OTHER, repr(settings))
        self.assertNotIn("Third", repr(settings))

    def test_legacy_settings_enable_only_in_app_alerts_by_default(self):
        settings = tracker.Settings.parse({"passport_code": CODE})
        self.assertTrue(settings.in_app)
        self.assertFalse(settings.email.enabled)
        self.assertFalse(settings.telegram.enabled)

    def test_validate_telegram_only_when_enabled(self):
        form = {"passport_code": CODE, "email": {"smtp_port": ""}}
        for draft in [
            {"bot_token": "", "chat_id": "-42"},
            {"bot_token": "1:bad/path", "chat_id": "-42"},
            {"bot_token": TELEGRAM.bot_token, "chat_id": "no spaces"},
            {"bot_token": TELEGRAM.bot_token, "chat_id": ""},
        ]:
            settings = tracker.Settings.parse({**form, "telegram": draft})
            self.assertFalse(settings.telegram.enabled)
            with self.assertRaises(ValueError) as caught:
                tracker.Settings.parse({**form, "telegram": {**draft, "enabled": True}})
            self.assertNotIn(TELEGRAM.bot_token, str(caught.exception))
        for chat in ["-123", "123", "@mock_channel"]:
            bot = replace(TELEGRAM, chat_id=chat)
            settings = tracker.Settings.parse({**form, "telegram": asdict(bot)})
            self.assertEqual(settings.telegram, bot)
            self.assertNotIn(bot.bot_token, repr(settings))
            self.assertNotIn(chat, repr(settings))

    def test_normalizes_form_values_without_losing_leading_zeroes(self):
        form = asdict(SETTINGS)
        form.update(
            passport_code=f" {CODE} ", check_interval_seconds="600", timeout="15"
        )
        form["email"]["smtp_port"] = "587"
        self.assertEqual(tracker.Settings.parse(form), SETTINGS)
        self.assertNotIn(CODE, repr(SETTINGS))
        self.assertNotIn(EMAIL.password, repr(SETTINGS))

    def test_rejects_malformed_values(self):
        for field, value in [
            ("passport_code", "123456"),
            ("passport_code", 1234567),
            ("passport_code", "１２３４５６７"),
            ("name", "x" * 43),
            ("check_interval_seconds", 29),
            ("check_interval_seconds", "604801"),
            ("timeout", 4),
            ("timeout", 121),
            ("timeout", "slow"),
            ("email", []),
            ("email", {"enabled": True}),
            ("email", {"smtp_port": 65536}),
            ("email", {**asdict(EMAIL), "recipient": "x@y\nBcc: z@w"}),
        ]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                tracker.Settings.parse({**asdict(SETTINGS), field: value})

    def test_legacy_email_details_do_not_grant_consent(self):
        form = asdict(SETTINGS)
        del form["email"]["enabled"]
        self.assertFalse(tracker.Settings.parse(form).email.enabled)
        form["email"]["enabled"] = "false"
        self.assertFalse(tracker.Settings.parse(form).email.enabled)


class TelegramTests(unittest.TestCase):
    def setUp(self):
        self.entry = {
            "source": "website",
            "rows": [("Дані відправлено на перевірку", "1/2/2025, 4:05:06 PM"), SENT],
            "checked": "2025-01-03T11:35:00+04:00",
        }

    @patch("passport_check.build_opener")
    def test_sends_only_latest_checked_status_and_disables_redirects(self, build):
        opener = build.return_value
        opener.open.return_value = io.BytesIO(b'{"ok": true}')
        tracker.send_telegram(TELEGRAM, self.entry, manual=True)
        request = opener.open.call_args.args[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(
            request.full_url,
            f"https://api.telegram.org/bot{TELEGRAM.bot_token}/sendMessage",
        )
        self.assertEqual(
            parse_qs(request.data.decode()),
            {
                "chat_id": [TELEGRAM.chat_id],
                "text": [
                    "Ukraine Passport Checker · Manual check\n"
                    "Дані відправлено на перевірку\nSent for verification\n"
                    "Status date · 02 Jan 2025, 16:05:06\n"
                    "Checked · 2025-01-03 11:35:00+04:00"
                ],
            },
        )
        handler = build.call_args.args[0]
        self.assertIsNone(
            handler.redirect_request(
                request, None, 302, "", {}, "https://example.invalid"
            )
        )

    def test_unknown_status_does_not_forward_private_or_arbitrary_text(self):
        self.entry["rows"][0] = (
            f"Документ {CODE} {SETTINGS.name} https://example.invalid",
            "03.01.2025",
        )
        text = tracker._telegram_message(self.entry, manual=False)
        self.assertIn("Status changed", text)
        self.assertIn("dashboard", text)
        for value in (CODE, SETTINGS.name, "example.invalid", SENT[0]):
            self.assertNotIn(value, text)

    def test_sequential_message_uses_position_only(self):
        text = tracker._telegram_message(self.entry, manual=False, ordinal=2)
        self.assertIn("Tracker #2", text)
        self.assertNotIn(
            "Tracker #", tracker._telegram_message(self.entry, manual=False)
        )
        with self.assertRaises(ValueError):
            tracker._telegram_message(self.entry, manual=False, ordinal=CODE)

    @patch("passport_check.build_opener")
    def test_ignores_disabled_channels_and_pasted_timelines(self, build):
        tracker.send_telegram(replace(TELEGRAM, enabled=False), self.entry, manual=True)
        tracker.send_telegram(TELEGRAM, {**self.entry, "source": "pasted"}, manual=True)
        build.assert_not_called()

    @patch("passport_check.build_opener")
    def test_api_and_transport_errors_hide_bot_token(self, build):
        opener = build.return_value
        opener.open.side_effect = [
            io.BytesIO(b'{"ok": false}'),
            io.BytesIO(b"not json"),
            OSError("sensitive URL " + TELEGRAM.bot_token),
        ]
        for _ in range(3):
            with self.assertRaises(RuntimeError) as caught:
                tracker.send_telegram(TELEGRAM, self.entry, manual=False)
            self.assertNotIn(TELEGRAM.bot_token, str(caught.exception))
            self.assertIsNone(caught.exception.__context__)


class TrackerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.store = tracker.Store(self.path)
        self.check = self.enterContext(
            patch("passport_check.mfa.check_status", autospec=True)
        )
        self.notify = self.enterContext(
            patch("passport_check.send_email", autospec=True)
        )
        self.telegram = self.enterContext(
            patch("passport_check.send_telegram", autospec=True)
        )

    def test_settings_and_history_survive_restart(self):
        self.assertEqual(self.store.settings(), tracker.Settings())
        settings = replace(SETTINGS, telegram=TELEGRAM, in_app=False)
        self.store.save(settings)
        self.store.record(CODE, [SENT])
        restarted = tracker.Store(self.path)
        self.assertEqual(restarted.settings(), settings)
        history = restarted.history(CODE)
        self.assertEqual(history["rows"], [list(SENT)])
        self.assertIsNotNone(datetime.fromisoformat(history["checked"]).tzinfo)
        self.assertEqual(restarted.record(CODE, [SENT])[1], "No change")

    @unittest.skipUnless(os.name == "nt", "Windows protects local files with DPAPI.")
    def test_windows_encrypts_settings_and_history_without_plaintext_copies(self):
        from win32crypt import CryptUnprotectData

        self.store.save(replace(SETTINGS, telegram=TELEGRAM))
        self.store.record(CODE, [SENT])
        self.assertEqual(
            {p.name for p in self.path.iterdir()}, {"settings.state", "history.state"}
        )
        for filename, values in [
            (
                "settings.state",
                [
                    CODE,
                    SETTINGS.name,
                    EMAIL.password,
                    EMAIL.recipient,
                    TELEGRAM.bot_token,
                ],
            ),
            ("history.state", [CODE, SENT[0]]),
        ]:
            encrypted = (self.path / filename).read_bytes()
            decrypted = CryptUnprotectData(encrypted, None, None, None, 1)[1]
            for value in values:
                self.assertNotIn(value.encode(), encrypted)
                self.assertIn(value.encode(), decrypted)

    def test_interrupted_save_keeps_previous_settings(self):
        self.store.save(SETTINGS)
        with patch.object(Path, "replace", side_effect=OSError("write failed")):
            with self.assertRaises(tracker.StorageError):
                self.store.save(replace(SETTINGS, passport_code=OTHER))
        self.assertEqual(self.store.settings(), SETTINGS)
        self.assertFalse(list(self.path.glob("*.tmp")))

    def test_first_unchanged_changed_and_repeated_status(self):
        self.check.side_effect = [
            [SENT],
            [("Заявку  подано", SENT[1])],
            [SENT, READY],
            [READY, SENT, SENT],
        ]
        for outcome in ["First check", "No change"]:
            self.assertEqual(tracker.run_single_check(SETTINGS, self.store)[1], outcome)
            self.notify.assert_not_called()
        self.check.assert_called_with(CODE, SETTINGS.timeout, visible=False)
        entry, result = tracker.run_single_check(SETTINGS, self.store)
        self.assertEqual(entry["rows"], [READY, SENT])
        self.assertIn("Email sent", result)
        self.assertEqual(tracker.run_single_check(SETTINGS, self.store)[1], "No change")
        self.notify.assert_called_once_with(EMAIL)

    def test_disabled_email_never_sends_even_after_a_change(self):
        settings = replace(
            SETTINGS,
            email=replace(EMAIL, enabled=False),
            telegram=replace(TELEGRAM, enabled=False),
            in_app=False,
        )
        self.store.save(settings)
        self.store.record(CODE, [SENT])
        self.check.return_value = [READY, SENT]
        result = tracker.run_single_check(self.store.settings(), self.store)
        self.assertEqual(result[1], "Status changed")
        self.notify.assert_not_called()
        self.telegram.assert_not_called()

    def test_telegram_only_notifies_on_new_changes(self):
        settings = replace(
            SETTINGS, email=tracker.Email(), telegram=TELEGRAM, in_app=False
        )
        self.check.side_effect = [[SENT], [SENT], [READY, SENT], [READY, SENT]]
        for expected in [
            "First check",
            "No change",
            "Status changed · Telegram sent",
            "No change",
        ]:
            self.assertEqual(
                tracker.run_single_check(settings, self.store)[1], expected
            )
        self.telegram.assert_called_once()
        bot, entry = self.telegram.call_args.args
        self.assertEqual(bot, TELEGRAM)
        self.assertEqual(entry["rows"][0], READY)
        self.assertFalse(self.telegram.call_args.kwargs["manual"])
        self.notify.assert_not_called()

    def test_manual_check_sends_once_even_on_first_and_unchanged_status(self):
        settings = replace(SETTINGS, telegram=TELEGRAM)
        self.check.side_effect = [[SENT], [SENT], [READY, SENT], [READY, SENT]]
        for expected in ["First check", "No change", "Status changed"]:
            entry, result = tracker.run_single_check(settings, self.store, manual=True)
            self.assertEqual(entry["outcome"], expected)
            self.assertIn("Telegram sent", result)
            self.telegram.assert_called_once_with(
                TELEGRAM, entry, manual=True, ordinal=None
            )
            self.telegram.reset_mock()
        tracker.run_single_check(settings, self.store)
        self.telegram.assert_not_called()
        self.notify.assert_called_once_with(EMAIL)

    def test_automatic_telegram_ignores_older_rows_and_latest_date_changes(self):
        settings = replace(SETTINGS, telegram=TELEGRAM)
        self.store.record(CODE, [READY])
        self.check.side_effect = [
            [READY, SENT],
            [("Документ готовий.", "03.01.2025"), SENT],
        ]
        for _ in range(2):
            entry, message = tracker.run_single_check(settings, self.store)
            self.assertFalse(entry["latest_changed"])
            self.assertIn("Email sent", message)
        self.telegram.assert_not_called()

    def test_failed_or_disabled_manual_checks_never_send(self):
        self.check.side_effect = [mfa.CheckError("Unavailable"), [SENT], [READY, SENT]]
        with self.assertRaises(mfa.CheckError):
            tracker.run_single_check(
                replace(SETTINGS, telegram=TELEGRAM), self.store, manual=True
            )
        for _ in range(2):
            tracker.run_single_check(SETTINGS, self.store, manual=True)
        self.telegram.assert_not_called()

    def test_channel_failures_are_independent(self):
        settings = replace(SETTINGS, telegram=TELEGRAM)
        self.store.record(CODE, [SENT])
        self.check.side_effect = [
            [READY, SENT],
            [("Документ видано", "03.01.2025"), READY, SENT],
        ]
        self.notify.side_effect = [OSError(EMAIL.password), None]
        self.telegram.side_effect = [None, RuntimeError(TELEGRAM.bot_token)]
        entry, message = tracker.run_single_check(settings, self.store)
        self.assertEqual(entry["outcome"], "Status changed")
        self.assertIn("Email failed", message)
        self.assertIn("Telegram sent", message)
        self.assertNotIn(EMAIL.password, message)
        entry, message = tracker.run_single_check(settings, self.store)
        self.assertIn("Email sent", message)
        self.assertIn("Telegram failed", message)
        self.assertNotIn(TELEGRAM.bot_token, message)
        self.assertEqual(self.store.history(CODE)["rows"][0], list(entry["rows"][0]))

    def test_check_errors_preserve_last_success_and_do_not_notify(self):
        self.store.record(CODE, [SENT])
        before = self.store.history(CODE)
        self.check.side_effect = [
            mfa.CheckError("Site unavailable"),
            [],
            [("Помилка", SENT[1])],
        ]
        for _ in range(3):
            with self.assertRaises(mfa.CheckError):
                tracker.run_single_check(
                    replace(SETTINGS, telegram=TELEGRAM), self.store
                )
            self.assertEqual(self.store.history(CODE), before)
        self.notify.assert_not_called()
        self.telegram.assert_not_called()

    def test_cli_checks_each_profile_in_order_even_after_failure(self):
        settings = replace(
            SETTINGS,
            telegram=TELEGRAM,
            additional_passports=(tracker.Passport("Second", OTHER),),
        )
        self.store.save(settings)
        self.assertEqual(self.store.settings(), settings)
        self.store.record(OTHER, [SENT])
        self.check.side_effect = [mfa.CheckError("Unavailable"), [READY, SENT]]
        with (
            patch("passport_check.Store", return_value=self.store),
            patch("passport_check.time.sleep", side_effect=KeyboardInterrupt),
            patch("sys.stdout", new_callable=io.StringIO) as output,
            self.assertRaises(KeyboardInterrupt),
        ):
            tracker.main()
        self.assertEqual([c.args[0] for c in self.check.call_args_list], [CODE, OTHER])
        self.telegram.assert_called_once()
        self.assertEqual(
            self.telegram.call_args.kwargs, {"manual": False, "ordinal": 2}
        )
        self.assertEqual(self.store.history(CODE), {})
        self.assertEqual(self.store.history(OTHER)["rows"][0], list(READY))
        for hidden in (OTHER, CODE, "Second", SETTINGS.name):
            self.assertNotIn(hidden, output.getvalue())

    def test_failed_notification_keeps_new_status_without_repeated_alerts(self):
        self.store.record(CODE, [SENT])
        self.check.return_value = [READY, SENT]
        self.notify.side_effect = smtplib.SMTPException("private mail details")
        _, message = tracker.run_single_check(SETTINGS, self.store)
        self.assertIn("Email failed", message)
        self.assertNotIn("private mail details", message)
        self.assertEqual(self.store.history(CODE)["rows"][0], list(READY))
        self.assertEqual(tracker.run_single_check(SETTINGS, self.store)[1], "No change")
        self.notify.assert_called_once_with(EMAIL)

    def test_switching_profiles_keeps_separate_histories(self):
        other = replace(SETTINGS, passport_code=OTHER)
        self.check.side_effect = [[SENT], [READY], [SENT]]
        for settings, expected in [
            (SETTINGS, "First check"),
            (other, "First check"),
            (SETTINGS, "No change"),
        ]:
            self.store.save(settings)
            outcome = tracker.run_single_check(self.store.settings(), self.store)[1]
            self.assertEqual(outcome, expected)
        self.assertEqual(self.store.history(CODE)["rows"], [list(SENT)])
        self.assertEqual(self.store.history(OTHER)["rows"], [list(READY)])
        self.notify.assert_not_called()
