"""The two Lovelace cards, run for real in Node (Dec 2026 audit).

tests/test_card_contract.py checks what the cards read by scanning their source;
nothing ran them.  tests/card_harness.mjs loads the real card files in Node
against a fake ``hass`` and prints what each scenario did; the tests here read
that.  Six defects are pinned (each fails on the card files before the fix):

- two override ranges marked in quick succession: the first one was lost;
- the Grid Mode dropdown left the card on its own simulation until a reload;
- the energy-flow card's SOC tile could show the battery-capacity setting (kWh);
- an unavailable power sensor showed "NaN W";
- `advanced: true` offered sections that blanked the card;
- Lit came from a public CDN at page load, version not fixed.

The Node tests are skipped where Node is not installed.  The first two tests
below need no Node.
"""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess

import pytest

_ROOT = pathlib.Path(__file__).parent.parent
_FRONTEND = _ROOT / "custom_components" / "ha_felicity" / "frontend"
_HARNESS = pathlib.Path(__file__).parent / "card_harness.mjs"
_CARDS = ("ha_felicity.js", "ha_felicity_ems.js")
_LIT = "ha_felicity_lit.js"


# ── no Node needed ──────────────────────────────────────────────────────────

def test_the_cards_load_nothing_from_another_host():
    """Both cards imported Lit from unpkg, unversioned: no dashboard without
    internet, and whatever that URL served ran inside Home Assistant."""
    for path in sorted(_FRONTEND.glob("*.js")):
        source = path.read_text(encoding="utf-8")
        remote = re.findall(r"""(?:from|import)\s*\(?\s*["'](?:https?:)?//[^"']+["']""", source)
        assert not remote, f"{path.name} imports from another host: {remote}"
    for card in _CARDS:
        first_line = (_FRONTEND / card).read_text(encoding="utf-8").splitlines()[0]
        assert first_line == f'import {{ LitElement, html, css }} from "./{_LIT}";'


def test_the_lit_bundle_says_what_it_is_and_how_it_was_built():
    header = (_FRONTEND / _LIT).read_text(encoding="utf-8").splitlines()[0]
    assert re.search(r"\blit 3\.\d+\.\d+\b", header), header      # an exact release
    assert "BSD-3-Clause" in header
    assert "npm install --save-exact lit@3." in header and "esbuild" in header


# ── the cards in Node ───────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def cards():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed")
    run = subprocess.run([node, str(_HARNESS), str(_FRONTEND)],
                         capture_output=True, text=True, timeout=120, check=False)
    assert run.returncode == 0, run.stderr
    results = json.loads(run.stdout)
    errors = {name: r["error"] for name, r in results.items() if "error" in r}
    assert not errors, errors
    return results


def test_a_second_override_range_does_not_lose_the_first(cards):
    """Mark 90-93, then 80-81 before the backend has shown the first range.

    The backend's attribute changes only after its next poll; the card took the
    old (empty) attribute on the next state change anywhere in HA, so the
    second call was sent without the first range, which never ran."""
    r = cards["override_race"]
    assert sorted(map(int, r["localAfterUnrelatedUpdate"])) == [90, 91, 92, 93]
    assert r["secondCallToday"] == [80, 81, 90, 91, 92, 93]


def test_the_card_follows_the_backend_again_once_it_shows_what_was_sent(cards):
    r = cards["override_race"]
    assert r["pendingAfterConfirm"] is None
    assert r["localAfterOtherTab"] == {"today": {"5": "charge"}, "tomorrow": {}}


def test_unconfirmed_overrides_are_given_up_after_a_minute(cards):
    """A call that failed silently must not keep stale overrides on the card."""
    r = cards["override_timeout"]
    assert r["localAt59s"] == [90, 91]
    assert r["localAt61s"] == []


def test_a_failed_override_call_shows_the_backends_overrides_at_once(cards):
    assert cards["override_failed_call"]["local"] == []


def test_the_grid_mode_dropdown_returns_the_card_to_the_backend_schedule(cards):
    """Its preview override was never cleared, so the card drew its own
    simulation (here: no charge slots) over the backend's plan (80-83)."""
    r = cards["grid_mode_dropdown"]
    assert r["before"] == [80, 81, 82, 83]
    assert r["overrideRightAfter"] == {"gridMode": "both"}     # instant preview stays
    assert r["delays"] == [3000]
    assert r["overrideLater"] == {}
    assert r["after"] == [80, 81, 82, 83]


def test_hovering_the_chart_shows_the_price_of_that_slot(cards):
    """The chart's own labels are 9 px: the price under the pointer is shown large."""
    r = cards["slot_price_hover"]
    assert r["middle"]["hidden"] is False and r["middle"]["markerHidden"] is False
    assert (r["middle"]["time"], r["middle"]["price"]) == ("12:30 – 12:45", "0.110 €/kWh")
    assert (r["first"]["time"], r["first"]["price"]) == ("00:00 – 00:15", "0.100 €/kWh")
    assert (r["last"]["time"], r["last"]["price"]) == ("23:45 – 00:00", "0.140 €/kWh")
    # The label (120 px wide here) stays inside the 460 px chart.
    assert r["first"]["left"] == 0 and r["last"]["left"] <= 460 - 120
    # Nothing beside the bars, nothing after the mouse has gone.
    assert r["onTheAxis"]["hidden"] and r["left"]["hidden"] and r["left"]["markerHidden"]
    # A lifted finger leaves it readable for a moment.
    assert r["fingerLifted"]["hidden"] is False and r["threeSecondsLater"]["hidden"] is True
    assert r["tomorrow"]["price"] == "-0.050 €/kWh"
    # Looking is not marking: no override started or sent.
    assert r["pendingClick"] is None and r["calls"] == 0


def test_the_ems_card_survives_every_entity_being_unavailable(cards):
    assert cards["ems_all_unavailable"]["badCanvasCalls"] == 0


def test_the_soc_tile_is_the_sensor_whatever_the_registry_order(cards):
    """`sensor.<title>_battery_capacity` (SOC %) and the integration's own
    `number.<title>_battery_capacity` (kWh) are equally long; the registry's
    order used to pick."""
    for order in ("sensor_first", "number_first"):
        assert cards["flow_tie"][order] == {
            "entity": "sensor.felicity_inverter_battery_capacity",
            "icon": "mdi:battery-80",
        }, order


@pytest.mark.parametrize("state", ["unavailable", "unknown", "empty"])
def test_a_power_sensor_without_a_reading_shows_a_dash_never_nan(cards, state):
    r = cards["flow_unavailable"][state]
    assert not r["hasNaN"]
    assert set(r["tiles"].values()) == {"—"}, r["tiles"]
    assert r["batteryLabel"] == "—"                 # not "Idle": nobody knows


def test_readings_are_still_shown_as_before(cards):
    r = cards["flow_unavailable"]["readings"]
    assert r["tiles"] == {"pv": "1.46 kW", "grid": "350 W", "battery": "809 W",
                          "generator": "0 W", "home": "420 W"}
    assert r["batteryLabel"] == "Charging"
    # Solar on the generator port still stands in for a PV sensor with no reading.
    assert cards["flow_unavailable"]["generatorAsPv"]["tiles"]["pv"] == "2.50 kW"


def test_advanced_mode_offers_no_section_that_is_not_rendered(cards):
    r = cards["flow_sections"]
    assert r["rendersEnergyFlow"]
    assert not r["offersUnrenderedSection"]
    assert not r["hasSendWrite"]                    # its only caller was never rendered


def test_the_lit_bundle_exports_what_the_cards_import(cards):
    r = cards["lit_bundle"]
    assert r["exists"]
    assert r["exports"] == ["LitElement", "css", "html"]
    assert r["litElementIsClass"] and r["htmlKeepsValues"]
    assert r["cssText"] == "a{color:red}"
