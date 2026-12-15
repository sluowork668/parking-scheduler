# Parking Scheduler architecture and execution flow

[Overview](../README.md) · [User guide](guide.md) · [Validation](validation.md)

## Missed tasks

The [system overview](../README.md#architecture) shows two independent processes sharing SQLite. The dashboard binds to this Mac only. The optional per-user launch agent uses `StartCalendarInterval` for minute checks and `RunAtLoad` for startup at login.

Suppose a task is due at 8:00 AM and the Mac sleeps until 8:30 AM.

| Mode | What happens at 8:30 AM |
| --- | --- |
| Scheduled simulation | The next scheduler pass records a late dry run. A recurring series advances to its next future date. |
| One-time browser preparation | The launch agent never runs this mode. If explicitly invoked at 8:30, the browser executor is over its 15-minute limit. The scheduler records `EXPIRED` without opening Passport. |

If the Mac is off, the next login loads the installed agent and it checks SQLite for pending work. A locked screen is fine while the computer stays awake and the user remains logged in. Simulations work offline. Interacting with Passport requires internet access.

## A scheduler pass

```mermaid
flowchart TD
    Start["Manual command or launchd"] --> Lock{"Database lock available?"}
    Lock -->|No| Exit["Exit without touching tasks"]
    Lock -->|Yes| Recovery["Mark interrupted runs failed"]
    Recovery --> Claim{"Claim a due task"}
    Claim -->|None left| Release["Release lock and send result alerts"]
    Claim -->|Recurring| Next["Save next occurrence in the same transaction"]
    Next --> Dry["Simulate locally"]
    Claim -->|One-time| Mode{"Execution mode"}
    Mode -->|Default| Dry
    Mode -->|Browser| Guard{"On time and no overlap?"}
    Guard -->|No| Failed["Record failure"]
    Guard -->|Yes| Site["Check sign-in and current parking state"]
    Site --> Zone["Submit and verify zone"]
    Zone -->|No payment required| Free["Record current no-fee notice"]
    Zone -->|Selection available| Select["Match vehicle and set duration"]
    Select --> Check{"Details and configured limit verified?"}
    Check -->|Yes| Prepared["Stop before payment"]
    Check -->|No| Failed
    Site -->|Cannot proceed| Failed
    Zone -->|Unknown response| Failed
    Dry --> Save["Store outcome in SQLite"]
    Free --> Save
    Prepared --> Save
    Failed --> Save
    Save --> Claim
```

## Why the scheduler works this way

**One pending occurrence per series.** The store creates the next occurrence while it claims the current one or skips a date. A crash cannot leave a committed claim without its successor. On wake, one overdue simulation runs and the next occurrence is computed in the future. The scheduler does not replay every missed day.

**Wall-clock recurrence.** The model stores UTC instants and an IANA time zone. A Saturday 8 AM rule advances in local calendar days, so the local time remains 8 AM when the UTC offset changes. A missing hour is skipped on subsequent runs. A repeated hour runs once.

**Separate scheduling and execution.** The scheduler hands a claimed task to one executor. The installed launch agent always uses the dry run executor. Browser mode skips recurring tasks and rejects a task more than 15 minutes late. Its overlap check only sees earlier browser tasks in the same database.

**Results before notifications.** Intermediate events use a task-scoped recorder and fixed English labels. The UI combines those records with lifecycle timestamps. All result dialogs run after the scheduler releases its lock. An unavailable notification service cannot trigger a second execution.

**Dashboard lifecycle.** The [dashboard LaunchAgent](../dashboard/service.py) starts the loopback server in the current macOS login session. The server owns the Auto Pay worker and Keep Awake process. An unexpected worker exit stops the background server so launchd can restart it. The dry run agent remains independent. The desktop web shortcut opens the local URL without starting a second worker.

**Local data boundaries.** The HTTP server binds to loopback and serves an allowlist of files. Mutations require the local origin and JSON. The server exposes payment history and supports validated reporting imports. It has no payment submission or credential endpoints. Other users or processes with access to this Mac may be able to read local task data. The dashboard is designed for one trusted desktop.

## Offline payment simulation

The [demo](../tools/payment_demo.py) supplies a fixed clock, synthetic vehicle token and isolated HTML fixture. The [simulation](../scheduling/payment_simulation.py) shares the [read-only quote inspector](../payment_review.py) with the interactive CLI. Neither the scheduler nor the dashboard invokes the demo.

1. Validate the scheduled minute, one-time task, vehicle, zone, duration, itemized fees and limit.
2. Under a SQLite write lock, reject duplicate task IDs and overlapping time intervals for the same vehicle token. Commit an `unknown` record before any simulated submission.
3. Recheck the quote. Stop if the fee breakdown changes, even when the new total stays below the limit.
4. Submit once to the fixture. Require matching reference and cents plus an explicit outcome. An approval also needs an active simulated session.
5. Save the result. If the process exits or the final write fails, the original `unknown` record still blocks replay in that database.

The log stores no card information, raw page text or license plates. Protection is local to one database. A real payment integration would also need a reliable way to reconcile unknown results with provider records.

## Dashboard Auto Pay

The local dashboard starts a separate worker. Only a new, one-time task with a positive cap and explicit macOS or phone passkey authorization receives a binding to its ID, zone, vehicle, time, duration and cap. The binding detects edits within the trusted local store. It cannot protect against someone with write access to the code or database. The worker and the launch agent use the same file lock and claim disjoint sets of tasks. A simulated clock cannot authorize a payment.

The worker selects the requested duration through Choose Stay and requires one saved card. Both checkout paths pin the current confirmation, reserve the attempt and recheck the quote. The [receipt reader](../payment_receipt.py) checks the Passport origin, active session, transaction number, vehicle, zone, timestamps and itemized fees. It ignores payment method rows. An exact replay is idempotent. An ambiguous result remains unresolved.

## Supervised checkout

The interactive [single-payment command](../tools/pay_once.py) is separate from scheduler execution. A fresh confirmation on the configured HTTPS origin is bound to the original dialog, selected vehicle, zone, duration, fee breakdown and current minute. The browser checks for changes immediately before dispatching a single Yes click. No direct payment submission endpoint is exposed over HTTP.

Before dispatch, a SQLite write transaction stores an unresolved attempt. A crash, lost reply or uncertain outcome never initiates a retry. A definitive pre-dispatch mismatch is recorded as blocked. The [local reconciliation command](../tools/reconcile_payment.py) records an operator-verified receipt and resolves the attempt in one transaction. It never calls Passport. The local ledger allows only one unresolved payment at a time.

## History sync

```mermaid
flowchart LR
    Analytics -->|Local POST| Reader[Read Parker History]
    Reader -->|Selected columns| Validation[Validate all pages and fees]
    CSV --> Validation
    Validation -->|Atomic merge| Imported[(Imported receipts)]
    Imported --> Unique[Unique transactions]
    Local[(Verified receipts)] --> Unique
    Unique --> Analytics
```

[Sync Passport](../dashboard/passport_sync.py) does not enter checkout. Only one sync runs at a time. A successful sync retains hashed transaction identifiers for coverage checks. Local receipts take precedence over matching imports. The sync timestamp, coverage and imported records commit together.

## Payment history

The dashboard reads a separate local SQLite file through `GET /api/payment-history`. Simulation metadata and the original attempt reservation commit together. The dashboard reads the current attempt outcome directly, so a crash cannot turn an unknown outcome into a successful payment. An explicit demo save uses a separate fixture vehicle token for each independent scenario.

Only the confirmed receipt table contributes to spending. Receipt references and task IDs are unique. Replaying an identical receipt is harmless and conflicting amounts are rejected. The internal receipt writer requires prior verification by a trusted caller. A verified active-session receipt is recorded automatically. Manual reconciliation is a fallback. The response excludes receipt identifiers, license plates, vehicle tokens and raw payment data.

## Source map

| Files | Responsibility |
| --- | --- |
| [main.py](../main.py) and [CLI](../scheduling/cli.py) | Startup and command routing |
| [Dashboard](../dashboard/) | Local HTTP endpoints, task form, statistics and timeline |
| [Model](../scheduling/model.py) and [store](../scheduling/store.py) | Input validation, time zones, recurrence and SQLite transactions |
| [Runner](../scheduling/runner.py) and [executors](../scheduling/executor.py) | Locking, recovery, execution and result logging |
| [launchd](../scheduling/launchd.py) and [notifications](../scheduling/notifications.py) | Optional macOS integration |
| [Activity](../scheduling/activity.py) | Event labels, task context and timeline generation |
| [Passport](../passport.py), [login](../login.py) and [session recovery](../session_login.py) | Browser profile, sign-in detection and Keychain fallback |
| [Parking](../parking.py) and [browser executor](../browser_executor.py) | Page recognition, selection and prepayment checks |
| [Tests](../tests/) | Offline unit, integration and browser tests |

## Optional phone bridge

The desktop listener retains its loopback host and HTTP origin checks. A separate loopback listener on port 8766 starts only with a private configuration file. It checks the exact HTTPS host, [Tailscale Serve identity](https://tailscale.com/kb/1312/serve), method, endpoint and write origin before sharing the desktop task store and power manager. The proxy must strip client-supplied identity headers. Local processes are trusted, as on the desktop. The login allowlist identifies one user and can include several of that user's devices. Use tailnet access rules for device restrictions. Remote approval uses the same spending limits and execution checks. Mobile access cannot run the scheduler while the Mac is asleep.

The bridge pins one WebAuthn public credential to the exact HTTPS origin and allowed login in a private SQLite database. First enrollment trusts the allowed Serve account and local processes on the Mac. A synced passkey can also be available on other devices. Enrollment and test challenges carry no payable task. Each payment review stores the validated task in memory under a fresh challenge for two minutes. The server consumes it once, verifies the signature, origin, relying party and user verification, then checks worker availability and unresolved attempts again. The final request cannot change payment terms. The desktop keeps its native dialog.
