"""Offline checks. Never send test numbers to the official site."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

import mfa


class StatusTests(unittest.TestCase):
    def test_us_browser_timestamps_use_month_first_and_12_hour_clock(self):
        self.assertEqual(
            mfa.parse_date("8/24/2025, 4:09:37 PM"),
            mfa.parse_date("24.08.2025, 16:09:37"),
        )
        self.assertEqual(
            mfa.parse_date("1/2/2025, 12:00:00 AM"), mfa.parse_date("02.01.2025")
        )

    def test_dated_entries_are_sorted_and_deduplicated(self):
        self.assertEqual(
            mfa.parse_rows(
                [
                    ["Статус", "Дата"],
                    ["Заявку подано", "31.12.2024, 09:20:21"],
                    ["Документ  готовий", "01/01/2025, 09:21:00"],
                    ["Документ\xa0готовий", "01/01/2025, 09:21:00"],
                    ["Дані відправлено\nна перевірку", "2025-01-01 08:21"],
                ]
            ),
            [
                ("Документ готовий", "01/01/2025, 09:21:00"),
                ("Дані відправлено на перевірку", "2025-01-01 08:21"),
                ("Заявку подано", "31.12.2024, 09:20:21"),
            ],
        )

    def test_bad_data_never_overwrites_a_good_status(self):
        for rows in [
            [],
            [["Status", "Date"]],
            [["Just a moment", "12.10.2025"]],
            [["Помилка", "12.10.2025"]],
            [["Відомості тимчасово недоступні", "12.10.2025"]],
            [["Нічого не знайдено", "12.10.2025"]],
            [["Документ готовий", "31.02.2025"]],
            [["Заявку подано", "12.10.2025"], ["Документ видано", ""]],
            [["Проблема із завантаженням"]],
        ]:
            with self.subTest(rows=rows), self.assertRaises(mfa.CheckError):
                mfa.parse_rows(rows)

    def test_reject_invalid_number_before_opening_browser(self):
        for code in ["", "123456", " 1234567", "1234567&", "１２３４５６７", 1234567]:
            with self.subTest(code=code), self.assertRaises(mfa.CheckError):
                mfa.check_status(code)

    def test_browser_errors_do_not_expose_private_values(self):
        with patch("mfa._launch", side_effect=RuntimeError("private details")):
            with self.assertRaises(mfa.CheckError) as caught:
                mfa.check_status("0000000", visible=False)
            self.assertNotIn("private details", str(caught.exception))

    @patch("mfa.time.sleep")
    @patch("mfa.subprocess.run")
    def test_visible_window_keeps_number_off_command_line(self, run, sleep):
        run.return_value.stdout = json.dumps(
            {
                "status": 200,
                "error": "",
                "message": "",
                "rows": [["Заявку подано", "01.01.2025"]],
            }
        )
        self.assertEqual(
            mfa._window_check(Path("window.exe"), "0000000", 30),
            [("Заявку подано", "01.01.2025")],
        )
        self.assertNotIn("0000000", str(run.call_args.args))
        self.assertEqual(run.call_args.kwargs["input"], "0000000\n")
        run.return_value.stdout = json.dumps(
            {
                "status": 403,
                "error": "",
                "message": "Відомості тимчасово недоступні",
                "rows": [],
            }
        )
        with self.assertRaisesRegex(mfa.CheckError, "denied"):
            mfa._window_check(Path("window.exe"), "0000000", 30)


class LocalFormTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise unittest.SkipTest("Playwright is unavailable.") from None
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        try:
            cls.browser = mfa._launch(playwright, visible=False)
        except mfa.CheckError as exc:
            raise unittest.SkipTest(str(exc)) from None
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        context = self.browser.new_context(offline=True, service_workers="block")
        self.addCleanup(context.close)
        self.page = context.new_page()

    def test_real_browser_with_local_form_only(self):
        form = """
            <meta charset="utf-8">
            <table><tr><td>Документ видано</td><td>12.11.2025</td></tr></table>
            <form id="formSessionId">
                <input name="userId"><input type="submit">
            </form>
            <div id="statusResultId"></div>
            <script>
                document.querySelector('form').onsubmit = event => {
                    event.preventDefault();
                    setTimeout(() => {
                        document.querySelector('#statusResultId').innerHTML =
                          '<table><tr><th>Статус</th><th>Дата</th></tr>' +
                          '<tr><td>Заявку подано</td><td>10.10.2025</td></tr></table>';
                    }, 30);
                };
            </script>
        """
        self.page.route(
            "**/*", lambda route: route.fulfill(content_type="text/html", body=form)
        )
        self.assertEqual(
            mfa._submit(self.page, "0000000", 3), [("Заявку подано", "10.10.2025")]
        )
        self.assertEqual(
            self.page.locator("input[name=userId]").input_value(), "0000000"
        )

    def test_block_page(self):
        self.page.route("**/*", lambda route: route.fulfill(status=403, body="Blocked"))
        with self.assertRaisesRegex(mfa.CheckError, "denied this check"):
            mfa._submit(self.page, "0000000", 3)

    def test_status_http_failure_takes_precedence_over_generic_page_text(self):
        form = """<meta charset="utf-8"><form id="formSessionId">
        <input name="userId"><input type="submit"></form><div id="statusResultId"></div>
        <script>document.forms[0].onsubmit=async event=>{
          event.preventDefault();
          await fetch('/Home/CurrentSessionStatus?sessionId=0000000');
          document.querySelector('#statusResultId').textContent="Відомості тимчасово недоступні";
        }</script>"""
        for status, expected in [
            (403, "denied"),
            (429, "limited"),
            (503, "service"),
            (200, "temporarily unavailable"),
        ]:
            with self.subTest(status=status):

                def serve(route):
                    if route.request.resource_type == "document":
                        route.fulfill(content_type="text/html", body=form)
                    else:
                        route.fulfill(status=status, body="")

                self.page.route("**/*", serve)
                with self.assertRaisesRegex(mfa.CheckError, expected):
                    mfa._submit(self.page, "0000000", 3)
                self.page.unroute("**/*", serve)

    def test_plain_text_errors_without_alert_or_table(self):
        form = """
            <meta charset="utf-8">
            <form id="formSessionId"><input name="userId"><input type="submit"></form>
            <div id="statusResultId"></div>
            <script>
                window.onload = () => {
                    window.submissions = 0;
                    document.querySelector('form').onsubmit = event => {
                        event.preventDefault();
                        window.submissions++;
                        setTimeout(() => {
                            document.querySelector('#statusResultId').textContent = 'MESSAGE';
                        }, 30);
                    };
                };
            </script>
        """
        for message, expected in [
            (
                "Відомості тимчасово недоступні. Спробуйте виконати запит пізніше.",
                "temporarily unavailable",
            ),
            ("Невірний ідентифікатор сесії", "Check the tracking number"),
            ("Дані не знайдено", "Check the tracking number"),
            ("Помилка завантаження", "returned an error"),
            ("Доступ заборонено", "denied access"),
        ]:
            with self.subTest(message=message):

                def serve(route):
                    route.fulfill(
                        content_type="text/html", body=form.replace("MESSAGE", message)
                    )

                self.page.route("**/*", serve)
                with self.assertRaisesRegex(mfa.CheckError, expected):
                    mfa._submit(self.page, "0000000", 3)
                self.assertEqual(self.page.evaluate("window.submissions"), 1)
                self.page.unroute("**/*", serve)

    def test_wrong_origin_never_receives_a_number(self):
        self.page.route(
            "**/*",
            lambda route: route.fulfill(
                content_type="text/html",
                body='<form id="formSessionId"><input name="userId"></form>',
            ),
        )
        response = self.page.goto("https://passport.mfa.gov.ua.example/")
        with patch.object(self.page, "goto", return_value=response):
            with self.assertRaisesRegex(mfa.CheckError, "denied access"):
                mfa._submit(self.page, "0000000", 3)
        self.assertEqual(self.page.locator("input").input_value(), "")
