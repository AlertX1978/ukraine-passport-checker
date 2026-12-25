"""Read the Ukrainian MFA passport status form with a temporary browser."""

import json
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

URL = "https://passport.mfa.gov.ua/"
_FORM = "#formSessionId input[name=userId]"
_RESULT = "#statusResultId table:visible tr:visible"
_ERRORS = {
    r"тимчасово\s+недоступн|спробуйте\s+.*пізніше|temporarily\s+unavailable": "The passport site says information is temporarily unavailable. Try again later.",
    r"не\s+знайден|відсутн|невірн|некоректн|неправильн|not\s+found": "No passport status found. Check the tracking number.",
    r"доступ\s+заборонено|captcha|cloudflare|access\s+denied": "The passport site denied access. Open the official site to check manually.",
    r"помилк|error": "The passport site returned an error. Try again later.",
}
_ERROR_TEXT = re.compile("|".join(_ERRORS), re.I)


class CheckError(Exception):
    """A user-facing failure that contains no tracking number or response body."""


class RateLimited(CheckError):
    """The Ministry asked the client to stop submitting checks."""


def check_response(status):
    if status in (401, 403):
        raise CheckError(
            "The official site denied this check. Use the official site and paste the status table."
        )
    if status == 429:
        raise RateLimited(
            "The official site limited requests. Wait before checking again."
        )
    if status >= 500:
        raise CheckError(
            "The official service could not complete this check. Try again later."
        )
    if status >= 400:
        raise CheckError(
            "The official site rejected the request. Check your number on the official site."
        )


def _check_message(text: str) -> None:
    text = " ".join(text.split())
    for pattern, message in _ERRORS.items():
        if re.search(pattern, text, re.I):
            raise CheckError(message)


def parse_date(value: str) -> datetime:
    # The site formats timestamps in the browser's locale.
    if re.search(r"\s[AP]M$", value, re.I):
        for pattern in ("%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %I:%M %p"):
            try:
                return datetime.strptime(value.replace(",", ""), pattern)
            except ValueError:
                continue
    date = value.replace("T", " ").replace("/", ".").replace("-", ".").replace(",", "")
    for pattern in ("%d.%m.%Y", "%Y.%m.%d"):
        for suffix in ("", " %H:%M", " %H:%M:%S"):
            try:
                return datetime.strptime(date, pattern + suffix)
            except ValueError:
                continue
    raise CheckError("The passport site returned an unrecognized status date.")


def parse_rows(rows: list[list[str]]) -> list[tuple[str, str]]:
    """Return distinct status/date pairs, newest first. Reject incomplete tables."""
    entries = {}
    for row in rows:
        cells = [" ".join(cell.split()) for cell in row]
        if not any(cells):
            continue
        if len(cells) != 2:
            raise CheckError("The passport site returned an unexpected table.")
        status, date = cells
        if status.casefold() in {"статус", "стан", "status"} and date.casefold() in {
            "дата",
            "date",
        }:
            continue
        _check_message(status)
        if not re.search(r"[а-яіїєґ]{3}", status, re.I):
            raise CheckError("The passport site did not return a valid status.")
        entries[status, date] = parse_date(date)
    if not entries:
        raise CheckError("No passport status found. Check the tracking number.")
    return sorted(entries, key=entries.get, reverse=True)


def pasted_rows(text: str) -> list[tuple[str, str]]:
    """Accept a table copied from the Ministry page, never a full page or URL."""
    if not isinstance(text, str) or not text.strip():
        raise CheckError("Paste the status and date columns from the official table.")
    rows = []
    for line in text.splitlines():
        line = " ".join(line.split())
        if not line or line.casefold() in {"статус дата", "стан дата", "status date"}:
            continue
        match = re.fullmatch(
            r"(.{3,350}?)\s+(\d{1,4}[./-]\d{1,2}[./-]\d{1,4}(?:,?\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s+[AP]M)?)?)",
            line,
            re.I,
        )
        if (
            not match
            or re.search(r"\d{6,}|https?://|[<>@]", match[1])
            or not re.search(
                r"\b(?:заяв\w*|документ\w*|паспорт\w*|дані|персоналізаці\w*|зду)\b",
                match[1],
                re.I,
            )
        ):
            raise CheckError(
                "Copy only the status and date table. Include both columns."
            )
        rows.append([match[1], match[2]])
    return parse_rows(rows)


def _launch(playwright, visible):
    from playwright.sync_api import Error

    for channel in ("chrome", "msedge", None):
        try:
            return playwright.chromium.launch(channel=channel, headless=not visible)
        except Error:
            continue
    raise CheckError(
        "The browser could not start. Install Microsoft Edge or Google Chrome."
    )


def _submit(page, code: str, timeout: int) -> list[tuple[str, str]]:
    page.set_default_timeout(timeout * 1000)
    response = page.goto(URL, wait_until="load")
    if response:
        check_response(response.status)
    if not response or not response.ok or not page.url.startswith(URL):
        raise CheckError(
            "The passport site denied access. Open the official site to check manually."
        )
    field = page.locator(_FORM)
    field.wait_for(state="visible")
    if not page.url.startswith(URL) or page.locator(_RESULT).count():
        raise CheckError("The passport site returned an unexpected form.")
    field.fill(code)
    status = 0

    def observe(response):
        nonlocal status
        endpoint = urlsplit(response.url)
        if (endpoint.scheme, endpoint.netloc, endpoint.path) == (
            "https",
            "passport.mfa.gov.ua",
            "/Home/CurrentSessionStatus",
        ):
            status = response.status

    page.on("response", observe)
    result = page.locator("#statusResultId:visible")
    try:
        page.locator("#formSessionId input[type=submit]").click()
        # The site renders the same generic message for several HTTP errors.
        entries = page.locator(f"{_RESULT} td:visible, #statusResultId .alert:visible")
        entries.or_(result.filter(has_text=_ERROR_TEXT)).first.wait_for()
    finally:
        page.remove_listener("response", observe)
        check_response(status)
    if not page.url.startswith(URL):
        raise CheckError("The passport site redirected to an unexpected page.")
    _check_message(result.inner_text())
    rows = page.locator(_RESULT).evaluate_all(
        "rows => rows.map(row => Array.from(row.cells, cell => cell.innerText))"
    )
    return parse_rows(rows)


def _window_check(executable: Path, code: str, timeout: int) -> list[tuple[str, str]]:
    """Use a separate Windows WebView2 profile for each visible check."""
    try:
        with tempfile.TemporaryDirectory(
            prefix="passport-window-", ignore_cleanup_errors=True
        ) as folder:
            result = subprocess.run(
                [str(executable), folder, str(timeout)],
                input=code + "\n",
                encoding="utf-8",
                capture_output=True,
                timeout=timeout + 10,
                check=True,
            )
            # The WebView2 child processes release the profile after the host exits.
            time.sleep(0.4)
            data = json.loads(result.stdout)
        check_response(data["status"])
        error = data["error"]
        if error:
            raise CheckError(
                {
                    "timeout": "The official form did not return a result in time.",
                    "denied": "The official form redirected to an unexpected page.",
                    "cancelled": "The passport window closed before the check finished.",
                    "startup": "The passport window could not start. Check the Microsoft Edge WebView2 installation.",
                }.get(error, "The passport window could not read the official form.")
            )
        if data["status"] != 200:
            raise CheckError("The official site did not confirm a successful check.")
        _check_message(data["message"])
        return parse_rows(data["rows"])
    except CheckError:
        raise
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
    ):
        raise CheckError(
            "The passport window could not complete the check. Try the official site manually."
        ) from None


def check_status(
    code: str, timeout: int = 30, *, visible: bool = True
) -> list[tuple[str, str]]:
    """Submit a single tracking number. Keep browser errors and personal data private."""
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]{7}", code):
        raise CheckError("Enter the seven-digit tracking number.")
    if not isinstance(timeout, int) or timeout <= 0:
        raise CheckError("Enter a positive timeout in seconds.")
    if visible and sys.platform == "win32":
        root = Path(__file__).resolve().parent
        directory = root if getattr(sys, "frozen", False) else root / "build"
        executable = directory / "webview" / "PassportWindow.exe"
        if executable.is_file():
            return _window_check(executable, code, timeout)
    try:
        from playwright.sync_api import TimeoutError as BrowserTimeout
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise CheckError("Install Playwright or reinstall the desktop app.") from None

    try:
        with sync_playwright() as playwright:
            browser = _launch(playwright, visible)
            try:
                context = browser.new_context(service_workers="block")
                context.route(
                    "**/*",
                    lambda route: (
                        route.continue_()
                        if route.request.url.startswith(URL)
                        else route.abort()
                    ),
                )
                return _submit(context.new_page(), code, timeout)
            finally:
                browser.close()
    except CheckError:
        raise
    except BrowserTimeout:
        raise CheckError(
            "The passport site did not return a status in time. Try the official site manually."
        ) from None
    except Exception:
        # Playwright call logs can include form values and request URLs.
        raise CheckError(
            "The browser could not complete the check. Try the official site manually."
        ) from None
