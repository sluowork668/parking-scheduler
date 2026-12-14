"""Open Passport Parking in a visible browser that remembers your login.

Sign in yourself in the browser window. This script does not type your
password, click payment buttons, or print cookies, tokens, or account data.
"""

from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from playwright.sync_api import Error, sync_playwright

PASSPORT_URL = "https://park.passportparking.com"
PROFILE_DIR = Path(__file__).resolve().parent / ".browser-profile"


def visible_url(url: str) -> str:
    """Return the page address without query parameters or fragments.

    Login redirects sometimes put short-lived codes in the query string.
    Those values stay out of the terminal.
    """
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


# Screens that are part of signing in. The parking app only shows these first.
SIGNED_OUT_PAGE_IDS = {"login", "verify", "mobileVerification"}
SIGNED_OUT_TITLES = ("Secure Login", "Code Verification", "Verification -")

# Screens the app opens after a successful sign-in.
SIGNED_IN_PAGE_IDS = {"zoneEntry", "session", "options", "profile", "parkerHistory"}
SIGNED_IN_TITLES = ("Enter Zone", "Active Session")


def check_login_status(page) -> bool | None:
    """Return whether the visible Passport screen looks signed in.

    True means signed in, False means a sign-in screen is showing, and
    None means the screen is not one we can classify. This looks at the
    visible page title and the active screen only. It does not read the
    PIN field, cookies, or tokens.
    """
    try:
        if page.is_closed():
            return None

        active_page = page.locator("div.ui-page-active")
        if active_page.count() == 0:
            return None

        page_id = active_page.first.get_attribute("id") or ""
        title = page.title()
        welcome = is_welcome_screen(page)
    except Error:
        return None

    signed_out = (
        page_id in SIGNED_OUT_PAGE_IDS
        or title.startswith(SIGNED_OUT_TITLES)
        or welcome
    )
    signed_in = page_id in SIGNED_IN_PAGE_IDS or title.startswith(SIGNED_IN_TITLES)
    if signed_in == signed_out:
        return None
    return signed_in


def is_welcome_screen(page) -> bool:
    """Return True only when the three welcome choices are visible.

    Other screens, including a welcome page that is still loading, stay unknown.
    """
    content = _welcome_content(page)
    try:
        if content is None:
            return False
        return all(
            _visible_choice(content, label) is not None
            for label in ("Sign In", "Register", "Continue as Guest")
        )
    except Error:
        return False


def welcome_sign_in_control(page):
    """Return the welcome screen's Sign In control, when that screen is showing."""
    if not is_welcome_screen(page):
        return None
    content = _welcome_content(page)
    if content is None:
        return None
    return _visible_choice(content, "Sign In")


def _welcome_content(page):
    content = page.locator("#mobilewebstart.ui-page-active #guestContent")
    try:
        if content.count() != 1 or not content.is_visible():
            return None
    except Error:
        return None
    return content


def _visible_choice(content, label: str):
    """Return one visible link or button with this exact label."""
    found = None
    for role in ("link", "button"):
        choice = content.get_by_role(role, name=label, exact=True)
        if choice.count() > 1:
            return None
        if choice.count() == 1 and choice.is_visible():
            if found is not None:
                return None
            found = choice
    return found


def format_login_status(status: bool | None) -> str:
    """Turn the checker result into a short label for the terminal."""
    if status is True:
        return "signed in"
    if status is False:
        return "signed out"
    return "unknown"


def describe_passport_cookies(context) -> str | None:
    """Count Passport cookies. Names and values are not included."""
    try:
        cookies = context.cookies(PASSPORT_URL)
    except Error as error:
        print("Could not read the cookie summary.")
        print(f"Details: {error}")
        return None

    session_cookies = sum(1 for cookie in cookies if cookie.get("expires", -1) == -1)
    lasting_cookies = len(cookies) - session_cookies
    return f"{lasting_cookies} with an expiry, {session_cookies} session cookies"


def open_passport_site(attempt_login: bool = False, on_ready=None, *, restore_only=False) -> None:
    """Open Passport Parking and wait until you press Enter.

    attempt_login is used by login.py. on_ready runs only after sign-in
    succeeds. The normal passport.py command leaves both off.
    """
    profile_existed = PROFILE_DIR.exists()
    print(f"Profile directory: {PROFILE_DIR}")
    print(f"Profile already exists: {'yes' if profile_existed else 'no'}")
    print("Starting Chromium with your saved browser profile...")

    try:
        playwright = sync_playwright().start()
    except Error as error:
        print("Could not start Playwright.")
        print(f"Details: {error}")
        return

    context = None
    try:
        try:
            # The same absolute profile folder is reused on every run.
            context = playwright.chromium.launch_persistent_context(
                user_data_dir=str(PROFILE_DIR),
                headless=False,
            )
        except Error as error:
            print("Could not launch Chromium.")
            print(f"Details: {error}")
            return

        restored = describe_passport_cookies(context)
        if restored is not None:
            print(f"Restored Passport cookies: {restored}")

        page = context.pages[0] if context.pages else context.new_page()

        try:
            print(f"Opening {PASSPORT_URL}...")
            page.goto(PASSPORT_URL)
        except Error as error:
            print(f"Could not open {PASSPORT_URL}.")
            print(f"Details: {error}")
            return

        print(f"Page title: {page.title()}")
        print(f"Current URL: {visible_url(page.url)}")
        try:
            page.wait_for_function(
                """() => {
                    const active = document.querySelector("div.ui-page-active");
                    if (!active || !active.id) {
                        return false;
                    }
                    if (active.id !== "mobilewebstart") {
                        return true;
                    }
                    const content = active.querySelector("#guestContent");
                    const text = content ? content.innerText : "";
                    return text.includes("Sign In")
                        && text.includes("Register")
                        && text.includes("Continue as Guest");
                }""",
                timeout=15000,
            )
        except Error:
            pass
        print(f"Login status: {format_login_status(check_login_status(page))}")
        signed_in = False
        if attempt_login or restore_only:
            import session_login

            signed_in = session_login.ensure_signed_in(page, allow_pin=attempt_login and not restore_only)
            if restore_only:
                print("Session restored." if signed_in else "No usable session. No PIN submitted.")
        else:
            print("If you are not signed in, sign in yourself in the browser window.")
            print("This terminal will not ask for your password.")
        if on_ready is not None:
            if signed_in:
                try:
                    on_ready(page)
                except Error:
                    print("The next step stopped because the page changed unexpectedly.")
            else:
                print("The next step did not start because sign-in did not finish.")
        print("Press Enter here when you are done. The next run reuses this profile.")

        try:
            input("Press Enter to close the browser... ")
        except (EOFError, KeyboardInterrupt):
            print()

        final_status = check_login_status(page)
        print(f"Login status before close: {format_login_status(final_status)}")
        if restore_only and not signed_in and final_status is True:
            session_login.ensure_signed_in(page, allow_pin=False)

        before_close = describe_passport_cookies(context)
        if before_close is not None:
            print(f"Passport cookies before close: {before_close}")
            print("Session cookies have no expiry. Chromium removes them on close.")
    finally:
        if context is not None:
            try:
                context.close()
                print("Browser closed.")
                print(f"Profile still present: {'yes' if PROFILE_DIR.exists() else 'no'}")
            except Error as error:
                print("Could not close the browser cleanly.")
                print(f"Details: {error}")
        try:
            playwright.stop()
        except Error as error:
            print("Could not stop Playwright cleanly.")
            print(f"Details: {error}")


if __name__ == "__main__":
    open_passport_site()
