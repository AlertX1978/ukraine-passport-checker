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
        self.alert.assert_not_called()
        self.check.return_value = [
            ("Дані відправлено на перевірку", "02.01.2025, 12:00:00"),
            *self.check.return_value,
        ]
        select("#check").click()
        self.expect(select("#notice")).to_contain_text("Status changed")
        self.mail.assert_called_once()
        self.alert.assert_called_once()
        self.shot("desktop")
        self.check.side_effect = mfa.CheckError("Temporarily unavailable")
        select("#check").click()
        self.expect(select("#notice")).to_have_text("Temporarily unavailable")
        self.expect(select("#timeline li")).to_have_count(2)
        page.set_viewport_size({"width": 390, "height": 844})
        self.shot("mobile")
        self.assertTrue(page.evaluate("document.body.scrollWidth <= innerWidth"))
        select("#paste").click()
        select("#rows").fill("Заявку подано\t01.01.2025")
        select("#saveRows").click()
        self.expect(select("#pasteError")).to_contain_text("older")
        select("#rows").fill(
            "Статус\tДата\nДокумент виготовлено\t1/4/2025, 4:55:06 PM\nЗаявку подано\t01.01.2025"
        )
        select("#saveRows").click()
        self.expect(select("#last")).to_contain_text("Pasted timeline")
        self.expect(select("#status")).to_have_text("Passport produced")
        self.mail.assert_called_once()
        self.alert.assert_called_once()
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
