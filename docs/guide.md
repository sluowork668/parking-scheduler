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

Open [Parking Scheduler](http://127.0.0.1:8765/) in your browser. With the [background service](#dashboard-background-service) installed, you can close Terminal and use a bookmark or desktop Internet location shortcut. The header shows **Background service** when connected to that service.

For foreground use, double-click **Parking Scheduler.command** in the project folder or run `.venv/bin/python main.py dashboard`. If this starts a foreground server, keep its launcher open. Control-C stops that server. If a dashboard is already running, the command opens it instead of starting another copy.

1. Enter the parking zone and vehicle label. Suggestions come from previous tasks on this Mac and can include test vehicles.
2. Choose a future date and start time in Eastern time. Select a preset duration or enter a custom number of minutes.
3. For a simulation, choose **Payment Mode → Dry Run** and click **Schedule dry run** to save the task in the same SQLite database used by the CLI. The installed launch agent runs simulations while the Mac is awake and the user is logged in. The launch agent handles only dry runs.
4. Open a task to read its result, cancel a pending task or copy the zone, vehicle and duration with **Use again**. Check the date and time before saving another task. The list refreshes every 15 seconds while visible.

The dashboard listens only on the loopback interface. It displays saved vehicle labels and task details to users of this Mac. The form never requests a card number, PIN or verification code.

### One-time Auto Pay

**Auto Pay can charge real money.** The desktop defaults to Auto Pay when the local worker is available. Phones open in Dry Run. Only use Auto Pay for a real parking need when the vehicle, zone and posted restrictions are correct. A supervised live payment succeeded. A [scheduled checkout](validation.md) also succeeded while the Mac was locked.

1. Keep the dashboard server running, stay logged in to macOS and keep the Mac awake and online. Close any project Chromium window using the saved profile. Use a unique Passport vehicle nickname and exactly one saved card. The worker uses the single saved card available at execution time.
2. Enter the task and select **Auto Pay**. This resets Repeat to Never. Enter a positive USD maximum including all fees. Select **Review Auto Pay task**.
3. For [phone approval](#phone-auto-pay), follow the passkey instructions below. On desktop, review the macOS dialog. **Authorize once** permits a single real checkout for that task. Cancel or timeout saves nothing. No action is needed at execution. Cancel a pending task in Upcoming to withdraw approval. **Use again** always returns to Dry run.
4. The server checks every five seconds. The browser tab can close. In background mode, the worker runs independently of Terminal. An approved task more than two minutes late cannot pay. The worker refuses unexpected screens, missing or multiple cards, unsupported durations, mismatched totals and unresolved prior attempts. It does not change a requested duration to match a different available option.
5. Check Payment History and Passport. **Paid** requires a matching active session and transaction number. **Unknown** blocks automatic resubmission. Check the provider before using the reconciliation command below. Another phone, account or database is outside the duplicate guard.

Recurring tasks and the installed launch agent remain dry runs. Changing the form does not authorize any previous task. The dashboard worker uses the actual system time and cannot be triggered through a simulated scheduler clock.

### Payment History

On desktop, **Payment History** sits to the right of **Tasks**. Narrower windows place it below the task list. **Payments** shows local checkout attempts, confirmed receipts and imported history. **Total paid** sums unique paid sessions in USD. Quotes, charge limits, task dry runs and simulated outcomes are excluded.

Choose **Simulations** to inspect offline attempts. Expand a row for duration, parking fee, convenience fee, quoted total and limit. The timestamp is when the simulation was recorded. An unknown outcome blocks automatic retry in its attempt log. History refreshes with the dashboard. If the history database is unavailable, the amount shows a dash and task scheduling remains available.

To keep a set of fictional examples on this Mac, run `python -m tools.payment_demo --save-history`. Each run adds eight simulations. The over-limit case never reaches a reservation and a blocked replay does not create another record. Running without the flag still uses disposable files.

### Parking Analytics

Open **Analytics** from the dashboard. Select a date range to see spending, session count, hours, average cost per session and hourly cost. **This Month** always covers the current calendar month. Dates use Eastern time. The trend includes zero-spend periods and partial periods at the edges of the range. Hover over the chart or use the arrow keys to compare consecutive periods. Percent changes require a nonzero prior amount.

Select a zone or search by location to narrow the transaction list. **Export CSV** includes every matching row across pages. The export uses hashed transaction numbers for duplicate detection. Treat exported locations and dates as private.

Use **Import CSV** to preview a UTF-8 file of paid USD sessions. Download the template for column names. Supply a numeric transaction ID or an exported token, an ISO start timestamp with offset, a numeric zone, optional location name, minutes and decimal dollar amounts for parking, convenience fees and total. The importer also accepts Parker History columns including Tran Number, Date, Entry Time and Duration. Review the preview before saving. Only import paid sessions without refunds or discounts. The total must equal the sum of both fees. Conflicting charges for an existing transaction block the entire import.

New local receipts appear on refresh. Choose **Sync Passport** on the Mac to refresh external history. Close any project Chromium window first. The app opens the saved browser profile, tries the existing session and may sign in using Keychain. It reads Parker History from the earliest offered year through today, then closes the browser. Keep the same Passport account for each local database. Only a complete, supported report updates the sync time. Newly missing transactions, unrecognized layouts and unsupported discounts stop the import. Sync waits for you to retry if a task is running or due within five minutes, or a payment is unresolved. No automatic background polling occurs. Imports cannot authorize a purchase, reconcile an uncertain payment or clear a retry block.

### Payment Safety

Open **Schedule Parking → Payment Safety** to set a **Maximum charge (USD)** for each occurrence, including fees. The limit is required for Auto Pay and optional for Dry Run. The dashboard stores it in cents. **Use again** and recurring tasks carry it over. Dry runs never fetch prices. The CLI also accepts `--max-charge 12.50` for task creation and standalone browser preparation.

- The dashboard and CLI reject a second pending or running task for the same vehicle and start time. Before opening a browser, the scheduler also checks earlier browser runs for overlapping times. These checks compare normalized vehicle labels within one SQLite database. They cannot detect bookings made elsewhere.
- Browser preparation stops on an active parking session or unexpected payment screen. It checks the zone before selecting one matching vehicle, then validates the duration and any recognized zone or vehicle labels on the duration screen.
- With a limit, the browser requires a single explicitly labeled, positive dollar total on the duration screen. A convenience fee alone is insufficient. Missing, conflicting, unreadable or over-limit totals stop preparation. Without a limit, preparation can finish but the charge remains unverified.
- Preparation ends automatically after the checks. No review action is required. The preparation command cannot authorize charges.

The live site may show a total only on a later screen. The read-only preparation command will not click through to find it. A **Payment Not Required** notice ends preparation before any price check.

### Activity Log

Open an entry in **Upcoming** or **History** to see its timeline under **Task details**. While a pending or running task is open, the dashboard checks for updates every three seconds. Times use the task's time zone. Hover over a timestamp to see the full date.

The timeline combines saved task timestamps with individual events in SQLite. Each occurrence of a recurring task has its own history. Skipping a date and stopping a series are separate events. Older tasks show only the information already available. A missing cancellation time appears as **Time unavailable**.

Dry runs record simulation only. Browser preparation records the steps reached, such as sign-in confirmation, zone submission, vehicle selection and duration verification. An error or a no-payment notice ends the flow. Completion does not confirm a parking purchase. Event labels come from a fixed list and exclude credentials, vehicle labels and raw page content.

If Passport shows **Parking Not Allowed** after zone submission, the task fails without dismissing the dialog or submitting payment. The Activity Log and macOS alert report **Daily limit reached** only when the message explicitly identifies today's maximum parking duration. Other refusals show **Parking not allowed**. The scheduler saves a fixed reason and never copies the popup body into the log. Auto Pay does not retry or switch zones.

### Dashboard statistics

**System Status** reports the local Auto Pay worker, payment availability, Mac responsiveness, browser network status and unresolved payments. The update time is Eastern. An awake Mac can still fall asleep later. The network indicator does not test Passport connectivity. An unresolved payment blocks new Auto Pay submissions.

The six metrics use all local records regardless of the selected list filter. They refresh with the task list. Each saved occurrence of a recurring task counts separately.

- **Total Tasks** includes canceled tasks.
- **Completed** counts successful executions across all modes. This does not confirm a parking purchase.
- **Auto Pay Success Rate** divides confirmed paid tasks by finished Auto Pay tasks, excluding no-fee results. Failures and unresolved results count in the denominator. Canceled, pending, running, supervised and simulated tasks are excluded. Hover for counts. A dash means there are no qualifying tasks.
- **Total Spent** sums confirmed local receipts and imported paid sessions, counting each transaction once. **This Month** uses the same receipts for the current calendar month in New York. Neither includes simulations or unresolved attempts.
- **Upcoming** counts pending tasks. A task in progress remains visible in the Upcoming list until it finishes, but no longer counts as pending.

### Recurring dry runs

In **Schedule Parking**, select **Dry Run** and choose **Repeat**. **Never** keeps the task one-time. Choose **Every day**, **Every weekday** (Monday through Friday), **Every week** on the selected date's weekday, **Every Saturday**, or **Custom** for any combination of weekdays. The date is the earliest possible start. Check the next three dates before saving.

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

### Dashboard background service

The optional per-user service runs the dashboard, Auto Pay worker and power manager. It starts in your graphical login session without opening a browser. The dashboard stays on `127.0.0.1:8765`. Installing the service does not authorize purchases. Previously approved tasks can execute when due.

Before switching modes, check that no task is running or due soon. Stop a foreground server using Control-C in its launcher. From the project root, run the following commands.

```bash
.venv/bin/python -m dashboard.service install
.venv/bin/python -m dashboard.service status
```

The installer checks the process ID against launchd and the local service health endpoint. A different application using port 8765 must be closed separately. The service restarts after an unexpected exit. A restart ends manual Keep Awake sessions. It restores automatic requests for active tasks. Check Passport before retrying an interrupted payment.

To stop automatic startup and remove the dashboard agent, run `.venv/bin/python -m dashboard.service uninstall` when idle. Tasks and payment records remain on disk. This does not cancel existing approvals or remove the separate dry run agent. Uninstall before moving the project, then install from the new directory. Use `.venv/bin/python -m dashboard.service print-plist` to inspect the configuration.

### Install the launch agent

The dashboard works independently of the background scheduler. To schedule simulations while logged in on this Mac, inspect the configuration and install the per-user agent.

```bash
python main.py scheduler print-plist
python main.py scheduler install
python main.py scheduler status
```

The installer asks for confirmation. Pass `--yes` to accept the summary without a prompt. The agent uses the Python interpreter in `.venv` when present. It runs approximately once a minute while the Mac is awake, at login and after wake. It cannot wake the Mac or run while powered off. The job always uses `data/tasks.sqlite` and the dry run executor.

To stop background checks, run `python main.py scheduler uninstall`. This keeps saved tasks. If you move the project, reinstall the agent so its paths are current.

### Keep Mac Awake

Open **System Status → Keep Mac Awake** to start a manual session. Protection begins immediately. To change the duration or stop it, reopen the same control. **Off** means this dashboard holds no idle-sleep assertion. Other apps and macOS settings can still keep the Mac awake.

| Option | When it ends |
| --- | --- |
| Until Next Scheduled Task | When the earliest pending task at activation finishes, fails or is canceled. Adding an earlier task later does not change the target. |
| Custom | After the selected number of hours and minutes. |
| Until Manually Stopped | When you stop manual protection or quit the dashboard server. |

For automatic protection, check **Keep Mac awake until this task finishes** before saving a task. The box is off by default and applies to one occurrence, including the first occurrence of a recurring dry run. Canceling that occurrence releases its request. Overlapping requests share one managed process. Stopping a manual session leaves any task requests in effect. A task that never runs can keep the Mac awake until canceled. Make sure the dry run scheduler is installed when using automatic protection for simulations.

Closing the browser tab leaves the local dashboard server running. Quitting the server stops protection. Restarting the server restores protection for pending and running tasks that requested it. Manual sessions end when the server quits. The dashboard uses the built-in macOS command `caffeinate -i -w <server-pid>` and never terminates an independently started process. Keep the lid open and stay logged in. The display can turn off. This feature cannot wake a sleeping or powered-off Mac.

The dashboard checks battery percentage and power source every 30 seconds. On battery power at 20% or below, a warning appears in System Status. During protection, the Mac also shows a temporary alert at 20% and another at 10%. Connecting power or charging above 20% resets these alerts. Consider external power for overnight scheduling.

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

Use a unique saved vehicle label. On the vehicle list, Passport may prefix a nickname with the plate and state, as in `TEST01 (MA) - Blue Car`. Either the full label or the exact nickname `Blue Car` can select this row. Partial nicknames and multiple matches stop preparation. Overlap checks compare saved labels, parsed nicknames and any common plate/state pair in the same database. Use a consistent nickname because two different nicknames alone cannot identify the same car.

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

### Inspect a confirmation without paying

The interactive command can check a manually opened **Please Confirm** dialog once. The following example uses a fictional vehicle and an illustrative USD limit. This is a live login and preparation command. It does not use the scheduler database or check other bookings.

```bash
python parking.py --zone 4102 --vehicle "Blue Car" --minutes 120 --max-charge 5.00 --inspect-confirmation
```

The program stops at its usual preparation boundary. If a confirmation is available, leave it open and press Enter in Terminal at the inspection prompt. **Do not press Yes or Confirm on the site.** Stop if any step is unclear. The program does not navigate through payment screens or fill card details.

The inspector requires one visible dialog with the expected Yes and No controls. It checks the zone, the state and plate from the selected vehicle, and the stay length using Eastern time. For immediate starts, a quote outside the current minute is flagged for refresh. Ambiguous times also stop verification. It checks that the parking fee plus the convenience fee equals the positive total in cents and that the total is within the specified limit. A missing limit leaves the quote unverified.

The check prints a redacted summary. It skips payment method rows and never clicks either button. A matching quote cannot authorize payment or establish that the account has no other transactions. The launch agent runs simulations only.

### Supervised one-time checkout

**This separate command can charge real money.** It is intended for one attended parking session. One supervised submission using a saved card was verified on Passport. Use the read-only inspector or offline demo to test without paying. The dashboard, scheduler, existing tasks and ordinary preparation commands cannot invoke this entry point.

- Run `python -m tools.pay_once --help` to see the required zone, vehicle, duration and charge limit. There are no defaults for these options. The command requires an interactive terminal.
- Verify the local rules, vehicle, payment method and any existing sessions. The browser stops for manual navigation to **Please Confirm**. Never click Yes yourself while using this command. Enter alone cancels the terminal prompt.
- Typing `REVIEW` inspects the current dialog. Only the exact payment phrase shown in Terminal authorizes a single submission. A change to the dialog or a start time outside the current minute invalidates that authorization. The command never fills payment information.
- The program checks the active session for up to 12 seconds. If verification fails, it waits one second and checks the same page once more for up to 12 seconds. This step never reloads checkout or submits a second payment. A location may include a parenthetical direction before the final zone number. The vehicle, zone, start minute, duration, fees, total and transaction reference must all pass verification. An unverified attempt remains **Unknown**. Check Passport for an active session and the actual receipt. Do not retry an uncertain charge. One unresolved local attempt or an overlapping confirmed stay blocks another submission, even for a different vehicle on this Mac.
- Run `python -m tools.reconcile_payment` only to update local history. Verify the zone, vehicle, amount, date and time independently. A matching receipt total and reference can be recorded as paid. Reconciliation and dashboard startup sync verified payments to matching unresolved Auto Pay tasks. The timeline retains the initial inconclusive result and the later confirmation. Only record a rejection if the provider confirms no charge. A missing receipt, timeout or inactive session alone is insufficient. Leave an ambiguous result unresolved.
- The receipt check uses the visible active session. It cannot independently verify bank settlement. Duplicate protection covers this local history file only. Other devices, accounts and deleted history are outside its scope.

### Offline payment demo

Run `python -m tools.payment_demo` after installing Chromium. The demo takes no account information. It opens a fresh offline browser context for each scenario, generates a fictional confirmation page in memory and submits only to that page. No task database, saved browser profile, Keychain or payment service is involved.

The demo checks an immediate one-time quote against a $5.00 limit. The over-limit scenario lowers the limit to $4.54 for a $4.55 quote. Each line prints a simulated outcome and the number of synthetic submissions.

| Outcome | Meaning |
| --- | --- |
| `blocked` | The task or quote failed a check, or the attempt could not be recorded before submission. |
| `duplicate` | An existing attempt or an overlapping interval for the same synthetic vehicle prevented submission. |
| `success` | A matching simulated reference, amount, approval and active session were all present. |
| `declined` or `failed` | The fixture returned an explicit matching rejection or failure with no active session. |
| `unknown` | The result could not be confirmed. The simulator never retries automatically. |

By default the demo reopens the same temporary SQLite file after a simulated disconnect to check replay protection. It deletes all demo data on exit. A new invocation starts a separate rehearsal. These synthetic receipts do not establish how Passport confirms a real transaction.

## Local files and privacy

The original Keychain service and launchd label are retained so existing credentials and installed schedules continue to work after the rename.

| Location | Contents |
| --- | --- |
| `data/tasks.sqlite.payments.sqlite` | Optional local receipt and simulation history, separate from task data |
| `data/tasks.sqlite` | Task details, vehicle labels, results and activity events |
| `data/scheduler.log`, `data/scheduler.err.log` | Background output and errors |
| `data/login-paused` | Marker that prevents repeated PIN attempts |
| `.browser-profile/` | Persistent Chromium profile |
| `~/Library/LaunchAgents/com.parking-agent.scheduler.plist` | Optional dry run agent |
| `~/Library/LaunchAgents/com.parking-scheduler.dashboard.plist` | Optional dashboard service |

Git ignores the local data directory and browser profile. Text logs mask labels containing digits but may show nicknames, task times and zone numbers. Keep local databases, logs and screenshots private. Use the [synthetic capture tool](validation.md#reproduce-the-screenshots) for project images.

## Active Parking

The dashboard shows an estimated countdown from each confirmed local receipt or directly synced Passport record. It uses the Mac clock and the recorded start minute plus the purchased duration. It displays Eastern time, turns amber in the final ten minutes and removes expired stays. Dry runs, unresolved attempts and CSV-only entries cannot start a timer. The app does not continuously query Passport. A changed, extended or externally purchased stay may be missing or outdated. Check Passport before relying on an end time or starting another session.

## Private phone access

Phone access is optional and disabled by default. It requires an awake Mac with the dashboard service running. The phone can view upcoming tasks, activity, payments, Analytics and battery status. It can change Keep Mac Awake, create dry runs and cancel tasks. Remote Auto Pay requires a passkey and explicit confirmation on the phone. Check Tasks before retrying if the phone loses its connection. CSV import and Passport sync remain desktop actions.

### Connect a phone

1. Install Tailscale on the Mac and phone. Sign in with the same personal account. Configure tailnet access so only trusted devices can reach this Mac on port 8443. Review [Serve identity headers](https://tailscale.com/kb/1312/serve) and [Serve commands](https://tailscale.com/kb/1242/tailscale-serve). HTTPS must be enabled. Review the machine name before requesting its certificate.
2. Run `tailscale status --json` locally to find the Mac's Self.DNSName and the owner's LoginName. Keep the output private. Use the DNS name without its trailing dot. Check `tailscale serve status` for conflicting routes first. Keep the desktop port 8765 private.
3. From the project root, substitute the actual host and account for the fictional values below. The dashboard checks the owner-only configuration while running. Confirm that the bridge is listening on loopback and rejects requests without identity before starting the proxy.

```bash
.venv/bin/python -m dashboard.mobile enable mac.example.ts.net:8443 driver@example.org
curl -i http://127.0.0.1:8766/api/tasks
```

Expect HTTP 403. If the port is unavailable or the request succeeds, stop and check the dashboard service and local port ownership. Use only Tailscale Serve with the dedicated bridge. Never use Funnel or forward port 8765.

```bash
tailscale serve --bg --https=8443 http://127.0.0.1:8766
tailscale serve status
```

4. With Tailscale connected on the phone, open the private HTTPS URL from Serve. Look for **Private remote**. Check the displayed time and create a **Dry Run** several minutes ahead. Verify the same task on the Mac, cancel it from the phone and confirm the cancellation on the Mac. Do not authorize a real payment for this check.

### iPhone on-demand connection

Keep Tailscale connected on the Mac. In Safari, open the private dashboard and choose **Share → Add to Home Screen**. In the iPhone Tailscale app, open the profile menu and select **VPN On Demand**. Set Wi-Fi and Cellular to **Do Nothing**, then enable MagicDNS hostname matching. See [Tailscale's connection rules](https://tailscale.com/docs/features/client/ios-vpn-on-demand).

To test without scheduling anything, disconnect Tailscale on the iPhone and tap the car icon. Confirm that the dashboard loads with **Private remote**. Visiting a matching `.ts.net` address triggers the connection. Closing the web app does not guarantee disconnection. Disconnect manually if desired. This does not wake a sleeping Mac.

### Phone Auto Pay

On the private HTTPS dashboard, go to **Schedule → Set up or test passkey**. Select **Create passkey** and save it in your password manager. The first registration from the allowed Tailscale account sets the one accepted passkey. Keep the account and all signed-in devices secure. Select the setup button again, then **Verify passkey** to test without scheduling a task. No payment or Mac dialog is involved in either step.

To schedule a real purchase, select **Auto Pay**, enter a positive maximum including fees and tap **Review Auto Pay task**. Check the zone, vehicle, Eastern start time, duration, Keep Awake selection and maximum. Confirm the posted restrictions and select **Authorize & Schedule**. Verify with the passkey on your phone. Look for the task in **Upcoming**. An interrupted connection after confirmation can leave a saved task. Refresh Tasks before retrying.

The passkey is used only at scheduling time. The Mac must stay logged in, awake, online and running the dashboard service. You may close the phone browser once the task is saved. Disabling phone access does not cancel authorized tasks. If the passkey is lost, disable phone access before recovering the credential. The phone interface cannot replace a registered key.

### Troubleshoot the Mac connection

If Tailscale is installed but the Mac still reports **Disconnected**, check **System Settings → General → Login Items & Extensions → Network Extensions**. Allow the Tailscale extension and the VPN configuration, then finish signing in. See the [macOS authorization guide](https://tailscale.com/docs/concepts/macos-sysext). If the standalone client has no command in your shell, use the [built-in Tailscale CLI](https://tailscale.com/docs/reference/tailscale-cli?tab=macos) at `/Applications/Tailscale.app/Contents/MacOS/Tailscale`.

### Disconnect

```bash
.venv/bin/python -m dashboard.mobile disable
tailscale serve --bg --https=8443 http://127.0.0.1:8766 off
```

Disabling access blocks new mobile requests. Tasks already scheduled on the Mac remain in effect.
