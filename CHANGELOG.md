# Changelog

## 1.9.0

1. Choose **Mark Entry Now** from the clock menu to clock in. Once an entry is saved for today, the same line changes to **Mark Exit Now**. Choose it again to update the latest exit and task row.
2. The clock menu sends a macOS notification with the result of each manual update, even when routine update notifications are off.

## 1.8.0

1. The menu bar clock now shows today’s latest entry and its exit, if recorded.

## 1.7.0

1. Remote work is enabled by default. Away from office Wi-Fi, 10 minutes of sustained Mac activity triggers a real-time entry. Use **Pause Automation for Today** on days off.
2. A home day stays open through breaks for nine hours. If the Mac is asleep or offline when the exit is due, the app punches out when available that same day.
3. Office Wi-Fi closes the remote session. A separate office entry follows 10 minutes later if still connected. A return trip can have its own interval, ending after 15 idle minutes.
4. Adjust the timers under **Reporting → Remote work → Timing…**.

## 1.6.1

- Setup and Reporting automatically select the project or task when its menu has only one choice.

## 1.6.0

- Setup and Reporting now load project and task menus from ProperTime. Choosing a project shows only its tasks. Use the refresh button to check for new assignments.

## 1.5.0

- **Entry** and **Exit** now show progress and results beside the buttons. If an update fails, you can see the reason when available and open **Logs…** for details.
- If the reporting page times out, the app retries loading it once with a longer timeout. It never repeats a punch as part of this retry.
- **Trigger Wi-Fi** now shows whether your Mac is connected to the selected network. The indicator refreshes every four seconds.

## 1.4.3

- Entry and Latest exit each have a labeled time box in Today. The exit box stays visible and empty during an open interval.

## 1.4.2

- Latest exit stays blank while the displayed entry is open. Closing that interval shows its exit time.

## 1.4.1

- Start Automation now checks the latest interval on Today. It can punch in again after a completed interval and uses an existing open entry for scheduling. A temporary failure reading Today is retried on the trigger Wi-Fi.

## 1.4.0

- The dashboard and menu-bar clock show the installed version. Choose **What’s New…** from either one or from the app menu to read the release notes offline.

## [1.3.3](https://github.com/Crebain-Intelligence/propertime-wifi/releases/tag/v1.3.3) — 2026-12-09

- The app and clock menus now use Sparkle to check for signed updates. Starting with this version, updates download directly from the public release feed without a GitHub login. Version 1.3.2 can install this release using its existing updater.

## [1.3.2](https://github.com/Crebain-Intelligence/propertime-wifi/releases/tag/v1.3.2) — 2026-12-08

- Setup asks for the project and task. New installations read the Mac’s time zone for the dashboard, reporting engine, and browser, with UTC as the fallback. Existing configurations keep their saved values.
- Release builds package only the required Python dependencies and omit local installation records.

## 1.3.1 — 2026-12-08

- Fixed exit reporting when ProperTime shows one or more exits before the day's first entry. The app preserves those punches when closing and refreshing the work interval.

## 1.3.0 — 2026-12-08

- The app and clock menus can check the private GitHub releases, install a verified update, and relaunch. The app also checks for new versions on launch and once a day while running.

## 1.2.0 — 2026-11-30

- Added separate **Entry** and **Exit** controls to the dashboard for immediate manual updates. Entry starts another interval after a completed entry–exit pair, while Exit closes the open interval or replaces the latest exit using the automation’s task-row routine.

## 1.1.4 — 2026-11-24

- Automatic attendance reporting now runs in the background by default. Existing app installations adopt the new default on first launch after upgrading. Interactive sign-in and manual reporting still open a browser window.

## 1.1.3 — 2026-11-24

- Save one task row per worked interval on split days. Repair missing rows after a partial save and refresh only the latest interval’s exit and row.
- Select the visible project and task, click the visible exit delete icon, and include ProperTime’s validation message on a rejected save.

## 1.1.2 — 2026-11-24

- The standard reporting page uses date and control identifiers across display languages. After **New line** opens, the app selects the configured assignment in that row.
- Project and task appear as a compact summary until **Edit…** is selected. One **Setup** button opens the wizard while the dashboard keeps the Wi-Fi, account, and page-check status visible.

## 1.1.1 — 2026-11-24

- The three-step Setup Assistant captures the trigger Wi-Fi, signs in to ProperTime, checks the saved session, and configures reporting.
- An expired session can renew through the prefilled ProperTime sign-in form. If interactive sign-in is required, reporting waits and resumes after verification.
- The dashboard shows the selected network, today’s first entry, and the latest exit. **Open ProperTime** opens the reporting site for manual corrections.
- On connection, the automation waits for Today’s punch history and reuses an existing entry. The default schedule reports the first exit after six hours and refreshes it and the configured task row every 15 minutes while connected.
- The dashboard and clock menu can pause new attendance updates for the rest of the reporting day and resume them early.
- A live clock in the macOS menu bar provides window, automation, login, and quit controls while the main window is hidden.
- The app supports start at login, punch notifications, a local SQLite audit trail, diagnostic screenshots, and service logs.
- The project includes build, test, packaging, and private GitHub release workflows.
