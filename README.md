# NACEX Parcel Tracker

<!-- ha-marketplace:exclude-start -->
[![Release](https://img.shields.io/github/v/release/ha-parcel-integrations/ha-nacex.svg)](https://github.com/ha-parcel-integrations/ha-nacex/releases)
[![Downloads](https://img.shields.io/github/downloads/ha-parcel-integrations/ha-nacex/total.svg)](https://github.com/ha-parcel-integrations/ha-nacex/releases)
[![Marketplace](https://img.shields.io/badge/Marketplace-Custom-41BDF5.svg)](https://hacs.xyz)
[![License](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
<!-- ha-marketplace:exclude-end -->

> 📦 Part of [**ha-parcel-integrations**](https://ha-parcel-integrations.github.io/), a family of package-tracking integrations for Home Assistant that all publish the same parcel format, statuses and events, so they plug into cross-carrier automations and the optional [Parcel Aggregator](https://github.com/ha-parcel-integrations/ha-parcel-aggregator). Browse the other carriers on the website.
>
> 💬 Questions or feedback? Join the discussion on the [Home Assistant community](https://community.home-assistant.io/t/packages-postnl-dhl-nl-dpd-and-gls-parcel-integration/112433/).

A custom Home Assistant integration that tracks your [NACEX](https://www.nacex.es) shipments in Spain and Portugal (NACEX also delivers in Andorra and the Benelux, but no parcel from there has been seen yet). No account is needed: you enter each shipment as agency and waybill number, for example `0833/12345678`, the pair NACEX prints on the label and in its notification e-mail.

> **Pre-1.0.** Only a delivered parcel has been seen so far. Parcels still on their way, delivery to a NACEX.shop pickup point and returns are not confirmed yet; anything the integration does not recognise is logged once with a link to report it.

## Contents

- [Features](#features)
- [Requirements](#requirements)
- [Installation](#installation)
- [Configuration](#configuration)
- [Options](#options)
- [Removal](#removal)
- [Sensors](#sensors)
- [Parcel status reference](#parcel-status-reference)
- [Events](#events)
- [Services](#services)
- [Examples](#examples)
- [Debugging](#debugging)
- [Troubleshooting](#troubleshooting)
- [Related integrations](#related-integrations)
- [Disclaimer](#disclaimer)
- [Contributing](#contributing)
- [License](#license)

## Features

- Track any number of NACEX shipments by agency and waybill number — no account needed
- Per-parcel sensor with the canonical status (`registered` / `in_transit` / `out_for_delivery` / `delivered` / …), the carrier's own status text, the delivery moment once delivered and a tracking deep-link
- Summary sensors: incoming parcels, next delivery, recently delivered parcels
- Read-only **Deliveries** calendar (it fills once NACEX shows an expected delivery date, which has not been seen yet)
- `nacex.track_parcel` / `nacex.untrack_parcel` services, so a dashboard button can add a parcel
- A `contents` field on every parcel, set in your own words with the `nacex.update_contents` service; a change shows at once, without contacting the carrier
- Events + device triggers for no-code automations (parcel registered, status changed, delivered, delivery time changed)
- Opt-in per-parcel status history
- Manual refresh button and a diagnostic last-update sensor

## Requirements

- Home Assistant 2025.12 or newer
- A NACEX shipment's agency and waybill number as `AGENCY/WAYBILL`
  (printed on the label and in the notification e-mail), e.g. `0833/12345678`.
  Three or four digits for the agency and eight to ten for the waybill;
  separators `/`, `-` or a space all work. No account needed.

<!-- ha-marketplace:exclude-start -->
## Installation

### Marketplace (recommended)

Click the button below to open this repository in the Marketplace, then install **NACEX**:

[![Open your Home Assistant instance and open a repository inside the Marketplace.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=ha-parcel-integrations&repository=ha-nacex&category=integration)

Or add it by hand: in the Marketplace, choose the three-dot menu → **Custom repositories**, add `https://github.com/ha-parcel-integrations/ha-nacex` as an **Integration** and install **NACEX**.

Restart Home Assistant if it asks you to.

### Manual

Copy `custom_components/nacex` into your `config/custom_components/` folder and restart Home Assistant.
<!-- ha-marketplace:exclude-end -->

## Configuration

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=nacex)

Add the integration via **Settings → Devices & Services → Add Integration → NACEX**. There is nothing to fill in: the hub is created immediately (NACEX tracking needs no account).

Then add parcels via the integration's **Configure** dialog, the [`nacex.track_parcel`](#services) service, or a [dashboard button](examples/dashboards/add_parcel_card.yaml). Enter each shipment as `AGENCY/WAYBILL`, for example `0833/12345678`; it is printed on the label and in the notification e-mail.

## Options

Open **Configure** on the integration entry:

| Section | Option | Default | Description |
|---|---|---|---|
| Parcels | Add / remove | — | Manage the tracked shipments (`AGENCY/WAYBILL`). Changes apply immediately, no restart. |
| Delivered parcels | Filter by / amount | last 7 days | How long delivered parcels stay visible on the delivered sensor. |
| Parcel history | Include status history | off | Adds a `history` attribute per parcel with each status update. |

Polling isn't one of these settings: the integration polls on a dynamic,
status-driven schedule with nothing to configure.

## Dynamic polling

Polling isn't a setting here — the integration adjusts its own cadence to
what your tracked parcels are actually doing:

- **Quiet hours** — no polling between 00:00–06:00 local time, aside from one
  catch-up check at each end of that window (around midnight and around 6
  AM), so an overnight update is never missed.
- **Hot (every 15 minutes)** — while any tracked parcel is out for delivery
  today, starting an hour before its delivery window opens (or immediately if
  no window is known yet).
- **Normal (every 45 minutes)** — for anything else still on its way.
- **Fully paused** — once every tracked parcel has been delivered, or nothing
  is tracked at all, polling stops until you add a parcel back (adding one
  always triggers an immediate check, regardless of the pause).
- A small, fixed per-hub offset is added on top, so not every NACEX
  hub out there polls at exactly the same second.

NACEX shows no delivery window on the parcel seen so far, so a parcel that is out for delivery is checked every 15 minutes until it is delivered.

## Removal

Standard HA removal applies: **Settings → Devices & Services → NACEX → ⋮ → Delete**. Nothing is stored on NACEX's side.

## Sensors

| Entity | Description |
|---|---|
| `sensor.nacex_incoming_parcels` | Number of active tracked parcels, full list under the `parcels` attribute |
| `sensor.nacex_parcel_<code>` | One per tracked parcel; state is the canonical status, attributes carry the full normalised parcel |
| `sensor.nacex_next_delivery` | Earliest expected delivery moment across all active parcels |
| `sensor.nacex_en_route_to_pickup_point` | Incoming parcels on their way to a pickup point that have not arrived yet |
| `sensor.nacex_awaiting_pickup` | Incoming parcels that are ready to collect at a pickup point |
| `sensor.nacex_delivered_parcels` | Recently delivered parcels (see the retention option) |
| `calendar.nacex_deliveries` | Read-only calendar of expected deliveries, no extra API calls |
| `sensor.nacex_last_successful_update` | Diagnostic: when NACEX was last polled successfully |

A delivered parcel moves from its per-parcel sensor to the delivered sensor automatically.

## Parcel status reference

The `status` field is the carrier-agnostic enum shared by the whole integration family:

| Status | Meaning |
|---|---|
| `registered` | Notified to NACEX by the sender |
| `in_transit` | Accepted and moving through the NACEX network, including an arranged delivery |
| `out_for_delivery` | With the courier today |
| `at_pickup_point` | Available at a NACEX point (not seen on a real parcel yet) |
| `delivered` | Delivered |
| `problem` | Absent on delivery, contact the agency, or solved without confirmation |
| `unknown` | Not found yet, or a status we have not mapped yet (returns are among them) |

The carrier's own human-readable text is always available as `raw_status`.

## Events

The integration fires these on the event bus (also available as device triggers on the NACEX device):

| Event | When |
|---|---|
| `nacex_parcel_registered` | A new parcel appears in the active list |
| `nacex_parcel_status_changed` | A parcel's canonical status changes (`old_status` / `new_status` in the payload), except the final hop to delivered |
| `nacex_parcel_delivered` | A parcel is delivered |
| `nacex_parcel_delivery_time_changed` | The expected delivery window changes (NACEX gives none yet) |

Every payload is the full normalised parcel plus the hub's `device_id`. Events are suppressed on the first refresh after start-up.

## Services

| Service | Fields | Description |
|---|---|---|
| `nacex.track_parcel` | `tracking_code`, `contents` (optional) | Start tracking a parcel, optionally noting what is in it |
| `nacex.untrack_parcel` | `tracking_code` | Stop tracking a parcel |
| `nacex.update_contents` | `tracking_code`, `contents` | Set what is in a parcel, tracked or not; an empty `contents` clears it |

## Examples

Ready-to-paste automations and dashboard snippets live in [`examples/`](examples/), including tracking a new parcel straight from a dashboard.

### Community Lovelace cards

Third-party cards that work with this integration's sensors:

- [jonisnet/ha-parcel-card](https://github.com/jonisnet/ha-parcel-card)
- [klaptafel/ha-package-tracker-card](https://github.com/klaptafel/ha-package-tracker-card)

## Debugging

```yaml
logger:
  logs:
    custom_components.nacex: debug
```

## Troubleshooting

- **A parcel shows `unknown`** — NACEX does not know the shipment yet, or the agency/waybill pair is wrong. It will pick up automatically once NACEX registers it.
- **Failed updates (HTTP 503)** — NACEX may refuse requests from hosting or VPN addresses. The last known state is kept and the next poll tries again.
- **A status logs "Unrecognised NACEX status"** — please [open an issue](https://github.com/ha-parcel-integrations/ha-nacex/issues/new?template=unrecognised_status.yml) with the logged line so the mapping can be extended.

## Related integrations

This integration is part of [**ha-parcel-integrations**](https://ha-parcel-integrations.github.io/) — a family of
parcel-carrier integrations that all publish the same canonical parcel format,
statuses and events.

- [**Parcel Aggregator**](https://github.com/ha-parcel-integrations/ha-parcel-aggregator) rolls every installed carrier
  up into one set of sensors.
- Browse [the organisation](https://ha-parcel-integrations.github.io/) for the current list of supported carriers.

## Disclaimer

This is an independent, community-built project. It is not affiliated with, endorsed by, sponsored by, or supported by NACEX, Home Assistant, or any other third party referenced in this project. Please don't contact NACEX for support with this integration.

All third-party trademarks, trade names, product names, logos, and other brand assets are the property of their respective owners. References to them are solely to identify the relevant carrier or service and do not imply affiliation, sponsorship, or endorsement. Nothing in this project grants or implies any licence or right to use third-party brand assets.

This integration relies on a public, unofficial carrier interface. It may change or be withdrawn without notice and may be subject to NACEX's terms. Data is sent only to NACEX's own services or those of its group; this project operates no servers of its own. You are responsible for ensuring that your use complies with applicable law and those terms. Use is at your own risk; see the [licence](LICENSE) for warranty limitations.

This integration reads the same public tracking page as the NACEX consumer website, one request per shipment you track.

## Contributing

Pull requests and issues are welcome. Please open an issue before
submitting a large change.

## License

[MIT](LICENSE)
