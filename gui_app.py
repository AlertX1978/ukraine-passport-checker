"""Local browser dashboard and single-instance Windows launcher."""

import hashlib
import logging
import os
import secrets
import threading
import webbrowser
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from http.client import HTTPConnection
from pathlib import Path

from flask import Flask, abort, jsonify, render_template, request, send_file
from werkzeug.serving import make_server

import mfa
from passport_check import (
    VERSION,
    Passport,
    Settings,
    StorageError,
    Store,
    available_update,
    run_single_check,
)

HOST = "127.0.0.1"
PORT = 8765
ORIGIN = f"http://{HOST}:{PORT}"


class Dashboard:
    """Serialize changes and checks. Never hold the lock during a network call."""

    def __init__(self, store):
        self.store = store
        self.lock = threading.RLock()
        self.busy = False
        self.closed = False
        self.timer = None
        self.next_check = None
        self.settings = store.settings()
        self.active_index = None
        self.profiles = {}
        self.profiles = self._profiles(self.settings)
        self._schedule()

    def _profiles(self, settings):
        """Use internal keys for history and session-specific references in the UI."""
        profiles = {}
        for passport in settings.passports or (Passport("", ""),):
            code = passport.passport_code
            entry = self.profiles.get(code)
            if entry is None:
                entry = dict(
                    ref=secrets.token_urlsafe(12),
                    history=self.store.history(code),
                    code_tail=code[-2:],
                    attempt=None,
                    outcome="",
                    error="",
                )
            profiles[code] = {**entry, "name": passport.name}
        return profiles

    def _schedule(self):
        if self.timer:
            self.timer.cancel()
        self.timer = self.next_check = None
        if self.closed or self.busy or not self.settings.automatic:
            return
        delay = self.settings.check_interval_seconds
        self.next_check = (
            datetime.now().astimezone() + timedelta(seconds=delay)
        ).isoformat()
        self.timer = threading.Timer(delay, self._scheduled_check)
        self.timer.daemon = True
        self.timer.start()

    def _scheduled_check(self):
        with self.lock:
            if self.timer is threading.current_thread():
                self.start_check(manual=False)

    def state(self):
        with self.lock:
            data = asdict(self.settings)
            data["code_tail"] = data.pop("passport_code")[-2:]
            passports = [dict(profile) for profile in self.profiles.values()]
            primary = passports[0]
            data["additional_passports"] = [
                {key: item[key] for key in ("name", "code_tail", "ref")}
                for item in passports[1:]
            ]
            data["email"]["saved"] = bool(data["email"].pop("password"))
            data["telegram"]["saved"] = bool(data["telegram"].pop("bot_token"))
            return dict(
                settings=data,
                passports=passports,
                active_index=self.active_index,
                history=primary["history"],
                busy=self.busy,
                error=primary["error"],
                next_check=self.next_check,
                attempt=primary["attempt"],
                outcome=primary["outcome"],
                version=VERSION,
            )

    def configure(self, data):
        with self.lock:
            if self.busy or self.closed:
                raise RuntimeError("Wait for the current check to finish.")
            if not isinstance(data, dict):
                raise ValueError("Review your settings.")
            previous = self.settings
            if (
                data.get("ref")
                and data["ref"] != self.profiles[previous.passport_code]["ref"]
            ):
                raise ValueError("This profile changed. Reopen Settings.")
            if not data.get("passport_code"):
                data["passport_code"] = previous.passport_code
            # Resolve masked entries by stable reference. Removing an earlier row
            # must never associate a name with another passport's number.
            if "additional_passports" not in data:
                data["additional_passports"] = [
                    asdict(p) for p in previous.additional_passports
                ]
            extras = data["additional_passports"]
            if not isinstance(extras, list) or not all(
                isinstance(item, dict) for item in extras
            ):
                raise ValueError("Check the passport list.")
            lookup = {
                item["ref"]: code
                for code, item in self.profiles.items()
                if code != previous.passport_code
            }
            for extra in extras:
                ref = extra.get("ref")
                if ref:
                    if not isinstance(ref, str) or ref not in lookup:
                        raise ValueError("The passport list changed. Reopen Settings.")
                    if not extra.get("passport_code"):
                        extra["passport_code"] = lookup[ref]
            for key, field in (("email", "password"), ("telegram", "bot_token")):
                section = data.setdefault(key, {})
                if not isinstance(section, dict):
                    raise ValueError("Review the notification settings.")
                if not section.get(field) and not section.get("forget"):
                    old = getattr(previous, key)
                    if (
                        key == "email"
                        and old.password
                        and section.get("smtp_server") != old.smtp_server
                    ):
                        raise ValueError(
                            "Enter a new app password when you change the mail server."
                        )
                    section[field] = getattr(old, field)
            settings = Settings.parse(data)
            profiles = self._profiles(settings)
            self.store.save(settings)
            self.settings = settings
            self.profiles = profiles
            self._schedule()

    def start_check(self, *, manual=True):
        with self.lock:
            if self.busy or self.closed:
                return False
            if not self.settings.passport_code:
                raise ValueError("Add your tracking number in Settings first.")
            self.busy = True
            for entry in self.profiles.values():
                entry.update(outcome="", error="")
            self.active_index = 0
            self._schedule()
            threading.Thread(
                target=self._check, args=(self.settings, manual), daemon=True
            ).start()
            return True

    def _check(self, settings, manual):
        try:
            passports = settings.passports
            for index, passport in enumerate(passports):
                with self.lock:
                    if self.closed:
                        return
                    self.active_index = index
                    entry = self.profiles[passport.passport_code]
                    entry["attempt"] = (
                        datetime.now().astimezone().isoformat(timespec="seconds")
                    )
                single = replace(
                    settings,
                    name=passport.name,
                    passport_code=passport.passport_code,
                    additional_passports=(),
                )
                try:
                    history, outcome = run_single_check(
                        single,
                        self.store,
                        manual=manual,
                        ordinal=index + 1 if len(passports) > 1 else None,
                    )
                    with self.lock:
                        entry.update(history=history, outcome=outcome)
                except mfa.RateLimited as exc:
                    with self.lock:
                        entry["error"] = str(exc)
                        for skipped in passports[index + 1 :]:
                            self.profiles[skipped.passport_code].update(
                                error="The site limited requests. The tracker skipped this check.",
                                attempt=None,
                            )
                    break
                except (StorageError, mfa.CheckError) as exc:
                    with self.lock:
                        entry["error"] = str(exc)
                except Exception:
                    with self.lock:
                        entry["error"] = (
                            "The check failed. Try again later or open the official site."
                        )
        finally:
            with self.lock:
                self.active_index = None
                self.busy = False
                self._schedule()

    def close(self):
        with self.lock:
            self.closed = True
            self._schedule()


def create_app(dashboard, ticket):
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 32768
    cookie = secrets.token_urlsafe(32)
    instance = hashlib.sha256(ticket.encode()).hexdigest()

    @app.before_request
    def guard():
        if request.host != f"{HOST}:{PORT}":
            abort(403)
        if request.method == "POST" and (
            request.headers.get("Origin") != ORIGIN
            or request.headers.get("X-Tracker") != "1"
            or not request.is_json
        ):
            abort(403)
        if request.path.startswith("/api/") and request.path != "/api/session":
            if not secrets.compare_digest(
                request.cookies.get("tracker", "").encode(), cookie.encode()
            ):
                abort(403)

    @app.after_request
    def protect(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        )
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/")
    def home():
        response = app.make_response(render_template("index.html"))
        response.headers["X-Tracker-Instance"] = instance
        return response

    @app.get("/favicon.ico")
    def icon():
        return send_file(Path(__file__).with_name("app.ico"))

    @app.post("/api/session")
    def session():
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not secrets.compare_digest(
            str(data.get("ticket", "")).encode(), ticket.encode()
        ):
            abort(403)
        response = jsonify(ok=True)
        response.set_cookie(
            "tracker", cookie, httponly=True, samesite="Strict", path="/api"
        )
        return response

    @app.get("/api/state")
    def state():
        return jsonify(dashboard.state())

    @app.post("/api/settings")
    def configure():
        try:
            dashboard.configure(request.get_json(silent=True))
            return state()
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        except RuntimeError as exc:
            return jsonify(error=str(exc)), 409
        except StorageError as exc:
            return jsonify(error=str(exc)), 500

    @app.post("/api/check")
    def check():
        try:
            if not dashboard.start_check():
                return jsonify(error="A check is already running."), 409
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        return state(), 202

    @app.post("/api/paste")
    def paste():
        data = request.get_json(silent=True)
        with dashboard.lock:
            if dashboard.busy or dashboard.closed:
                return jsonify(error="Wait for the current check to finish."), 409
            if not dashboard.settings.passport_code or not isinstance(data, dict):
                return jsonify(error="Save a tracking number first."), 400
            ref = data.get("ref")
            if not ref and len(dashboard.profiles) == 1:
                ref = next(iter(dashboard.profiles.values()))["ref"]
            code = next(
                (k for k, v in dashboard.profiles.items() if v["ref"] == ref), None
            )
            if not code:
                return jsonify(error="Select the passport again before pasting."), 400
            profile = dashboard.profiles[code]
            try:
                rows = mfa.pasted_rows(data.get("text"))
                if profile["history"]:
                    latest = mfa.parse_date(profile["history"]["rows"][0][1])
                    if mfa.parse_date(rows[0][1]) < latest:
                        raise mfa.CheckError(
                            "The table is older than the saved status."
                        )
                profile["history"], _ = dashboard.store.record(
                    code, rows, source="pasted"
                )
                profile.update(error="", outcome="")
            except mfa.CheckError as exc:
                return jsonify(error=str(exc)), 400
            except StorageError as exc:
                return jsonify(error=str(exc)), 500
            return state()

    @app.post("/api/update")
    def update():
        try:
            return jsonify(version=available_update())
        except Exception:
            return jsonify(
                error="GitHub did not return a version. See the release page."
            ), 502

    @app.post("/api/stop")
    def stop():
        with dashboard.lock:
            if dashboard.busy:
                return jsonify(error="Wait for the current check to finish."), 409
            dashboard.close()
        callback = app.config.get("SERVER_SHUTDOWN")
        if callback:
            threading.Thread(target=callback, daemon=True).start()
        return jsonify(ok=True)

    return app


def launch():
    store = Store()
    logging.getLogger("werkzeug").disabled = True
    # A second launch should reopen this user's dashboard, never send a ticket to another service.
    connection = HTTPConnection(HOST, PORT, timeout=2)
    try:
        connection.request("HEAD", "/")
        response = connection.getresponse()
        previous = store._read("launcher").get("ticket", "")
        if (
            previous
            and response.getheader("X-Tracker-Instance")
            == hashlib.sha256(previous.encode()).hexdigest()
        ):
            webbrowser.open(ORIGIN + "/#" + previous)
            return
        raise RuntimeError("Another program is using the dashboard port.")
    except (ConnectionRefusedError, TimeoutError):
        # Windows can time out before refusing an unused loopback port.
        # The bind below still fails if another process actually owns it.
        pass
    finally:
        connection.close()

    ticket = secrets.token_urlsafe(32)
    dashboard = Dashboard(store)
    app = create_app(dashboard, ticket)
    server = make_server(HOST, PORT, app, threaded=True)
    app.config["SERVER_SHUTDOWN"] = server.shutdown
    try:
        store._write("launcher", {"ticket": ticket})
        if not webbrowser.open(ORIGIN + "/#" + ticket):
            raise RuntimeError("Set a default browser and restart the tracker.")
        server.serve_forever()
    finally:
        dashboard.close()
        server.server_close()


if __name__ == "__main__":
    try:
        launch()
    except (Exception, SystemExit) as exc:
        if os.name != "nt":
            raise
        import ctypes

        reason = (
            str(exc)
            if isinstance(exc, (StorageError, RuntimeError))
            else "Close any program using port 8765 and restart the tracker."
        )
        ctypes.windll.user32.MessageBoxW(
            0, reason, "Passport tracker could not start", 16
        )
