"""Restore a short-lived Passport session before considering a Keychain login."""

import json
import time
from urllib.parse import urlsplit

import keyring
from playwright.sync_api import Error

import login
import passport

SESSION = "passport-browser-session"
MAX_AGE = 12 * 3600
HOST = urlsplit(passport.PASSPORT_URL).hostname


def clear_session():
    if keyring.get_password(login.SERVICE_NAME, SESSION) is not None:
        keyring.delete_password(login.SERVICE_NAME, SESSION)


def _eligible(cookie):
    return (
        isinstance(cookie, dict)
        and cookie.get("domain") in (HOST, "." + HOST, ".passportparking.com")
        and cookie.get("expires") == -1
        and cookie.get("secure") is True
        and isinstance(cookie.get("name"), str)
        and isinstance(cookie.get("value"), str)
    )


def _remember(page):
    try:
        cookies = [c for c in page.context.cookies(passport.PASSPORT_URL) if _eligible(c)]
        if cookies:
            data = json.dumps({"saved": time.time(), "cookies": cookies})
            keyring.set_password(login.SERVICE_NAME, SESSION, data)
            print("Saved a session in Keychain. Restoration is not yet verified.")
        else:
            clear_session()
            print("No eligible session cookies to restore on the next run.")
    except (Error, keyring.errors.KeyringError):
        print("Could not save the session. The current window is still signed in.")


def _restore(page):
    raw = keyring.get_password(login.SERVICE_NAME, SESSION)
    if not raw:
        return
    # Consume before use. Only a confirmed signed-in page can refresh it.
    keyring.delete_password(login.SERVICE_NAME, SESSION)
    try:
        state = json.loads(raw)
        cookies = state["cookies"]
        if not 0 <= time.time() - state["saved"] < MAX_AGE:
            return
        if not isinstance(cookies, list) or not cookies or not all(map(_eligible, cookies)):
            return
    except (KeyError, TypeError, ValueError):
        return
    page.context.add_cookies(cookies)
    page.goto(passport.PASSPORT_URL, wait_until="domcontentloaded", timeout=30000)


def _status(page):
    for _ in range(30):
        if not login.trusted_page(page):
            return None
        status = passport.check_login_status(page)
        if status is not None:
            if login._needs_manual_intervention(page) or login._visible_login_error(page):
                return None
            return status
        page.wait_for_timeout(500)
    return None


def ensure_signed_in(page, *, allow_pin=False):
    """Only a recognized signed-out screen may advance to another method."""
    try:
        status = _status(page)
        if status is False:
            _restore(page)
            status = _status(page)
        if status is False and allow_pin:
            status = login.login_if_needed(page)
        if status is True and login.trusted_page(page):
            _remember(page)
            return True
    except (Error, keyring.errors.KeyringError):
        print("Session check failed. Stopping without retry.")
    return False
