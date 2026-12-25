"""Settings, saved results and change detection for the dashboard and CLI."""

from __future__ import annotations

import json
import os
import re
import smtplib
import ssl
import tempfile
import time
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

import mfa

VERSION = "2.1.0"
RELEASES = "https://github.com/AlertX1978/ukraine-passport-checker/releases/latest"
CHANGE_MESSAGE = (
    "The Ukrainian passport service reported a change. "
    "Open Ukraine Passport Checker to review it."
)
# Only send known official labels. An unfamiliar row might contain personal data.
TELEGRAM_STATUSES = {
    uk.casefold(): (uk, en)
    for uk, en in (
        ("Заявку подано", "Application submitted"),
        ("Заяву подано", "Application submitted"),
        ("Дані відправлено на перевірку", "Sent for verification"),
        ("Дані надіслано на перевірку", "Sent for verification"),
        ("Дані відправлено на персоналізацію", "Sent for personalization"),
        ("Дані надіслано на персоналізацію", "Sent for personalization"),
        ("Документ виготовлено", "Passport produced"),
        ("Документ готовий", "Document ready"),
        ("Документ готовий до видачі", "Ready for issuance"),
        ("Документ прибув до ЗДУ", "Arrived at the diplomatic mission"),
        ("Документ видано", "Passport issued"),
    )
}


def _status_key(status: str) -> str:
    return " ".join(status.split()).casefold().rstrip(".")


def available_update() -> str | None:
    """Check GitHub only at the user's request. Never execute downloaded code."""
    request = Request(
        "https://api.github.com/repos/AlertX1978/ukraine-passport-checker/releases/latest",
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"UkrainePassportChecker/{VERSION}",
        },
    )
    with urlopen(request, timeout=10) as response:
        tag = json.load(response)["tag_name"]
    if not isinstance(tag, str) or not re.fullmatch(
        r"v?[0-9]{1,6}(?:\.[0-9]{1,6}){2}", tag
    ):
        raise ValueError("Unrecognized release version")
    latest = tag.removeprefix("v")
    if tuple(map(int, latest.split("."))) > tuple(map(int, VERSION.split("."))):
        return latest
    return None


@dataclass(frozen=True)
class Email:
    enabled: bool = False
    sender: str = ""
    recipient: str = ""
    smtp_server: str = "smtp.gmail.com"
    smtp_port: int = 587
    username: str = ""
    password: str = field(default="", repr=False)


@dataclass(frozen=True)
class Telegram:
    enabled: bool = False
    bot_token: str = field(default="", repr=False)
    chat_id: str = field(default="", repr=False)


@dataclass(frozen=True)
class Passport:
    name: str = field(repr=False)
    passport_code: str = field(repr=False)


@dataclass(frozen=True)
class Settings:
    passport_code: str = field(default="", repr=False)
    name: str = field(default="", repr=False)
    check_interval_seconds: int = 1800
    timeout: int = 30
    automatic: bool = False
    visible: bool = True
    email: Email = field(default_factory=Email)
    in_app: bool = True
    telegram: Telegram = field(default_factory=Telegram)
    additional_passports: tuple[Passport, ...] = ()

    @property
    def passports(self) -> tuple[Passport, ...]:
        primary = Passport(self.name, self.passport_code)
        return (primary, *self.additional_passports) if self.passport_code else ()

    @classmethod
    def parse(cls, data: dict) -> Settings:
        """Validate form or legacy JSON values. Keep leading zeroes in identifiers."""
        if not isinstance(data, dict) or not all(
            isinstance(data.get(key, {}), dict) for key in ("email", "telegram")
        ):
            raise ValueError("Choose a valid settings file.")
        mail = data.get("email", {})
        bot = data.get("telegram", {})

        def text(source, key, default=""):
            value = source.get(key, default)
            if not isinstance(value, str) or any(c in value for c in "\r\n\0"):
                raise ValueError(f"Check the {key.replace('_', ' ')} field.")
            return value.strip()

        def number(value, label, low, high):
            if (
                not re.fullmatch(r"[0-9]{1,8}", str(value).strip())
                or not low <= int(value) <= high
            ):
                raise ValueError(f"Enter {label} between {low} and {high}.")
            return int(value)

        additional = data.get("additional_passports", ())
        if not isinstance(additional, (list, tuple)):
            raise ValueError("Check the additional passports list.")
        codes = set()
        passports = []
        for item in (data, *additional):
            if not isinstance(item, dict):
                raise ValueError("Check each passport in the list.")
            code = text(item, "passport_code")
            if not re.fullmatch(r"[0-9]{7}", code):
                raise ValueError("Enter the seven digits from the tracking slip.")
            if code in codes:
                raise ValueError("Enter each tracking number only once.")
            codes.add(code)
            name = text(item, "name")
            if len(name) > 42:
                raise ValueError("Use up to 42 characters for the display name.")
            passports.append(Passport(name, code))
        interval = number(
            data.get("check_interval_seconds", 1800),
            "an interval in seconds",
            30,
            604800,
        )
        timeout = number(data.get("timeout", 30), "a timeout in seconds", 5, 120)
        port = mail.get("smtp_port", 587)
        if mail.get("enabled") is not True and not str(port).strip():
            port = 587
        email = Email(
            enabled=mail.get("enabled") is True,
            sender=text(mail, "sender"),
            recipient=text(mail, "recipient"),
            smtp_server=text(mail, "smtp_server", "smtp.gmail.com"),
            smtp_port=number(port, "an SMTP port", 1, 65535),
            username=text(mail, "username"),
            password=text(mail, "password"),
        )
        if email.enabled:
            for address in [email.sender, email.recipient]:
                if not re.fullmatch(r"[^\s@,;<>]+@[^\s@,;<>]+", address):
                    raise ValueError("Check the sender and recipient addresses.")
            if not email.smtp_server or not email.username or not email.password:
                raise ValueError("Enter the mail server, username and app password.")
        telegram = Telegram(
            enabled=bot.get("enabled") is True,
            bot_token=text(bot, "bot_token"),
            chat_id=text(bot, "chat_id"),
        )
        if telegram.enabled:
            if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", telegram.bot_token):
                raise ValueError("Enter a valid Telegram bot token.")
            if not re.fullmatch(r"-?[1-9][0-9]*|@[a-zA-Z0-9_]+", telegram.chat_id):
                raise ValueError("Enter a Telegram chat ID or @channel name.")
        return cls(
            passports[0].passport_code,
            passports[0].name,
            interval,
            timeout,
            data.get("automatic") is True,
            data.get("visible", True) is True,
            email,
            data.get("in_app", True) is True,
            telegram,
            tuple(passports[1:]),
        )


class StorageError(Exception):
    """Private settings or history could not be loaded or saved."""


def data_dir() -> Path:
    if os.name == "nt":
        return Path(os.environ["LOCALAPPDATA"]) / "UkrainePassportChecker"
    return Path.home() / ".local" / "share" / "ukraine-passport-checker"


class Store:
    """Protect local data with Windows DPAPI. Never write to the executable folder."""

    def __init__(self, directory: Path | None = None):
        self.directory = directory or data_dir()

    def _read(self, key):
        try:
            raw = (self.directory / (key + ".state")).read_bytes()
        except FileNotFoundError:
            return {}
        except OSError:
            raise StorageError(
                f"Cannot open {key}. Check your folder permissions."
            ) from None
        try:
            if os.name == "nt":
                from win32crypt import CryptUnprotectData

                raw = CryptUnprotectData(raw, None, None, None, 1)[1]
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError
            return data
        except Exception:
            raise StorageError(
                f"Cannot read {key}. Use the original Windows account and check the file."
            ) from None

    def _write(self, key, data):
        temporary = None
        try:
            raw = json.dumps(data, ensure_ascii=False).encode()
            if os.name == "nt":
                from win32crypt import CryptProtectData

                raw = CryptProtectData(raw, None, None, None, None, 1)
            self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            with tempfile.NamedTemporaryFile(
                dir=self.directory, suffix=".tmp", delete=False
            ) as f:
                temporary = Path(f.name)
                f.write(raw)
            temporary.replace(self.directory / (key + ".state"))
        except Exception:
            raise StorageError(
                f"Cannot save {key}. Check free space and folder permissions."
            ) from None
        finally:
            if temporary:
                temporary.unlink(missing_ok=True)

    def settings(self) -> Settings:
        data = self._read("settings")
        return Settings.parse(data) if data else Settings()

    def save(self, settings: Settings):
        self._write("settings", asdict(Settings.parse(asdict(settings))))

    def history(self, code: str) -> dict:
        if not code:
            return {}
        return self._read("history").get(code, {})

    def record(
        self, code: str, rows: list[tuple[str, str]], *, source="website"
    ) -> tuple[dict, str]:
        clean = mfa.parse_rows(rows)
        histories = self._read("history")
        previous = histories.get(code, {})
        before = [tuple(pair) for pair in previous.get("rows", [])]

        def events(items):
            return {(text, mfa.parse_date(date)) for text, date in items}

        outcome = (
            "First check"
            if not before
            else "Status changed"
            if events(clean) != events(before)
            else "No change"
        )
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        entry = {
            "rows": clean,
            "checked": now,
            "outcome": outcome,
            "source": source,
            "latest_changed": bool(before)
            and _status_key(clean[0][0]) != _status_key(before[0][0]),
        }
        histories[code] = entry
        self._write("history", histories)
        return entry, outcome


def send_email(email: Email):
    """Notify without including the name, status details or tracking number."""
    message = EmailMessage()
    message["From"] = email.sender
    message["To"] = email.recipient
    message["Subject"] = "Passport status changed"
    message.set_content(CHANGE_MESSAGE)
    context = ssl.create_default_context()
    if email.smtp_port == 465:
        connection = smtplib.SMTP_SSL(
            email.smtp_server, email.smtp_port, timeout=15, context=context
        )
    else:
        connection = smtplib.SMTP(email.smtp_server, email.smtp_port, timeout=15)
    with connection:
        if email.smtp_port != 465:
            connection.starttls(context=context)
        connection.login(email.username, email.password)
        connection.send_message(message)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _telegram_message(entry: dict, *, manual: bool, ordinal: int | None = None) -> str:
    status, date = entry["rows"][0]
    labels = TELEGRAM_STATUSES.get(_status_key(status))
    summary = (
        "\n".join(labels) if labels else "Open the dashboard to read the latest status."
    )
    title = "Manual check" if manual else "Status changed"
    if ordinal is not None:
        if type(ordinal) is not int or ordinal < 1:
            raise ValueError("Use a positive tracker position.")
        title += f" · Tracker #{ordinal}"
    status_date = mfa.parse_date(date).strftime(
        "%d %b %Y, %H:%M:%S" if ":" in date else "%d %b %Y"
    )
    checked = datetime.fromisoformat(entry["checked"]).isoformat(
        sep=" ", timespec="seconds"
    )
    return (
        f"Ukraine Passport Checker · {title}\n"
        f"{summary}\n"
        f"Status date · {status_date}\n"
        f"Checked · {checked}"
    )


def send_telegram(
    telegram: Telegram, entry: dict, *, manual: bool, ordinal: int | None = None
):
    """Send only the latest status. Never log or expose the request URL."""
    if not telegram.enabled or entry.get("source") != "website":
        return
    try:
        request = Request(
            f"https://api.telegram.org/bot{telegram.bot_token}/sendMessage",
            data=urlencode(
                {
                    "chat_id": telegram.chat_id,
                    "text": _telegram_message(entry, manual=manual, ordinal=ordinal),
                }
            ).encode(),
        )
        with build_opener(_NoRedirect()).open(request, timeout=15) as response:
            if json.load(response).get("ok") is True:
                return
    except Exception:
        # A transport exception can contain the bot token or the response body.
        pass
    raise RuntimeError("Telegram could not send the notification.")


def run_single_check(
    settings: Settings,
    store: Store,
    *,
    manual: bool = False,
    ordinal: int | None = None,
) -> tuple[dict, str]:
    rows = mfa.check_status(
        settings.passport_code, settings.timeout, visible=settings.visible
    )
    entry, outcome = store.record(settings.passport_code, rows)
    if settings.email.enabled and outcome == "Status changed":
        try:
            send_email(settings.email)
            outcome += " · Email sent"
        except Exception:
            outcome += " · Email failed. Review email settings."
    if settings.telegram.enabled and (manual or entry["latest_changed"]):
        try:
            send_telegram(settings.telegram, entry, manual=manual, ordinal=ordinal)
            outcome += " · Telegram sent"
        except Exception:
            outcome += " · Telegram failed. Review Telegram settings."
    return entry, outcome


def main():
    """Run a command-line monitor. The GUI and CLI use the same tracking code."""
    store = Store()
    while True:
        try:
            settings = store.settings()
            if not settings.passport_code:
                raise ValueError("Save your tracking number in the dashboard first.")
            for position, profile in enumerate(settings.passports, 1):
                ordinal = position if settings.additional_passports else None
                if ordinal is not None:
                    print(f"Tracker #{ordinal}")
                current = replace(
                    settings,
                    passport_code=profile.passport_code,
                    name=profile.name,
                    additional_passports=(),
                )
                try:
                    entry, message = run_single_check(current, store, ordinal=ordinal)
                except mfa.RateLimited as exc:
                    print(exc)
                    break
                except mfa.CheckError as exc:
                    print(exc)
                    continue
                print(entry["checked"], message)
                for status, date in entry["rows"]:
                    print(date, status)
        except (StorageError, ValueError) as exc:
            raise SystemExit(str(exc)) from None
        time.sleep(settings.check_interval_seconds)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
