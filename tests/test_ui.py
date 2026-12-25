"""Run the dashboard in an isolated localhost session with synthetic data."""

import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from werkzeug.serving import make_server

import gui_app
import mfa
from passport_check import Store


class WebTests(unittest.TestCase):
    def setUp(self):
        from playwright.sync_api import expect, sync_playwright

        self.expect = expect
        pw = self.enterContext(sync_playwright())
        try:
            self.browser = mfa._launch(pw, False)
        except mfa.CheckError as exc:
            self.skipTest(str(exc))
        self.addCleanup(self.browser.close)
        self.store = Store(Path(self.enterContext(tempfile.TemporaryDirectory())))
        self.manager = gui_app.Dashboard(self.store)
        self.addCleanup(self.manager.close)
        self.server = make_server(
            "127.0.0.1",
            0,
            gui_app.create_app(self.manager, "local-test"),
            threaded=True,
        )
        self.addCleanup(self.server.server_close)
        origin = f"http://127.0.0.1:{self.server.server_port}"
        self.enterContext(patch.object(gui_app, "ORIGIN", origin))
        self.enterContext(patch.object(gui_app, "PORT", self.server.server_port))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.check = self.enterContext(patch("passport_check.mfa.check_status"))
        self.check.return_value = [("Заявку подано", "01.01.2025, 11:50:00")]
        self.alert = self.enterContext(patch("passport_check.send_telegram"))
        self.mail = self.enterContext(patch("passport_check.send_email"))
        self.enterContext(patch("gui_app.available_update", return_value="2.1.0"))
        self.page = self.browser.new_page(viewport={"width": 1366, "height": 920})
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.goto(origin + "/#local-test")
        self.expect(self.page.locator("#dashboard")).to_be_visible()
        self.assertNotIn("#", self.page.url)

    def shot(self, name):
        if os.environ.get("TRACKER_TEST_SCREENSHOTS") == "1":
            self.page.screenshot(path=f"build/{name}.png", full_page=True)

    def test_multiple_passports(self):
        select = self.page.locator
        select("#check").click()
        select("[name=passport_code]").fill("0000000")
        for name, code in [("Second", "0000001"), ("Third", "0000101")]:
            select("#addPassport").click()
            select(".extra-name").last.fill(name)
            select(".extra-code").last.fill(code)
        self.shot("multiple-settings")
        select("#save").click()
        self.expect(select("#check")).to_have_text("Check all")
        tabs = select("#passportList button")
        self.expect(tabs).to_have_count(3)
        self.page.reload()
        self.expect(tabs.last).to_contain_text("Third")
        release = threading.Event()

        def check(code, *args, **kwargs):
            if code == "0000001":
                release.wait(15)
                raise mfa.CheckError("Temporarily unavailable")
            if code == "0000101":
                return [("Документ видано", "04.01.2025")]
            return self.check.return_value

        self.check.side_effect = check
        try:
            select("#check").click()
            self.expect(select("#check")).to_have_text("Checking 2 of 3")
            self.expect(select("#check")).to_be_disabled()
            self.expect(select("#status")).to_have_text("Application submitted")
            self.expect(tabs.first).to_contain_text("Checked")
            self.expect(tabs.nth(1)).to_contain_text("Checking")
            self.expect(tabs.last).to_contain_text("Waiting")
            tabs.last.click()
            self.expect(select("#status")).to_have_text("Waiting to check")
            self.expect(select("#timeline li")).to_have_count(0)
            self.expect(select("#paste")).to_be_disabled()
            tabs.nth(1).click()
            self.expect(select("#title")).to_contain_text("Second")
            self.shot("multiple-checking")
        finally:
            release.set()

        self.expect(select("#check")).to_have_text("Check all")
        self.expect(select("#notice")).to_have_text("Temporarily unavailable")
        self.expect(select("#toast")).to_contain_text("2 of 3 checks succeeded")
        self.assertEqual(
            [call.args[0] for call in self.check.call_args_list],
            ["0000000", "0000001", "0000101"],
        )
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.shot("multiple-mobile")
        self.assertTrue(self.page.evaluate("document.body.scrollWidth <= innerWidth"))
        select("#pasteAfterFailure").click()
        self.expect(select("#tail")).to_have_text("Tracker #2 ending in 01")
        select("#rows").fill("Документ виготовлено\t03.01.2025")
        select("#saveRows").click()
        self.expect(select("#status")).to_have_text("Passport produced")
        self.expect(tabs.nth(1)).to_contain_text("Pasted")
        tabs.last.click()
        self.expect(select("#status")).to_have_text("Passport issued")
        self.expect(select("#feedback")).to_be_hidden()
        self.page.set_viewport_size({"width": 1366, "height": 920})
        self.shot("multiple-desktop")
        select("header [data-settings]").click()
        for box in select(".extra-code").all():
            self.expect(box).to_have_value("")
            self.expect(box).to_have_attribute("type", "password")
        select(".extra-passport button").first.click()
        select(".extra-name").fill("Renamed")
        select("#save").click()
        self.expect(tabs).to_have_count(2)
        self.expect(select("#title")).to_contain_text("Renamed")
        self.expect(select("#status")).to_have_text("Passport issued")
        self.assertEqual(
            self.store.settings().additional_passports[0].passport_code, "0000101"
        )
        select("header [data-settings]").click()
        select(".extra-code").fill("0000000")
        select("#save").click()
        self.expect(select("#formError")).to_contain_text("only once")
        select(".extra-code").fill("0000004")
        select("#save").click()
        self.expect(tabs.last).to_contain_text("•••••04")
        tabs.last.click()
        self.expect(select("#timeline li")).to_have_count(0)
        tabs.first.click()
        self.expect(select("#status")).to_have_text("Application submitted")
        self.assertFalse(self.errors)

    def test_first_failure_and_retry(self):
        select = self.page.locator
        select("#check").click()
        select("[name=passport_code]").fill("0000000")
        select("#save").click()
        self.check.side_effect = mfa.CheckError("The site denied access.")
        select("#check").click()
        self.expect(select("#notice")).to_have_text("The site denied access.")
        self.expect(select("#last")).to_have_text("No successful checks yet")
        self.expect(select("#failedAttempt")).to_contain_text("Check failed")
        self.expect(select("#recovery")).to_be_visible()
        self.expect(select("#empty")).to_be_visible()

        release = threading.Event()

        def wait_for_result(*args, **kwargs):
            release.wait(10)
            return self.check.return_value

        self.check.side_effect = wait_for_result
        try:
            select("#check").click()
            self.expect(select("#status")).to_have_text("Checking passport status…")
            self.expect(select("#feedback")).to_be_hidden()
            self.expect(select("#paste")).to_be_disabled()
        finally:
            release.set()
        self.expect(select("#sourceLabel")).to_have_text("Current status")
        self.expect(select("#status")).to_have_text("Application submitted")
        self.expect(select("#recovery")).to_be_hidden()
        self.expect(select("#failedAttempt")).to_have_text("")
        self.expect(select("#notice")).to_have_text("")
        self.assertFalse(self.errors)

    def test_dashboard(self):
        page = self.page
        select = page.locator
        self.shot("home")
        select("#check").click()
        select("#save").click()
        self.expect(select("#formError")).to_contain_text("seven")
        select("[name=name]").fill("Example")
        select("[name=passport_code]").fill("0000000")
        select("[name=automatic]").check()
        self.shot("tracking")
        select("[data-tab=notifications]").click()
        self.expect(select("#telegramHelp")).to_contain_text(
            "every successful manual check"
        )
        select("[name=email_enabled]").check()
        select("[name=telegram_enabled]").check()
        for key, value in dict(
            sender="test@example.invalid",
            recipient="test@example.invalid",
            username="demo",
            password="fake",
            bot_token="0:fake",
            chat_id="123",
        ).items():
            select(f"[name={key}]").fill(value)
        self.shot("alerts")
        select("#save").click()
        self.expect(select("#title")).to_contain_text("Example")
        self.expect(select("#telegram")).to_have_text("On")
        self.expect(select("#interval")).to_have_text("Every 30 min")
        page.reload()
        self.expect(select("#tracking")).to_contain_text("•••••00")
        select("#check").click()
        self.expect(select("#status")).to_have_text("Application submitted")
        self.mail.assert_not_called()
        self.alert.assert_called_once()
        self.expect(select("#toast")).to_have_text(
            "First check complete · Telegram sent"
        )
        select("#check").click()
        self.expect(select("#toast")).to_have_text("No change · Telegram sent")
        self.assertEqual(self.alert.call_count, 2)
        self.mail.assert_not_called()
        self.check.return_value = [
            ("Дані відправлено на перевірку", "02.01.2025, 12:00:00"),
            *self.check.return_value,
        ]
        select("#check").click()
        self.expect(select("#notice")).to_contain_text("Status changed")
        self.expect(select("#sourceLabel")).to_have_text("Current status")
        self.expect(select("#recovery")).to_be_hidden()
        last_success = select("#last").inner_text()
        self.mail.assert_called_once()
        self.assertEqual(self.alert.call_count, 3)
        self.shot("desktop")
        self.check.side_effect = mfa.CheckError("Temporarily unavailable")
        select("#check").click()
        self.expect(select("#notice")).to_have_text("Temporarily unavailable")
        self.expect(select("#failedAttempt")).to_contain_text("Check failed")
        self.expect(select("#failedAttempt")).to_contain_text(":")
        self.expect(select("#last")).to_have_text(last_success)
        self.expect(select("#sourceLabel")).to_have_text("Last confirmed status")
        self.expect(select("#status")).to_have_text("Sent for verification")
        self.expect(select("#recovery a")).to_have_attribute("href", mfa.URL)
        self.expect(select("#timeline li")).to_have_count(2)
        page.set_viewport_size({"width": 390, "height": 844})
        self.shot("mobile")
        self.assertTrue(page.evaluate("document.body.scrollWidth <= innerWidth"))
        select("#pasteAfterFailure").click()
        select("#rows").fill("Заявку подано\t01.01.2025")
        select("#saveRows").click()
        self.expect(select("#pasteError")).to_contain_text("older")
        select("#rows").fill(
            "Статус\tДата\nДокумент виготовлено\t1/4/2025, 4:55:06 PM\nЗаявку подано\t01.01.2025"
        )
        select("#saveRows").click()
        self.expect(select("#last")).to_contain_text("Pasted timeline")
        self.expect(select("#sourceLabel")).to_have_text("Pasted status")
        self.expect(select("#feedback")).to_be_hidden()
        self.expect(select("#status")).to_have_text("Passport produced")
        select("#check").click()
        self.expect(select("#recovery")).to_be_visible()
        self.expect(select("#sourceLabel")).to_have_text("Pasted status")
        self.expect(select("#last")).to_contain_text("Pasted timeline")
        self.mail.assert_called_once()
        self.assertEqual(self.alert.call_count, 3)
        select("[data-settings=notifications]").click()
        self.expect(select("[name=bot_token]")).to_have_value("")
        self.expect(select("[name=password]")).to_have_value("")
        self.shot("compact")
        select("[name=telegram_enabled]").uncheck()
        select("[name=in_app]").uncheck()
        select("#save").click()
        self.expect(select("#telegram")).to_have_text("Off")
        self.expect(select("#inApp")).to_have_text("Off")
        self.assertEqual(self.store.settings().telegram.bot_token, "0:fake")
        select("#update").click()
        self.expect(select("#message")).to_contain_text("2.1.0")
        select("#message [data-close]").click()
        select("#stop").click()
        select("#confirmStop").click()
        self.expect(select("#blocked")).to_contain_text("Tracker stopped")
        self.assertFalse(self.errors)
