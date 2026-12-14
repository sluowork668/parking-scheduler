# Parking Scheduler validation notes · v0.2.0

[Overview](../README.md) · [User guide](guide.md) · [Architecture](architecture.md)

## Automated checks

The release suite passed **164 tests** on macOS with Python 3.13.1, Playwright 1.64.1 and pytest 9.1.1. Run it from the repository root in an activated virtual environment. The test suite needs a Git working tree for its ignore rules and local Chromium for browser tests.

```bash
python -m playwright install chromium
python -m pytest -q
```

| Area | Coverage |
| --- | --- |
| [Scheduling](../tests/test_scheduling.py) and [recurrence](../tests/test_recurring.py) | Time zone changes, invalid inputs, skip and stop behavior, restart and rollover |
| [Scheduler](../tests/test_scheduler.py) | Lock contention, missed runs, SQLite migration, notifications and interruption recovery |
| [Dashboard](../tests/test_dashboard.py) | Creating and canceling tasks, filter behavior, statistics, live timeline updates, duplicate checks and legacy history |
| [Login](../tests/test_login_errors.py) | Simulated Keychain, visible errors, manual challenges, session expiry and failed PIN protection |
| [Page interaction](../tests/test_parking_preparation.py) and [browser execution](../tests/test_browser_executor.py) | Zone and vehicle matching, active sessions, unknown dialogs, amount limits, stop conditions and untouched payment controls |

## Manual verification

| Scenario | Result |
| --- | --- |
| Schedule a simulation, wait for launchd and open History | Verified on a Mac, including a result dialog and Activity Log |
| Authenticate through Keychain and submit a zone during a no-fee period | Verified. The site returned **Payment Not Required** and the browser stopped. |
| Restore a signed-in session after closing Chromium | The live site returned to the welcome screen. Do not rely on session persistence. |
| Select a vehicle, set the duration and read the final total during paid hours | Covered by simulated pages. Live verification is pending. |
| Start parking or submit payment | Outside the scope of v0.2.0 |

## Reproduce the screenshots

```bash
python -m tools.capture_demo
```

The capture tool starts a separate loopback server on a temporary port with synthetic tasks, a fixed demo date and a disposable SQLite file. It renders the dashboard and one completed dry run using Chromium. Only [dashboard.png](images/dashboard.png) and [activity.png](images/activity.png) are designated for publication. Do not replace them with screenshots of your personal task history.
