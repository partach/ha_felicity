# HA-Felicity (Modbus)

Felicity inverter Home Assistant integration for easy setup and use of the device via Modbus. Includes a full Energy Management System to buy and sell electricity at the best moments, with dynamic power management to safeguard against overcurrent.

## Features

- No YAML configuration required
- Full Energy Management System (EMS) with automatic charge/discharge scheduling based on electricity prices
- Keeps the battery above Min SOC and through the night, buying in the cheapest slots; fills it on the cheapest day of the week
- Two-day optimization — uses tomorrow's prices when available
- Solar-first approach — never buys what the sun will deliver for free
- Consumption profile learned from your own Home Assistant history (7 days, per hour)
- Flexible load control — schedule up to 3 loads (EV charger, boiler, pool pump) during cheap/solar hours
- EV Boost override — one-press +1h button to force EV charging
- Dynamic power management — per-phase overcurrent protection that only steps in when a phase is over your limit
- Negative price strategies — profit from negative electricity prices
- Manual slot overrides — click slots in the EMS card to force a charge or sale
- Price per slot — point at a bar in the EMS card's chart (or tap it) to read its time and price
- Serial and TCP Modbus support (including RS485-to-Ethernet gateways)
- Multiple hubs supported for multiple inverters
- EMS dashboard card with interactive price chart, SOC trajectory, and live slider preview
- Download diagnostics — a full register dump with built-in sanity checks

## Supported Inverters

| Model | Control | Notes |
|---|---|---|
| T-REX-5K-P1G01 / IVGM5048 | Full EMS | Single phase |
| T-REX-6KLP1G01 / IVGM6048 | Full EMS | Same registers as the 5K, 6 kW rating |
| T-REX-10K-P3G01 / IVGM10048 | Full EMS | Three phase |
| T-REX-25KHP3G01 | Full EMS | |
| T-REX-50KHP3G01 | Full EMS | |
| IVGM-50K | Full EMS | T-REX-50 layout, power in 0.01 kW (issue #237) |
| IVGM-8KLP1G1 / 10KLP3G1 / 15KLP3G1 / 20KLP3G1 | Full EMS (**provisional**) | Power scales and rule encoding confirmed from customer register dumps; selling not yet proven. Read [IVGM support gaps](https://github.com/partach/ha_felicity/blob/main/docs/IVGM_SUPPORT_GAPS.md) before enabling the EMS. |
| IVAM6048P1G1 | **Monitoring only** | Its protocol has no control registers; the EMS stays off and nothing is ever written. |
| IVGM100600 (10 kW HV, 3-phase) | **Monitoring only, provisional — own risk** | Reads like a T-REX-10K but is not identical (issue #206); high-voltage battery, so the EMS stays off and nothing is written. |

## Quick Links

- [Energy and Power Management](Energy-and-Power-management) — Overview of all management features
- [Energy Management Basics](Energy-Management-Basics) — How the scheduling algorithm works
- [Power Management Basics](Power-Management-Basics) — Overcurrent protection and load shedding
- [TREX10 Energy Management](TREX10-Energy-Management) — TREX-5/6/10K register details
- [TREX10 Power Management](TREX10-Power-Management) — TREX-5/6/10K power register details
- [TREX25/50 Energy Management](TREX25-50-Energy-Management) — TREX-25/50K (and IVGM) register details
- [TREX25/50 Power Management](TREX25-50-Power-Management) — TREX-25/50K (and IVGM) power register details
- [Diagnostics and Troubleshooting](Diagnostics-and-Troubleshooting) — Register dump, slow links, what the card's warnings mean
- [Waveshare RS485 TO POE ETH (B)](Waveshare-RS485_TO_POE_ETH_%28B%29) — Setting up the Waveshare RS485-to-Ethernet gateway

## Installation

1. **Home Assistant 2026.11 or newer**: **Settings → Marketplace**, search for `ha_felicity` (or use [this link](https://my.home-assistant.io/redirect/hacs_repository/?owner=partach&repository=ha_felicity&category=integration)), then **Install**. Not found? Use **Add from link** with `partach/ha_felicity` (needs a GitHub account).
2. **Home Assistant 2026.10 or older**: search for `ha_felicity` in HACS and download it.

After installation, restart Home Assistant and add the integration via Devices & Services.

The Marketplace (and HACS) installs **released versions**. A fix merged on GitHub reaches you only once a new release is published.

## Configuration

All EMS settings are available as configuration entities on the device page. Entity assignments (Nordpool, Solar Forecast, EV charger, flexible loads, consumption meter) are configured via the integration options flow (gear icon).

See the [README](https://github.com/partach/ha_felicity/blob/main/README.md) for full installation and configuration details.

See [FLEXIBLE_LOADS.md](https://github.com/partach/ha_felicity/blob/main/FLEXIBLE_LOADS.md) for the flexible load control setup guide.

## Support

- [Discussions](https://github.com/partach/ha_felicity/discussions)
- [Issues](https://github.com/partach/ha_felicity/issues) — please attach a **Download diagnostics** file (see [Diagnostics and Troubleshooting](Diagnostics-and-Troubleshooting))
- [Changelog](https://github.com/partach/ha_felicity/blob/main/CHANGELOG.md)
