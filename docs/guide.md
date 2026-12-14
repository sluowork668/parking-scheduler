# Parking Scheduler user guide

**Automated Parking Scheduling and Payment Agent**

[Overview](../README.md) · [Architecture](architecture.md) · [Validation](validation.md)

## Setup

Use macOS and Python 3.11 or newer. Run the commands in the project directory. No account or credentials are needed for dry runs.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python main.py --help
python main.py dashboard
```

In a new terminal, run `source .venv/bin/activate` again. The browser executor and offline browser tests also require `python -m playwright install chromium`.

## Local dashboard

After setup, double-click **Parking Scheduler.command** in Finder or run `.venv/bin/python main.py dashboard` in the project directory. The default browser opens [Parking Scheduler](http://127.0.0.1:8765/). Keep the launcher window open while using the dashboard. Control-C stops the web server without removing tasks or changing the launch agent.

1. Enter the parking zone and vehicle label. Suggestions come from previous tasks on this Mac and can include test vehicles.
2. Choose a future date and start time in Eastern time. Select a preset duration or enter a custom number of minutes.
3. Click **Schedule dry run** to save the task in the same SQLite database used by the CLI. The installed launch agent runs simulations while the Mac is awake and the user is logged in. The dashboard does not install or start the scheduler.
4. Open a task to read its result, cancel a pending task or copy the zone, vehicle and duration with **Use again**. Check the date and time before saving another task. The list refreshes every 15 seconds while visible.

The dashboard listens only on the loopback interface. It displays saved vehicle labels and task details to users of this Mac. It never requests credentials, opens Passport, starts parking or pays.

### Payment Safety

Open **New task → Payment Safety** to set an optional **Maximum charge (USD)** for each occurrence, including fees. The dashboard stores the limit in cents. **Use again** and recurring tasks carry it over. Dry runs never fetch prices. The CLI also accepts `--max-charge 12.50` for task creation and standalone browser preparation.

- The dashboard and CLI reject a second pending or running task for the same vehicle and start time. Before opening a browser, the scheduler also checks earlier browser runs for overlapping times. These checks compare normalized vehicle labels within one SQLite database. They cannot detect bookings made elsewhere.
- Browser preparation stops on an active parking session or unexpected payment screen. It checks the zone before selecting one matching vehicle, then validates the duration and any recognized zone or vehicle labels on the duration screen.
- With a limit, the browser requires a single explicitly labeled, positive dollar total on the duration screen. A convenience fee alone is insufficient. Missing, conflicting, unreadable or over-limit totals stop preparation. Without a limit, preparation can finish but the charge remains unverified.
- Preparation ends automatically after the checks. No review action is required. Payments are disabled, and existing tasks do not authorize charges.

The live site may show a total only on a later screen. The agent will not click through to find it. A **Payment Not Required** notice ends preparation before any price check.

### Activity Log

Open an entry in **Upcoming** or **History** to see its timeline under **Task details**. While a pending or running task is open, the dashboard checks for updates every three seconds. Times use the task's time zone. Hover over a timestamp to see the full date.

The timeline combines saved task timestamps with individual events in SQLite. Each occurrence of a recurring task has its own history. Skipping a date and stopping a series are separate events. Older tasks show only the information already available. A missing cancellation time appears as **Time unavailable**.

Dry runs record simulation only. Browser preparation records the steps reached, such as sign-in confirmation, zone submission, vehicle selection and duration verification. An error or a no-payment notice ends the flow. Completion does not confirm a parking purchase. Event labels come from a fixed list and exclude credentials, vehicle labels and raw page content.

### Dashboard statistics

The four totals cover all saved tasks, regardless of the selected list filter. They refresh with the task list. Each saved occurrence of a recurring task counts separately.

- **Total Tasks** includes canceled tasks.
- **Completed** counts successful executions across all modes. This does not confirm a parking purchase.
- **Dry Run Success Rate** divides successful dry runs by successful plus failed dry runs. A dash means no dry run has finished yet. Hover over the percentage to see the counts.
- **Upcoming** counts pending tasks. A task in progress remains visible in the Upcoming list until it finishes, but no longer counts as pending.

### Recurring dry runs

In **New task**, choose **Repeat**. **Never** keeps the task one-time. Choose **Every day**, **Every weekday** (Monday through Friday), **Every week** on the selected date's weekday, **Every Saturday**, or **Custom** for any combination of weekdays. The date is the earliest possible start. Check the next three dates before saving.

For example, set the start time to **08:00 AM**, select **Every Saturday**, and click **Schedule dry run**. The first Saturday on or after the selected date must still be in the future. Recurring tasks are limited to simulation, even when the browser executor runs manually.

**Upcoming** shows the next occurrence of each series. Open it and confirm **Skip once** to advance one date or **Stop series** to cancel all remaining runs. **History** retains completed, failed and canceled occurrences. **Use again** copies task details into a one-time form. From the CLI, `task cancel TASK_ID` skips one occurrence and `task cancel TASK_ID --series` stops the series.

Each time the scheduler claims a recurring task, it saves the next occurrence in the same transaction. A failed run does not stop the series. After downtime the scheduler processes the outstanding dry run once and skips any additional missed dates. Eastern wall-clock time stays fixed across daylight saving changes. For subsequent runs the scheduler skips nonexistent times and uses the first occurrence of a repeated hour.

## Command-line simulation

This example uses a disposable database and a simulated clock. In June, 18:00 in New York is 22:00 UTC. Choose a future date if the example date has passed. Keep the task date and simulated clock aligned.

```bash
DEMO_DB="$(mktemp -d)/demo.sqlite"
python main.py task create --db "$DEMO_DB" --zone 4102 --vehicle "Blue Sedan" --minutes 60 --at "2030-06-15 18:00" --yes
python main.py scheduler run --db "$DEMO_DB" --now "2030-06-15T22:05:00+00:00"
python main.py task list --db "$DEMO_DB"
python main.py scheduler run --db "$DEMO_DB" --now "2030-06-15T22:05:00+00:00"
```

The first pass records a successful simulation five minutes late. The second prints `No due tasks.` A simulated clock can consume pending tasks, so always give `--now` an isolated database.

Omit `--db` to work with the dashboard database. Use `python main.py task list` to find an ID and replace `TASK_ID` below.

```bash
python main.py task show TASK_ID
python main.py task cancel TASK_ID
```

Only pending tasks can be canceled. For CLI creation, `--timezone` takes an IANA zone. If a local time occurs twice, specify `--fold first` or `--fold second`.

## Background scheduling

### Install the launch agent

The dashboard works independently of the background scheduler. To schedule simulations while logged in on this Mac, inspect the configuration and install the per-user agent.

```bash
python main.py scheduler print-plist
python main.py scheduler install
python main.py scheduler status
```

The installer asks for confirmation. Pass `--yes` to accept the summary without a prompt. The agent uses the Python interpreter in `.venv` when present. It runs approximately once a minute while the Mac is awake, at login and after wake. It cannot wake the Mac or run while powered off. The job always uses `data/tasks.sqlite` and the dry run executor.

To stop background checks, run `python main.py scheduler uninstall`. This keeps saved tasks. If you move the project, reinstall the agent so its paths are current.

### Keep Mac awake temporarily

Start this command in Terminal **before** leaving the Mac idle. This example prevents idle system sleep for two hours on battery or external power while allowing the screen to lock and turn off.

```bash
caffeinate -i -t 7200
```

The timeout is in seconds from launch. Use `28800` for eight hours. Allow time for the task to finish. Keep the command running in its Terminal window. Press Control-C there to end it early. Without `-t`, the request lasts until the process exits.

Keep the lid open and stay logged in to macOS. This command cannot wake a sleeping Mac, prevent shutdown or guarantee battery life. For longer runs, connect power and check **System Settings → Battery → Options → Prevent automatic sleeping on power adapter when the display is off**. The display timers under **Lock Screen** control screen inactivity separately.

### Task result alerts on this Mac

By default, `scheduler run` shows a Parking Scheduler dialog in English for each newly saved result in `data/tasks.sqlite`, including runs started by launchd. It displays the zone and scheduled local time. Vehicle labels, account details and raw error text stay out of the dialog. Click **OK** or wait 15 seconds to dismiss it.

The dialog distinguishes a dry run, preparation without payment, a current no-payment notice, and failures such as expired tasks or a required sign-in. None of these results confirms a parking purchase. The scheduler completes the batch and releases its lock before showing dialogs. Empty passes are silent. Delivery is best effort. A notification failure never triggers another parking attempt. Check `task show` if you missed a result.

Use `--no-notify` to silence a pass or `--notify` to enable alerts for a temporary database. Add `--notification-style banner` to request a macOS banner instead. Banner visibility depends on macOS settings. These alerts are local to the Mac.

### Troubleshooting

- `scheduler status` says the agent is not loaded. Install it again from Terminal while you are logged in. `gui` launch agents do not load at the login window before anyone logs in.
- A task is still `pending` after its time. The Mac may have been asleep, off, or you were logged out. Wake it and log in, then either wait one minute or run `python main.py scheduler run` once. The log's actual time will be later than the scheduled time.
- `scheduler run` prints `Scheduler is already running.` Another pass holds the lock. Wait for it to finish. A pass that died releases the lock automatically.
- A task is `failed` and the note says it was not run again. The previous pass stopped in the middle. It will not retry. Cancel is only for tasks that are still `pending`.
- `Could not load the scheduler` includes the `launchctl` error. Read it, run `scheduler print-plist`, and install again. The plist file may already have been written.
- Nothing is added to the log while the Mac is asleep or powered off. That is launchd's behavior, not a stuck task.
- Do not point the installed agent at a database outside this project. It uses `data/tasks.sqlite` only.

## Live browser options

Install Chromium and check the account in a normal browser first. These commands contact the real site. They do not start parking.

```bash
python -m playwright install chromium
python passport.py
```

The first command installs Chromium. The second opens the saved profile for manual login. Press Enter in Terminal to close the window. To replace credentials, run `python login.py setup` interactively. It requests the phone number and PIN privately. Never put them in configuration files or command arguments.

### Login and session recovery

Manual sign-in worked, but closing Chromium and reopening the same profile returned to the welcome screen. Passport previously limited failed attempts. A reset can leave the saved PIN out of date. Confirm or replace it locally with `python login.py setup` before enabling PIN submission. Setup clears the cached session and resets the pause on PIN attempts.

- `python login.py restore` checks the profile and tries a saved session without requesting the phone number or PIN. If you sign in manually in this window, press Enter on the signed-in screen to save eligible session cookies.
- `python login.py` and `python parking.py` check the profile first, then try session recovery. Only a recognized signed-out page can trigger one Keychain sign-in. Verification, CAPTCHA, visible login errors and unknown pages stop the flow.
- Browser tasks require `--executor browser --allow-browser --allow-profile --auto-login` to use this sequence. The installed launchd job remains a dry run.

The app caches secure Passport session cookies in the macOS Keychain under `parking-agent / passport-browser-session`. It consumes the snapshot before use and ignores snapshots aged 12 hours or more. Passport can invalidate a session earlier. No session values appear in logs. An unconfirmed PIN attempt leaves a local marker at `data/login-paused` so later tasks cannot keep trying. Verify the credentials and run setup again to resume.

## Browser preparation

Browser preparation is off by default. `scheduler run` without `--executor browser` is still a dry run, including when `--allow-browser` is passed by itself. The launchd agent does not pass `--executor browser`, so installing it cannot open Passport.

A browser run claims due tasks in the database you name, opens Passport, and reuses the existing preparation flow: zone, saved vehicle, and duration. It then reads the duration screen. Success stays in the existing status `succeeded`. When the duration is set and verified, the note starts with `PREPARED`, and the log says `Result: prepared, not purchased`. `task show` prints that note. Status `succeeded` means the executor finished. It does not mean Passport confirmed a parking session.

If Passport shows a single **Payment Not Required** dialog on the zone entry screen after the task submits its zone, the browser run finishes with status `succeeded` and the note `PAYMENT_NOT_REQUIRED: Passport says no payment is required right now. No parking session was started.`. The agent leaves the dialog untouched and does not retry the task. This message only describes the current payment requirement. It does not confirm that parking is permitted or that the full requested duration is free. The agent does not infer free hours from the clock.

`python parking.py` still treats the length-of-stay screen as a safe stop: it prints the choices and does not click them. The browser executor reports `PAYMENT_BOUNDARY`, because the duration was not set and a shortcut can move toward payment. `PREPARED` is used when the duration picker shows the requested minutes and the payment controls were not used.

The run stops without a purchase when:

- The page is signed out or asks for a code. The result is `AUTH_REQUIRED`. Without `--auto-login`, no PIN is typed and the Keychain is not read.
- The zone or vehicle is not on the page.
- The duration, zone, vehicle or amount conflicts with the task. A configured maximum requires an explicit total within the limit.
- The page layout is not one this project recognizes.
- The next control could start payment. Length-of-stay shortcuts, Start Parking, Pay, Purchase, and the duration picker's Next button are not clicked.
- The browser itself fails. The stored note does not include the page address, cookies, or the raw error text.

The saved Chromium profile in `.browser-profile/` is not opened unless you also pass `--allow-profile`. Leave that flag off unless you have decided to reuse the existing sign-in. The flag still does not type a password.

A browser task that is more than 15 minutes late is marked `failed` with `EXPIRED` and the browser is not opened. It is not retried. Fifteen minutes allows a manual start that is a little late. A longer delay, such as after the Mac was asleep or off, must not open Passport unexpectedly. The dry run does not use this limit: a late dry run is still logged once, as before.

The limit is `MAX_BROWSER_LATENESS` in `browser_executor.py`. The scheduler reads it from the executor. There is no command flag for it, so the launchd agent cannot widen the window. A later change can edit that constant, or give another executor its own `max_lateness`, without changing the task statuses.

Browser preparation will not use `data/tasks.sqlite` unless you pass `--allow-saved-tasks`. Point `--db` at a temporary file so a test cannot claim tasks you saved for later.

### Prepare one task in an isolated database

The following example opens a new browser without the saved profile. Replace the vehicle label with an exact match. Without a signed-in session, expect `AUTH_REQUIRED`.

```bash
BROWSER_DB="$(mktemp -d)/browser.sqlite"
python main.py task create --db "$BROWSER_DB" --zone 4102 --vehicle "Blue Sedan" --minutes 60 --at "2030-06-15 18:00" --max-charge 8.00 --yes
python main.py scheduler run --db "$BROWSER_DB" --executor browser --allow-browser --now "2030-06-15T22:05:00+00:00"
```

The clock override changes the local scheduler only. Passport uses the actual time. To reuse the project profile, add `--allow-profile`. To permit Keychain login, also add `--auto-login`. Failed tasks are final. Prepare a new task only after resolving the issue.

For interactive preparation outside the scheduler, `python parking.py --vehicle "Blue Sedan" --zone 4102 --minutes 60 --max-charge 8.00` may sign in with the Keychain. It runs immediately and does not use the task database or its overlap checks. Legacy `--date` and `--payment-time` arguments do not schedule execution.

## Local files and privacy

The original Keychain service and launchd label are retained so existing credentials and installed schedules continue to work after the rename.

| Location | Contents |
| --- | --- |
| `data/tasks.sqlite` | Task details, vehicle labels, results and activity events |
| `data/scheduler.log`, `data/scheduler.err.log` | Background output and errors |
| `data/login-paused` | Marker that prevents repeated PIN attempts |
| `.browser-profile/` | Persistent Chromium profile |
| `~/Library/LaunchAgents/com.parking-agent.scheduler.plist` | Optional launch agent with local paths |

Git ignores the local data directory and browser profile. Text logs mask labels containing digits but may show nicknames, task times and zone numbers. Keep local databases, logs and screenshots private. Use the [synthetic capture tool](validation.md#reproduce-the-screenshots) for project images.
