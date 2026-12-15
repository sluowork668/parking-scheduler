# Changelog

## v0.3.0 — Automated Parking & Payment

Released December 14, 2026

- Added one-time Auto Pay with a macOS authorization dialog, a fee-inclusive spending limit and a local payment ledger. An unresolved attempt blocks another payment until reconciled.
- Added read-only receipt rechecks and support for directions in parentheses before a zone number. Reconciled tasks retain the initial verification result in their timeline.
- Added specific parking refusal and daily limit messages to the Activity Log and macOS alerts.
- Updated the dashboard with a three-column layout, service status, payment history, confirmed spending and Auto Pay outcomes. Recurring tasks remain dry runs.
- Added manual and task-based Keep Mac Awake controls, battery monitoring and low battery alerts.
- Added a per-user dashboard LaunchAgent with automatic restart, a local service status check and a [desktop icon](dashboard/parking-icon.svg).
- Updated the [setup guide](docs/guide.md), [architecture](docs/architecture.md), demo screenshots and [validation notes](docs/validation.md).
