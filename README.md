# Parking Scheduler

**Automated Parking Scheduling and Payment Agent**

A local macOS app that schedules one-time [Passport Parking](https://park.passportparking.com/) purchases, checks the total against your limit and verifies the receipt.

Use Dry Run to rehearse a schedule without paying. Recurring tasks support simulations only. The dashboard and command line share the same SQLite task database. [See the latest changes](CHANGELOG.md).

**The desktop opens in Auto Pay when enabled. Phones open in Dry Run.** [Auto Pay](docs/guide.md#one-time-auto-pay) can start parking and charge a saved card for one explicitly authorized task. The Mac must stay awake and the dashboard server must stay running. No second prompt appears at execution. The [supervised checkout](docs/guide.md#supervised-one-time-checkout) has been tested on Passport. A scheduled payment also succeeded on a locked, awake Mac. The original receipt was verified separately after a location parsing fix.

![Parking Scheduler dashboard with system status, task statistics and spending using demo data](docs/images/dashboard.png)

*Demo data generated in a temporary database. Viewing saved data works offline. Sync Passport and live checkout require sign-in.*

![Parking Analytics with synthetic spending and fee breakdowns](docs/images/analytics.png)

## Project status

As of December 16, 2026, this development phase is complete. The latest release is **v0.5.0**. The matching iPhone Home Screen icon is available on the main branch. Opening it successfully connected a disconnected iPhone through [Tailscale VPN On Demand](docs/guide.md#iphone-on-demand-connection).

[Phone testing](docs/validation.md#iphone-validation) confirmed passkey authorization and cross-device cancellation. The test task was canceled before execution. A full mobile-authorized purchase and receipt check remain unverified.

## Quick start

From the repository root on macOS with Python 3.11 or later, run the following commands.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python main.py dashboard
```

Open [127.0.0.1:8765](http://127.0.0.1:8765/) if the browser doesn't open automatically. For [background operation](docs/guide.md#dashboard-background-service), stop the foreground server when idle and run `python -m dashboard.service install` once. The service starts at macOS login. Open the local URL whenever you need the dashboard.

To try a dry run, choose **Payment Mode → Dry Run** and create a task a few minutes ahead in Eastern time. After it becomes due, run `python main.py scheduler run` in another activated terminal. Open **History** and select the task. For unattended simulations, [install the optional launch agent](docs/guide.md#install-the-launch-agent).

## What the app does

| Feature | Behavior |
| --- | --- |
| [Dashboard background service](docs/guide.md#dashboard-background-service) | Starts at login and recovers after an unexpected exit without an open Terminal window |
| One-time Auto Pay | Native Mac or phone passkey authorization at creation, a required fee cap and receipt matching after submission |
| [Active Parking](docs/guide.md#active-parking) | Local countdown from confirmed or synced receipts, including an expiry warning |
| [Private phone access](docs/guide.md#private-phone-access) | Optional Tailscale Serve connection with an owner allowlist and [passkey confirmation](docs/guide.md#phone-auto-pay) for real charges |
| Calendar scheduling | One-time, daily, weekday, weekly and custom schedules with a preview of the next dates |
| Recurring tasks | **Skip once** advances one date. **Stop series** preserves previous results. |
| [Payment History](docs/guide.md#payment-history) | Local and imported receipts, itemized fees and a separate simulation view |
| [Parking Analytics](docs/guide.md#parking-analytics) | Spending trends, fee breakdown, zone details, one-click Passport history sync and CSV import and export |
| [Keep Mac Awake](docs/guide.md#keep-mac-awake) | Manual timers, task-based idle sleep prevention, battery status and low battery alerts on macOS |
| Dashboard statistics | Counts saved, completed and pending tasks. Shows the Auto Pay success rate and confirmed spending for this month and all time. |
| Activity Log | Shows timestamps, execution steps and stop reasons for each occurrence |
| macOS notifications | Shows a local result dialog after execution. Optional Notification Center banners are available. |
| Browser preparation | Checks for an existing session, verifies zone and vehicle, sets duration and compares a displayed total with an optional limit |
| [Read-only quote check](docs/guide.md#inspect-a-confirmation-without-paying) | Inspects a manually opened confirmation for matching vehicle, zone, stay, fee breakdown and charge limit |
| [Offline payment demo](docs/guide.md#offline-payment-demo) | Exercises simulated submissions, lost responses and duplicate prevention in an isolated browser with fictional data |

## Architecture

```mermaid
flowchart TD
    UI["Parking Scheduler Dashboard<br/>HTML · CSS · JavaScript"]
    UI <-->|Local HTTP API · JSON| API["Python backend"]
    API <-->|Tasks and history| DB[("SQLite")]
    Mac["macOS launchd"] -->|Dry runs only| Runner["Python scheduler"]
    CLI["Command line"] -->|Run once| Runner
    Runner <-->|Claim tasks and save results| DB
    Runner --> Dry["Local simulation"]
    Mac -->|Dashboard LaunchAgent| API
    API -->|Authorized once| Worker["Auto Pay worker"]
    Worker <-->|Claim one-time task| DB
    Worker --> Live["Passport checkout"]
    Live --> Receipt["Verify active session and receipt"]
    Receipt --> Ledger[("Payment history")]
    Runner --> Alerts["macOS notifications"]
    Runner -->|CLI opt-in only| Browser["Playwright · Chromium"]
    Browser -.->|Optional sign-in| Keys["macOS Keychain"]
    Browser --> Passport["Passport Parking<br/>Stop before payment"]
```

Closing the browser tab is fine. The local server runs Auto Pay. The separate launch agent runs simulations even when the server is closed. Neither can run during system sleep.

**When does it run?** The dashboard worker checks for authorized Auto Pay tasks every five seconds. The dry run agent checks about once a minute while the Mac is awake and the user is logged in. It checks again after wake or login. It cannot wake a sleeping Mac or run while the Mac is off. [See how missed tasks are handled](docs/architecture.md#missed-tasks).

The scheduler takes a lock per database and claims one due task at a time. For recurring tasks, the claim and the next occurrence share a transaction. If a process stops mid-run, the next pass marks that attempt as interrupted and does not replay it. [Explore the execution flow and design decisions](docs/architecture.md).

## Inspect a result

<img align="right" width="315" src="docs/images/activity.png" alt="Task details showing a completed dry run, disabled payments and timestamped events">

An example task scheduled for 8 AM ran three seconds late. The timeline shows when the scheduler picked it up and confirms that the simulation never opened Passport.

- **Dry run** means the simulation completed.
- **Prepared** means the browser reached the requested duration.
- **No fee now** means Passport displayed *Payment Not Required* at that moment.
- **Failed** means the task stopped. The timeline and result note explain why.
- **Paid** means a matching receipt was verified or reconciled. Check Passport for the current session status.
- **Check Passport** means payment is unresolved. Verify the original transaction before scheduling another attempt.

Vehicle labels and account details stay out of notification text. The local dashboard displays saved vehicle labels.

<br clear="right">

## Testing

Install Chromium once for the browser and dashboard tests.

```bash
python -m playwright install chromium
python -m pytest -q
python -m tools.payment_demo
```

**304 tests passed** locally on macOS with Python 3.13. The offline suite uses temporary databases, browser fixtures, local HTTP and simulated credentials. It covers DST transitions, concurrent claims, crash recovery, payment boundaries, notifications and dashboard interactions.

[Validation notes](docs/validation.md) distinguish automated coverage from live checks. [The user guide](docs/guide.md) covers setup, the CLI, scheduler troubleshooting, Keychain access and safe browser tests.

## Roadmap

1. Verify receipt recognition during the next scheduled purchase under the background service.
2. Investigate why a saved session can be rejected after a browser restart.
3. Verify service startup after a fresh macOS login and confirm Keychain access in that session.

See the [roadmap](docs/roadmap.md) for task editing, expiry reminders, Remote Wake, Cloud Deployment and deferred analytics features.

Existing dry runs never authorize charges. This independent project is not affiliated with Passport.
