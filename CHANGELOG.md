# Changelog

## Unreleased

- Added an iOS Home Screen icon matching the Mac desktop car icon for both Dashboard and Analytics.

## v0.5.0 — Mobile Remote Control & Passkey Authorization

Released December 15, 2026

- Added a receipt-based Active Parking countdown and phone navigation shortcuts.
- Added an optional private phone bridge with an explicit login allowlist. One-time Auto Pay can be authorized on the phone with a passkey. Setup and testing do not schedule a task.
- Added remote scheduling, cancellation, battery monitoring and Keep Mac Awake controls through Tailscale Serve.

All 304 offline tests passed. An iPhone successfully authorized a task that was canceled before execution. End-to-end payment execution from a mobile-authorized task is pending live validation.

## v0.4.0 — Parking Analytics & History Import

Released December 15, 2026

- Added one-click, read-only Passport history sync with Keychain fallback, pagination checks and a last successful sync timestamp.

- Added Parking Analytics with date filters, daily, weekly and monthly trends, a fee breakdown and searchable transactions by zone.
- Added local CSV preview, duplicate detection and export. Imported payments contribute to spending totals without changing checkout state.

## v0.3.0 — Automated Parking & Payment

Released December 14, 2026

- Added one-time Auto Pay with a macOS authorization dialog, a fee-inclusive spending limit and a local payment ledger. An unresolved attempt blocks another payment until reconciled.
- Added read-only receipt rechecks and support for directions in parentheses before a zone number. Reconciled tasks retain the initial verification result in their timeline.
- Added specific parking refusal and daily limit messages to the Activity Log and macOS alerts.
- Updated the dashboard with a three-column layout, service status, payment history, confirmed spending and Auto Pay outcomes. Recurring tasks remain dry runs.
- Added manual and task-based Keep Mac Awake controls, battery monitoring and low battery alerts.
- Added a per-user dashboard LaunchAgent with automatic restart, a local service status check and a [desktop icon](dashboard/parking-icon.svg).
- Updated the [setup guide](docs/guide.md), [architecture](docs/architecture.md), demo screenshots and [validation notes](docs/validation.md).
