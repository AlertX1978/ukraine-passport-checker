# Ukraine Passport Checker

Track Ukrainian passport renewals from a local web dashboard. The app checks the [official Ministry of Foreign Affairs website](https://passport.mfa.gov.ua/).

## Start on Windows

1. Use 64-bit Windows with [Microsoft Edge WebView2](https://developer.microsoft.com/en-us/microsoft-edge/webview2/). Hidden checks use Chrome or Edge.
2. Download [UkrainePassportChecker.exe](https://github.com/AlertX1978/ukraine-passport-checker/releases/latest/download/UkrainePassportChecker.exe) from the latest release.
3. Open the executable. It starts a local server and opens your default browser.
4. Select **Settings → Tracking**. Enter the seven-digit tracking number from the consulate receipt.
5. Select **+ Add passport** for each additional receipt. Give each entry a recognizable name.
6. Select **Save settings**, then **Check now** or **Check all**.

You can also run the executable from the `dist` folder. The optional `install.bat` creates a desktop shortcut under your Windows account.

The dashboard listens on `127.0.0.1:8765`. Start it from the app to open an authorized session. Opening the app again reconnects to the running tracker.

**Closing the tab keeps the tracker running.** Select **Stop tracker** to stop the server and scheduled checks. Keep your PC awake during monitoring.

## Tracking and notifications

- The tracker checks each number in order. Select a passport to see its timeline and the last check result.
- A failed check leaves other passports in the queue. A rate limit stops the remaining checks for that run.
- Leave a saved tracking number blank to keep it. Remove additional entries in Settings to stop checking those numbers.
- All passports share the same schedule and notification destinations. The dashboard keeps separate timelines.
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

With Telegram on, every successful manual check sends the latest status for that passport. Automatic checks send Telegram messages only when the latest status changes.
The first automatic check establishes a baseline. An unchanged result, a failed check or a pasted table sends no automatic message.
Telegram shows the tracker position for multiple passports, the latest known stage, its date and the check time.
Telegram omits names and tracking numbers. For unfamiliar status text, the message directs you to the dashboard.
Email and dashboard alerts report timeline changes. Email messages contain no passport details.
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
.\.venv\Scripts\python.exe build_exe.py --browser-only
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe gui_app.py
```

The browser build uses the Windows .NET Framework compiler. It downloads the [WebView2 SDK](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.4443.33) and verifies the package checksum.
The tests use synthetic data and local pages. They never submit tracking numbers or send notifications.
Run `build_executable.bat` on Windows to rebuild the single-file app. The build checks the archive before replacing the executable.

The optional command-line monitor uses `passport_check.py` and the same saved settings. Run only one monitor per profile.
The separate legacy API starts with `start_api_server.bat` and listens on `127.0.0.1:8000`.
It accepts `GET /health`, `GET /status`, `POST /check-passport` and `POST /check-multiple`.
Send a JSON string under `passportCode` or a list of strings under `passportCodes`.
The API does not read the dashboard profile.

The Ministry operates the official service. This independent app cannot guarantee availability. See the [MIT license](LICENSE).
