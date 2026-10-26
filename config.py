"""Load settings from a local .env file.

Values stay empty until login and payment are added later.
A missing .env file is fine for now.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent


def load_settings() -> None:
    """Read .env into environment variables, if the file exists."""
    load_dotenv(PROJECT_ROOT / ".env")


def get_passport_url() -> str:
    """Return the Passport Parking site URL from the environment."""
    load_settings()
    return os.getenv("PASSPORT_URL", "")
