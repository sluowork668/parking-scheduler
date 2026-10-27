# Parking Agent

A personal Python tool for [Passport Parking](https://park.passportparking.com). It opens the site in a visible Chromium window, can sign in with a phone number and PIN stored in the macOS Keychain, and can prepare a parking session.

The intended workflow is to ask on Friday evening whether to schedule parking, let you choose the zone, saved vehicle, duration, date, and payment time, then run that workflow at the approved time and report the result.

Zone `6840` in Cambridge, MA and `120` minutes are example defaults. They are not required.

Scheduling and payment are not implemented. Nothing in this project starts parking or pays for it.

## Current status

| Piece | Status |
| --- | --- |
| Project setup (`main.py`, virtual environment, settings file) | Done |
| Persistent browser profile and signed-in / signed-out detection (`passport.py`) | Done |
| Automatic login from the macOS Keychain (`login.py`) | Done. Stops on a visible login error and does not retry. |
| Parking preparation (`parking.py`) | Done through zone, saved vehicle, and duration. Stops before payment. |
| Offline login-error tests | Done |
| Friday scheduling, confirmation, and notification | Not implemented |
| Payment | Not implemented |

## Do not test a real login right now

Passport's website has shown **failed attempts exceeded the limit** after repeated login tests. The phone app still had a working session, but a new website login has not been verified since then. A PIN reset was also done, so the PIN saved in Keychain may no longer match.

Until that restriction is resolved:

- Do not run `python login.py` (except reading this warning).
- Do not run `python login.py setup` unless you intend to replace the saved PIN.
- Do not run `python parking.py`.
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

## Tests

Run the offline login-error tests:

```bash
python -m pytest tests/test_login_errors.py
```

These tests use mocked text and a local HTML page. They do not open Passport, read Keychain, or use the network. Ten tests should pass.

## Security and payment limits

- The Keychain holds the phone number and PIN. Terminal output does not include them.
- `.browser-profile/` keeps the Chromium login session on this Mac. Git ignores it, along with `.venv/`, `.env`, cookies, screenshots, and Keychain exports.
- Login stops on the first visible login error. It does not retry, and it does not handle verification codes or CAPTCHA.
- A future payment step must check parking restrictions and wait for an explicit approval. Unattended payment is not implemented.

## Planned next steps

1. Confirm that Passport allows a website login again, and that the Keychain PIN matches the current PIN.
2. Ask before scheduling, then run the existing preparation at the approved time.
3. Verify the result and notify you.
4. Add payment only after an explicit approval, and only when the session respects the posted restrictions.

## Project files

| File | Purpose |
| --- | --- |
| `main.py` | Starts the program and prints a startup message. Does not open the browser. |
| `passport.py` | Opens Passport with a persistent browser profile and reports whether the screen looks signed in. |
| `login.py` | Saves or reads the Keychain login and signs in when the site shows the normal sign-in form. |
| `parking.py` | Prepares a zone, vehicle, and duration, then stops before payment. |
| `config.py` | Loads an optional `PASSPORT_URL` from `.env`. |
| `tests/test_login_errors.py` | Offline checks that visible login errors stop the run. |
| `requirements.txt` | Lists the Python packages to install. |
| `.env.example` | Shows unused placeholder setting names. Not used for the PIN. |
| `.gitignore` | Tells Git to skip the virtual environment, secrets, caches, browser sessions, and screenshots. |
| `README.md` | These setup, safety, and run instructions. |
