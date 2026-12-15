# Parking Scheduler roadmap

[Overview](../README.md) · [Architecture](architecture.md)

These are proposals for future releases. The dashboard defaults to Auto Pay when available. The CLI defaults to Dry Run. One-time Auto Pay requires explicit authorization at creation. Recurring tasks remain simulations.

## Product priorities

### 1. Parking expense analysis

Answer two questions first. How much did I spend this month? Which parking zones accounted for it?

- Show monthly net spending and a breakdown by zone name and number. Let users drill down to individual transactions.
- Start with confirmed receipts or imported payment history. Record currency, date, fees, refunds and a transaction identifier to prevent double counting.
- Exclude simulations, quotes, maximum charge limits and failed attempts. Show which dates the available records cover.

### 2. Mobile remote control

- Start with a phone view of upcoming tasks, results and the last time the scheduler checked in. Show when the Mac is unavailable.
- Add authenticated actions to create, cancel or skip tasks. Confirm that the scheduler received a change before showing it as applied.
- Keep the desktop API private. Evaluate a secure remote connection or a separate authenticated service. A phone interface alone cannot run tasks while the Mac is off.
- If execution must continue independently of the Mac, evaluate an always-on host or a managed scheduler and worker. Plan credential storage and duplicate prevention before moving execution.

## Other ideas

Consider vehicle profiles, live task updates, calendar views, advanced settings and multi-user support as demand grows.

## Technology options

Keep the current stack until a specific requirement justifies a change.

| Area | Current approach | When to reconsider |
| --- | --- | --- |
| Frontend | HTML, CSS and vanilla JavaScript | Evaluate React and TypeScript for shared mobile and desktop components. Consider Next.js for a hosted web app and Tailwind CSS for shared styles. |
| API | Python standard library HTTP server | Evaluate FastAPI for typed request validation and a documented API for multiple clients. |
| Storage | SQLite | Consider PostgreSQL for concurrent writers across multiple machines or users. |
| Scheduling | macOS launchd | Evaluate a managed scheduler or Celery with a broker and workers for remote execution. |
| Quality | Pytest and Playwright | Consider Vitest for frontend logic and GitHub Actions for automated checks. |
