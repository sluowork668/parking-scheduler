"""Exercise synthetic checkout scenarios in an isolated, offline Chromium context."""

import argparse
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

from scheduling.model import plan_task
from scheduling.payment_history import history_path
from scheduling.store import DEFAULT_DATABASE
from scheduling.payment_simulation import AttemptLog, Outcome, simulate_attempt

NOW = datetime(2030, 6, 12, 14, 30, tzinfo=timezone.utc)
SCENARIOS = {
    "approved": Outcome.SUCCESS,
    "declined": Outcome.DECLINED,
    "failed": Outcome.FAILED,
    "disconnect": Outcome.UNKNOWN,
    "missing-receipt": Outcome.UNKNOWN,
    "wrong-total": Outcome.UNKNOWN,
    "wrong-reference": Outcome.UNKNOWN,
    "inactive": Outcome.UNKNOWN,
    "over-limit": Outcome.BLOCKED,
}


def demo_task():
    return plan_task(zone_number="4102", vehicle="Demo Car", duration_minutes=120,
                     when="2030-06-12 10:30", max_charge="5.00", now=NOW - timedelta(hours=1))


def _fixture():
    fields = [
        ("Zone", "4102"), ("License Plate", "MA DEMO01"),
        ("Start", "Wed, Jun 12, 10:30 AM"), ("End", "Wed, Jun 12, 12:30 PM"),
        ("Parking Fee", "$4.00"), ("Convenience Fee", "$0.55"), ("Total Fee", "$4.55"),
    ]
    rows = "".join(
        f'<div class="line-item-sec"><label class="line-item-key">{key}:</label>'
        f'<label class="line-item-value">{value}</label></div>' for key, value in fields
    )
    return f"""
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; form-action 'none'">
    <h2>Offline simulation only</h2>
    <div class="ui-page-active"><section class="ui-popup-active" role="dialog">
      <h1 id="confirmationPopupHeader">Please Confirm</h1>
      <div class="confirmation-items-list">{rows}</div>
      <button type="button" id="demo-submit">Yes</button><button type="button">No</button>
    </section></div><output id="demo-receipt"></output>
    """


class DemoCheckout:
    """Only operate on a newly created about:blank fixture. Never accept a user page."""

    selected_label = "DEMO01 (MA) - Demo Car"
    vehicle_token = "synthetic-car-1"

    def __init__(self, browser, scenario):
        if scenario not in SCENARIOS:
            raise ValueError("Unknown demo scenario.")
        self.context = browser.new_context(offline=True, service_workers="block")
        self.context.route("**/*", lambda route: route.abort())
        self.page = self.context.new_page()
        self.page.set_content(_fixture())
        self.page.evaluate("""scenario => {
            window.submissions = 0;
            const submit = document.querySelector('#demo-submit');
            submit.addEventListener('click', () => {
                window.submissions++;
                submit.disabled = true;
                if (['disconnect', 'missing-receipt'].includes(scenario)) return;
                const status = ['declined','failed'].includes(scenario) ? scenario : 'approved';
                document.querySelector('#demo-receipt').textContent = JSON.stringify({
                    status, active: status === 'approved' && scenario !== 'inactive',
                    reference: scenario === 'wrong-reference' ? 'other' : submit.dataset.reference,
                    cents: scenario === 'wrong-total' ? 456 : 455
                });
            });
        }""", scenario)
        self.scenario = scenario

    def simulate_submit(self, reference):
        if self.page.url != "about:blank":
            raise RuntimeError("Unexpected demo page.")
        button = self.page.locator("#demo-submit")
        button.evaluate("(e, ref) => e.dataset.reference = ref", reference)
        button.click(timeout=1000)
        if self.scenario == "disconnect":
            raise ConnectionError("Simulated lost response.")
        return self.page.locator("#demo-receipt").evaluate("e => JSON.parse(e.textContent || 'null')")

    def close(self):
        self.context.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save-history", action="store_true",
                        help="Keep simulated attempts in the local dashboard history.")
    args = parser.parse_args()
    print("OFFLINE SIMULATION ONLY. No real parking or charges.")
    with TemporaryDirectory() as folder, sync_playwright() as pw:
        browser = pw.chromium.launch()
        for scenario, expected in SCENARIOS.items():
            checkout = DemoCheckout(browser, scenario)
            try:
                task = demo_task()
                if scenario == "over-limit":
                    task = replace(task, max_charge_cents=454)
                if args.save_history:
                    # Each scenario is a separate fictional vehicle at the same fixed time.
                    checkout.vehicle_token = f"demo-{task.id}"
                    log = AttemptLog(history_path(DEFAULT_DATABASE))
                else:
                    log = AttemptLog(Path(folder) / f"{scenario}.sqlite")
                result = simulate_attempt(checkout, task, log, NOW)
                count = checkout.page.evaluate("window.submissions")
                print(f"{scenario:18} {result.value:12} simulated submissions: {count}")
                if result != expected or count != int(expected != Outcome.BLOCKED):
                    raise RuntimeError("Unexpected simulation outcome.")
                if scenario == "disconnect":
                    checkout.close()
                    checkout = DemoCheckout(browser, "approved")
                    replay = simulate_attempt(checkout, task, AttemptLog(log.path), NOW)
                    print(f"{'restart after loss':18} {replay.value:12} simulated submissions: "
                          f"{checkout.page.evaluate('window.submissions')}")
                    if replay != Outcome.DUPLICATE or checkout.page.evaluate("window.submissions"):
                        raise RuntimeError("Replay protection failed.")
            finally:
                checkout.close()
        browser.close()


if __name__ == "__main__":
    main()
