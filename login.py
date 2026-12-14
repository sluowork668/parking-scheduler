"""Sign in to Passport Parking with values stored in the macOS Keychain.

Setup saves your phone number and PIN. It does not print them.
The sign-in command uses Passport's normal form only when the status
checker says you are signed out. A disabled phone field is left unchanged
when it already matches. A visible login error stops the run immediately.
It does not handle verification codes, CAPTCHA, or payment.
"""

import getpass
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

import keyring
from playwright.sync_api import Error

import passport

SERVICE_NAME = "parking-agent"
PHONE_ACCOUNT = "passport-phone"
PIN_ACCOUNT = "passport-pin"

# These screens ask for a code or a new PIN. Stop there.
MANUAL_PAGE_IDS = {"verify", "mobileVerification", "createPin"}

# Visible wording that means the PIN must not be submitted again.
# The first match is reported. Wording is matched after lowercasing.
_LOGIN_ERROR_CHECKS = (
    (
        "attempt limit",
        (
            "failed attempts exceeded the limit",
            "attempts exceeded the limit",
            "login attempts are limited",
        ),
    ),
    (
        "account lock",
        (
            "account has been locked",
            "locked account",
            "account locked",
        ),
    ),
    (
        "incorrect PIN",
        (
            "incorrect pin",
            "pin you entered is incorrect",
        ),
    ),
    (
        "invalid PIN",
        (
            "invalid pin",
        ),
    ),
)


PAUSE = Path(__file__).resolve().parent / "data" / "login-paused"


def trusted_page(page):
    url = urlsplit(page.url)
    return url.scheme == "https" and url.netloc == urlsplit(passport.PASSPORT_URL).netloc


def setup_credentials() -> None:
    """Ask for a phone number and PIN and store them in Keychain."""
    if not sys.stdin.isatty():
        print("Run this command in Terminal so the values stay hidden.")
        return

    print("Saving your Passport phone number and PIN in the macOS Keychain.")
    print("Typing is hidden. The values are not printed.")
    try:
        phone = getpass.getpass("Phone number: ")
        pin = getpass.getpass("4-digit PIN: ")
        pin_again = getpass.getpass("4-digit PIN again: ")
    except (EOFError, KeyboardInterrupt):
        print()
        print("Nothing was saved.")
        return

    normalized_phone = _normalize_phone(phone)
    if normalized_phone is None:
        print("The phone number needs to be 10 digits. Nothing was saved.")
        return
    if not _valid_pin(pin) or pin != pin_again:
        print("The PIN needs to be 4 digits and match both entries. Nothing was saved.")
        return

    try:
        import session_login

        PAUSE.parent.mkdir(exist_ok=True)
        PAUSE.touch()
        session_login.clear_session()
        keyring.set_password(SERVICE_NAME, PHONE_ACCOUNT, normalized_phone)
        keyring.set_password(SERVICE_NAME, PIN_ACCOUNT, pin)
        PAUSE.unlink()
    except (OSError, keyring.errors.KeyringError):
        print("Could not save to the macOS Keychain. Nothing was printed.")
        return

    print("Saved in Keychain.")


def login_if_needed(page) -> bool:
    """Sign in when the page is signed out. Return True only if it is signed in."""
    status = passport.check_login_status(page)
    if status is True:
        print("Already signed in. Login was not attempted.")
        return True
    if status is None:
        print("Login status is unknown. Manual intervention is required.")
        return False

    if not trusted_page(page) or _needs_manual_intervention(page):
        return False
    if PAUSE.exists():
        print("Automatic PIN login paused. Verify credentials with python login.py setup.")
        return False
    if passport.is_welcome_screen(page):
        print("Welcome screen found.")
        if not _open_sign_in_form(page):
            print("The sign-in form did not appear. Manual intervention is required.")
            return False

    if _active_page_id(page) != "login":
        print("This is not the normal sign-in form. Manual intervention is required.")
        return False
    if _needs_manual_intervention(page):
        print("A security check is visible. Manual intervention is required.")
        return False
    if _report_if_login_error(page, submitted=False):
        return False

    if not trusted_page(page):
        return False
    secrets = _load_credentials()
    if secrets is None:
        return False
    phone, pin = secrets
    print("Loaded the phone number and PIN from Keychain.")

    try:
        ready = _fill_login_form(page, phone, pin)
    except Error:
        print("Could not use the sign-in form. Manual intervention is required.")
        return False
    if not ready:
        return False
    if _report_if_login_error(page, submitted=False):
        return False

    if not trusted_page(page) or _needs_manual_intervention(page):
        return False
    # Atomic claim survives a crash or an ambiguous response across tasks.
    try:
        PAUSE.parent.mkdir(exist_ok=True)
        PAUSE.touch(exist_ok=False)
    except OSError:
        print("Cannot reserve a single PIN attempt. Stopped.")
        return False
    try:
        page.locator("#login.ui-page-active #loginBtn").click()
        print("Clicked Sign In.")
    except Error:
        print("Could not click Sign In. Manual intervention is required.")
        return False

    result = _wait_for_sign_in(page)
    if result is True and trusted_page(page):
        PAUSE.unlink(missing_ok=True)
        print("Signed in.")
        return True
    if _visible_login_error(page) is not None:
        return False
    print("Sign-in did not finish. Manual intervention is required.")
    return False


def _open_sign_in_form(page) -> bool:
    """Click the welcome screen's Sign In link once, then wait for the form."""
    if not passport.is_welcome_screen(page):
        return False

    sign_in = passport.welcome_sign_in_control(page)
    if sign_in is None:
        return False
    try:
        sign_in.click()
        print("Clicked Sign In on the welcome screen.")
        page.locator("#login.ui-page-active #phoneNumberEmailInput").wait_for(
            state="visible",
            timeout=15000,
        )
        page.locator("#login.ui-page-active #pin").wait_for(
            state="visible",
            timeout=15000,
        )
    except Error:
        return False
    return _active_page_id(page) == "login"


def _load_credentials() -> tuple[str, str] | None:
    """Read the saved phone number and PIN. Do not print them."""
    try:
        phone = keyring.get_password(SERVICE_NAME, PHONE_ACCOUNT)
        pin = keyring.get_password(SERVICE_NAME, PIN_ACCOUNT)
    except keyring.errors.KeyringError:
        print("Could not read the macOS Keychain.")
        return None
    if not phone or not pin or _normalize_phone(phone) is None or not _valid_pin(pin):
        print("No usable saved login. Run: python login.py setup")
        return None
    return phone, pin


def _fill_login_form(page, phone: str, pin: str) -> bool:
    """Fill the sign-in form. Return False when the user must take over.

    A disabled phone box is left as Passport rendered it. Sign In is clicked
    only when this returns True.
    """
    form = page.locator("#login")
    phone_box = form.locator("#phoneNumberEmailInput")
    pin_box = form.locator("#pin")
    phone_box.wait_for(state="visible", timeout=10000)
    pin_box.wait_for(state="visible", timeout=10000)
    form.locator("#loginBtn").wait_for(state="visible", timeout=10000)

    if not trusted_page(page):
        return False
    if phone_box.is_disabled():
        if not _phones_match(phone_box.input_value(), phone):
            # Change Number opens the verification screen, which sends a text
            # or call and then asks for a code. That step is not automated.
            print("The phone number on the form does not match the saved number.")
            print("Manual intervention is required.")
            return False
        print("Phone number already matches. The phone field was left unchanged.")
    else:
        phone_box.fill(phone)

    if not trusted_page(page):
        return False
    pin_box.fill(pin)
    print("Filled the PIN.")
    return True


def _wait_for_sign_in(page) -> bool | None:
    """Wait until the status checker reports signed in, or a stop screen appears."""
    for _ in range(15):
        if _report_if_login_error(page, submitted=True):
            return None
        if _needs_manual_intervention(page):
            return None
        status = passport.check_login_status(page)
        if status is True:
            return True
        if _active_page_id(page) in MANUAL_PAGE_IDS:
            return None
        try:
            page.wait_for_timeout(1000)
        except Error:
            return None
    if _report_if_login_error(page, submitted=True):
        return None
    if _needs_manual_intervention(page):
        return None
    return passport.check_login_status(page)


def _visible_login_error(page) -> str | None:
    """Return the kind of visible login error, if one is showing."""
    try:
        text = page.locator("body").inner_text()
    except Error:
        return None
    normalized = re.sub(r"\s+", " ", text).strip().lower()
    for kind, phrases in _LOGIN_ERROR_CHECKS:
        if any(phrase in normalized for phrase in phrases):
            return kind
    return None


def _report_if_login_error(page, submitted: bool) -> bool:
    """Print a short stop message. The visible Passport text is not printed."""
    kind = _visible_login_error(page)
    if kind is None:
        return False
    print(f"A login error is visible ({kind}).")
    if submitted:
        print("Stopped. The PIN will not be submitted again.")
    else:
        print("Stopped before submitting the PIN.")
    return True


def _needs_manual_intervention(page) -> bool:
    """Return True for verification, CAPTCHA, or an account-creation form."""
    page_id = _active_page_id(page)
    if page_id in MANUAL_PAGE_IDS:
        return True
    # These inputs live on the sign-in screen, but only count when that screen is showing.
    if page_id == "login" and (
        _is_visible(page, "#login #confirmPin")
        or _is_visible(page, "#login #usernameInput")
    ):
        return True
    selectors = (
        "#acceptLatestTermsPopup.ui-popup-active",
        "iframe[src*='recaptcha']",
        "iframe[src*='hcaptcha']",
        "#px-captcha",
        ".g-recaptcha",
    )
    for selector in selectors:
        if _is_visible(page, selector):
            return True
    try:
        title = page.title().lower()
    except Error:
        return True
    return "captcha" in title


def _active_page_id(page) -> str:
    try:
        active_page = page.locator("div.ui-page-active")
        if active_page.count() == 0:
            return ""
        return active_page.first.get_attribute("id") or ""
    except Error:
        return ""


def _is_visible(page, selector: str) -> bool:
    try:
        match = page.locator(selector)
        return match.count() > 0 and match.first.is_visible()
    except Error:
        return False


def _phones_match(displayed: str, saved: str) -> bool:
    """Compare two phone numbers after removing formatting."""
    displayed_phone = _normalize_phone(displayed)
    saved_phone = _normalize_phone(saved)
    return displayed_phone is not None and displayed_phone == saved_phone


def _normalize_phone(phone: str) -> str | None:
    digits = re.sub(r"\D", "", phone)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10:
        return None
    return digits


def _valid_pin(pin: str) -> bool:
    return bool(re.fullmatch(r"\d{4}", pin))


def main() -> None:
    """Save Keychain values, or open Passport and sign in if needed."""
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "setup":
        setup_credentials()
        return
    if command == "restore":
        passport.open_passport_site(restore_only=True)
        return
    if command:
        print("       python login.py restore")
        print("Usage: python login.py setup")
        print("       python login.py")
        return
    passport.open_passport_site(attempt_login=True)


if __name__ == "__main__":
    main()
