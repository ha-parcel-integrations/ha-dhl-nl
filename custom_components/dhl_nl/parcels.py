"""Pure parcel mapping, normalization and list helpers for DHL.

No I/O and no Home Assistant objects beyond the config entry's options: this is
the carrier-specific status mapping and canonical-shape logic, kept apart from
the coordinator (fetching, caching, events) so it stays trivially unit-testable.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime, time, timedelta, tzinfo
import logging
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.config_entries import ConfigEntry

from .const import (
    CONF_DELIVERED_FILTER_AMOUNT,
    CONF_DELIVERED_FILTER_TYPE,
    DEFAULT_DELIVERED_FILTER_AMOUNT,
    DEFAULT_DELIVERED_FILTER_TYPE,
    HISTORY_MAX_EVENTS,
    STATUS_AT_SERVICE_POINT,
    STATUS_COLLECTED_AT_SERVICE_POINT,
    ParcelStatus,
)

_LOGGER = logging.getLogger(__name__)

_ZONE = ZoneInfo("Europe/Amsterdam")


# Granular DHL status strings → canonical ParcelStatus. Status takes
# precedence over category because it is more specific: the category only
# distinguishes registered / in-transit / delivered / problem, so the finer
# states (out_for_delivery, at_pickup_point, returning) MUST be mapped here or
# they fall through to a coarser — and for returns, wrong — category.
#
# Sourced from DHL's official `parcel-nl` status catalogue (the same vocabulary
# this consumer API reports). Grouped by bucket; each entry is backed by the
# catalogue's description. Extend from that catalogue as new statuses appear.
_STATUS_MAP: dict[str, ParcelStatus] = {
    # --- Registered / not yet handed to the carrier ---
    # Category DATA_RECEIVED already falls back to REGISTERED for these, but
    # mapping them explicitly stops the unmapped-status warning from firing on
    # every new prefix-label variant DHL reports for the same registered state.
    # ha-parcel-integrations/ha-dhl-nl#12
    "PRENOTIFICATION_RECEIVED": ParcelStatus.REGISTERED,
    "DATA_RECEIVED_WITH_PREFIX_LABEL": ParcelStatus.REGISTERED,
    # --- Out for delivery (with the courier) ---
    "OUT_FOR_DELIVERY": ParcelStatus.OUT_FOR_DELIVERY,
    "LOAD_VEHICLE": ParcelStatus.OUT_FOR_DELIVERY,
    "PARCEL_INTO_FALLBACK": ParcelStatus.OUT_FOR_DELIVERY,
    "PARCEL_WILL_BE_DELIVERED_SOON": ParcelStatus.OUT_FOR_DELIVERY,
    # --- Ready for the recipient to collect (ServicePoint / locker / depot) ---
    STATUS_AT_SERVICE_POINT: ParcelStatus.AT_PICKUP_POINT,
    # Locker (ParcelStation) sibling of STATUS_AT_SERVICE_POINT — same
    # "arrived, recipient notified" event, different destination type.
    "NOTIFICATION_FOR_PARCELSTATION_COLLECTION_HAS_BEEN_SENT": ParcelStatus.AT_PICKUP_POINT,
    "AWAITING_RECEIVER_COLLECTION": ParcelStatus.AT_PICKUP_POINT,
    "CLOSED_AWAITING_COLLECTION": ParcelStatus.AT_PICKUP_POINT,
    "DELIVERED_AT_ACCESSPOINT": ParcelStatus.AT_PICKUP_POINT,
    "DELIVERED_AT_PARCELSTATION": ParcelStatus.AT_PICKUP_POINT,
    "DELIVERY_CODE_MISSING_PICK_UP": ParcelStatus.AT_PICKUP_POINT,
    "ON_HOLD_FOR_COLLECTION": ParcelStatus.AT_PICKUP_POINT,
    "PARCEL_FOUND_AT_PARCELSHOP": ParcelStatus.AT_PICKUP_POINT,
    "PARCEL_HELD_FOR_COLLECTION_AT_LOCAL_DEPOT": ParcelStatus.AT_PICKUP_POINT,
    "REMINDER_FOR_COLLECTION_SENT_EMAIL": ParcelStatus.AT_PICKUP_POINT,
    "REMINDER_FOR_COLLECTION_SENT_LETTER": ParcelStatus.AT_PICKUP_POINT,
    "REMINDER_FOR_COLLECTION_SENT_SMS": ParcelStatus.AT_PICKUP_POINT,
    # --- Collected by / delivered to the recipient (terminal) ---
    STATUS_COLLECTED_AT_SERVICE_POINT: ParcelStatus.DELIVERED,
    "COLLECTED_AT_ACCESSPOINT": ParcelStatus.DELIVERED,
    "COLLECTED_AT_PARCELSTATION": ParcelStatus.DELIVERED,
    "SHIPMENT_COLLECTED": ParcelStatus.DELIVERED,
    # Direct delivery variants — the parcel reached the recipient (or their
    # neighbour / safe place / mailbox). All terminal; without these they fall
    # through to a coarser "in delivery" category and never reach DELIVERED.
    "DELIVERED_AT_NEIGHBOURS": ParcelStatus.DELIVERED,
    "DELIVERED_AT_PREFERED_NEIGHBOURS": ParcelStatus.DELIVERED,
    "DELIVERED_AT_SAFEPLACE": ParcelStatus.DELIVERED,
    "DELIVERED_IN_MAILBOX": ParcelStatus.DELIVERED,
    "DELIVERED_DAMAGED": ParcelStatus.DELIVERED,
    "DELIVERED_NOT_IN_TIME": ParcelStatus.DELIVERED,
    "DELIVERED_NO_CODE_VALIDATION": ParcelStatus.DELIVERED,
    # Category DELIVERED already falls back to DELIVERED for this, but mapping
    # it explicitly stops the unmapped-status warning from firing on the
    # generic terminal history event of the same name.
    "DELIVERED": ParcelStatus.DELIVERED,
    # --- Failed delivery, going back to the sender ---
    # None of these are expressible via the category map, which would mislabel
    # them IN_TRANSIT (UNDERWAY) or PROBLEM (INTERVENTION/EXCEPTION).
    "ADDRESS_UNKNOWN": ParcelStatus.RETURNING,
    "CUSTOMS_DATA_INCORRECT_RETURN_TO_SHIPPER": ParcelStatus.RETURNING,
    "DAMAGE_RETURN": ParcelStatus.RETURNING,
    "DELIVERED_AT_SHIPPER": ParcelStatus.RETURNING,
    "DELIVERY_CODE_MISSING_RETURN": ParcelStatus.RETURNING,
    "DELIVERY_DATA_INCORRECT_RETURN": ParcelStatus.RETURNING,
    "EXPECTED_RETURN_DELIVERED_AT_SHIPPER_CALCULATED": ParcelStatus.RETURNING,
    "INTERVENTION_RECEIVER_REQUEST_DELIVERY_CANCELLED": ParcelStatus.RETURNING,
    "INTERVENTION_REQUEST_CANCEL_INTERVENTION": ParcelStatus.RETURNING,
    "INTERVENTION_REQUEST_CANCEL_INTERVENTION_SUSPECTED_FRAUD": ParcelStatus.RETURNING,
    "INTERVENTION_SHIPPER_REQUEST_DELIVERY_CANCELLED": ParcelStatus.RETURNING,
    "INVALID_SHIPMENT_SPECIFICATION_RETURN": ParcelStatus.RETURNING,
    "MISROUTED_RETURN_TO_SHIPPER": ParcelStatus.RETURNING,
    "NOT_HOME_RETURN_TO_SHIPPER": ParcelStatus.RETURNING,
    "NO_MONEY_RETURN": ParcelStatus.RETURNING,
    "ON_ROUTE_TO_SHIPPER": ParcelStatus.RETURNING,
    "PARCELSTATION_DELIVERY_UNSUCCESFULL_RETURN": ParcelStatus.RETURNING,
    "PARCEL_ALREADY_RETURNED": ParcelStatus.RETURNING,
    "PARCEL_RELABELED_FOR_RETURN_TO_SHIPPER": ParcelStatus.RETURNING,
    "PARCEL_SCANNED_AT_RETURN_HUB": ParcelStatus.RETURNING,
    "PARCEL_TOO_HEAVY_RETURN": ParcelStatus.RETURNING,
    "PARCEL_TOO_LARGE_RETURN": ParcelStatus.RETURNING,
    "POSTAL_CODE_INCORRECT": ParcelStatus.RETURNING,
    "POSTPROCESS_DELIVERED_AT_SHIPPER": ParcelStatus.RETURNING,
    "POSTPROCESS_RETURN_CONSOLIDATION": ParcelStatus.RETURNING,
    "POSTPROCESS_RETURN_CONSOLIDATION_DEPART": ParcelStatus.RETURNING,
    "POSTPROCESS_RETURN_CONSOLIDATION_LOAD": ParcelStatus.RETURNING,
    "PO_BOX": ParcelStatus.RETURNING,
    "RECEIVER_RETURN": ParcelStatus.RETURNING,
    "RECEIVER_UNKNOWN_RETURN": ParcelStatus.RETURNING,
    "REFUSED_AT_PARCELSHOP": ParcelStatus.RETURNING,
    "REFUSED_BY_RECEIVER": ParcelStatus.RETURNING,
    "REFUSED_NOT_COLLECTED": ParcelStatus.RETURNING,
    "REFUSED_RETURN": ParcelStatus.RETURNING,
    "REFUSED_RETURN_TO_DD": ParcelStatus.RETURNING,
    "RETURNED_NOT_COLLECTED": ParcelStatus.RETURNING,
    "RETURNED_TO_SHIPPER": ParcelStatus.RETURNING,
    "RETURN_DELIVERED_AT_SHIPPER_CALCULATED": ParcelStatus.RETURNING,
    "SPONTANEOUS_RETURN": ParcelStatus.RETURNING,
    "STORAGE_PERIOD_ENDED_AT_ACCESSPOINT": ParcelStatus.RETURNING,
    "STORAGE_PERIOD_ENDED_AT_PARCELSHOP": ParcelStatus.RETURNING,
    "STORAGE_PERIOD_ENDED_AT_PARCELSTATION": ParcelStatus.RETURNING,
    "UNJUSTIFIED_SPONTANEOUS_RETURN": ParcelStatus.RETURNING,
    # --- Still on its way (mapped explicitly to avoid a wrong category) ---
    # Receiver asked for delivery at another time/date/place — benign, the
    # parcel is still on its way. Without these they fall through to the
    # INTERVENTION category and are mislabelled as PROBLEM.
    "INTERVENTION_RECEIVER_REQUESTS_DELIVERY_AT_ANOTHER_TIME/DATE": ParcelStatus.IN_TRANSIT,
    "INTERVENTION_RECEIVER_REQUESTS_DELIVERY_AT_ACCESSPOINT": ParcelStatus.IN_TRANSIT,
    "INTERVENTION_RECEIVER_REQUESTS_DELIVERY_AT_NEIGHBOURS": ParcelStatus.IN_TRANSIT,
    "INTERVENTION_RECEIVER_REQUESTS_DELIVERY_AT_PARCELSHOP": ParcelStatus.IN_TRANSIT,
    "INTERVENTION_RECEIVER_REQUESTS_DELIVERY_AT_PARCELSTATION": ParcelStatus.IN_TRANSIT,
    "INTERVENTION_RECEIVER_REQUESTS_DELIVERY_AT_PREFERRED_NEIGHBOURS": ParcelStatus.IN_TRANSIT,
    "INTERVENTION_RECEIVER_REQUESTS_RING_DOORBELL_THEN_SAFEPLACE": ParcelStatus.IN_TRANSIT,
    # Delivery moved to another date; category PROBLEM would overstate it.
    # ha-parcel-integrations/ha-dhl-nl#32
    "FORCE_MAJEURE": ParcelStatus.IN_TRANSIT,
    # Routine hub/depot scan events. Category UNDERWAY already falls back to
    # IN_TRANSIT for these, but mapping them explicitly stops the
    # unmapped-status warning from firing on every ordinary sort/arrival scan.
    "PARCEL_ARRIVED_AT_LOCAL_DEPOT": ParcelStatus.IN_TRANSIT,
    "PARCEL_SORTED_AT_HUB": ParcelStatus.IN_TRANSIT,
    # ha-parcel-integrations/ha-dhl-nl#28
    "PARCEL_SORTED_AT_GATEWAY": ParcelStatus.IN_TRANSIT,
    # ha-parcel-integrations/ha-dhl-nl#36
    "DEPOT_SCAN": ParcelStatus.IN_TRANSIT,
    # ha-parcel-integrations/ha-dhl-nl#40
    "ARRIVED_AT_DELIVERY_FACILITY": ParcelStatus.IN_TRANSIT,
    # DHL lost track of the parcel; PROBLEM is right, mapped to stop the warning.
    # ha-parcel-integrations/ha-dhl-nl#34
    "PARCEL_MISSING": ParcelStatus.PROBLEM,
    # Sender dropped the parcel off at a DHL ServicePoint — a routine
    # collection scan, not the recipient-facing AT_PICKUP_POINT states above.
    # ha-parcel-integrations/ha-dhl-nl#15
    "PARCEL_PICKED_UP_AT_PARCELSHOP": ParcelStatus.IN_TRANSIT,
    # Sender handed the parcel to DHL (ServicePoint, locker, depot) — the
    # acceptance scan before PARCEL_PICKED_UP_AT_PARCELSHOP.
    # ha-parcel-integrations/ha-dhl-nl#21
    "SHIPMENT_ACCEPTANCE": ParcelStatus.IN_TRANSIT,
    "SHIPMENT_ACCEPTANCE_DEPOT": ParcelStatus.IN_TRANSIT,
    "SHIPMENT_ACCEPTANCE_PARCELSHOP": ParcelStatus.IN_TRANSIT,
    "SHIPMENT_ACCEPTANCE_PARCELSTATION": ParcelStatus.IN_TRANSIT,
}

# Hub-scan statuses the catalogue vocabulary reuses on both legs: their name
# says "RETURN" but the catalogue description says "to the sorting center",
# not "to the sender" — a routine consolidation scan DHL also emits for an
# ordinary ParcelShop/locker drop-off (ha-dhl-nl#25). Only ``isReturn`` tells
# the two apart, so they're resolved in map_parcel_status instead of here.
_AMBIGUOUS_HUB_STATUSES = {
    "PARCEL_READY_FOR_RETURN_TO_HUB",
    "PARCEL_RETURNED_FROM_ROUTE",
    "PARCEL_SCANNED_FOR_RETURN_TO_HUB",
}

# DHL category (high-level state) → canonical ParcelStatus. Used as a
# fallback when no specific status mapping applies. ``DELIVERED`` here
# is the only terminal category; everything else is some flavour of
# "in motion".
_CATEGORY_MAP: dict[str, ParcelStatus] = {
    "DATA_RECEIVED": ParcelStatus.REGISTERED,
    "LEG": ParcelStatus.REGISTERED,
    "CUSTOMS": ParcelStatus.IN_TRANSIT,
    "UNDERWAY": ParcelStatus.IN_TRANSIT,
    "IN_DELIVERY": ParcelStatus.IN_TRANSIT,
    "INTERVENTION": ParcelStatus.PROBLEM,
    "EXCEPTION": ParcelStatus.PROBLEM,
    "PROBLEM": ParcelStatus.PROBLEM,
    "DELIVERED": ParcelStatus.DELIVERED,
}

# New-issue link surfaced in the unknown-status warnings so users can paste a
# ready-made line into a bug report.
# Points at the pre-filled issue template rather than a blank form, so a
# user following this link from their log lands somewhere that already
# asks the right questions.
_NEW_ISSUE_URL = (
    "https://github.com/ha-parcel-integrations/ha-dhl-nl/issues/new"
    "?template=unrecognised_status.yml"
)

# Already-logged values so we surface each unmapped one only once per HA
# session. Parcel-level keys on (status, category); history keys on
# (event key, phase).
_unmapped_statuses_logged: set[tuple[str, str]] = set()
_unmapped_event_keys_logged: set[tuple[str, str]] = set()
_missing_is_return_logged: set[str] = set()


def _is_return(parcel: dict) -> bool:
    """Return whether a parcel is a return, defaulting missing ``isReturn`` to False.

    ``isReturn`` is the only thing that splits DHL's single parcels list into
    incoming vs. return. If it's ever absent, treating it as unknown-and-drop
    (the old behaviour) meant the parcel matched neither ``filter_*_parcels``
    nor ``filter_*_returns`` and vanished from every sensor with no trace.
    Defaulting to "incoming" plus a one-shot warning at least keeps it visible
    somewhere while surfacing the shape change so it can be reported and fixed.
    """
    value = parcel.get("isReturn")
    if value is None:
        barcode = parcel.get("barcode") or "unknown"
        if barcode not in _missing_is_return_logged:
            _missing_is_return_logged.add(barcode)
            _LOGGER.warning(
                "DHL parcel %s has no 'isReturn' field — treating it as "
                "incoming. Please open an issue at %s so we can confirm "
                "this shape",
                barcode,
                "https://github.com/ha-parcel-integrations/ha-dhl-nl/issues/new",
            )
        return False
    return bool(value)


def map_parcel_status(parcel: dict) -> ParcelStatus:
    """Map a raw DHL parcel to a canonical :class:`ParcelStatus`.

    Strategy: prefer the granular ``status`` field for known terminal /
    pickup-point situations, fall back to the high-level ``category``,
    and surface unknown raw values via a one-shot info-level log so we
    can extend the maps as new statuses appear.
    """
    raw_status = parcel.get("status") or ""
    raw_category = parcel.get("category") or ""

    if raw_status in _AMBIGUOUS_HUB_STATUSES:
        return ParcelStatus.RETURNING if _is_return(parcel) else ParcelStatus.IN_TRANSIT

    if raw_status in _STATUS_MAP:
        mapped = _STATUS_MAP[raw_status]
        # A return the account sends back (isReturn) that reached the shipper
        # is a delivery for the outgoing side; an incoming parcel DHL sends
        # back stays ``returning``.
        if (
            mapped == ParcelStatus.RETURNING
            and raw_category == "DELIVERED"
            and _is_return(parcel)
        ):
            return ParcelStatus.DELIVERED
        return mapped

    # raw_status itself is unmapped — per the parcel contract this always
    # gets a one-shot warning, even when the category fallback below still
    # yields a plausible result. Without this, an unmapped status hides
    # behind a coincidentally-correct category and is never reported.
    result = _CATEGORY_MAP.get(raw_category, ParcelStatus.UNKNOWN)
    key = (raw_status, raw_category)
    if key not in _unmapped_statuses_logged:
        _unmapped_statuses_logged.add(key)
        _LOGGER.warning(
            "Unrecognised DHL status — help us map it. Open an issue and "
            "paste this line: %s\n  [parcel] status=%s category=%s "
            "→ reported as '%s'",
            _NEW_ISSUE_URL,
            raw_status,
            raw_category,
            result,
        )
    return result


def map_event_status(event_key: str | None, phase: str | None) -> ParcelStatus | None:
    """Map a track-trace event to a canonical status, reusing the parcel maps.

    DHL's per-event ``key`` shares the granular ``status`` vocabulary and the
    ``phase`` shares the ``category`` vocabulary, so the same two maps drive
    history: the granular ``_STATUS_MAP`` first (more specific), then the
    coarser ``_CATEGORY_MAP`` on the phase. Unmapped → ``None`` (history keeps
    ``status: null``) plus a one-shot warning with copy-paste issue text.
    """
    if event_key and event_key in _STATUS_MAP:
        return _STATUS_MAP[event_key]

    # Only incoming parcels get a history (returns fetch none), and for those
    # these hub scans are the routine sorting-center leg.
    if event_key in _AMBIGUOUS_HUB_STATUSES:
        return ParcelStatus.IN_TRANSIT

    # event_key itself is unmapped — same one-shot-warning rule as
    # map_parcel_status: log it even when the phase fallback below still
    # yields a result, so an unmapped key never hides behind it.
    result = _CATEGORY_MAP.get(phase) if phase else None
    key = (event_key or "", phase or "")
    if key not in _unmapped_event_keys_logged:
        _unmapped_event_keys_logged.add(key)
        _LOGGER.warning(
            "Unrecognised DHL status — help us map it. Open an issue and "
            "paste this line: %s\n  [history] key=%s phase=%s "
            "→ reported as '%s'",
            _NEW_ISSUE_URL,
            event_key,
            phase,
            result if result is not None else "unknown",
        )
    return result


def _parse_iso(value: str | None) -> datetime | None:
    """Parse an ISO 8601 string to an aware datetime, or ``None`` on failure.

    Track-trace timestamps are UTC (``Z`` suffix); a naive value is treated
    as UTC so a list always sorts without crashing on a mixed set.
    """
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def _extract_events(track_trace: list | dict | None) -> list[tuple[dict, str | None]]:
    """Flatten a track-trace response into ``(event, phase)`` pairs.

    The response is a JSON array (one object per matched parcel — in practice
    a single object). Events live under ``[0].view.phases[].events[]``; each
    is tagged with its parent phase so the per-event mapping can fall back to
    the phase.
    """
    if not track_trace:
        return []
    first = track_trace[0] if isinstance(track_trace, list) else track_trace
    view = (first or {}).get("view") or {}
    pairs: list[tuple[dict, str | None]] = []
    for phase_block in view.get("phases") or []:
        phase = phase_block.get("phase")
        pairs.extend((event, phase) for event in phase_block.get("events") or [])
    return pairs


def build_history(
    track_trace: list | dict | None, *, max_events: int = HISTORY_MAX_EVENTS
) -> list[dict]:
    """Build the canonical ``history`` list from a track-trace response.

    Each entry is ``{timestamp, status, raw_status}`` — identical across all
    suite carriers. DHL has no human event text, so ``raw_status`` is the
    event ``key`` (a code), mirroring how the parcel-level ``raw_status`` is
    the carrier's own status string. Sorted oldest → newest by timestamp
    (DHL returns phases newest-first) and capped to the most recent
    ``max_events``.
    """
    parseable: list[tuple[datetime, dict]] = []
    unparseable: list[dict] = []
    for event, phase in _extract_events(track_trace):
        timestamp = event.get("timestamp")
        if not timestamp:
            continue
        event_key = event.get("key")
        entry = {
            "timestamp": timestamp,
            "status": map_event_status(event_key, phase),
            "raw_status": event_key,
        }
        dt = _parse_iso(timestamp)
        if dt is None:
            unparseable.append(entry)
        else:
            parseable.append((dt, entry))
    parseable.sort(key=lambda item: item[0])
    ordered = [entry for _, entry in parseable] + unparseable
    return ordered[-max_events:]


def _delivery_window(parcel: dict) -> tuple[Any, Any]:
    """Return the raw (start, end) of receivingTimeIndication."""
    indication = parcel.get("receivingTimeIndication") or {}
    indication_type = indication.get("indicationType")
    if indication_type == "MomentIndication":
        return indication.get("moment"), None
    if indication_type == "IntervalIndication":
        return indication.get("start"), indication.get("end")
    return None, None


def _tracking_url(parcel: dict) -> str | None:
    """Construct the my.dhlecommerce.nl tracking URL for a parcel.

    The portal keys the lookup on the **receiver's** postcode, not the delivery
    destination's. For a normal home delivery the two match, but a parcel routed
    to a ServicePoint has the pickup point's postcode as ``destination`` — and
    the portal returns "package not found" for that, so the receiver postcode is
    the correct one (it is also what the track-trace API call keys on, see
    ``async_get_track_trace``). Fall back to ``destination`` only when the
    receiver has no postcode.

    Returns ``None`` when the parcel is missing the barcode or both postcodes.
    The URL pattern is taken from the public portal and depends on DHL keeping
    it stable.
    """
    barcode = parcel.get("barcode")
    postal = (
        ((parcel.get("receiver") or {}).get("address") or {}).get("postalCode")
        or ((parcel.get("destination") or {}).get("address") or {}).get("postalCode")
        or ""
    )
    postal = postal.replace(" ", "")
    if not barcode or not postal:
        return None
    return f"https://my.dhlecommerce.nl/home/tracktrace/{barcode}/{postal}"


def _moment(value: Any, zone: tzinfo) -> tuple[datetime, bool, str] | None:
    """Return ``(aware datetime, date_only, text)`` for a carrier time, or ``None``.

    A naive time or a bare date gets ``zone``; an aware time keeps its offset
    and, when it came in as a string, its own spelling.
    """
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        moment = datetime.combine(value, time.min, tzinfo=zone)
        return moment, True, moment.isoformat()
    elif isinstance(value, str) and value:
        try:
            if len(value) == 10:
                moment = datetime.combine(
                    date.fromisoformat(value), time.min, tzinfo=zone
                )
                return moment, True, moment.isoformat()
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return None
        if parsed.tzinfo:
            return parsed, False, value
    else:
        return None
    moment = parsed if parsed.tzinfo else parsed.replace(tzinfo=zone)
    return moment, False, moment.isoformat()


def _end_of_day(moment: datetime, zone: tzinfo) -> datetime:
    local = moment.astimezone(zone)
    return datetime.combine(local.date(), time(23, 59, 59), tzinfo=zone)


def planned_window(
    start: Any, end: Any, *, zone: tzinfo
) -> tuple[str | None, str | None]:
    """Return ``(planned_from, planned_to)`` in the canonical window shape.

    ``start`` and ``end`` are ISO strings, dates or datetimes, or ``None``; an
    epoch number must be converted first (see ``to_iso_timestamp``). A window
    keeps both ends. One moment with a time ends at ``23:59:59`` the same local
    day; a date covers ``00:00:00`` to ``23:59:59``; two dates run from the
    first day's start to the last day's end. Equal values are one moment,
    reversed values are swapped, and ``planned_to`` is never set without
    ``planned_from``. ``zone`` is the carrier's own zone: it dates naive times
    and bare dates and decides which day a moment ends on, so a ``Z`` moment
    still ends on the carrier's local day. When nothing is left of that day
    after the moment, there is no ``planned_to``.
    """
    first = _moment(start, zone)
    last = _moment(end, zone)
    if first is None:
        first, last = last, None
    if first is None:
        return None, None

    def closing(moment: tuple[datetime, bool, str]) -> datetime:
        return _end_of_day(moment[0], zone) if moment[1] else moment[0]

    if last is not None and closing(last) < first[0]:
        first, last = last, first
    if last is not None and closing(last) == first[0]:
        last = None

    if last is None:
        end_of_day = _end_of_day(first[0], zone)
        return first[2], end_of_day.isoformat() if end_of_day > first[0] else None
    return first[2], closing(last).isoformat() if last[1] else last[2]


_NO_WINDOW_STATUSES = frozenset(
    {ParcelStatus.AT_PICKUP_POINT, ParcelStatus.RETURNING, ParcelStatus.DELIVERED}
)


def planned_for_status(
    status: ParcelStatus, planned_from: str | None, planned_to: str | None
) -> tuple[str | None, str | None]:
    """Empty the delivery window once the parcel is at its destination or done."""
    if status in _NO_WINDOW_STATUSES:
        return None, None
    return planned_from, planned_to


def is_pickup(
    route_flag: bool | None,
    status: ParcelStatus,
    event_statuses: Iterable[ParcelStatus | None] = (),
) -> bool:
    """Whether the delivery route ends at a pickup point.

    The carrier's own route flag wins; otherwise the parcel having reached
    ``AT_PICKUP_POINT`` at any point counts, so the value survives collection.
    """
    if route_flag:
        return True
    return status is ParcelStatus.AT_PICKUP_POINT or any(
        event is ParcelStatus.AT_PICKUP_POINT for event in event_statuses
    )


def normalize_parcel(parcel: dict, *, history: list[dict] | None = None) -> dict:
    """Return a carrier-agnostic parcel dict with the original DHL payload under ``raw``.

    ``weight`` and ``dimensions`` are part of the canonical shape every carrier
    integration publishes but DHL does not expose them in any endpoint we know
    of, so they are always ``None`` here. Aggregator and cross-carrier cards
    can still rely on the keys being present.

    ``history`` is the optional per-parcel status timeline (opt-in option,
    default off → ``None``). It comes from a separate track-trace call and
    stays top-level so it survives the aggregator's ``strip_raw()``.
    """
    sender = parcel.get("sender") or {}
    receiver = parcel.get("receiver") or {}
    destination = parcel.get("destination") or {}
    status = map_parcel_status(parcel)
    delivered = _is_delivered(parcel, status)
    moment_from, moment_to = _delivery_window(parcel)
    planned_from, planned_to = planned_for_status(
        status,
        *planned_window(moment_from, moment_to, zone=_ZONE),
    )
    pickup = is_pickup(
        destination.get("locationType") == "SERVICEPOINT",
        status,
        (event.get("status") for event in history or []),
    )

    return {
        "carrier": "DHL",
        "barcode": parcel.get("barcode"),
        "sender": sender.get("name"),
        "receiver": receiver.get("name"),
        "contents": None,
        "status": status,
        "raw_status": parcel.get("status"),
        "delivered": delivered,
        "delivered_at": moment_from if delivered else None,
        "planned_from": planned_from,
        "planned_to": planned_to,
        "pickup": pickup,
        "pickup_point": (
            destination.get("name")
            if destination.get("locationType") == "SERVICEPOINT"
            else None
        ),
        "url": _tracking_url(parcel),
        "weight": None,
        "dimensions": None,
        "history": history,
        "raw": parcel,
    }


def _is_delivered(parcel: dict, status: ParcelStatus | None = None) -> bool:
    """Whether the parcel's journey is over.

    Delivered, or on its way back to the shipper and DHL's category says it has
    arrived there.
    """
    status = status or map_parcel_status(parcel)
    return status is ParcelStatus.DELIVERED or (
        status is ParcelStatus.RETURNING and parcel.get("category") == "DELIVERED"
    )


def filter_active_parcels(parcels: list[dict]) -> list[dict]:
    """Return only active incoming parcels (not returns, not delivered)."""
    return [p for p in parcels if not _is_return(p) and not _is_delivered(p)]


def filter_delivered_parcels(parcels: list[dict]) -> list[dict]:
    """Return delivered incoming parcels (not returns), including one DHL sent back."""
    return [p for p in parcels if not _is_return(p) and _is_delivered(p)]


def filter_active_sent_shipments(shipments: list[dict]) -> list[dict]:
    """Return only outgoing shipments that are still in transit (not yet delivered)."""
    return [
        s for s in shipments if s.get("type") == "outgoing" and not _is_delivered(s)
    ]


def filter_delivered_sent_shipments(shipments: list[dict]) -> list[dict]:
    """Return outgoing shipments that have been delivered."""
    return [s for s in shipments if s.get("type") == "outgoing" and _is_delivered(s)]


def filter_active_returns(parcels: list[dict]) -> list[dict]:
    """Return active return parcels (on their way back to the shipper).

    Sourced from the same receiver-parcel-api list as incoming parcels — a
    webshop-generated return label never appears on the sent-shipments
    endpoint because the account holder isn't its sender of record. This
    is why returns are folded into the "outgoing" sensors alongside
    ``DhlSentShipmentsCoordinator``'s own data rather than exposed under a
    DHL-specific "return" name — externally a return is just one more way
    a parcel becomes outgoing.
    """
    return [p for p in parcels if _is_return(p) and not _is_delivered(p)]


def filter_delivered_returns(parcels: list[dict]) -> list[dict]:
    """Return return parcels that have arrived back at the shipper."""
    return [p for p in parcels if _is_return(p) and _is_delivered(p)]


def _delivery_dt(parcel: dict) -> datetime | None:
    """Parse the delivery datetime from a parcel's receivingTimeIndication."""
    indication = parcel.get("receivingTimeIndication") or {}
    indication_type = indication.get("indicationType")
    if indication_type == "MomentIndication":
        moment_str = indication.get("moment")
    elif indication_type == "IntervalIndication":
        moment_str = indication.get("start")
    else:
        return None
    if not moment_str:
        return None
    try:
        dt = datetime.fromisoformat(moment_str)
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _apply_delivered_filter(parcels: list[dict], entry: ConfigEntry) -> list[dict]:
    """Apply the configured delivered-filter option to a list of raw parcels.

    Shared by both coordinators — the same days/count option governs
    delivered incoming parcels, delivered returns, and delivered sent
    shipments.
    """
    options = entry.options
    filter_type = options.get(CONF_DELIVERED_FILTER_TYPE, DEFAULT_DELIVERED_FILTER_TYPE)
    filter_amount = int(
        options.get(CONF_DELIVERED_FILTER_AMOUNT, DEFAULT_DELIVERED_FILTER_AMOUNT)
    )

    if filter_type == "days":
        cutoff = datetime.now(UTC) - timedelta(days=filter_amount)
        return [p for p in parcels if (dt := _delivery_dt(p)) is None or dt >= cutoff]

    # "parcels" — return the most recent N. Sort first rather than trusting
    # the API's own ordering, so this holds regardless of what DHL returns.
    ordered = sorted(
        parcels,
        key=lambda p: _delivery_dt(p) or datetime.min.replace(tzinfo=UTC),
        reverse=True,
    )
    return ordered[:filter_amount]


def sort_parcels_by_ts(
    parcels: list[dict], key_field: str, *, descending: bool = False
) -> list[dict]:
    """Return normalized parcels sorted by the ISO timestamp at ``key_field``.

    Parcels whose value is missing or unparseable always sort to the end,
    regardless of ``descending`` — so freshly registered parcels without
    an ETA stay visible at the bottom instead of jumping to the top.
    """
    with_ts: list[tuple[datetime, dict]] = []
    without_ts: list[dict] = []
    for parcel in parcels:
        value = parcel.get(key_field)
        if not isinstance(value, str) or not value:
            without_ts.append(parcel)
            continue
        try:
            dt = datetime.fromisoformat(value)
        except ValueError:
            without_ts.append(parcel)
            continue
        with_ts.append((dt, parcel))
    with_ts.sort(key=lambda item: item[0], reverse=descending)
    return [p for _, p in with_ts] + without_ts
