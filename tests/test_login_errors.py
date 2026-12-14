"""Offline checks for visible Passport login errors.

These tests use mocked text or a local HTML document. They do not open
Passport, read the Keychain, or make a network request.
"""

import pytest
from playwright.sync_api import sync_playwright

import login
import passport
import session_login

NORMAL_LOGIN_TEXT = (
    "Secure Login Please enter your PIN "
    "This is the same PIN you would use with our voice system"
)
HIDDEN_ERROR_TEXT = (
    "The PIN you entered is incorrect. Invalid Pin. "
    "failed attempts exceeded the limit. Your account has been locked out."
)


class _TextBody:
    def __init__(self, text: str) -> None:
        self.text = text

    def inner_text(self) -> str:
        return self.text


class _TextPage:
    def __init__(self, text: str) -> None:
        self.body = _TextBody(text)

    def locator(self, selector: str) -> _TextBody:
        if selector != "body":
            raise AssertionError(selector)
        return self.body


def test_visible_error_phrases_are_classified() -> None:
    cases = {
        "Invalid Pin": "invalid PIN",
        "The PIN you entered is incorrect. Please try again.": "incorrect PIN",
        "Either the phone number or PIN you entered is incorrect.": "incorrect PIN",
        "failed attempts exceeded the limit": "attempt limit",
        "Login attempts are limited. You have 1 attempts remaining.": "attempt limit",
        "Your account has been locked out.": "account lock",
        "Locked Account": "account lock",
        "account locked": "account lock",
    }
    for text, kind in cases.items():
        assert login._visible_login_error(_TextPage(text)) == kind


def test_ordinary_login_text_is_not_an_error() -> None:
    harmless = (
        NORMAL_LOGIN_TEXT,
        "This zone is closed to parking at this time.",
        "You have exceeded the maximum number of cards you can add.",
        "The number of minutes you are extending is exceeding the maximum parking time.",
    )
    for text in harmless:
        assert login._visible_login_error(_TextPage(text)) is None


LOGIN_DOCUMENT = """
<!DOCTYPE html>
<html>
<head><title>Secure Login</title></head>
<body>
<script>
var storedMessage = "%s";
</script>
<div id="login" class="ui-page-active">
  <h1>Secure Login</h1>
  <label for="phoneNumberEmailInput">Phone Number</label>
  <input id="phoneNumberEmailInput" disabled value="5555550100">
  <input id="usernameInput" style="display:none">
  <label for="pin">Please enter your PIN</label>
  <input id="pin" type="password">
  <input id="confirmPin" style="display:none">
  <button id="loginBtn" type="button">Sign In</button>
  <p id="loginError" hidden></p>
</div>
<script>
window.signInClicks = 0;
document.getElementById("loginBtn").addEventListener("click", () => {
  window.signInClicks += 1;
  const error = document.getElementById("loginError");
  error.hidden = false;
  error.textContent = window.errorAfterClick || "";
});
</script>
</body>
</html>
""" % HIDDEN_ERROR_TEXT


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        chromium = playwright.chromium.launch(headless=True)
        yield chromium
        chromium.close()


@pytest.fixture
def page(browser, monkeypatch, tmp_path):
    monkeypatch.setattr(login, "PAUSE", tmp_path / "pause")
    tab = browser.new_page()
    tab.route("**/*", lambda route: route.fulfill(content_type="text/html", body=LOGIN_DOCUMENT))
    tab.goto(passport.PASSPORT_URL)
    yield tab
    tab.close()


def test_hidden_page_text_is_not_a_visible_error(page) -> None:
    page.set_content(LOGIN_DOCUMENT)
    assert login._visible_login_error(page) is None


@pytest.mark.parametrize(
    ("message", "kind"),
    (
        ("Invalid Pin", "invalid PIN"),
        ("The PIN you entered is incorrect. Please try again.", "incorrect PIN"),
        ("failed attempts exceeded the limit", "attempt limit"),
        ("Your account has been locked out.", "account lock"),
        ("Locked Account", "account lock"),
    ),
)
def test_visible_login_message_is_detected(page, message: str, kind: str) -> None:
    page.set_content(LOGIN_DOCUMENT)
    page.locator("#loginError").evaluate(
        "(element, text) => { element.hidden = false; element.textContent = text; }",
        message,
    )
    assert login._visible_login_error(page) == kind


def test_existing_error_stops_before_submitting(page, monkeypatch, capsys) -> None:
    def fail_if_called():
        raise AssertionError("credentials were requested")

    monkeypatch.setattr(login, "_load_credentials", fail_if_called)
    page.set_content(LOGIN_DOCUMENT)
    page.locator("#loginError").evaluate(
        """(element) => {
            element.hidden = false;
            element.textContent = "failed attempts exceeded the limit";
        }"""
    )

    assert login.login_if_needed(page) is False
    assert page.evaluate("window.signInClicks") == 0
    output = capsys.readouterr().out
    assert "Stopped before submitting the PIN." in output
    assert "Clicked Sign In." not in output
    assert HIDDEN_ERROR_TEXT not in output


def test_one_submission_stops_when_the_error_appears(page, monkeypatch, capsys) -> None:
    monkeypatch.setattr(login, "_load_credentials", lambda: ("5555550100", "1234"))
    page.set_content(LOGIN_DOCUMENT)
    page.evaluate(
        "() => { window.errorAfterClick = 'The PIN you entered is incorrect. Please try again.'; }"
    )

    assert login.login_if_needed(page) is False
    assert page.evaluate("window.signInClicks") == 1
    output = capsys.readouterr().out
    assert output.count("Clicked Sign In.") == 1
    assert "Stopped. The PIN will not be submitted again." in output
    assert "1234" not in output
    assert "5555550100" not in output


@pytest.fixture
def vault(monkeypatch):
    entries = {}
    monkeypatch.setattr(login.keyring, "get_password", lambda s, k: entries.get(k))
    monkeypatch.setattr(login.keyring, "set_password", lambda s, k, v: entries.update({k: v}))
    monkeypatch.setattr(login.keyring, "delete_password", lambda s, k: entries.pop(k))
    monkeypatch.setattr(login, "_load_credentials", lambda: pytest.fail("Unexpected PIN request"))
    return entries


SIGNED_IN = '<title>Enter Zone</title><div class="ui-page-active" id="zoneEntry">Zone</div>'


def test_restore_session_across_contexts(page, browser, vault, capsys):
    page.set_content(SIGNED_IN)
    page.context.add_cookies([dict(name="example", value="mock-session", secure=True,
                                   httpOnly=True, url=passport.PASSPORT_URL)])
    assert session_login.ensure_signed_in(page, allow_pin=True)
    assert session_login.SESSION in vault
    other = browser.new_page()
    try:
        def respond(route):
            valid = "example=mock-session" in route.request.all_headers().get("cookie", "")
            route.fulfill(content_type="text/html", body=SIGNED_IN if valid else LOGIN_DOCUMENT)
        other.route("**/*", respond)
        other.goto(passport.PASSPORT_URL)
        assert passport.check_login_status(other) is False
        assert session_login.ensure_signed_in(other, allow_pin=True)
        assert passport.check_login_status(other) is True
        assert "mock-session" not in capsys.readouterr().out
    finally:
        other.close()


def test_expired_session_falls_back_once_then_pauses(page, vault, monkeypatch):
    vault[session_login.SESSION] = '{"saved":0,"cookies":[]}'
    monkeypatch.setattr(login, "_load_credentials", lambda: ("5555550100", "1234"))
    page.evaluate("window.errorAfterClick = 'Invalid PIN'")
    assert not session_login.ensure_signed_in(page, allow_pin=True)
    assert page.evaluate("window.signInClicks") == 1
    assert login.PAUSE.exists()
    assert session_login.SESSION not in vault
    page.reload()
    assert not session_login.ensure_signed_in(page, allow_pin=True)
    assert page.evaluate("window.signInClicks") == 0


def test_server_rejects_session_then_login_succeeds(page, vault, monkeypatch):
    page.set_content(SIGNED_IN)
    page.context.add_cookies([dict(name="expired", value="mock", secure=True, url=passport.PASSPORT_URL)])
    assert session_login.ensure_signed_in(page)
    page.context.clear_cookies()
    page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=LOGIN_DOCUMENT + """
        <script>document.querySelector('#loginBtn').onclick = () => {
        document.title = 'Enter Zone'; document.querySelector('#login').id = 'zoneEntry'
        }</script>"""))
    page.reload()
    monkeypatch.setattr(login, "_load_credentials", lambda: ("5555550100", "1234"))
    assert session_login.ensure_signed_in(page, allow_pin=True)
    assert page.evaluate("window.signInClicks") == 1
    assert not login.PAUSE.exists()


def test_restore_only_never_requests_pin(page, vault):
    assert not session_login.ensure_signed_in(page)
    assert page.evaluate("window.signInClicks") == 0


@pytest.mark.parametrize("screen", ["verify", "mobileVerification", "captcha", "wrong-origin"])
def test_security_checks_stop_before_keychain(page, screen, vault, monkeypatch):
    if screen == "wrong-origin":
        page.goto("https://example.invalid/")
    elif screen == "captcha":
        page.evaluate("document.title='CAPTCHA'")
    else:
        page.locator("#login").evaluate("(el,id) => el.id=id", screen)
    monkeypatch.setattr(login.keyring, "get_password", lambda *a: pytest.fail("Keychain accessed"))
    assert not session_login.ensure_signed_in(page, allow_pin=True)
    assert page.evaluate("window.signInClicks") == 0


def test_setup_resets_pause_and_removes_previous_session(tmp_path, vault, monkeypatch):
    monkeypatch.setattr(login, "PAUSE", tmp_path / "paused")
    login.PAUSE.touch()
    vault[session_login.SESSION] = "old"
    responses = iter(["5555550100", "1234", "1234"])
    monkeypatch.setattr(login.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(login.getpass, "getpass", lambda prompt: next(responses))
    login.setup_credentials()
    assert not login.PAUSE.exists()
    assert session_login.SESSION not in vault
    assert login.keyring.get_password(login.SERVICE_NAME, login.PIN_ACCOUNT) == "1234"
