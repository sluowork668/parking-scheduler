"""Offline checks for parking preparation.

These tests use a local HTML document. They do not open Passport, read
the Keychain, or make a network request.
"""

import pytest
from playwright.sync_api import sync_playwright

import parking

APP_HTML = """
<!DOCTYPE html>
<html>
<head>
  <title>Enter Zone</title>
  <style>
    .ui-page { display: none; }
    .ui-page-active { display: block; }
    #popupContainer { display: none; }
    #popupContainer.ui-popup-active { display: block; }
  </style>
</head>
<body>
  <div id="options" class="ui-page ui-page-active">
    <a href="#" id="enterZone">Enter Zone</a>
  </div>
  <div id="zoneEntry" class="ui-page">
    <input id="zoneNumber">
    <a href="#" class="ui-btn" id="zoneNext"><span class="ui-btn-text">Continue</span></a>
  </div>
  <div id="zoneSelect" class="ui-page">
    <a href="#" class="selectZone"><span class="zoneDescription">Cambridge 6840</span></a>
    <a href="#" class="selectZone"><span class="zoneDescription">Cambridge 16840</span></a>
  </div>
  <div id="zoneInfoPage" class="ui-page">
    <h1 id="zi_zoneName"></h1>
    <div id="zi_zoneno"></div>
    <div id="zi_freeform_info"></div>
    <a href="#" class="ui-btn" id="zi_selectZone"><span class="ui-btn-text">Select Zone</span></a>
  </div>
  <div id="vehicleManagement" class="ui-page">
    <div class="zoneInfoLabel"></div>
    <div id="selectVehicleLabel"></div>
    <a href="#" class="selectVehicle"><span class="vehicleDescription">Blue Car</span></a>
    <a href="#" class="selectVehicle"><span class="vehicleDescription">Blue Car 2</span></a>
    <button type="button" id="purchase">Purchase</button>
  </div>
  <div id="spaceEntry" class="ui-page">
    <label for="spaceNumber">Space number</label>
    <input id="spaceNumber">
  </div>
  <div id="lengthOfStay" class="ui-page">
    <div id="lengthOfStayDesc"></div>
    <a href="#" class="shortcutButton" id="shortcut">2 hours</a>
    <div id="zoneWarningMessage">2 hour maximum</div>
  </div>
  <div id="durationPickerPage" class="ui-page">
    <div id="dayTimeText"><span class="timepickerTimeValue">0</span></div>
    <div id="hourTimeText"><span class="timepickerTimeValue">0</span></div>
    <div id="minTimeText"><span class="timepickerTimeValue">0</span></div>
    <a href="#" class="ui-btn" id="hourPlus">+</a>
    <a href="#" class="ui-btn" id="minPlus">+</a>
    <a href="#" class="ui-btn" id="pickerNext">Next</a>
    <div id="durationShow"></div>
    <button type="button" id="startParking">Start Parking</button>
  </div>
  <div id="session" class="ui-page">
    <div id="sessionParkedZone">Already parked in 6840</div>
  </div>
  <div id="paymentMethod" class="ui-page">
    <button type="button" id="payNow">Pay Now</button>
  </div>
  <div id="creditCard" class="ui-page"></div>
  <div id="zoneCashPurchase" class="ui-page"></div>

  <div id="popupContainer" class="ui-popup-container" role="dialog">
    <div id="platePopup" class="confirmationPopupIdentify" role="dialog">
      <h1 class="ui-title" id="plateTitle">General Message</h1>
      <p id="plateBody">Please verify your license plate and state.</p>
      <a href="#" class="ui-btn" id="plateClose"><span class="ui-btn-text">Close</span></a>
      <a href="#" class="ui-btn" id="plateCancel"><span class="ui-btn-text">Cancel</span></a>
      <a href="#" class="ui-btn" id="plateContinue"><span class="ui-btn-text">Continue</span></a>
    </div>
  </div>
  <div id="extraPopup" role="dialog" hidden>
    <h1>Important Notice</h1>
    <p>A different message is open.</p>
    <a href="#" class="ui-btn" id="extraContinue"><span class="ui-btn-text">Continue</span></a>
  </div>

  <script>
    window.flow = {
      zoneSubmit: "popup",
      infoZone: "",
      afterVehicle: "picker",
      keepPopup: false,
      extraDialog: false,
      popupTitle: "General Message",
      popupBody: "Please verify your license plate and state."
    };
    window.clicks = {
      enterZone: 0,
      zoneNext: 0,
      listedZone: 0,
      selectZone: 0,
      vehicle: 0,
      hourPlus: 0,
      minPlus: 0,
      pickerNext: 0,
      startParking: 0,
      payNow: 0,
      purchase: 0,
      shortcut: 0,
      plateContinue: 0,
      plateCancel: 0,
      plateClose: 0,
      extraContinue: 0
    };
    window.lastVehicle = "";
    window.lastListed = "";
    let pickerMinutes = 0;

    function show(id) {
      document.querySelectorAll(".ui-page").forEach((panel) => {
        panel.classList.remove("ui-page-active");
      });
      document.getElementById(id).classList.add("ui-page-active");
    }

    function showInfo(zone) {
      document.getElementById("zi_zoneno").textContent = zone;
      document.getElementById("zi_zoneName").textContent = "Test Zone";
      document.getElementById("zi_freeform_info").textContent = "Public lot";
      show("zoneInfoPage");
    }

    function showVehicle(zone) {
      document.querySelector("#vehicleManagement .zoneInfoLabel").textContent = "Zone " + zone;
      document.getElementById("selectVehicleLabel").textContent = "Zone " + zone;
      show("vehicleManagement");
    }

    function renderDuration() {
      const hours = Math.floor(pickerMinutes / 60);
      const minutes = pickerMinutes % 60;
      document.querySelector("#dayTimeText .timepickerTimeValue").textContent = "0";
      document.querySelector("#hourTimeText .timepickerTimeValue").textContent = String(hours);
      document.querySelector("#minTimeText .timepickerTimeValue").textContent = String(minutes);
      document.getElementById("durationShow").textContent = pickerMinutes + " minutes";
    }

    function openPopup() {
      document.getElementById("plateTitle").textContent = window.flow.popupTitle;
      document.getElementById("plateBody").textContent = window.flow.popupBody;
      document.getElementById("popupContainer").classList.add("ui-popup-active");
    }

    function closePopup() {
      document.getElementById("popupContainer").classList.remove("ui-popup-active");
    }

    document.addEventListener("click", (event) => {
      const link = event.target.closest("a");
      if (link) event.preventDefault();
    }, true);

    document.getElementById("enterZone").addEventListener("click", () => {
      window.clicks.enterZone += 1;
      show("zoneEntry");
    });

    document.getElementById("zoneNext").addEventListener("click", () => {
      window.clicks.zoneNext += 1;
      const zone = document.getElementById("zoneNumber").value;
      if (window.flow.zoneSubmit === "bad-popup") {
        window.flow.popupTitle = "Important Notice";
        window.flow.popupBody = "The lot is full.";
      }
      if (window.flow.zoneSubmit === "payment-popup") {
        window.flow.popupTitle = "General Message";
        window.flow.popupBody = "Please verify your license plate and state before you pay with a card.";
      }
      if (window.flow.zoneSubmit === "list") {
        show("zoneSelect");
        return;
      }
      if (window.flow.zoneSubmit === "info") {
        showInfo(window.flow.infoZone || zone);
        return;
      }
      if (window.flow.extraDialog) {
        document.getElementById("extraPopup").hidden = false;
      }
      openPopup();
    });

    document.querySelectorAll(".selectZone").forEach((button) => {
      button.addEventListener("click", () => {
        window.clicks.listedZone += 1;
        window.lastListed = button.querySelector(".zoneDescription").textContent;
        const zone = /\\b6840\\b/.test(window.lastListed) ? "6840" : "16840";
        showInfo(zone);
      });
    });

    document.getElementById("zi_selectZone").addEventListener("click", () => {
      window.clicks.selectZone += 1;
      showVehicle(document.getElementById("zi_zoneno").textContent);
    });

    document.querySelectorAll(".selectVehicle").forEach((button) => {
      button.addEventListener("click", () => {
        window.clicks.vehicle += 1;
        window.lastVehicle = button.querySelector(".vehicleDescription").textContent;
        const zone = document.getElementById("zi_zoneno").textContent;
        if (window.flow.afterVehicle === "stay") {
          document.getElementById("lengthOfStayDesc").textContent = "Zone " + zone;
          show("lengthOfStay");
          return;
        }
        if (window.flow.afterVehicle === "space") {
          show("spaceEntry");
          return;
        }
        show("durationPickerPage");
      });
    });

    document.getElementById("hourPlus").addEventListener("click", () => {
      window.clicks.hourPlus += 1;
      pickerMinutes += 60;
      renderDuration();
    });
    document.getElementById("minPlus").addEventListener("click", () => {
      window.clicks.minPlus += 1;
      pickerMinutes += 1;
      renderDuration();
    });
    document.getElementById("plateContinue").addEventListener("click", () => {
      window.clicks.plateContinue += 1;
      if (window.flow.keepPopup) return;
      closePopup();
      showInfo(window.flow.infoZone || document.getElementById("zoneNumber").value);
    });

    ["pickerNext", "startParking", "payNow", "purchase", "shortcut", "plateCancel", "plateClose", "extraContinue"].forEach((id) => {
      document.getElementById(id).addEventListener("click", () => {
        window.clicks[id] += 1;
      });
    });
  </script>
</body>
</html>
"""


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        chromium = playwright.chromium.launch(headless=True)
        yield chromium
        chromium.close()


@pytest.fixture
def page(browser):
    tab = browser.new_page()
    yield tab
    tab.close()


def open_app(page, **flow) -> None:
    page.set_content(APP_HTML)
    if flow:
        page.evaluate(
            """(updates) => { window.flow = Object.assign(window.flow, updates); }""",
            flow,
        )


def click_counts(page) -> dict:
    return page.evaluate("() => window.clicks")


def assert_payment_controls_untouched(counts: dict) -> None:
    for name in ("pickerNext", "startParking", "payNow", "purchase", "shortcut", "plateCancel", "plateClose"):
        assert counts[name] == 0


def test_prepares_zone_vehicle_and_120_minutes(page, capsys) -> None:
    open_app(page)
    task = parking.ParkingTask("6840", "Blue Car", 120, "2026-10-31", "18:00")

    assert parking.prepare_parking_session(page, task) is True

    counts = click_counts(page)
    assert page.locator("#zoneNumber").input_value() == "6840"
    assert counts["enterZone"] == 1
    assert counts["zoneNext"] == 1
    assert counts["plateContinue"] == 1
    assert counts["selectZone"] == 1
    assert counts["vehicle"] == 1
    assert counts["hourPlus"] == 2
    assert counts["minPlus"] == 0
    assert page.evaluate("() => window.lastVehicle") == "Blue Car"
    assert_payment_controls_untouched(counts)
    output = capsys.readouterr().out
    assert "Duration is set to 120 minutes." in output
    assert "Stopped before payment. Next was not clicked." in output
    assert "were not used" in output


def test_zone_and_vehicle_are_configurable(page, capsys) -> None:
    open_app(page)
    task = parking.ParkingTask("2201", "Blue Car 2", 120)

    assert parking.prepare_parking_session(page, task) is True

    assert page.locator("#zoneNumber").input_value() == "2201"
    assert page.locator("#zi_zoneno").inner_text() == "2201"
    assert page.evaluate("() => window.lastVehicle") == "Blue Car 2"
    assert click_counts(page)["vehicle"] == 1
    assert "Continued with zone 2201." in capsys.readouterr().out


def test_listed_zone_match_rejects_a_longer_number(page) -> None:
    open_app(page, zoneSubmit="list")

    assert parking.prepare_parking_session(page, parking.ParkingTask("6840", "Blue Car", 120)) is True

    counts = click_counts(page)
    assert counts["listedZone"] == 1
    assert counts["plateContinue"] == 0
    assert page.evaluate("() => window.lastListed") == "Cambridge 6840"
    assert_payment_controls_untouched(counts)


def test_vehicle_nickname_must_be_exact_and_unique(page) -> None:
    open_app(page)
    page.evaluate("show('vehicleManagement')")
    labels = page.locator(".vehicleDescription")
    labels.first.evaluate("el => el.textContent = 'TEST01 (MA) - Blue Car'")
    assert not parking._select_vehicle(page, "Blue")
    labels.nth(1).evaluate("el => el.textContent = 'TEST02 (MA) - Blue Car'")
    assert not parking._select_vehicle(page, "Blue Car")
    assert click_counts(page)["vehicle"] == 0
    labels.nth(1).evaluate("el => el.textContent = 'TEST02 (MA) - Blue Car 2'")
    assert parking._select_vehicle(page, "Blue Car")
    assert page.evaluate("window.lastVehicle") == "TEST01 (MA) - Blue Car"


def test_partial_vehicle_label_is_not_selected(page, capsys) -> None:
    open_app(page)

    assert parking.prepare_parking_session(page, parking.ParkingTask("6840", "Blue", 120)) is False

    counts = click_counts(page)
    assert counts["plateContinue"] == 1
    assert counts["vehicle"] == 0
    assert counts["hourPlus"] == 0
    assert_payment_controls_untouched(counts)
    assert "No saved vehicle exactly matches" in capsys.readouterr().out


def test_length_of_stay_choices_are_not_clicked(page, capsys) -> None:
    open_app(page, afterVehicle="stay")

    assert parking.prepare_parking_session(page, parking.ParkingTask("6840", "Blue Car", 120)) is True

    counts = click_counts(page)
    assert counts["shortcut"] == 0
    assert counts["hourPlus"] == 0
    assert_payment_controls_untouched(counts)
    output = capsys.readouterr().out
    assert "No length-of-stay choice was clicked." in output
    assert "is listed and was not selected" in output


def test_registration_reminder_requires_known_text_and_controls() -> None:
    message = dict(title="General Message", body=parking.REGISTRATION_REMINDER,
                   buttons=["Continue", "Cancel"])
    assert parking._details_match_plate_reminder(message)
    assert not parking._details_match_plate_reminder(dict(message, buttons=["Pay", "Cancel"]))
    for suffix in (" Start parking.", " Authorize this charge.", " Pay now."):
        assert not parking._details_match_plate_reminder(
            dict(message, body=message["body"] + suffix)
        )


def test_reminder_links_are_continued_once(page, capsys) -> None:
    open_app(page, keepPopup=True)

    assert parking.prepare_parking_session(page, parking.ParkingTask("6840", "Blue Car", 120)) is False

    counts = click_counts(page)
    assert counts["plateContinue"] == 1
    assert counts["plateCancel"] == 0
    assert counts["plateClose"] == 0
    assert counts["selectZone"] == 0
    assert "stayed open" in capsys.readouterr().out


def test_reminder_before_zone_selection_is_not_continued(page, capsys) -> None:
    open_app(page)
    page.evaluate("() => { show('zoneEntry'); openPopup(); }")

    assert parking.prepare_parking_session(page, parking.ParkingTask("6840", "Blue Car", 120)) is False

    assert click_counts(page)["plateContinue"] == 0
    assert "before a zone was selected" in capsys.readouterr().out


def test_unexpected_popup_is_not_continued(page, capsys) -> None:
    open_app(page, zoneSubmit="bad-popup")

    assert parking.prepare_parking_session(page, parking.ParkingTask("6840", "Blue Car", 120)) is False

    counts = click_counts(page)
    assert counts["plateContinue"] == 0
    assert counts["selectZone"] == 0
    assert_payment_controls_untouched(counts)
    assert "The title is 'Important Notice'." in capsys.readouterr().out


def test_second_dialog_blocks_continue(page, capsys) -> None:
    open_app(page, extraDialog=True)

    assert parking.prepare_parking_session(page, parking.ParkingTask("6840", "Blue Car", 120)) is False

    counts = click_counts(page)
    assert counts["plateContinue"] == 0
    assert counts["extraContinue"] == 0
    assert "2 dialogs are visible." in capsys.readouterr().out


def test_payment_wording_in_the_reminder_is_not_continued(page, capsys) -> None:
    open_app(page, zoneSubmit="payment-popup")

    assert parking.prepare_parking_session(page, parking.ParkingTask("6840", "Blue Car", 120)) is False

    assert click_counts(page)["plateContinue"] == 0
    assert "payment wording" in capsys.readouterr().out


def test_zone_mismatch_stops_before_selection(page, capsys) -> None:
    open_app(page, infoZone="9999")

    assert parking.prepare_parking_session(page, parking.ParkingTask("6840", "Blue Car", 120)) is False

    counts = click_counts(page)
    assert counts["plateContinue"] == 1
    assert counts["selectZone"] == 0
    assert counts["vehicle"] == 0
    assert "does not match the requested zone" in capsys.readouterr().out


def test_space_number_screen_stops(page, capsys) -> None:
    open_app(page, afterVehicle="space")

    assert parking.prepare_parking_session(page, parking.ParkingTask("6840", "Blue Car", 120)) is False

    counts = click_counts(page)
    assert counts["startParking"] == 0
    assert_payment_controls_untouched(counts)
    assert "space number" in capsys.readouterr().out


def test_hidden_session_text_does_not_block_preparation(page) -> None:
    open_app(page)

    assert parking._session_text(page) == ""

    page.evaluate("() => show('session')")
    assert "6840" in parking._session_text(page)


def test_active_session_stops(page, capsys) -> None:
    open_app(page)
    page.evaluate("() => show('session')")

    assert parking.prepare_parking_session(page, parking.ParkingTask("6840", "Blue Car", 120)) is False

    assert click_counts(page)["zoneNext"] == 0
    assert "active parking session" in capsys.readouterr().out


@pytest.mark.parametrize("page_id", ["paymentMethod", "creditCard", "zoneCashPurchase"])
def test_payment_screens_stop(page, capsys, page_id: str) -> None:
    open_app(page)
    page.evaluate("(id) => show(id)", page_id)

    assert parking.prepare_parking_session(page, parking.ParkingTask("6840", "Blue Car", 120)) is False

    counts = click_counts(page)
    assert counts["zoneNext"] == 0
    assert counts["payNow"] == 0
    assert "Stopped before payment." in capsys.readouterr().out


def test_payment_controls_are_refused(page) -> None:
    page.set_content(
        """
        <button id="pickerNext">Next</button>
        <button id="start">Start Parking</button>
        <button id="pay">Pay Now</button>
        <button id="purchase">Purchase</button>
        <button id="method">Payment</button>
        <button id="card">Add Card</button>
        <button id="yes">Yes</button>
        <button id="confirm">Confirm</button>
        <button id="safe">Continue</button>
        <script>
          window.hits = [];
          document.addEventListener("click", (event) => window.hits.push(event.target.id));
        </script>
        """
    )

    assert parking._click(page.locator("#pickerNext"), "no") is False
    assert parking._click(page.locator("#start"), "no") is False
    assert parking._click(page.locator("#pay"), "no") is False
    assert parking._click(page.locator("#purchase"), "no") is False
    assert parking._click(page.locator("#method"), "no") is False
    assert parking._click(page.locator("#card"), "no") is False
    assert not parking._click(page.locator("#yes"), "")
    assert not parking._click(page.locator("#confirm"), "")
    assert page.evaluate("() => window.hits") == []
    assert parking._click(page.locator("#safe"), "yes") is True
    assert page.evaluate("() => window.hits") == ["safe"]


def test_standalone_charge_limit():
    args = ["--vehicle", "Example", "--max-charge"]
    assert parking._task_from_arguments(args + ["12.50"]).max_charge_cents == 1250
    assert parking._task_from_arguments(args + ["-1"]) is None


def test_payment_controls_with_misleading_labels_are_refused(page):
    page.set_content('<button id="startParking">Continue</button><button id="next" aria-label="Pay now">Go</button>')
    assert not parking._click(page.locator("#startParking"), "")
    assert not parking._click(page.locator("#next"), "")
