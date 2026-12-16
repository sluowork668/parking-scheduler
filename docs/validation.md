# Parking Scheduler validation notes

[Overview](../README.md) · [User guide](guide.md) · [Architecture](architecture.md)

## Automated checks

The local suite passed **304 tests** on macOS with Python 3.13.1, Playwright 1.64.1 and pytest 9.1.1. Run it from the repository root in an activated virtual environment. The test suite needs a Git working tree for its ignore rules and local Chromium for browser tests.

```bash
python -m playwright install chromium
python -m pytest -q
```

| Area | Coverage |
| --- | --- |
| [Phone access](../tests/test_mobile.py) | Simulated Serve identity, rejected origins, disabled routes, virtual passkey registration and verification, cancellation, expiration, repeated submissions and one-time phone approvals |
| [Active Parking](../tests/test_payment_history.py) | Midnight rollover, expiry, unavailable data and unverified imports |
| [Analytics](../tests/test_analytics.py) | Import validation, deduplication, zone filters, date ranges and CSV round trips |
| [Scheduling](../tests/test_scheduling.py) and [recurrence](../tests/test_recurring.py) | Time zone changes, invalid inputs, skip and stop behavior, restart and rollover |
| [Scheduler](../tests/test_scheduler.py) | Lock contention, missed runs, SQLite migration, notifications and interruption recovery |
| [Dashboard](../tests/test_dashboard.py) | Creating and canceling tasks, filter behavior, statistics, live timeline updates, duplicate checks and legacy history |
| [Login](../tests/test_login_errors.py) | Simulated Keychain, visible errors, manual challenges, session expiry and failed PIN protection |
| [Page interaction](../tests/test_parking_preparation.py) and [browser execution](../tests/test_browser_executor.py) | Zone and vehicle matching, active sessions, unknown dialogs, amount limits, stop conditions and untouched payment controls |
| [Power management](../tests/test_power.py) | Manual timers, overlapping task requests, cancellation, restart and low battery alerts |
| [Dashboard service](../tests/test_dashboard_service.py) | LaunchAgent configuration, worker exit, process checks and installation rollback |

## Offline payment execution

Run `python -m tools.payment_demo` to reproduce the synthetic scenarios. The [payment simulation tests](../tests/test_payment_simulation.py) use a temporary SQLite log and offline Chromium.

| Scenario | Observed result |
| --- | --- |
| Matched approval, decline or failure | One simulated submission and the expected distinct outcome |
| Lost reply, missing receipt, inconsistent reference or amount, inactive approval | Unknown outcome without automatic resubmission |
| Restart following a lost reply or crash after submission | No further submission with the same attempt log |
| Quote change within the limit, missing limit or excess amount | No submission |
| Two processes claiming the same vehicle interval | Only one reservation succeeded |
| Write failure before or after submission | Blocked before submission or retained the original unknown result afterward |

These checks do not exercise real charges, saved cards or Passport receipts.

## Manual verification

| Scenario | Result |
| --- | --- |
| Schedule a simulation, wait for launchd and open History | Verified on a Mac, including a result dialog and Activity Log |
| Authenticate through Keychain and submit a zone during a no-fee period | Verified. The site returned **Payment Not Required** and the browser stopped. |
| Restore a signed-in session after closing Chromium | The live site returned to the welcome screen. Do not rely on session persistence. |
| Submit a zone and select a vehicle during paid hours | Verified in stages after updating registration reminder and nickname matching. The site showed a two-hour maximum and a quoted price. A subsequent scheduled run also selected the saved vehicle successfully. |
| Set the duration after choosing **Choose Stay** | Verified in a supervised run. The picker and summary both showed two hours. No fee or total was visible on this screen. A read-only check with a sample limit rejected the missing total. |
| Verify the confirmation quote | The supervised read-only inspector matched the zone, plate, state and 120-minute stay. The displayed fees added up to the total. The start time had already passed and no maximum was configured. A separate check detected a test limit one cent below the total. |
| Verify payment history or exclude duplicate charges | The local ledger records verified receipts once and blocks unresolved attempts. The scheduler checks local task overlaps. It cannot establish whether a separate device or transaction has already paid. |
| Submit the supervised payment and read the provider response | Verified once with a saved card. The active session, transaction reference, vehicle, zone, start, end and fees matched the quote. The receipt was reconciled manually. The [offline suite](../tests/test_pay_once.py) uses an intercepted fictional origin and disposable history files. |
| Parse a previously confirmed live session | Verified read-only against Passport. Replaying the same reference twice in a temporary ledger produced one receipt. |
| Scheduled Auto Pay with live credentials | One scheduled purchase succeeded while the Mac was locked. A parenthetical street description initially prevented receipt matching. A read-only check using the corrected parser verified the original transaction and fees. No additional payment was submitted. |

## iPhone validation

| Check | Observed result |
| --- | --- |
| Home Screen launch | The iPhone displayed the same car artwork as the Mac shortcut. |
| VPN On Demand | After manually disconnecting Tailscale on the iPhone, tapping the car icon reconnected it and opened the dashboard. Automatic disconnection on exit was not verified. |
| Mobile approval | A passkey-authorized one-time task appeared on the Mac. Canceling it on the Mac removed it from Upcoming on the phone after refresh. No payment was attempted. |

The next live check can wait for a genuine parking need. Verify the scheduled charge, receipt matching and a single ledger entry for a mobile-authorized task.

## Local background checks

The per-user dashboard LaunchAgent served the local dashboard without a Terminal window. After a controlled termination, launchd started a replacement process. The local status endpoint and launchd reported the same new process ID. A separate dry run agent remained installed. A fresh login and a live payment under the new service still need verification.

A disposable dry run started a macOS idle sleep assertion. The assertion remained active after the browser closed and ended when the task finished. Low battery alerts were tested with simulated readings.

## Receipt recovery

The [Auto Pay tests](../tests/test_auto_pay.py) cover parenthetical location names, conflicting zone numbers, a delayed receipt, an incorrect total and repeated synchronization. The delayed receipt scenario submits once. Automatic rechecking has been exercised offline. The live receipt was verified separately after the original task ended.

## Locked-screen verification

The macOS lock and unlock events bracketed the live scheduled run from task pickup through payment submission and the initial receipt check. This confirms operation during screen lock on this Mac while awake.

Run `python -m tools.locked_demo` on macOS and lock the screen when ready. This uses an isolated offline Chromium context, a fictional origin and a temporary database. The detected lock persisted through the complete simulated task, including receipt verification. It did not exercise the real Keychain, network, launch agent, or card. The Mac must stay awake.

## Reproduce the screenshots

```bash
python -m tools.capture_demo
```

The capture tool starts a separate loopback server on a temporary port with synthetic tasks, a fixed demo date and a disposable SQLite file. It renders the dashboard and one completed dry run using Chromium. Only [dashboard.png](images/dashboard.png) and [activity.png](images/activity.png) are designated for publication. Do not replace them with screenshots of your personal task history.
