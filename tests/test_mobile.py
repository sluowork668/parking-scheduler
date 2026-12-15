"""Exercise the phone listener using a synthetic Serve identity and disposable data."""

import json
from http.client import HTTPConnection
from unittest.mock import Mock

import pytest
from playwright.sync_api import expect, sync_playwright

from dashboard.mobile import Bridge, policy
from dashboard.server import Dashboard, PhoneHandler
from auto_pay import _binding

HOST = 'demo.example.ts.net:8443'
LOGIN = 'driver@example.org'
ORIGIN = 'https://' + HOST


@pytest.fixture
def phone(tmp_path):
    config = tmp_path / "mobile.json"
    with Dashboard(tmp_path / "test.sqlite", 0, enable_payments=True) as dashboard:
        dashboard.worker = Mock()
        dashboard.worker.is_alive.return_value = True
        bridge = Bridge(dashboard, PhoneHandler, config=config, port=0)
        bridge.refresh()
        assert not bridge.listener
        config.write_text(json.dumps(policy(HOST, LOGIN)))
        config.chmod(0o600)
        bridge.refresh()
        try:
            yield bridge
        finally:
            bridge.close()


def request(phone, path, body=None, login=LOGIN, origin=ORIGIN, host=HOST):
    conn = HTTPConnection(*phone.listener.server_address, timeout=5)
    headers = {'Host':host, 'Content-Type':'application/json'}
    if origin:
        headers['Origin'] = origin
    if login:
        headers['Tailscale-User-Login'] = login
    try:
        conn.request('GET' if body is None else 'POST', path, body, headers)
        res = conn.getresponse()
        return res.status, res.getheader("Content-Type"), res.read()
    finally:
        conn.close()


def test_phone_boundaries(phone):
    assert phone.listener.server_address[0] == '127.0.0.1'
    for page in ("/", "/analytics.html"):
        assert b'rel="apple-touch-icon" sizes="180x180" href="/apple-touch-icon.png"' in request(phone, page)[2]
    status, mime, icon = request(phone, "/apple-touch-icon.png")
    assert status == 200 and mime.startswith("image/png")
    assert icon.startswith(b"\x89PNG\r\n\x1a\n") and icon[16:24] == (180).to_bytes(4, "big") * 2
    for options in [dict(login=None), dict(login='other'), dict(host='evil.example'),
                    dict(origin='https://evil.example')]:
        assert request(phone, '/api/tasks', **options)[0] == 403
    for path in ('/api/service','/api/history/import','/api/history/sync','/api/activity/../'):
        assert request(phone, path)[0] == 403
        assert request(phone, path, '{}')[0] == 403
    assert request(phone, '/api/power', '{}', origin=None)[0] == 403
    assert request(phone, '/api/power', '{"mode":"off"}')[0] == 200
    phone.config.unlink()
    assert request(phone, '/api/tasks')[0] == 403
    phone.refresh()
    assert not phone.listener


def test_phone_view(phone, monkeypatch):
    def decline(task):
        pytest.fail("Phone invoked native Mac dialog")
    monkeypatch.setattr("dashboard.server.approve_once", decline)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            tab = browser.new_page(viewport={"width":390,"height":844}, is_mobile=True, has_touch=True)
            tab.set_default_timeout(5000)
            cdp = tab.context.new_cdp_session(tab)
            cdp.send("WebAuthn.enable")
            cdp.send("WebAuthn.addVirtualAuthenticator", {"options": {
                "protocol":"ctap2", "transport":"internal","hasResidentKey":True,
                "hasUserVerification":True,"isUserVerified":True,"automaticPresenceSimulation":True}})
            proofs = []
            def serve(route):
                req = route.request
                assert req.url.startswith(ORIGIN + '/')
                if req.url.endswith("/mobile/finish"):
                    proofs.append(req.post_data)
                status, mime, body = request(phone,req.url[len(ORIGIN):],req.post_data,
                                              origin=req.headers.get("origin"))
                route.fulfill(status=status,content_type=mime,body=body)
            tab.route("**/*", serve)
            tab.goto(ORIGIN + '/')
            expect(tab.locator('#connection')).to_have_text('Private remote')
            expect(tab.locator('#paymentMode')).to_have_value('dry_run')
            tab.click('.phone-links a[href="#schedule"]')
            tab.fill('#vehicle', 'Demo Car')
            tab.fill('#date', '2030-06-12')
            tab.select_option('#paymentMode','auto_pay')
            tab.fill('#maxCharge','5.00')
            tab.click('#save')
            expect(tab.locator('#phoneConfirm')).to_have_text("Create passkey")
            tab.click("#phoneConfirm")
            expect(tab.locator('#phoneTitle')).to_have_text("Confirm Auto Pay")
            expect(tab.locator('#phoneTerms')).to_contain_text("$5.00 USD")
            expect(tab.locator('#phoneConfirm')).to_be_disabled()
            tab.click("#phoneCancel")
            assert not phone.dashboard.store.list_tasks()
            tab.click("#passkeyTest")
            tab.click("#phoneConfirm")
            expect(tab.locator("#passkeyNote")).to_contain_text("verified")
            assert not phone.dashboard.store.list_tasks()
            tab.click("#save")
            tab.check("#phoneAgree")
            tab.click("#phoneConfirm")
            expect(tab.locator("#upcomingCount")).to_have_text("1")
            saved, = phone.dashboard.store.list_tasks()
            assert saved.payment_approval == _binding(saved) and saved.max_charge_cents == 500
            assert request(phone, '/api/mobile/finish', proofs[-1])[0] == 400
            assert len(phone.dashboard.store.list_tasks()) == 1
            tab.click(".row")
            tab.click("#cancel")
            tab.click("#cancel")
            expect(tab.locator("#upcomingCount")).to_have_text("0")
            tab.select_option('#paymentMode','dry_run')
            tab.click('#save')
            expect(tab.locator('#upcomingCount')).to_have_text('1')
            tab.click('.row')
            tab.click('#cancel')
            tab.click('#cancel')
            expect(tab.locator('#upcomingCount')).to_have_text('0')
            assert all(t.status == 'canceled' for t in phone.dashboard.store.list_tasks())
            tab.click('a[href="/analytics.html"]')
            expect(tab.locator('#connection')).to_have_text('Private remote')
            expect(tab.locator('#sync')).to_be_hidden()
            expect(tab.locator('#importOpen')).to_be_hidden()
        finally:
            browser.close()


def test_no_direct_payment_or_changed_terms(phone):
    payload = dict(mode="auto_pay", zone="4102", vehicle="Demo", when="2030-06-12 12:30",
                   minutes="60", maxCharge="4.55")
    assert request(phone, '/api/tasks', json.dumps(payload))[0] == 400
    for change in [dict(repeat='daily'), dict(maxCharge=''), dict(maxCharge='0')]:
        assert request(phone, '/api/mobile/review', json.dumps(payload | change))[0] == 400
    def begin():
        return json.loads(request(phone, '/api/mobile/review', json.dumps(payload))[2])['token']
    def finish(token, **changes):
        body = dict(action="register", credential="invalid", token=token)
        return request(phone, '/api/mobile/finish', json.dumps(body | changes))
    assert finish(begin(), maxCharge="9.00")[0] == 400
    assert finish(begin(), action="authorize")[0] == 400
    assert finish(begin())[0] == 400
    token = begin()
    pending = phone.listener.approval.pending
    pending[token] = (0, *pending[token][1:])
    assert b"expired" in finish(token)[2]
    assert not phone.dashboard.store.list_tasks()
