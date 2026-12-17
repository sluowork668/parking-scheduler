# Parking Scheduler roadmap

[Overview](../README.md) · [Architecture](architecture.md)

The desktop defaults to Auto Pay when available. The phone and CLI default to Dry Run. One-time Auto Pay requires explicit authorization at creation. Recurring tasks remain simulations.

## Product priorities

### Proposed next phase — Multi-platform parking

The first milestone targets four parking services in one dashboard. Passport Parking is the only integration available today. The proposed order for the next three integrations is based on what each needs us to verify.

| Parking service | Status | First step |
| --- | --- | --- |
| [Passport Parking](https://park.passportparking.com/) | Supported | Use the existing workflow as the reference and preserve saved tasks, approvals and receipt history. |
| [ParkBoston](https://www.boston.gov/departments/parking-clerk/parkboston) | First planned integration | Compare the city's Passport-powered checkout and Parker History with the existing integration. Check whether the two services share receipts. |
| [ParkMobile](https://support.parkmobile.io/hc/en-us/articles/36854907118747-FREQUENTLY-ASKED-QUESTIONS) | Second planned integration | Test the mobile web flow for zone selection, duration rules, saved vehicles, payment confirmation and receipts. |
| [PayByPhone](https://www.paybyphone.com/drivers/how-it-works) | Third planned integration | Map location numbers to parking sessions and check when checkout requires a card security code. Require user interaction when needed. |

#### Shared workflow

Let users choose a parking service when scheduling a stay. Reuse scheduling, phone authorization, Keep Awake, activity logs and spending reports. Keep existing tasks tied to Passport Parking. Show the selected service in the review screen and bind it to the payment authorization so a task cannot switch providers after approval.

- Check each provider's automation terms, supported APIs, web checkout and sign-in requirements. Track history import, price lookup and unattended payment as separate capabilities.
- Use a provider adapter for authentication, zone and vehicle selection, duration rules, fees, checkout and receipt verification. Stop for interactive verification or an uncertain payment outcome.
- Start with read-only history and quote checks. Test for overlapping zone numbers and duplicate receipts across branded services before combining spending reports. Verify spending limits and duplicate payment protection before enabling Auto Pay.

## Other product priorities

### Parking expense analysis

Phase 1 includes [local analytics](guide.md#parking-analytics), date filters, zone details, fee breakdowns and CSV import and export. Phase 2 is deferred. Revisit monthly budgets, 80% and 100% alerts, personalized spending insights, annual reports, vehicle breakdowns, refunds, discounts and net spending. Keep original receipts separate from adjustments.

### Mobile remote control

[iPhone testing](validation.md#iphone-validation) confirmed on-demand connection, mobile authorization and cross-device cancellation. Remaining checks include the following.

- Verify a mobile-authorized payment and automatic receipt matching during a real parking session.
- Test recovery after switching networks or losing connectivity during submission. Check saved tasks before retrying.
- Investigate whether iOS Shortcuts can detect closing the Home Screen web app and optionally disconnect Tailscale. Check for other active connections and unfinished requests before considering automation.

### Everyday use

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
