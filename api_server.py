#!/usr/bin/env python3
"""Local JSON API for Ukrainian passport checks. Clients supply each code."""

import logging
import re
import threading
import time
from datetime import datetime

from flask import Flask, jsonify, request

import mfa
from passport_check import VERSION

app = Flask(__name__)
SERVICE = "Ukraine Passport Checker API"
_check_lock = threading.Lock()


def _timestamp():
    return datetime.now().isoformat()


def _valid_code(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9]{7}", value.strip())


def _status_type(text):
    """Keep legacy categories. The original text distinguishes ready from issued."""
    value = text.casefold().rstrip(".")
    if value in {"документ готовий", "документ готовий до видачі", "документ видано"}:
        return "VALID"
    if value in {
        "заявку подано",
        "заяву подано",
        "документ виготовлено",
    } or value.startswith(("дані відправлено на ", "дані надіслано на ")):
        return "PROCESSING"
    return "UNKNOWN"


def check_passport_status(code):
    """Use only the newest status. Never return raw browser diagnostics."""
    try:
        with _check_lock:
            entries = mfa.check_status(code)
        text, date = entries[0]
        return {
            "passportCode": code,
            "status": _status_type(text),
            "statusText": text,
            "details": {
                "checkTime": _timestamp(),
                "source": "passport.mfa.gov.ua",
                "date": date,
            },
        }
    except mfa.CheckError as exc:
        message = str(exc)
    except Exception:
        message = "The passport check failed."
    return {
        "passportCode": code,
        "status": "ERROR",
        "statusText": message,
        "details": {},
    }


def _error(message, http_status=400):
    return jsonify(success=False, error=message, timestamp=_timestamp()), http_status


@app.after_request
def prevent_caching(response):
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/health")
def health_check():
    return jsonify(status="healthy", service=SERVICE, timestamp=_timestamp())


@app.get("/status")
def api_status():
    return jsonify(
        service=SERVICE,
        version=VERSION,
        status="running",
        timestamp=_timestamp(),
        driver_status="initialized" if _check_lock.locked() else "not_initialized",
    )


@app.post("/check-passport")
def check_single_passport():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or "passportCode" not in body:
        return _error("Missing passport code")
    code = body["passportCode"]
    if not _valid_code(code):
        return _error("Enter a seven-digit tracking number as text.")
    result = check_passport_status(code.strip())
    if result["status"] == "ERROR":
        return _error(result["statusText"], 500)
    return jsonify(success=True, data=result, timestamp=_timestamp())


@app.post("/check-multiple")
def check_multiple_passports():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or "passportCodes" not in body:
        return _error("Missing passport codes")
    codes = body["passportCodes"]
    if not isinstance(codes, list) or not codes or not all(map(_valid_code, codes)):
        return _error("Expected a list of seven-digit tracking numbers as text.")

    # Keep input order and duplicates, but check each distinct number only once.
    codes = [code.strip() for code in codes]
    results = {}
    for code in dict.fromkeys(codes):
        if results:
            time.sleep(2)
        results[code] = check_passport_status(code)
    return jsonify(
        success=True, data=[results[code] for code in codes], timestamp=_timestamp()
    )


if __name__ == "__main__":
    # Keep request URLs out of development server access logs.
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    print("Ukraine Passport Checker API at http://127.0.0.1:8000")
    app.run(host="127.0.0.1", port=8000, debug=False)
