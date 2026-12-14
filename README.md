# Parking Scheduler

**Automated Parking Scheduling and Payment Agent**

A local macOS app for scheduling parking tasks, simulating recurring runs and inspecting how far a browser gets through [Passport Parking](https://park.passportparking.com/).

Set a weekly schedule once, skip a date when plans change, and see what happened after the Mac wakes up. Each occurrence gets its own history. The dashboard and command line share one SQLite database.

**No parking purchase is made.** Scheduled runs are simulations. A separate, opt-in Playwright workflow can prepare a one-time session and stops before payment.

![Parking Scheduler dashboard with weekly schedules, dry run statistics and upcoming tasks](docs/images/dashboard.png)

*Demo data generated in a temporary database. The dashboard never needs a Passport login.*

## Quick start

From the repository root on macOS with Python 3.11 or later, run the following commands.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python main.py dashboard
```

Open [127.0.0.1:8765](http://127.0.0.1:8765/) if the browser doesn't open automatically. For subsequent launches, double-click **Parking Scheduler.command** in Finder.

To try a dry run, create a task a few minutes ahead in Eastern time. After it becomes due, run `python main.py scheduler run` in another activated terminal. Open **History** and select the task. For unattended simulations, [install the optional launch agent](docs/guide.md#install-the-launch-agent).

## What the app does

| Feature | Behavior |
| --- | --- |
| Calendar scheduling | One-time, daily, weekday, weekly and custom schedules with a preview of the next dates |
| Recurring tasks | **Skip once** advances one date. **Stop series** preserves previous results. |
| Dashboard statistics | Counts saved, completed and pending tasks. Only finished simulations contribute to dry run success rate. |
| Activity Log | Shows timestamps, execution steps and stop reasons for each occurrence |
| macOS notifications | Shows a local result dialog after execution. Optional Notification Center banners are available. |
| Browser preparation | Checks for an existing session, verifies zone and vehicle, sets duration and compares a displayed total with an optional limit |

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
    Runner --> Alerts["macOS notifications"]
    Runner -->|CLI opt-in only| Browser["Playwright · Chromium"]
    Browser -.->|Optional sign-in| Keys["macOS Keychain"]
    Browser --> Passport["Passport Parking<br/>Stop before payment"]
```

The dashboard saves tasks. A separate scheduler reads them from SQLite, so closing the dashboard does not stop the installed launch agent. No cloud service is required.

**When does it run?** The agent checks about once a minute while the Mac is awake and the user is logged in. It checks again after wake or login. It cannot wake a sleeping Mac or run while the Mac is off. [See how missed tasks are handled](docs/architecture.md#missed-tasks).

The scheduler takes a lock per database and claims one due task at a time. For recurring tasks, the claim and the next occurrence share a transaction. If a process stops mid-run, the next pass marks that attempt as interrupted and does not replay it. [Explore the execution flow and design decisions](docs/architecture.md).

## Inspect a result

<img align="right" width="315" src="docs/images/activity.png" alt="Task details showing a completed dry run, disabled payments and timestamped events">

An example task scheduled for 8 AM ran three seconds late. The timeline shows when the scheduler picked it up and confirms that the simulation never opened Passport.

- **Dry run** means the simulation completed.
- **Prepared** means the browser reached the requested duration.
- **No fee now** means Passport displayed *Payment Not Required* at that moment.
- **Failed** means the task stopped. The timeline and result note explain why.

None of these results confirms an active parking session. Vehicle labels and account details stay out of notification text. The local dashboard displays saved vehicle labels.

<br clear="right">

## Testing

Install Chromium once for the browser and dashboard tests.

```bash
python -m playwright install chromium
python -m pytest -q
```

**164 tests passed** for this release on macOS with Python 3.13. The offline suite uses temporary databases, browser fixtures, local HTTP and simulated credentials. It covers DST transitions, concurrent claims, crash recovery, payment boundaries, notifications and dashboard interactions.

[Validation notes](docs/validation.md) distinguish automated coverage from live checks. [The user guide](docs/guide.md) covers setup, the CLI, scheduler troubleshooting, Keychain access and safe browser tests.

## Roadmap

1. Verify vehicle selection, duration and the full total during paid hours.
2. Investigate why a saved session can be rejected after a browser restart.
3. Explore advance authorization for eligible tasks, with charge limits, duplicate prevention and confirmation of payment outcomes. Keep dry runs available for demos.

Future priorities include **parking expense analysis** and **mobile remote control**. See the [product and engineering roadmap](docs/roadmap.md) for proposed features and technology options.

Existing tasks never authorize charges. This independent project is not affiliated with Passport.
