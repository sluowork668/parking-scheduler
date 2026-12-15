"""Offline analytics using fictional receipts and isolated databases."""

import csv
from io import StringIO
from threading import Thread

import pytest
from playwright.sync_api import sync_playwright, expect

from dashboard.server import Dashboard
from scheduling.analytics import import_history
from scheduling.model import SchedulingError
from scheduling.payment_history import PaymentHistory

HEADER = "Tran Number,Date,Zone,Name,Entry Time,Duration,Parking Fee,Convenience Fee:,Discounted Fee,Total Fee,Payment Info,Space/LPN\n"
FIRST = '12345678,1/1/24,0012,"Main, North",10:00 AM,1 hour and 15 minutes,$2.50,$0.50,$0.00,$3.00,PRIVATE,PLATE\n'
SECOND = "12345679,2/1/24,234,Test,11:30 AM,30 minutes,1.00,0.50,0.00,1.50,PRIVATE,PLATE\n"
SAMPLE = HEADER + FIRST + SECOND


def test_import_is_reporting_only(tmp_path):
    h = PaymentHistory(tmp_path / "history.sqlite")
    assert import_history(h.path, SAMPLE)["added"] == 2
    assert not h.path.exists()
    assert import_history(h.path, SAMPLE + FIRST, commit=True) == dict(added=2, cents=450, duplicates=1)
    assert import_history(h.path, SAMPLE, commit=True)["added"] == 0
    assert h.unresolved() is None
    assert h.read()["paidCents"] == 450
    rows = h.read(analytics=True)["payments"]
    assert rows[1]["minutes"] == 75 and rows[1]["zone"] == "0012"
    assert rows[1]["start"] == "2024-01-01T10:00:00-05:00"
    for field in ("PRIVATE", "PLATE", "12345678"):
        assert field not in str(rows)
    with pytest.raises(SchedulingError):
        import_history(h.path, SAMPLE.replace("0012", "9999"), commit=True)
    assert h.read()["paidCents"] == 450


@pytest.mark.parametrize("bad", ["", "garbage",
    SAMPLE.replace("Payment Info", "Status").replace("PRIVATE", "Refunded"),
    SAMPLE.replace("Payment Info", "Currency").replace("PRIVATE", "CAD"), SAMPLE.replace("1.50", "1.51"),
    SAMPLE.replace("Test", "=bad"), SAMPLE.replace("30 minutes", "-1"), SAMPLE.replace("11:30 AM", "invalid"),
    SAMPLE.replace("2/1/24", "3/10/24").replace("11:30 AM", "2:30 AM"), SAMPLE.replace("0.00", "0.10")])
def test_reject_whole_bad_file(tmp_path, bad):
    history = PaymentHistory(tmp_path / "history.sqlite")
    with pytest.raises(SchedulingError):
        import_history(history.path, bad, commit=True)
    assert not history.path.exists()


def test_analytics_ui(tmp_path):
    with Dashboard(tmp_path / "tasks.sqlite", 0) as server, sync_playwright() as pw:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        browser = pw.chromium.launch()
        try:
            url = "http://" + server.address
            tab = browser.new_page()
            tab.set_default_timeout(4000)
            errors = []
            tab.on("pageerror", lambda e: errors.append(str(e)))
            assert tab.request.post(url+"/api/history/import", headers={"Origin":"https://example.invalid"},
                                    data={"csv": SAMPLE}).status == 403
            tab.goto(url)
            tab.click('a[href="/analytics.html"]')
            expect(tab.locator("#plot")).to_contain_text("No paid sessions")
            tab.click("#importOpen")
            tab.set_input_files("#file", {"name":"demo.csv","mimeType":"text/csv","buffer":SAMPLE.encode()})
            expect(tab.locator("#previewImport")).to_contain_text("2 new")
            assert not server.history.path.exists()
            tab.click("#confirmImport")
            expect(tab.locator("#previewImport")).to_contain_text("Imported 2")
            tab.click("#close")
            expect(tab.locator("#stats strong")).to_have_text(["$4.50","$0.00","2","1.75","$2.25","$2.57"])
            expect(tab.locator("#fees")).to_contain_text("77.8%")
            tab.select_option("#group", "week")
            tab.locator("#plot svg").press("ArrowRight")
            tab.click("#sortTotal")
            expect(tab.locator("tbody tr").first).to_contain_text("0012")
            with tab.expect_download() as event:
                tab.click("#export")
            downloaded = event.value.path().read_text(encoding="utf-8-sig")
            assert len(list(csv.reader(StringIO(downloaded)))) == 3
            assert import_history(server.history.path, downloaded)["duplicates"] == 2
            tab.locator(".zone").first.click()
            expect(tab.locator("tbody tr")).to_have_count(1)
            tab.fill("#search", "Test")
            expect(tab.locator("tbody tr")).to_contain_text("234")
            tab.select_option("#range", "custom")
            tab.fill("#from", "2024-01-01")
            tab.fill("#to", "2024-01-31")
            expect(tab.locator("#ringTotal")).to_have_text("$3.00")
            tab.select_option("#range", "all")
            for width in (1360, 1024, 820, 390, 320):
                tab.set_viewport_size({"width": width,"height":800})
                assert tab.evaluate("document.documentElement.scrollWidth") <= width
            tab.click('a[href="/"]')
            expect(tab.locator("#totalSpent")).to_have_text("$4.50")
            expect(tab.locator("#totalCount")).to_have_text("0")
            assert not errors
        finally:
            browser.close()
            server.shutdown()
            thread.join()


def test_sync_coverage_and_rollback(tmp_path, monkeypatch):
    from dashboard import passport_sync as ps
    with Dashboard(tmp_path / "tasks.sqlite", 0) as server:
        monkeypatch.setattr(ps, "fetch", lambda: SAMPLE)
        assert ps.sync(server)["added"] == 2
        assert ps.sync(server)["duplicates"] == 2
        stamp = ps.last_sync(server.history.path)
        assert stamp
        monkeypatch.setattr(ps, "fetch", lambda: HEADER + FIRST.replace("12345678", "88888888"))
        with pytest.raises(SchedulingError, match="incomplete"):
            ps.sync(server)
        assert ps.last_sync(server.history.path) == stamp
        assert server.history.read()["paidCents"] == 450
        with ps.BUSY, pytest.raises(SchedulingError, match="progress"):
            ps.sync(server)


def test_sync_pagination():
    from dashboard import passport_sync as ps
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_content("""<main><label id="totalParkerHistoryPagesLabel">Page 1/2</label>
            <table id="results"></table><button id="reportNext" onclick="fill(2)">Next</button></main>""")
        page.evaluate("""fields => {
          window.fill = n => {
            totalParkerHistoryPagesLabel.textContent = 'Page '+n+'/2';
            results.innerHTML = '<tr>'+fields.map(f=>'<th>'+f+'</th>').join('')+'</tr>';
            for (let i=0; i<(n===1?40:1); i++) {
              const row = results.insertRow();
              for (const k of fields) row.insertCell().textContent =
                  k==='Tran Number' ? String(n*100+i) : k==='Payment Info' ? 'PRIVATE' : 'demo';
            }
          };
          fill(1);
        }""", ps.FIELDS + ["Payment Info"])
        report = ps.pages(page.locator("main"), lambda: None)
        assert len(report.splitlines()) == 42 and "PRIVATE" not in report
        browser.close()
