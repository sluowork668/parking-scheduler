"""Exercise only synthetic checkout pages, disposable logs and a fixed clock."""

import multiprocessing
import sqlite3
from dataclasses import replace
from datetime import timedelta

import pytest
from playwright.sync_api import sync_playwright

from scheduling.payment_simulation import AttemptLog, Outcome, simulate_attempt
from tools.payment_demo import DemoCheckout, NOW, SCENARIOS, demo_task


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        chromium = pw.chromium.launch()
        yield chromium
        chromium.close()


@pytest.fixture
def checkout(browser, request):
    instance = DemoCheckout(browser, getattr(request, "param", "approved"))
    yield instance
    instance.close()


@pytest.fixture
def journal(tmp_path):
    return AttemptLog(tmp_path / "attempts.sqlite")


def submissions(checkout):
    return checkout.page.evaluate("window.submissions")


@pytest.mark.parametrize("checkout", SCENARIOS, indirect=True)
def test_simulated_outcomes_and_replay(checkout, journal):
    task = demo_task()
    expected = SCENARIOS[checkout.scenario]
    if checkout.scenario == "over-limit":
        task = replace(task, max_charge_cents=454)
    assert checkout.context.cookies() == []
    assert checkout.page.url == "about:blank"
    assert simulate_attempt(checkout, task, journal, NOW) == expected
    reopened = AttemptLog(journal.path)
    if expected == Outcome.BLOCKED:
        assert reopened.outcome(task.id) is None
        assert submissions(checkout) == 0
    else:
        assert reopened.outcome(task.id) == expected
        assert simulate_attempt(checkout, task, reopened, NOW) == Outcome.DUPLICATE
        assert submissions(checkout) == 1
    assert b"DEMO01" not in journal.path.read_bytes()


@pytest.mark.parametrize("change", [
    {"zone_number": "4103"}, {"vehicle": "Another Car"}, {"duration_minutes": 60},
    {"max_charge_cents": None}, {"max_charge_cents": 0}, {"repeat_days": "01"},
    {"scheduled_at": NOW - timedelta(minutes=1)}, {"status": "canceled"},
])
def test_ineligible_tasks_do_not_submit(checkout, journal, change):
    task = replace(demo_task(), **change)
    assert simulate_attempt(checkout, task, journal, NOW) == Outcome.BLOCKED
    assert submissions(checkout) == 0
    assert journal.outcome(task.id) is None


def test_changed_quote_within_limit_still_stops(checkout, journal, monkeypatch):
    reserve = journal.reserve

    def reprice(*args):
        reserved = reserve(*args)
        checkout.page.evaluate("""() => {
            const rows = document.querySelectorAll('.line-item-value');
            rows[4].textContent = '$4.10';
            rows[6].textContent = '$4.65';
        }""")
        return reserved

    monkeypatch.setattr(journal, "reserve", reprice)
    task = demo_task()
    assert simulate_attempt(checkout, task, journal, NOW) == Outcome.BLOCKED
    assert journal.outcome(task.id) == Outcome.BLOCKED
    assert submissions(checkout) == 0


def test_overlapping_occurrence_and_adjacent_time(journal):
    first = demo_task()
    assert journal.reserve(first, "demo", 455)
    assert not journal.reserve(replace(first, id="new", scheduled_at=NOW + timedelta(minutes=119)),
                               "demo", 455)
    assert journal.reserve(replace(first, id="next", scheduled_at=NOW + timedelta(minutes=120)),
                           "demo", 455)


def _compete(path, barrier, results):
    log = AttemptLog(path)
    task = demo_task()
    barrier.wait(timeout=10)
    results.put(log.reserve(task, "demo", 455))


def test_two_processes_only_one_claims_the_same_vehicle(journal):
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(2)
    results = context.Queue()
    workers = [context.Process(target=_compete, args=(journal.path, barrier, results)) for _ in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(15)
        assert worker.exitcode == 0
    assert sorted(results.get(timeout=2) for _ in workers) == [False, True]


def test_crash_after_click_is_not_replayed(checkout, browser, journal, monkeypatch):
    task = demo_task()
    submit = checkout.simulate_submit

    def crash(reference):
        assert AttemptLog(journal.path).outcome(task.id) == Outcome.UNKNOWN
        submit(reference)
        raise SystemExit

    monkeypatch.setattr(checkout, "simulate_submit", crash)
    with pytest.raises(SystemExit):
        simulate_attempt(checkout, task, journal, NOW)
    assert submissions(checkout) == 1
    fresh = DemoCheckout(browser, "approved")
    try:
        assert simulate_attempt(fresh, task, AttemptLog(journal.path), NOW) == Outcome.DUPLICATE
        assert submissions(fresh) == 0
        assert journal.outcome(task.id) == Outcome.UNKNOWN
    finally:
        fresh.close()


@pytest.mark.parametrize("method", ["reserve", "finish"])
def test_database_failure(checkout, journal, monkeypatch, method):
    task = demo_task()

    def fail(*args):
        raise sqlite3.OperationalError("Simulated write failure")

    monkeypatch.setattr(journal, method, fail)
    result = simulate_attempt(checkout, task, journal, NOW)
    if method == "reserve":
        assert result == Outcome.BLOCKED
        assert submissions(checkout) == 0
    else:
        assert result == Outcome.UNKNOWN
        assert journal.outcome(task.id) == Outcome.UNKNOWN
        assert simulate_attempt(checkout, task, journal, NOW) == Outcome.DUPLICATE
        assert submissions(checkout) == 1
