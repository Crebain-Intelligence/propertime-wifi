# ProperTime Wi-Fi

<p align="center">
  <img src="mac_app/Assets/AppIcon.png" width="160" alt="ProperTime Wi-Fi clock icon">
</p>

A macOS utility that reports ProperTime attendance using office Wi-Fi and Mac activity away from the office.

## What it does

- Captures a target Wi-Fi without storing its password.
- Prevents duplicate punch-ins while supporting multiple work intervals in one day.
- Shows the trigger Wi-Fi and today’s latest entry and exit in the main window, using the most recent attendance check.
- Provides manual **Entry** and **Exit** buttons for immediate attendance updates.
- In the office, reports an exit after six hours. Each interval has a separate task row for your selected assignment.
- While still connected, replaces the exit and the same row every 15 minutes.
- Sends a notification after every successful entry and exit update.
- Runs in the menu bar and can start automatically at login.
- Stops safely on expired login, CAPTCHA, missing selectors, or unexpected page state.

The six-hour delay and refresh interval are configurable. Under **Reporting**, choose **Edit…** next to **Project / task** to load the current choices from ProperTime. Choose a project, select one of its tasks, then choose **Done**. Changing the project clears the previous task. If a menu has just one option, the app selects it automatically. Use the refresh button beside **Project** to reload the menus, or **Cancel** to keep your saved assignment.

On ProperTime’s standard daily page, the app reads the menus without creating a row or recording a punch. It opens **New line** when reporting a worked interval. Custom layouts may require assignment names and selectors in **Advanced Config…**.

## Remote work and train journeys

**Reporting → Remote work** is enabled by default while automation is running, including when upgrading an older configuration. Choose **Timing…** to change any of the four timers, then **Save Settings**. Only the office network needs to be configured. To stop new remote entries, turn off the toggle. An open interval still finishes. Use **Pause Automation for Today** to suspend all automatic punches.

1. **Starting away from the office.** The app checks the Mac's idle time during the usual Wi-Fi poll. After 10 minutes of sustained input it punches in at the current time. A gap of more than two minutes at the default poll rate resets qualification. New remote entries start Sunday through Thursday between 06:00 and 22:00 in the reporting time zone. A first remote session must fit before midnight, so with the nine-hour default it must start before 15:00.
2. **Home.** The first remote interval stays open through breaks, locking and sleep. After nine elapsed hours the app reports one exit. If the Mac is asleep or offline, the app uses a real-time punch when it can reach ProperTime again that day. It never backdates or carries that exit into tomorrow. A completed home day or a successful manual **Exit** stops automatic reporting for the day.
3. **Arriving at work.** Office Wi-Fi closes an open remote interval even after a short break. ProperTime needs a positive duration, so a same-minute arrival waits for the next minute. After confirming the exit, the app waits 10 minutes before recording a fresh office entry. The delay survives restarts. Leaving Wi-Fi cancels the pending entry. A later arrival still respects the minimum gap. Ordinary office days start immediately.
4. **Leaving work.** After two minutes off office Wi-Fi the app keeps the latest confirmed office exit. If the office interval is still open, it punches out when it can reach ProperTime. Sustained Mac use can then start a separate return interval. After 15 minutes without input, the app punches out at the current time, including the idle period. The return interval also ends if office Wi-Fi reconnects.
5. **Privacy and accuracy.** The app reads elapsed idle time and saves session timing locally. It does not capture keys, screen contents or application usage to detect activity. Personal use can also trigger reporting. Use **Pause Automation for Today** on a day off.

Automatic remote sessions require ProperTime’s standard daily punch history and task rows. If a punch response is lost, the app checks the saved punches before continuing. An ambiguous history blocks the next punch. A new interval never refreshes the previous interval’s exit.

## Install on a Mac

1. On an Apple silicon Mac running macOS 13.5 or newer, download the attached `ProperTime-WiFi-<version>.zip` from the [latest release](https://github.com/Crebain-Intelligence/propertime-wifi/releases/latest).
2. Double-click the ZIP in Finder and drag **ProperTime Wi-Fi.app** into **Applications**.
3. The app uses Apple’s command-line Python. In Terminal, run `/usr/bin/python3 --version`. If macOS prompts you to install the Command Line Tools, complete the installation, then repeat the command. It should print Python 3.9 or newer.
4. Install the Chromium version that matches the app. Run this command in Terminal under the same Mac account that will run the automation. You can run it again after an app update.

   ```sh
   PYTHONPATH="/Applications/ProperTime Wi-Fi.app/Contents/Resources/engine/vendor" /usr/bin/python3 -m playwright install chromium
   ```

5. Open **ProperTime Wi-Fi** from Applications. Have your ProperTime sign-in details ready. Setup uses the website through a dedicated browser session and requires no API key.

Automatic reporting runs in the background. **Sign In** opens the sign-in window, and **Open ProperTime** opens the site for manual edits. On first launch after upgrading, the app switches the previous foreground default to background reporting. To show the automation browser for troubleshooting, set `headless` to `false` in **Advanced Config…** and reopen the app.

## Update the app

In 1.3.2, choose **Check for Updates…** to install 1.3.3. That last update uses the GitHub CLI and its existing login. If the CLI is unavailable, or if you have 1.2.0 or earlier, download the ZIP from the [latest release](https://github.com/Crebain-Intelligence/propertime-wifi/releases/latest) and replace the app in Applications.

Starting with 1.3.3, Sparkle checks the public feed daily and verifies the signed feed and update package. Choose **Check for Updates…** from the app or clock menu to check immediately. No GitHub login is needed. Settings and attendance history survive the upgrade. Finish active reporting or sign-in before restarting.

Find the installed version in **ProperTime Wi-Fi → About ProperTime Wi-Fi**. Starting in 1.4.0, the dashboard and menu-bar clock also show the version. Choose **What’s New…** from the dashboard, clock, or app menu to browse the bundled release notes.

## First-time setup

On first launch the Setup Assistant opens at step 1. If you choose **Set Up Later**, reopen it from the main window with **Setup**, including while automation is running.

1. **Choose your work Wi-Fi.** Connect the Mac to the network that should trigger reporting, then choose **Use Current Wi-Fi**. Confirm the name under **Selected Wi-Fi** and choose **Continue**. If the name is unavailable, choose **Show Wi-Fi Name** and allow location access when macOS asks.
2. **Connect your ProperTime account.** Choose **Sign In** and log in in the browser window that opens. Back in the assistant, choose **Check ProperTime Page**. Look for **Connected · Today’s reporting page opened.** If the session has expired, choose **Sign In Again** and repeat the check. Choose **Continue**.
3. **Review your reporting settings.** Choose a **Project** to see its available tasks under **Task**. The assistant selects the project or task automatically when there’s only one choice. If the menus fail to load, check your connection or go **Back** to sign in again. The first office exit defaults to **6 hours**, with updates every **15 minutes**. By default, reporting uses the Mac’s local time zone and falls back to UTC if it cannot read that zone. An existing explicit time zone in Advanced Config takes precedence. Choose your notification and start-at-login preferences, then **Finish Setup**.

### Start and verify

Choose **Start Automation** when you’re ready to record real attendance. On the trigger network, Start Automation checks Today. On the standard reporting page it opens a new work interval if the previous one is closed, or keeps the existing open entry. If the page is temporarily unavailable, the service retries. The start request applies only to the reporting day on which you pressed Start. Look for **Running** in the main window. Verify **Trigger Wi-Fi**, **Entry**, and **Latest exit** against Today in ProperTime. Entry and Latest exit each have a labeled time box. The exit box stays visible and empty while the displayed interval is open. **Logs…** opens the service logs if an update fails.

The **Trigger Wi-Fi** row shows **Connected** when your Mac is on the selected network, **Not connected** when it is off that network, and **Unknown** when macOS cannot confirm the connection. The indicator refreshes every four seconds.

Use **Entry** in **Today** to record an immediate punch-in. If the latest interval already has both an entry and exit, **Entry** starts another work interval; if an interval is still open, it confirms that entry without creating a duplicate. Use **Exit** to close the open interval, or to replace the latest exit when the interval is already closed, and run the same task-row update as the automation. These manual controls work whether the background automation is running, stopped, or paused. Only one update uses the dedicated reporting browser at a time.

Progress and results appear below **Entry** and **Exit**. If the reporting page takes longer than 15 seconds to load, the app tries loading it once more for up to 30 seconds. This retry only reloads the page. If an update fails, read the message beside **Logs…** and check Today in ProperTime before trying again.

For a manual correction, choose **Open ProperTime** in **Today**. It opens the configured site in your default browser. Sign in there if prompted, open Today, and edit the report. Choose **Pause Automation for Today** in the dashboard or clock menu to skip automatic punch-ins and exit updates for the rest of the reporting day. An update already underway can finish. The pause survives reconnects and restarts and expires at midnight in the configured time zone. Choose **Resume Automation** to resume earlier. A stopped service stays stopped.

Use the yellow minimize button, close the window, or choose **Hide to Menu Bar** to leave the app running in the menu bar. Click the clock icon to see today’s latest saved entry and, once recorded, its exit. Choose **Open ProperTime Wi-Fi** to return to the main window. You can also reopen the app from Applications.

Choose **Mark Entry Now** from the clock menu to clock in. Once today has a saved entry, the same line changes to **Mark Exit Now**. Choose it again to update the latest exit and task row. To start another interval, use **Entry** in the main window. With macOS notifications allowed, the clock menu reports success or failure even if routine update notifications are off.

## Why it signs in separately

The Setup Assistant signs in through a dedicated Chromium profile. If the session expires, the app tries the saved sign-in already filled in on ProperTime’s login page. If a person needs to sign in, the service waits. Open **Setup**, continue to the account step, and choose **Sign In** to resume reporting. **Open ProperTime** uses your default browser’s own session for manual edits.

## Safety model

The ProperTime page is the source of truth. Before every change, the engine reconciles today's visible state instead of blindly replaying clicks.

On a same-day reconnect, the app reuses the entry visible on Today. If it already recorded an entry locally and cannot verify that time on the page, it pauses that update. For a first punch, the app must recognize an empty entry field. If your layout needs calibration, point `ui.entry_time` at the element displaying today's saved punch-in (including its empty state). The app records the attempt before clicking. If a response is lost, check Today and complete a missing entry manually; once the time appears the app can resume.

On a split day, ProperTime requires a separate task row for each entry–exit pair. When a punch succeeded but its task row is missing, the app repairs the row using the existing punch. It preserves completed intervals and reports a conflict if another task overlaps the interval.

On the standard daily page, exits earlier than the first visible entry stay in ProperTime. The app starts pairing work intervals at that first entry and displays the entry and exit from the latest interval.

For an exit refresh it:

1. verifies the existing attendance state;
2. removes the latest interval’s matching task row;
3. removes the latest interval’s existing exit;
4. reports the new real-time exit;
5. records one row from that interval’s entry to its new exit;
6. saves and verifies the result.

If a control cannot be identified unambiguously, no speculative click is made. The app records a diagnostic screenshot, logs the error, and notifies the user.

## Local data

After interactive login, the app saves the cookies for the configured reporting URL in an owner-readable file inside its private browser profile. It checks the reporting page in a fresh browser before confirming sign-in. Protect this profile as you would a signed-in browser session. When ProperTime expires a session, use **Sign In Again**.

Runtime data stays outside the repository:

| Data | Location |
|---|---|
| Configuration and audit database | `~/Library/Application Support/ProperTimeWiFi/` |
| Dedicated browser session | `~/Library/Application Support/ProperTimeWiFi/browser-profile/` |
| Diagnostic screenshots | `~/Library/Application Support/ProperTimeWiFi/artifacts/` |
| Logs | `~/Library/Logs/ProperTimeWiFi/` |
| Launch agents | `~/Library/LaunchAgents/com.local.propertime-wifi*.plist` |

The app does not store the Wi-Fi password or the ProperTime password in `config.json`.

## Development

Requirements:

- macOS 13.5 or newer
- Apple Command Line Tools with Swift
- Python 3.9 or newer

```sh
make bootstrap
make check
make build
```

The build bundles the declared runtime dependencies from the build environment. The built app is written to `dist/ProperTime Wi-Fi.app`. Create the release archive with:

```sh
make package
```

### Command-line diagnostics

The native app is recommended, but the engine also exposes:

```sh
./manage network
./manage capture-network
./manage login
./manage diagnose
./manage once      # performs real reporting actions
./manage logs
```

## Releases

The project follows [Semantic Versioning](https://semver.org/). Update `VERSION` and `CHANGELOG.md`, commit the change, and push a matching `vMAJOR.MINOR.PATCH` tag. The tag workflow validates the build. On the release Mac with the app’s Sparkle key in the login Keychain (account `ProperTimeWiFi`), run `make signed-release` from the tagged source. This builds the app and verifies the signed ZIP and appcast. Create a draft GitHub release, attach both `dist/ProperTime-WiFi-<version>.zip` and `dist/appcast.xml`, then publish it as the latest stable release. The ZIP filename is also required by 1.3.2 clients.

See [CHANGELOG.md](CHANGELOG.md), [CONTRIBUTING.md](CONTRIBUTING.md), and [SECURITY.md](SECURITY.md).

### Discord announcements

Publishing a release or pre-release triggers **Announce release on Discord**. The announcement includes the version, release notes, the GitHub release page, and a direct download when the macOS ZIP is attached. Attach the ZIP before publishing. Drafts, tag pushes, and edits do not send announcements.

The repository uses the Actions secret `DISCORD_RELEASE_WEBHOOK` and the Actions variable `DISCORD_RELEASE_CHANNEL_ID`. The workflow checks that the webhook points to the expected channel before sending. To verify the connection without posting, choose **Actions → Announce release on Discord → Run workflow** on main. The run summary previews the latest stable release. Rerunning an actual publication run sends the announcement again, so check the channel first.

## Limitations

- Reporting requires an awake Mac and a working connection to ProperTime. Missed updates can run later on the same reporting day.
- The final office exit can precede Wi-Fi departure by up to the configured refresh interval.
- ProperTime layouts vary by organization; advanced CSS selectors may require one-time calibration.
- This is internal automation and is not an official ProperTime product.

## License

See [LICENSE](LICENSE) for copyright and usage terms.
