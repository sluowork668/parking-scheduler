# Parking Agent

A personal Python tool for [Passport Parking](https://park.passportparking.com). It opens the site in a visible Chromium window, can sign in with a phone number and PIN stored in the macOS Keychain, and can prepare a parking session.

The intended workflow is to save a parking task, run it at the scheduled time, and report the result. The scheduler dry-runs unless you opt in to browser preparation. That preparation can select the zone, vehicle, and duration, then stops before payment.

Zone `6840` in Cambridge, MA and `120` minutes are example defaults. They are not required.

You can save a task and dry-run it on a macOS schedule. Nothing in this project starts parking or pays for it. The dry run does not open Passport. The optional browser executor does not pay either, and the launchd agent does not run it.

## Current status

| Piece | Status |
| --- | --- |
| Project setup (`main.py`, virtual environment, settings file) | Done |
| Persistent browser profile and signed-in / signed-out detection (`passport.py`) | Done |
| Automatic login from the macOS Keychain (`login.py`) | Done. Stops on a visible login error and does not retry. |
| Parking preparation (`parking.py`) | Done through zone, saved vehicle, and duration. Stops before payment. |
| Offline login-error tests | Done |
| Local task scheduling | Done. Tasks are saved in SQLite on this Mac. |
| Scheduled dry run | Done. launchd can run due tasks and write a log. It does not open Passport or pay. |
| Browser preparation at a scheduled time | Opt-in only. It reuses parking preparation and stops before payment. launchd does not run it. A task more than 15 minutes late is marked failed and is not opened. |
| Payment | Not implemented |
| Running while this Mac is powered off | Not implemented. launchd cannot do this. |

## Do not test a real login right now

Passport's website has shown **failed attempts exceeded the limit** after repeated login tests. The phone app still had a working session, but a new website login has not been verified since then. A PIN reset was also done, so the PIN saved in Keychain may no longer match.

`python main.py`, `python main.py task ...`, and `python main.py scheduler ...` do not open Passport. A scheduler command opens Passport only when you pass both `--executor browser` and `--allow-browser`, and that form is listed with the commands to avoid below. The normal scheduler commands are safe to run while this restriction is unresolved.

Until that restriction is resolved:

- Do not run `python login.py` (except reading this warning).
- Do not run `python login.py setup` unless you intend to replace the saved PIN.
- Do not run `python parking.py`.
- Do not run `python main.py scheduler run --executor browser ...`.
- Do not otherwise open Passport from this project to try a login.

The login code looks for a visible error, including the attempt limit, an account lock, and an incorrect or invalid PIN. When it sees one, it stops immediately and does not submit the PIN again. The cause of the website restriction is still unknown. Use only the offline tests below while this remains unresolved.

## Requirements

- macOS
- Python 3.11 or newer (this project was set up with Python 3.13)

Check your Python version:

```bash
python3 --version
```

## Setup

Open Terminal and move into the project folder:

```bash
cd ~/Documents/Projects/parking-agent
```

Create a virtual environment. Skip this step if a `.venv` folder is already there.

```bash
python3 -m venv .venv
```

Turn the virtual environment on. Do this in every new Terminal window before you run the project.

```bash
source .venv/bin/activate
```

Your prompt should start with `(.venv)`.

Install the Python packages:

```bash
pip install -r requirements.txt
```

Install Chromium for Playwright. The offline tests need it, and later browser runs use the same browser.

```bash
playwright install chromium
```

The phone number and PIN are stored in the macOS Keychain by `python login.py setup`. They are not stored in `.env`, and the scripts do not print them. Do not run that setup command while the login restriction above is unresolved.

`config.py` can read an optional `PASSPORT_URL` from `.env`. The current login and parking scripts use the Passport address in `passport.py` instead. `.env.example` still lists email and password placeholders that these scripts do not read. Do not put a PIN or password in `.env`. If you create a `.env` file, do not commit it.

## Run

With the virtual environment still active, this only checks that the project starts. It does not open Passport or sign in.

```bash
python main.py
```

You should see:

```text
Parking Agent initialized successfully!
```

These commands exist, but do not run them until the login restriction is resolved:

```bash
python passport.py
python login.py
python parking.py --vehicle "EXACT SAVED VEHICLE LABEL"
```

`passport.py` opens the site with the saved browser profile and leaves sign-in to you. `login.py` signs in only when the page looks signed out. `parking.py` uses that same sign-in step, then selects a zone, an exact saved-vehicle label, and a duration. Optional flags are `--zone` (default `6840`), `--minutes` (default `120`), `--date`, and `--payment-time`. The date and payment time are stored on the task and are not used yet.

Parking preparation never clicks Start Parking, Pay, Purchase, or the duration picker's Next button. If a payment screen or an active parking session is already open, it stops.

The scheduled dry run below is safe to run during the login restriction.

## Scheduled dry runs on this Mac

A saved task does nothing by itself. A scheduler pass looks in the SQLite file for pending tasks whose time has arrived, claims each one, and dry-runs it. The dry run writes a log. It does not open Passport, sign in, or pay.

You can run one pass yourself, or install a macOS launch agent that runs a pass for you.

### What launchd will and will not do

The installed job is a **LaunchAgent** for your macOS user. It is not a system daemon. It runs only after you log in to the graphical session on this Mac.

While you are logged in and the Mac is **awake**, launchd starts the pass about once a minute. A task can therefore start up to about a minute after the minute you chose. The log records both the scheduled time and the actual time.

While the Mac is **asleep**:

- The pass does not run. The scheduler does not wake the Mac.
- macOS remembers a calendar job across sleep. When the Mac wakes for some other reason, launchd starts the pass once. Several missed minutes become that one run, not one run per missed minute.
- The Python pass then dry-runs every pending task whose time has already passed. If that is more than 90 seconds late, the log says so.

While the Mac is **shut down or powered off**:

- launchd is not running. No pass runs, and a missed time is not executed during the shutdown.
- After you turn the Mac on and log in, the agent loads and runs one pass immediately, then returns to the once-a-minute check.
- If the Mac boots to the login window and you do not log in, this agent does not run.

A task cannot run while this Mac is off. That requires the later cloud step. Sleep and shutdown only mean the dry run happens later, after the Mac is awake and you are logged in. The saved task is not forgotten: it stays pending until a pass claims it.

This project uses a calendar interval on purpose. A plain "every N seconds" timer is skipped when the Mac is asleep, so it would not reliably catch up after wake.

### Try a dry run without installing anything

Use a temporary database so this experiment is separate from `data/tasks.sqlite`. `2030-06-15 18:00` in `America/New_York` is 22:00 UTC, so the `--now` value below is five minutes after the scheduled time.

```bash
python main.py task create \
  --db /tmp/parking-dry-run.sqlite \
  --zone 6840 \
  --vehicle "Blue Car" \
  --minutes 120 \
  --at "2030-06-15 18:00" \
  --yes

python main.py scheduler run \
  --db /tmp/parking-dry-run.sqlite \
  --now "2030-06-15T22:05:00+00:00"

python main.py task show --db /tmp/parking-dry-run.sqlite TASK_ID
```

Replace `TASK_ID` with the id printed when the task was saved. You should see a dry-run log with the task id, zone, vehicle, duration, scheduled time, actual time, and status `succeeded`. The note says no parking was purchased. Run the same `scheduler run` command again. It should report `No due tasks.` The task stays `succeeded`.

A nickname such as `Blue Car` is printed in full. A label that contains a digit, such as a plate `ABC123`, is masked in the dry-run log (`A****3`). `task show` still shows the label you saved, because that command is for you, not for the launchd log.

To watch the real clock instead of `--now`, create a task two minutes in the future, wait, then run `scheduler run` without `--now`.

`--now` is only for this kind of test. The installed agent does not use it. `--now` can mark real pending tasks succeeded if you point it at `data/tasks.sqlite`, so prefer the temporary file above.

A failed dry run is stored as `failed` and is not retried. If the scheduler stops after claiming a task and before it finishes, the next pass marks that task `failed` and does not run it again. Create a new task if you still want a dry run. This is deliberate, so a later payment step cannot charge twice after a crash.

### Install the launch agent

Create the virtual environment first. The agent is started by `.venv/bin/python` when that file exists. Run this from Terminal while you are logged in to the Mac, not from a session that has no graphical login.

The agent reads `data/tasks.sqlite` in this project. A task you created with `--db /tmp/...` is not included. The agent is not installed until you run this command.

```bash
python main.py scheduler print-plist
python main.py scheduler install --yes
python main.py scheduler status
```

`print-plist` only prints the file. `install` writes `~/Library/LaunchAgents/com.parking-agent.scheduler.plist`, loads it, and enables it. Confirm the summary before you pass `--yes` if you want to read it first: omit `--yes` in a normal Terminal window and answer the prompt.

Check the logs after the next minute, or after you create a due task in the default database:

```bash
python main.py task list
```

The pass appends to `data/scheduler.log`. Problems from launchd's copy of Python go to `data/scheduler.err.log`. Git ignores the `data/` directory.

Remove the agent when you want the checks to stop. Saved tasks are kept.

```bash
python main.py scheduler uninstall --yes
```

If you move this project folder, uninstall and install again so the agent points at the new folder. Reinstalling is safe: install loads the new file, and if an older copy is already loaded it unloads that copy first.

### Troubleshooting

- `scheduler status` says the agent is not loaded. Install it again from Terminal while you are logged in. `gui` launch agents do not load at the login window before anyone logs in.
- A task is still `pending` after its time. The Mac may have been asleep, off, or you were logged out. Wake it and log in, then either wait one minute or run `python main.py scheduler run` once. The log's actual time will be later than the scheduled time.
- `scheduler run` prints `Scheduler is already running.` Another pass holds the lock. Wait for it to finish. A pass that died releases the lock automatically.
- A task is `failed` and the note says it was not run again. The previous pass stopped in the middle. It will not retry. Cancel is only for tasks that are still `pending`.
- `Could not load the scheduler` includes the `launchctl` error. Read it, run `scheduler print-plist`, and install again. The plist file may already have been written.
- Nothing is added to the log while the Mac is asleep or powered off. That is launchd's behavior, not a stuck task.
- Do not point the installed agent at a database outside this project. It uses `data/tasks.sqlite` only.

## Browser preparation

Browser preparation is off by default. `scheduler run` without `--executor browser` is still a dry run, including when `--allow-browser` is passed by itself. The launchd agent does not pass `--executor browser`, so installing it cannot open Passport.

A browser run claims due tasks in the database you name, opens Passport, and reuses the existing preparation flow: zone, saved vehicle, and duration. It then reads the duration screen. Success stays in the existing status `succeeded`. The note starts with `PREPARED`, and the log says `Result: prepared, not purchased`. `task show` prints that note. Status `succeeded` means the executor finished. It does not mean Passport confirmed a parking session.

`python parking.py` still treats the length-of-stay screen as a safe stop: it prints the choices and does not click them. The scheduled browser run marks that same screen failed, with `PAYMENT_BOUNDARY`, because the duration was not set and a shortcut can move toward payment. `PREPARED` is used when the duration picker shows the requested minutes and the payment controls were not used.

The run stops without a purchase when:

- The page is signed out or asks for a code. The result is `AUTH_REQUIRED`. No password or PIN is typed, and the Keychain is not read.
- The zone or vehicle is not on the page.
- The duration, zone, or fee on the duration screen does not match the task. A fee above `--max-charge` is a mismatch.
- The page layout is not one this project recognizes.
- The next control could start payment. Length-of-stay shortcuts, Start Parking, Pay, Purchase, and the duration picker's Next button are not clicked.
- The browser itself fails. The stored note does not include the page address, cookies, or the raw error text.

The saved Chromium profile in `.browser-profile/` is not opened unless you also pass `--allow-profile`. Leave that flag off unless you have decided to reuse the existing sign-in. The flag still does not type a password.

A browser task that is more than 15 minutes late is marked `failed` with `EXPIRED` and the browser is not opened. It is not retried. Fifteen minutes allows a manual start that is a little late. A longer delay, such as after the Mac was asleep or off, must not open Passport unexpectedly. The dry run does not use this limit: a late dry run is still logged once, as before.

The limit is `MAX_BROWSER_LATENESS` in `browser_executor.py`. The scheduler reads it from the executor. There is no command flag for it, so the launchd agent cannot widen the window. A later change can edit that constant, or give another executor its own `max_lateness`, without changing the task statuses.

Browser preparation will not use `data/tasks.sqlite` unless you pass `--allow-saved-tasks`. Point `--db` at a temporary file so a test cannot claim tasks you saved for later.

Do not run the command below while the login restriction above is unresolved. It opens the Passport website. When that restriction is lifted, this is a visible window, not a hidden one, and it still stops before payment:

```bash
python main.py task create \
  --db /tmp/parking-browser.sqlite \
  --zone 6840 \
  --vehicle "EXACT SAVED VEHICLE LABEL" \
  --minutes 120 \
  --at "2030-06-15 18:00" \
  --max-charge 12.50 \
  --yes

python main.py scheduler run \
  --db /tmp/parking-browser.sqlite \
  --executor browser \
  --allow-browser \
  --now "2030-06-15T22:05:00+00:00"
```

Without `--allow-profile`, expect `AUTH_REQUIRED` unless the fresh window is already signed in, which it will not be. Check `task show` afterward. The note should say that no parking was purchased. Run the same `scheduler run` again and confirm it reports `No due tasks.`

## Tests

Run the offline login-error tests:

```bash
python -m pytest tests/test_login_errors.py
```

These tests use mocked text and a local HTML page. They do not open Passport, read Keychain, or use the network. Ten tests should pass.

Run the full offline suite from the project folder, with the virtual environment active:

```bash
python -m pytest
```

The scheduling tests use a temporary database and a fake `launchctl`. They do not open Passport, read the Keychain, install a launch agent, or use the network.

`tests/test_browser_executor.py` checks preparation, a signed-out page, a missing zone or vehicle, a checkout mismatch, an unexpected page, a browser failure, a task more than 15 minutes late, and a second pass that does not run the task again. It uses local HTML and a fake browser. It does not open Passport, read the Keychain, or use the network.

## Security and payment limits

- The Keychain holds the phone number and PIN. Terminal output does not include them.
- `.browser-profile/` keeps the Chromium login session on this Mac. Git ignores it, along with `.venv/`, `.env`, cookies, screenshots, and Keychain exports.
- Login stops on the first visible login error. It does not retry, and it does not handle verification codes or CAPTCHA.
- A future payment step must check parking restrictions and wait for an explicit approval. Unattended payment is not implemented.
- Browser preparation does not type a password or PIN, does not read the Keychain, and does not open `.browser-profile/` unless you pass `--allow-profile`.
- A browser success log says `prepared, not purchased`. Pay, Purchase, Start Parking, and the duration picker's Next button are not clicked.
- A browser task more than 15 minutes late is failed and is not opened. The launchd agent never selects the browser executor.
- Scheduler logs are written under `data/`, which Git ignores. A vehicle label that contains a digit is masked in those logs. `task show` still prints the label you saved.
- The launch agent is installed only when you run `scheduler install`. It runs as your user after you log in. It does not run while the Mac is asleep or powered off, and it does not wake the Mac.

## Planned next steps

1. Confirm that Passport allows a website login again, and that the Keychain PIN matches the current PIN, before any live browser test.
2. After that confirmation, run one opted-in browser preparation against a temporary database and check the `PREPARED` or `AUTH_REQUIRED` note.
3. Verify the result and notify you.
4. Add payment only after an explicit approval, and only when the session respects the posted restrictions.
5. Move execution off this Mac so a task can run while the computer is powered off. launchd cannot do that.

## Project files

| File | Purpose |
| --- | --- |
| `main.py` | Starts the program and routes task and scheduler commands. Does not open the browser. |
| `scheduling/` | Saves tasks, dry-runs due tasks, and builds the macOS launch agent. Browser preparation is opt-in and is not part of the agent. |
| `browser_executor.py` | Opens Passport only after an explicit opt-in, prepares one task, and stops before payment. |
| `tests/test_scheduling.py` | Offline checks for saving, listing, and canceling tasks. |
| `tests/test_scheduler.py` | Offline checks for the dry run, missed tasks, failures, restarts, and the launch agent file. |
| `tests/test_browser_executor.py` | Offline checks for browser preparation, auth stops, mismatches, lateness, and payment boundaries. |
| `passport.py` | Opens Passport with a persistent browser profile and reports whether the screen looks signed in. |
| `login.py` | Saves or reads the Keychain login and signs in when the site shows the normal sign-in form. |
| `parking.py` | Prepares a zone, vehicle, and duration, then stops before payment. |
| `config.py` | Loads an optional `PASSPORT_URL` from `.env`. |
| `tests/test_login_errors.py` | Offline checks that visible login errors stop the run. |
| `requirements.txt` | Lists the Python packages to install. |
| `.env.example` | Shows unused placeholder setting names. Not used for the PIN. |
| `.gitignore` | Tells Git to skip the virtual environment, secrets, caches, browser sessions, and screenshots. |
| `README.md` | These setup, safety, and run instructions. |
