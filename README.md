# Parking Agent

A personal Python project for scheduling parking payments on the Passport Parking website.

This repository is only the project foundation. Browser automation, login, and payment are not implemented yet.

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

Playwright also needs a browser. You do not need it to run the project today, but install it once so it is ready later:

```bash
playwright install chromium
```

Copy the example environment file:

```bash
cp .env.example .env
```

Open `.env` in a text editor when you are ready to add your own values. Leave the values blank for now. Do not commit `.env`.

## Run

With the virtual environment still active:

```bash
python main.py
```

You should see:

```text
Parking Agent initialized successfully!
```

## Tests

`pytest` is installed so tests can be added later. There are no tests yet. Running `pytest` now prints that no tests were collected, and that is expected.

## Project files

| File | Purpose |
| --- | --- |
| `main.py` | Starts the program and prints a startup message. |
| `config.py` | Loads optional settings from `.env`. |
| `requirements.txt` | Lists the Python packages to install. |
| `.env.example` | Shows which settings exist, with empty placeholder values. |
| `.env` | Your private copy of those settings. Created by you. Not committed. |
| `.gitignore` | Tells Git to skip the virtual environment, secrets, caches, browser sessions, and screenshots. |
| `README.md` | These setup and run instructions. |
