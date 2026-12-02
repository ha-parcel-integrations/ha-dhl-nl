# DHL NL Parcel Tracker

<!-- ha-marketplace:exclude-start -->
[![Release](https://img.shields.io/github/v/release/ha-parcel-integrations/ha-dhl-nl.svg)](https://github.com/ha-parcel-integrations/ha-dhl-nl/releases)
[![Downloads](https://img.shields.io/github/downloads/ha-parcel-integrations/ha-dhl-nl/total.svg)](https://github.com/ha-parcel-integrations/ha-dhl-nl/releases)
[![Marketplace](https://img.shields.io/badge/Marketplace-Default-41BDF5.svg)](https://hacs.xyz)
[![License](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
<!-- ha-marketplace:exclude-end -->

> 📦 Part of [**ha-parcel-integrations**](https://ha-parcel-integrations.github.io/), a family of package-tracking integrations for Home Assistant that all publish the same parcel format, statuses and events, so they plug into cross-carrier automations and the optional [Parcel Aggregator](https://github.com/ha-parcel-integrations/ha-parcel-aggregator). Browse the other carriers on the website.
>
> 💬 Questions or feedback? Join the discussion on the [Home Assistant community](https://community.home-assistant.io/t/packages-postnl-dhl-nl-dpd-and-gls-parcel-integration/112433/).

A custom Home Assistant integration that tracks your incoming and outgoing DHL eCommerce NL shipments.

## Contents

- [Features](#features)
- [Requirements](#requirements)
- [Installation](#installation)
- [Configuration](#configuration)
- [Options](#options)
- [Removal](#removal)
- [Sensors](#sensors)
- [Actions](#actions)
- [Parcel status reference](#parcel-status-reference)
- [Events](#events)
- [Examples](#examples)
- [Troubleshooting](#troubleshooting)
- [Related integrations](#related-integrations)
- [Disclaimer](#disclaimer)
- [Contributing](#contributing)
- [License](#license)

## Features

- Incoming and outgoing parcel count sensors
- Per-parcel sensor per active incoming shipment
- Optional per-parcel status history timeline (opt-in; off by default)
- Next delivery datetime sensor (device class `timestamp`)
- ServicePoint sensors — en route and awaiting pickup
- Automatic lifecycle management — sensors are created and removed as parcels move through delivery
- Session recovery and re-authentication support

## Requirements

- A [DHL eCommerce NL](https://my.dhlecommerce.nl) account (the consumer portal, not the business API)

<!-- ha-marketplace:exclude-start -->
## Installation

### Marketplace (recommended)

1. Open the Marketplace and search for **DHL**
2. Install it
3. Restart Home Assistant if it asks you to

Or click the button below to open it directly in the Marketplace:

[![Open your Home Assistant instance and open a repository inside the Marketplace.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=ha-parcel-integrations&repository=ha-dhl-nl&category=integration)

### Manual

1. Copy the `dhl_nl` folder into your `config/custom_components/` directory
2. Restart Home Assistant
<!-- ha-marketplace:exclude-end -->

## Configuration

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=dhl_nl)

Or set it up by hand:

1. Go to **Settings → Devices & Services → Add Integration**
2. Search for **DHL**
3. Enter your DHL eCommerce NL **email address** and **password**
4. Click **Submit**

### Setup parameters

| Field | Description |
|---|---|
| Email | The email address of your DHL eCommerce NL account (the consumer portal at [my.dhlecommerce.nl](https://my.dhlecommerce.nl)). |
| Password | The password for that account. Stored in the HA config entry; updated automatically when the integration triggers a re-authentication. |

## Options

Click **Configure** on the integration card. The form is split into three
sections:

### Delivered parcels

| Option | Description |
|---|---|
| Filter by | `Days` keeps delivered parcels visible for the last N days. `Number of parcels` keeps only the N most recent regardless of age. |
| Amount | The N used by the filter above. |

### Parcel history

| Option | Description |
|---|---|
| Include status history | Adds a `history` attribute to each parcel — the ordered list of status updates (timestamp, canonical status, original DHL event code), capped to the most recent 20. **Off by default.** The attribute is kept out of the recorder database. |

## Dynamic polling

There is no refresh-interval setting. Instead of polling DHL at the same rate
around the clock, the integration adjusts its own cadence to what your
parcels — incoming **and** outgoing (sent shipments and returns) — are
actually doing:

- **Quiet hours** — no polling between 00:00–06:00 local time, aside from one
  catch-up check at each end of that window (around midnight and around 6
  AM), so an overnight update is never missed.
- **Hot (every 15 minutes)** — while any tracked parcel, incoming or
  outgoing, is out for delivery today, starting an hour before its delivery
  window opens (or immediately if no window is known yet).
- **Normal (every 45 minutes)** — for everything else still in transit. This
  is also the cadence used the rest of the time, so a new shipment that shows
  up in your account is still discovered without you having to do anything.
- A small, fixed per-install offset is added on top, so not every DHL
  installation out there polls at exactly the same second.

Delivered/returned parcels never affect the cadence — only what's still in
transit counts.

This is the only polling behaviour, and it matches the rest of the
parcel-integrations suite. Installs that were still on a fixed interval move
over automatically — there is nothing to change. Feedback is welcome in [this
discussion](https://github.com/orgs/ha-parcel-integrations/discussions/12).

## Removal

Standard HA removal applies: **Settings → Devices & Services →
DHL NL → ⋮ → Delete**. No DHL-side cleanup is needed; deleting the
config entry stops the polling. To revoke API access entirely, change
your DHL account password — the integration will trigger a re-auth
notification, which you can then ignore.

## Sensors

The integration creates one device per DHL account, named
**`DHL (<your-email>)`**. With multiple accounts each gets its own device
named after its email. The entities below show the friendly-name pattern;
their entity_ids carry the same account suffix:

| Friendly name pattern | Description |
|---|---|
| `DHL (account) Incoming parcels` | Number of active incoming parcels |
| `DHL (account) Parcel <barcode>` | Canonical status of a single incoming shipment |
| `DHL (account) Next delivery` | Earliest expected delivery datetime; its attributes carry that parcel's `barcode`, `sender`, `receiver`, `contents` and delivery window (`planned_from`, `planned_to`) |
| `DHL (account) En route to ServicePoint` | Parcels in transit to a ServicePoint |
| `DHL (account) Awaiting pickup` | Parcels ready for collection at a ServicePoint |
| `DHL (account) Delivered parcels` | Recently delivered incoming parcels (configurable window) |
| `DHL (account) Outgoing parcels` | Number of active outgoing parcels, including return shipments on their way back to a shop |
| `DHL (account) Outgoing delivered parcels` | Recently delivered outgoing parcels, including completed returns (same configurable window) |
| `DHL (account) Deliveries` | Read-only calendar of expected deliveries, no extra API calls |
| `DHL (account) Last update` | Diagnostic timestamp of the last successful poll — alert on this if the integration goes silently stale |

A **`DHL (account) Deliveries`** calendar entity is also created, showing
expected delivery dates for active parcels — read-only, no extra API calls.

A **`DHL (account) Refresh`** button entity forces both coordinators to poll
immediately, without waiting for the next scheduled interval.

Every parcel exposed on a sensor attribute uses a carrier-agnostic shape:

| Key | Type | Meaning |
|---|---|---|
| `carrier` | string | `"DHL"` |
| `barcode` | string | Parcel tracking number |
| `sender` | string \| null | Sender name (e.g. webshop) |
| `receiver` | string \| null | Recipient name (e.g. the household member the parcel is addressed to) |
| `contents` | string \| null | What is in the parcel, as set with `dhl_nl.update_contents`; `null` until you set it; it titles the calendar event and shows on the next-delivery sensor |
| `status` | `ParcelStatus` | Canonical status — see the [status reference](#parcel-status-reference) |
| `raw_status` | string \| null | Original DHL status string (for power users) |
| `delivered` | bool | Whether the parcel has been delivered |
| `delivered_at` | ISO 8601 \| null | Delivery moment, if known |
| `planned_from` | ISO 8601 \| null | Expected delivery window start; empty once the parcel is at a ServicePoint, returning or delivered |
| `planned_to` | ISO 8601 \| null | Expected delivery window end; a single delivery time runs to the end of that day |
| `pickup` | bool | Destined for a pickup point rather than a home address; stays true after collection |
| `pickup_point` | string \| null | ServicePoint name when `pickup` is true |
| `url` | string \| null | Deep link to the parcel's tracking page |
| `weight` | float \| null | Parcel weight in kilograms. Always `null` for DHL — the API does not expose it. |
| `dimensions` | dict \| null | Parcel dimensions in centimeters. Always `null` for DHL — same reason as `weight`. |
| `history` | list \| null | Ordered status timeline (oldest → newest), each entry `{timestamp, status, raw_status}` where `raw_status` is the DHL event code. Capped to the most recent 20. `null` unless the **Parcel history** option is enabled — see [Options](#options). |
| `raw` | dict | The original DHL API payload |

## Actions

| Action | Description |
|---|---|
| `dhl_nl.update_contents` | Set, replace or clear (empty text) what is in a parcel for a barcode; with several accounts it goes to the account that lists the barcode, or the one chosen in `config_entry_id` |

## Parcel status reference

`status` on every parcel is one of the canonical `ParcelStatus` values
below. Use these in your automations rather than DHL's raw strings —
the raw value stays available on `raw_status` for power users.

| `status` | Meaning | DHL raw status / category that maps here |
|---|---|---|
| `registered` | DHL knows about the label but the parcel is not yet in transit | category `DATA_RECEIVED` or `LEG` |
| `in_transit` | Picked up; somewhere in DHL's network | category `UNDERWAY`, `IN_DELIVERY`, or `CUSTOMS`, or raw status `FORCE_MAJEURE` or `INTERVENTION_RECEIVER_REQUESTS_RING_DOORBELL_THEN_SAFEPLACE` |
| `out_for_delivery` | On the delivery vehicle today | raw status `OUT_FOR_DELIVERY` |
| `at_pickup_point` | Arrived at the chosen ServicePoint, ready to be collected | raw status `NOTIFICATION_FOR_PARCELSHOP_COLLECTION_HAS_BEEN_SENT` |
| `delivered` | Handed over to the recipient, mailbox, neighbour, or picked up at a ServicePoint | category `DELIVERED` or raw status `COLLECTED_AT_PARCELSHOP` |
| `returning` | Failed delivery, on the way back to the sender | mapped from 46 raw DHL statuses/categories indicating a return-to-sender in progress |
| `problem` | Carrier reports an exception, intervention, or other issue with the parcel | category `INTERVENTION`, `EXCEPTION`, or `PROBLEM` |
| `unknown` | Raw status/category we have not mapped yet | anything else — logged once at warning level with a ready-to-paste issue link so it can be added to the map |

## Events

The coordinator fires events on the HA event bus when something
interesting happens to a parcel, so automations can react without
polling per-parcel sensors.

| Event | When | Payload |
|---|---|---|
| `dhl_nl_parcel_registered` | A new barcode appears in the active list | The full parcel dict (see the table above) |
| `dhl_nl_parcel_status_changed` | A known barcode's `status` value changes, except the final hop to delivered | Same payload plus `old_status` and `new_status` |
| `dhl_nl_parcel_delivered` | An incoming parcel is delivered | The full parcel dict |
| `dhl_nl_parcel_delivery_time_changed` | A known barcode's expected delivery time changes to a new value | Same payload plus `old_planned_from`, `new_planned_from`, `old_planned_to`, `new_planned_to` |
| `dhl_nl_outgoing_parcel_status_changed` | A known **outgoing** parcel (a return you sent back) changes status, except the final hop to delivered | Same payload plus `old_status` and `new_status` |
| `dhl_nl_outgoing_parcel_delivered` | An outgoing parcel reaches the recipient (e.g. your return arrives at the webshop) | The full parcel dict |

Every payload also carries a `device_id` identifying the DHL account the
parcel belongs to, so automations can tell two accounts apart.

Events do not fire for parcels that were already in your account when HA first started.

If you build automations in the UI, these same events are also available
as no-code **device triggers** (**Settings → Automations → Create → Add
trigger → Device**), scoped to the selected account's device. The raw
events above are there for templates and YAML automations.

See [`examples/automations/`](examples/automations/) for ready-to-paste
event-driven automations.

## Examples

Ready-to-paste automations and dashboard cards live in [`examples/`](examples/).

### Community Lovelace cards

Third-party cards that work with this integration's sensors:

- [jonisnet/ha-parcel-card](https://github.com/jonisnet/ha-parcel-card)
- [klaptafel/ha-package-tracker-card](https://github.com/klaptafel/ha-package-tracker-card)

## Debugging

To capture verbose information about the DHL API responses (useful when reporting a bug or helping map a new status value), enable debug logging for the integration:

1. Add this to your `configuration.yaml`:
   ```yaml
   logger:
     default: warning
     logs:
       custom_components.dhl_nl: debug
   ```
2. Restart Home Assistant.
3. Wait for the next poll cycle (or reload the integration from **Settings → Devices & Services → DHL NL → ⋮ → Reload**).
4. Open **Settings → System → Logs**, filter for `dhl_nl`, and copy the relevant log lines (including the `DHL parcels fetched: ...` summary) into your bug report or message to the maintainer.

## Troubleshooting

| Symptom | Likely cause |
|---------|--------------|
| `invalid_auth` error during setup | Wrong email or password |
| `cannot_connect` error during setup | DHL API is unreachable; check your network |
| Sensors disappear after delivery | Expected — delivered shipments are filtered out |
| Sensors not updating | Check **Settings → System → Logs** for `dhl` entries |

## Related integrations

This integration is part of [**ha-parcel-integrations**](https://ha-parcel-integrations.github.io/) — a family of
parcel-carrier integrations that all publish the same canonical parcel format,
statuses and events.

- [**Parcel Aggregator**](https://github.com/ha-parcel-integrations/ha-parcel-aggregator) rolls every installed carrier
  up into one set of sensors.
- Browse [the organisation](https://ha-parcel-integrations.github.io/) for the current list of supported carriers.

## Disclaimer

This is an independent, community-built project. It is not affiliated with, endorsed by, sponsored by, or supported by DHL, Home Assistant, or any other third party referenced in this project. Please don't contact DHL for support with this integration.

All third-party trademarks, trade names, product names, logos, and other brand assets are the property of their respective owners. References to them are solely to identify the relevant carrier or service and do not imply affiliation, sponsorship, or endorsement. Nothing in this project grants or implies any licence or right to use third-party brand assets.

This integration may rely on public, unofficial, or undocumented carrier interfaces, accessed with your own account or API key where required. These may change or be withdrawn without notice and may be subject to DHL's terms. Data is sent only to DHL's own services or those of its group; this project operates no servers of its own. You are responsible for ensuring that your use complies with applicable law and those terms. Use is at your own risk; see the [licence](LICENSE) for warranty limitations.

## Contributing

Pull requests and issues are welcome. Please open an issue before submitting a large change.

## License

MIT
