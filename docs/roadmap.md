# Parking Scheduler roadmap

[Overview](../README.md) · [Architecture](architecture.md)

The desktop defaults to Auto Pay when available. The phone and CLI default to Dry Run. One-time Auto Pay requires explicit authorization at creation. Recurring tasks remain simulations.

## Product priorities

### 1. Parking expense analysis

Phase 1 includes [local analytics](guide.md#parking-analytics), date filters, zone details, fee breakdowns and CSV import and export. Phase 2 is deferred. Revisit monthly budgets, 80% and 100% alerts, personalized spending insights, annual reports, vehicle breakdowns, refunds, discounts and net spending. Keep original receipts separate from adjustments.

### 2. Mobile remote control

[iPhone testing](validation.md#iphone-validation) confirmed on-demand connection, mobile authorization and cross-device cancellation. When development resumes, prioritize these checks.

- Verify a mobile-authorized payment and automatic receipt matching during a real parking session.
- Test recovery after switching networks or losing connectivity during submission. Check saved tasks before retrying.
- Investigate whether iOS Shortcuts can detect closing the Home Screen web app and optionally disconnect Tailscale. Check for other active connections and unfinished requests before considering automation.

### 3. Everyday use

Active Parking now estimates remaining time from saved receipts. Follow up with task editing, expiry reminders, a calendar and suggestions based on past visits.

## Future availability options

Both options are proposals. Today the Mac must be awake to receive a task and execute it. Keep Mac Awake prevents idle sleep after the Mac receives a request.

### Remote Wake

Explore waking a sleeping Mac from the phone before scheduling. Test hardware support, power source, network conditions and whether a trusted always-on device on the local network is required. Show the Mac's connection status and confirm the dashboard has saved the task before reporting success. Treat shutdown as a separate case.

### Cloud Deployment

Evaluate a hosted dashboard, persistent task store and scheduled worker so the phone can create tasks and the worker can execute them while the Mac sleeps or is powered off. Assess hosting costs, browser and sign-in compatibility, secure credential storage and passkey enrollment. Keep one authoritative executor per task, enforce payment limits and prevent duplicate charges across retries and migration. Test with dry runs before enabling live checkout.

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
