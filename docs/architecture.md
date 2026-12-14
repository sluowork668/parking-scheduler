# Parking Scheduler architecture and execution flow

[Overview](../README.md) · [User guide](guide.md) · [Validation](validation.md)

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

**Local data boundaries.** The HTTP server binds to loopback and serves an allowlist of files. Mutations require the local origin and JSON. The server has no payment or credential endpoints. Other users or processes with access to this Mac may be able to read local task data. The dashboard is designed for one trusted desktop.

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
