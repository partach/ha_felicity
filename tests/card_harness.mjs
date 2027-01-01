// Runs the two Lovelace cards in Node, without a browser, for
// tests/test_cards_js.py.  Prints one JSON object: {scenario: result}.
//
//   node tests/card_harness.mjs [frontend-dir]
//
// The cards are loaded from their real source files.  Only their first line
// (the Lit import) is swapped for a stand-in, because Lit needs a DOM; the
// stand-in's `html` keeps a template's strings and values so a test can read
// what would be rendered.  ha_felicity_lit.js itself is checked separately
// (the "lit_bundle" scenario) and, by hand, in a real browser.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const frontendDir = process.argv[2]
  || path.join(here, "..", "custom_components", "ha_felicity", "frontend");

// ── stand-ins for the browser ───────────────────────────────────────────────
const badCanvasCalls = [];      // canvas calls that got NaN / Infinity
function makeCanvas(w = 460, h = 180) {
  const ctx = new Proxy({}, {
    get(t, p) {
      if (p in t) return t[p];
      return (...args) => {
        if (args.some((a) => typeof a === "number" && !Number.isFinite(a))) badCanvasCalls.push(String(p));
      };
    },
    set(t, p, v) { t[p] = v; return true; },
  });
  return {
    offsetWidth: w, offsetHeight: h, width: 0, height: 0, style: {}, listeners: {},
    getContext: () => ctx, addEventListener(type, fn) { this.listeners[type] = fn; },
    getBoundingClientRect: () => ({ left: 0, top: 0 }),
  };
}

const timers = [];               // setTimeout is captured, run by runTimers()
globalThis.setTimeout = (fn, ms) => { timers.push({ fn, ms }); return timers.length; };
globalThis.clearTimeout = () => {};
const runTimers = () => { for (const t of timers.splice(0)) t.fn(); };
const flush = async () => { for (let i = 0; i < 5; i++) await Promise.resolve(); };

let clock = 1_700_000_000_000;   // Date.now() is a clock the scenarios move
Date.now = () => clock;

globalThis.window = { devicePixelRatio: 1, customCards: [] };
globalThis.document = { createElement: () => ({}) };
globalThis.localStorage = { getItem: () => null, setItem() {} };
globalThis.getComputedStyle = () => ({ getPropertyValue: () => "#888" });
const defined = {};
globalThis.customElements = { get: (n) => defined[n], define: (n, c) => { defined[n] = c; } };

class LitElement {
  constructor() {
    const canvas = makeCanvas();
    this._canvas = canvas;
    const time = { textContent: "" }, price = { textContent: "" };
    this._tip = { hidden: true, style: {}, offsetWidth: 120, time, price,
      querySelector: (s) => (s === ".slot-tip-time" ? time : price) };
    this._marker = { hidden: true, style: {} };
    const own = { "#slot-timeline": canvas, ".slot-tip": this._tip, ".slot-marker": this._marker };
    this.shadowRoot = {
      querySelector: (s) => (own[s] ?? { textContent: "", classList: { toggle() {} } }),
      querySelectorAll: () => [],
    };
  }
  requestUpdate() {}
  updated() {}
}
globalThis.__litStandIn = {
  LitElement,
  html: (strings, ...values) => ({ strings, values }),
  css: () => "",
};

// Everything a rendered template would put on the page, as one string.
function text(tpl) {
  if (tpl == null || typeof tpl === "function" || typeof tpl === "boolean") return "";
  if (Array.isArray(tpl)) return tpl.map(text).join("");
  if (typeof tpl === "object" && tpl.strings) {
    return tpl.strings.map((s, i) => s + (i < tpl.values.length ? text(tpl.values[i]) : "")).join("");
  }
  return String(tpl);
}
// The first event handler found in a template (the control's @change).
function handlerOf(tpl) {
  return tpl.values.find((v) => typeof v === "function");
}

async function loadCard(file, tmp) {
  const src = fs.readFileSync(path.join(frontendDir, file), "utf8")
    .replace(/^import .*$/m, "const { LitElement, html, css } = globalThis.__litStandIn;");
  const out = path.join(tmp, file.replace(/\.js$/, ".mjs"));
  fs.writeFileSync(out, src);
  await import(pathToFileURL(out).href);
}

// ── fake Home Assistant ─────────────────────────────────────────────────────
const DEV = "dev1";
const st = (state, attributes = {}) => ({ state, attributes });
function makeHass(states, { order, callService } = {}) {
  const entities = {};
  for (const eid of order || Object.keys(states)) entities[eid] = { entity_id: eid, device_id: DEV };
  const hass = {
    states, entities, devices: { [DEV]: {} }, calls: [],
    callApi: async () => [[]],
    callService(domain, service, data) {
      hass.calls.push({ domain, service, data });
      return callService ? callService() : Promise.resolve();
    },
  };
  return hass;
}

const SLOTS = 96;
const schedule = (chargeFrom, chargeTo) => [...Array(SLOTS)].map((_, i) => ({
  slot: i, price: 0.1 + (i % 7) * 0.01,
  action: i >= chargeFrom && i < chargeTo ? "charge" : null,
}));
function emsStates(overrides = {}) {
  return {
    "sensor.f_schedule_status": st("active", {
      slot_schedule: schedule(80, 84), slot_granularity_min: 15, slot_overrides: overrides,
      sim_params: { battery_soc_pct: 90, battery_capacity_kwh: 10 },
    }),
    "select.f_grid_mode": st("from_grid"),
    "select.f_ems_strategy": st("save_money"),
    "sensor.f_energy_state": st("idle"),
    "sensor.other": st("1"),
  };
}
function emsCard(states, opts) {
  const card = new defined["felicity-ems-card"]();
  card.setConfig({ device_id: DEV });
  const hass = makeHass(states, opts);
  card.hass = hass;
  card.updated(new Map([["hass", null]]));
  return { card, hass };
}
// A state change somewhere in HA: the card gets a new hass object.
function hassUpdate(card, hass, states) {
  const next = makeHass(states);
  next.calls = hass.calls;
  next.callService = hass.callService;
  card.hass = next;
  card.updated(new Map([["hass", hass]]));
  return next;
}
function markRange(card, from, to) {
  const barW = (460 - 60) / SLOTS;          // the card's own bar geometry
  const click = (slot) => card._handleCanvasClick({ target: card._canvas, clientX: 30 + slot * barW + 1 });
  click(from); click(to);
}
const sentOverrides = (hass, i) => JSON.parse(hass.calls.filter((c) => c.service === "set_slot_overrides").at(i).data.overrides);

// ── scenarios ───────────────────────────────────────────────────────────────
const scenarios = {
  // Two ranges marked before the backend has shown the first one.
  async override_race() {
    const states = emsStates({});
    let { card, hass } = emsCard(states);
    markRange(card, 90, 93);
    await flush();
    hass = hassUpdate(card, hass, { ...states, "sensor.other": st("2") });   // backend still shows {}
    const localAfterUnrelatedUpdate = { ...card._slotOverrides.today };
    markRange(card, 80, 81);
    await flush();
    const secondCall = sentOverrides(hass, -1);
    // The backend shows what was sent (plus its own date stamp): syncing resumes …
    hass = hassUpdate(card, hass, emsStates({ ...secondCall, date: "2026-12-27" }));
    const pendingAfterConfirm = card._pendingOverrides;
    // … so a change made in another browser tab is taken over.
    hassUpdate(card, hass, emsStates({ today: { 5: "charge" }, tomorrow: {} }));
    return {
      localAfterUnrelatedUpdate, secondCallToday: Object.keys(secondCall.today).map(Number),
      pendingAfterConfirm, localAfterOtherTab: card._slotOverrides,
    };
  },
  // The backend never shows what was sent: after 60 s its version wins again.
  async override_timeout() {
    const states = emsStates({});
    let { card, hass } = emsCard(states);
    markRange(card, 90, 91);
    await flush();
    clock += 59_000;
    hass = hassUpdate(card, hass, { ...states, "sensor.other": st("2") });
    const localAt59s = Object.keys(card._slotOverrides.today).map(Number);
    clock += 2_000;
    hassUpdate(card, hass, { ...states, "sensor.other": st("3") });
    return { localAt59s, localAt61s: Object.keys(card._slotOverrides.today).map(Number) };
  },
  // The service call fails: nothing was stored, so the backend's version shows.
  async override_failed_call() {
    const states = emsStates({});
    const quiet = console.warn; console.warn = () => {};
    let { card, hass } = emsCard(states, { callService: () => Promise.reject(new Error("boom")) });
    markRange(card, 90, 91);
    await flush();
    console.warn = quiet;
    hassUpdate(card, hass, { ...states, "sensor.other": st("2") });
    return { local: Object.keys(card._slotOverrides.today).map(Number) };
  },
  // Advanced settings → Grid Mode: the preview override must not stay.
  async grid_mode_dropdown() {
    const states = emsStates({});
    const { card, hass } = emsCard(states);
    const chargeSlots = () => card._simResult.slots.filter((s) => s.action === "charge").map((s) => s.slot);
    const before = chargeSlots();
    handlerOf(card._renderGridModeControl("from_grid"))({ target: { value: "both" } });
    const overrideRightAfter = { ...card._simOverrides };
    const delays = timers.map((t) => t.ms);
    runTimers();
    hassUpdate(card, hass, { ...states, "select.f_grid_mode": st("both") });
    return { before, overrideRightAfter, delays, overrideLater: { ...card._simOverrides }, after: chargeSlots() };
  },
  // Hovering (or touching) the chart shows the price of the slot under it.
  async slot_price_hover() {
    const states = emsStates({});
    const schedule = states["sensor.f_schedule_status"].attributes;
    schedule.slot_schedule_tomorrow = schedule.slot_schedule.map((s) => ({ ...s, price: -0.05 }));
    const { card, hass } = emsCard(states);
    const barW = (460 - 60) / SLOTS;
    const fire = (type, x, pointerType = "mouse") =>
      card._canvas.listeners[type]({ target: card._canvas, clientX: x, pointerType });
    const seen = () => ({ hidden: card._tip.hidden, markerHidden: card._marker.hidden,
      time: card._tip.time.textContent, price: card._tip.price.textContent,
      left: parseFloat(card._tip.style.left), marker: parseFloat(card._marker.style.left) });
    const mid = (slot) => 30 + (slot + 0.5) * barW;
    const out = {};
    fire("pointermove", mid(50)); out.middle = seen();
    fire("pointermove", mid(0)); out.first = seen();
    fire("pointermove", mid(95)); out.last = seen();
    fire("pointermove", 10); out.onTheAxis = seen();
    fire("pointermove", mid(50)); fire("pointerleave", mid(50)); out.left = seen();
    fire("pointerdown", mid(50), "touch"); fire("pointerleave", mid(50), "touch"); out.fingerLifted = seen();
    runTimers(); out.threeSecondsLater = seen();
    card._viewTomorrow = true; card._drawSlotTimeline();
    fire("pointermove", mid(50)); out.tomorrow = seen();
    out.pendingClick = card._pendingClick; out.calls = hass.calls.length;
    return out;
  },
  // Every entity unavailable: the EMS card neither throws nor draws NaN.
  async ems_all_unavailable() {
    const states = {};
    for (const k of ["sensor.f_schedule_status", "sensor.f_energy_state", "sensor.f_current_price",
      "select.f_grid_mode", "number.f_power_level", "sensor.f_safe_max_power", "select.f_ems_strategy"]) {
      states[k] = st("unavailable");
    }
    badCanvasCalls.length = 0;
    const { card } = emsCard(states);
    card.render();
    return { badCanvasCalls: badCanvasCalls.length };
  },

  // Energy-flow card: SOC key matches a sensor and a number of the same length.
  async flow_tie() {
    const states = {
      "sensor.felicity_inverter_battery_capacity": st("83", { unit_of_measurement: "%" }),
      "number.felicity_inverter_battery_capacity": st("10", { unit_of_measurement: "kWh" }),
    };
    const resolved = {};
    for (const [name, order] of [["sensor_first", Object.keys(states)], ["number_first", Object.keys(states).reverse()]]) {
      const card = new defined["felicity-inverter-card"]();
      card.setConfig({ device_id: DEV });
      card.hass = makeHass(states, { order });
      card._resolveDeviceEntities();
      resolved[name] = { entity: card._getEntityId("battery_capacity"), icon: card._getBatteryIcon() };
    }
    return resolved;
  },
  // Energy-flow card with its power sensors unavailable, then with readings.
  async flow_unavailable() {
    const ids = {
      pv: "sensor.f_total_pv_power", grid: "sensor.f_total_ac_input_power",
      battery: "sensor.f_battery_power", generator: "sensor.f_total_generator_active_power",
      home: "sensor.f_loadpower_lineside", backup: "sensor.f_total_ac_output_active_power",
    };
    const render = (value) => {
      const states = { "sensor.f_battery_capacity": st("83") };
      for (const [name, eid] of Object.entries(ids)) states[eid] = st(typeof value === "object" ? value[name] : value);
      const card = new defined["felicity-inverter-card"]();
      card.setConfig({ device_id: DEV });
      card.hass = makeHass(states);
      card._resolveDeviceEntities();
      return {
        page: text(card.render()),
        tiles: {
          pv: card._getEffectivePvPowerText?.() ?? card._formatPower(card._getEffectivePvPower()),
          grid: card._getPower("total_ac_input_power"),
          battery: card._getPower("battery_power"),
          generator: card._getEffectiveGeneratorPowerText?.() ?? card._formatPower(card._getEffectiveGeneratorPower()),
          home: card._getPower("loadpower_lineside"),
        },
        batteryLabel: card._getBatteryState(),
      };
    };
    const out = {};
    for (const state of ["unavailable", "unknown", ""]) {
      const r = render(state);
      out[state || "empty"] = { hasNaN: r.page.includes("NaN"), tiles: r.tiles, batteryLabel: r.batteryLabel };
    }
    const ok = render({ pv: "1460", grid: "-350", battery: "809", generator: "0", home: "420", backup: "0" });
    out.readings = { hasNaN: ok.page.includes("NaN"), tiles: ok.tiles, batteryLabel: ok.batteryLabel };
    // PV unavailable but the generator port supplies solar: that reading is shown.
    const gen = render({ pv: "unavailable", grid: "0", battery: "0", generator: "2500", home: "0", backup: "0" });
    out.generatorAsPv = { tiles: gen.tiles };
    return out;
  },
  // `advanced: true` used to add a selector whose other choices blanked the card.
  async flow_sections() {
    const card = new defined["felicity-inverter-card"]();
    card.setConfig({ device_id: DEV, advanced: true, entities: ["sensor.x"], econ_rules: [{ entity_id: "sensor.y" }] });
    card.hass = makeHass({ "sensor.f_battery_capacity": st("83") });
    card._resolveDeviceEntities();
    const page = text(card.render());
    return {
      rendersEnergyFlow: page.includes("flow-diagram"),
      offersUnrenderedSection: /write_register|econ_rules|value="sensors"/.test(page),
      hasSendWrite: typeof card._sendWrite === "function",
    };
  },

  // The vendored Lit bundle is an ES module exporting what the cards import.
  async lit_bundle() {
    const file = path.join(frontendDir, "ha_felicity_lit.js");
    if (!fs.existsSync(file)) return { exists: false };
    // The least DOM Lit touches while its module is evaluated.
    globalThis.HTMLElement ??= class {};
    const realDocument = globalThis.document;
    globalThis.document = { createTreeWalker: () => ({}), createComment: () => ({}), createElement: () => ({}) };
    try {
      const lit = await import(pathToFileURL(file).href);
      const tpl = lit.html`<p>${1}</p>`;
      return {
        exists: true, exports: Object.keys(lit).sort(),
        litElementIsClass: typeof lit.LitElement === "function",
        htmlKeepsValues: Array.isArray(tpl.values) && tpl.values[0] === 1,
        cssText: lit.css`a{color:red}`.cssText,
      };
    } finally {
      globalThis.document = realDocument;
    }
  },
};

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "ha_felicity_cards_"));
try {
  await loadCard("ha_felicity_ems.js", tmp);
  await loadCard("ha_felicity.js", tmp);
  const results = {};
  for (const [name, run] of Object.entries(scenarios)) {
    timers.length = 0;
    try { results[name] = await run(); } catch (err) { results[name] = { error: String(err && err.stack || err) }; }
  }
  process.stdout.write(JSON.stringify(results, null, 1) + "\n");
} finally {
  fs.rmSync(tmp, { recursive: true, force: true });
}
