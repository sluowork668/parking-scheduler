"""Local parking-task scheduling.

Tasks are saved in SQLite. On macOS, a launchd agent can dry-run each
task once its scheduled time has passed. The dry run writes a log only.
It does not open Passport, sign in, or pay.

Browser preparation is a separate opt-in on scheduler run. The launchd
agent does not use it, and it stops before payment.
"""
