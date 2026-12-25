# Ukraine Passport Checker

Track a Ukrainian passport renewal from a local web dashboard. The app checks the [official Ministry of Foreign Affairs website](https://passport.mfa.gov.ua/).

## Start on Windows

1. Install Google Chrome or Microsoft Edge if you need a browser.
2. Download [UkrainePassportChecker.exe](https://github.com/AlertX1978/ukraine-passport-checker/releases/latest/download/UkrainePassportChecker.exe) from the latest release.
3. Open the executable. It starts a local server and opens your default browser.
4. Select **Settings → Tracking**. Enter the seven-digit tracking number from the consulate receipt.
5. Select **Save settings**, then **Check now**.

You can also run the executable from the `dist` folder. The optional `install.bat` creates a desktop shortcut under your Windows account.

The dashboard listens on `127.0.0.1:8765`. Start it from the app to open an authorized session. Opening the app again reconnects to the running tracker.

**Closing the tab keeps the tracker running.** Select **Stop tracker** to stop the server and scheduled checks. Keep your PC awake during monitoring.

## Tracking and notifications

- The dashboard shows the official timeline with the newest entry first. It translates known statuses locally and retains the original Ukrainian text.
- A failed check leaves the last successful timeline intact. The official site can reject automated checks or return a temporary outage.
- Keep **Show browser during checks** on if the site blocks hidden browsers. Use **Official site** to verify any result manually.
- If the site rejects a check, copy its complete status table and select **Paste status**. The dashboard labels pasted timelines and sends no alerts for imports.
- Automatic checks start after the selected interval. The default interval is 30 minutes. The app prevents overlapping checks.
- You can import an old JSON configuration through **Settings → Tracking**. Review both tabs and save. Importing switches off automatic checks and external alerts.

Choose any combination under **Settings → Notifications**.

| Channel | What to enter |
| --- | --- |
| Dashboard | Enable the switch for a status change notice. |
| Email | Enter addresses, SMTP host, port, username and app password. Use port 465 for implicit TLS or 587 for STARTTLS. |
| Telegram | Enter a bot token and a chat ID. Start a conversation with the bot first. |

The first successful check establishes a baseline. Later changes trigger enabled alerts. Email and Telegram receive a generic message without passport details.
The dashboard reports delivery failures. It does not retry the same notification automatically.

**Check for app updates** compares your version with the latest GitHub release. Stop the tracker before replacing the executable.

## Local data

Windows protects local settings and status history with DPAPI under `%LOCALAPPDATA%\UkrainePassportChecker`. Each tracking number has separate history.
The dashboard masks tracking numbers and never returns saved app passwords or bot tokens to the browser.
Keep personal files outside the repository. The app does not remove old JSON files or logs from earlier versions.
On other systems, the Python app stores local files under `~/.local/share/ukraine-passport-checker` without Windows encryption.

## Development

Use Python 3.11 or later and an installed browser. Run these commands in PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe gui_app.py
```

The tests use synthetic data and local pages. They never submit tracking numbers or send notifications.
Run `build_executable.bat` on Windows to rebuild the single-file app. The build checks the archive before replacing the executable.

The optional command-line monitor uses `passport_check.py` and the same saved settings. Run only one monitor per profile.
The separate legacy API starts with `start_api_server.bat` and listens on `127.0.0.1:8000`.
It accepts `GET /health`, `GET /status`, `POST /check-passport` and `POST /check-multiple`.
Send a JSON string under `passportCode` or a list of strings under `passportCodes`.
The API does not read the dashboard profile.

The Ministry operates the official service. This independent app cannot guarantee availability. See the [MIT license](LICENSE).
