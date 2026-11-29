"""Sensor platform for the DHL Package Tracker integration."""

from __future__ import annotations

from datetime import UTC, datetime
import logging
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import DhlConfigEntry
from .const import DOMAIN, ParcelStatus
from .coordinator import DhlCoordinator, DhlSentShipmentsCoordinator, sort_parcels_by_ts
from .device import ATTRIBUTION, build_device_info

_LOGGER = logging.getLogger(__name__)

# The DataUpdateCoordinator handles fan-out to all entities; HA's per-entity
# update throttling adds nothing here.
PARALLEL_UPDATES = 0


def _migrate_summary_unique_ids(registry: er.EntityRegistry, user_id: str) -> None:
    """Preserve entity customisations while adopting canonical pickup IDs."""
    for old_suffix, new_suffix in (
        ("en_route_to_service_point", "en_route_to_pickup_point"),
        ("pickup_pending", "awaiting_pickup"),
    ):
        old_unique_id = f"{user_id}_{old_suffix}"
        new_unique_id = f"{user_id}_{new_suffix}"
        old_entity_id = registry.async_get_entity_id("sensor", DOMAIN, old_unique_id)
        if old_entity_id is None:
            continue
        if registry.async_get_entity_id("sensor", DOMAIN, new_unique_id) is not None:
            _LOGGER.warning(
                "Both legacy and canonical pickup summary entities exist; "
                "reconcile %s and %s manually",
                old_unique_id,
                new_unique_id,
            )
            continue
        registry.async_update_entity(old_entity_id, new_unique_id=new_unique_id)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DhlConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up DHL sensor entities from a config entry.

    The coordinators are already refreshed by __init__.py; this registers:
    - A summary sensor for incoming active parcels, plus one per-parcel sensor
    - Summary sensors for active and delivered outgoing parcels. "Outgoing"
      merges two sources: the account holder's own DHL-registered sent
      shipments (separate sent-shipments endpoint) and return parcels
      (filtered out of the same list as incoming parcels, tagged
      isReturn: true) — a webshop return label never appears on the
      sent-shipments endpoint, so in practice this is almost always just
      the returns. See ARCHITECTURE.md.
    """
    data = entry.runtime_data
    coordinator = data.coordinator
    sent_coordinator = data.sent_coordinator
    user_info = data.user_info

    # Both coordinators are already populated: __init__.py performs the first
    # refresh before forwarding to platforms, so ConfigEntryNotReady is raised
    # from the entry setup rather than (too late) from this forwarded platform.

    current_barcodes: set[str] = {p.get("barcode", "") for p in coordinator.data or []}
    user_id: str = user_info.get("userId", "")

    # Remove per-parcel sensors from the entity registry that are no longer
    # active — handles parcels that were delivered between HA restarts.
    registry = er.async_get(hass)
    _migrate_summary_unique_ids(registry, user_id)
    non_parcel_unique_ids = {
        f"{user_id}_incoming_parcels",
        f"{user_id}_next_delivery",
        f"{user_id}_awaiting_pickup",
        f"{user_id}_en_route_to_pickup_point",
        f"{user_id}_pickup_pending",  # collision: preserve for reconciliation
        f"{user_id}_en_route_to_service_point",  # collision: preserve for reconciliation
        f"{user_id}_outgoing_parcels",
        f"{user_id}_outgoing_delivered_parcels",
        f"{user_id}_delivered_parcels",
        f"{user_id}_last_update",
    }
    for entity_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        # Only per-parcel *sensors* are managed here; skip other platforms
        # (e.g. the refresh button) whose unique_id also starts with user_id_.
        if (
            entity_entry.domain == "sensor"
            and entity_entry.unique_id.startswith(f"{user_id}_")
            and entity_entry.unique_id not in non_parcel_unique_ids
        ):
            barcode = entity_entry.unique_id[len(f"{user_id}_") :]
            if barcode not in current_barcodes:
                registry.async_remove(entity_entry.entity_id)

    entities: list[SensorEntity] = []

    # Incoming parcels — summary + one sensor per parcel + derived sensors.
    summary_sensor = DhlIncomingParcelsSensor(
        coordinator=coordinator,
        user_info=user_info,
        async_add_entities=async_add_entities,
        known_barcodes=current_barcodes,
    )
    entities.append(summary_sensor)

    for parcel in coordinator.data or []:
        barcode = parcel.get("barcode", "")
        entities.append(
            DhlParcelSensor(
                coordinator=coordinator,
                user_info=user_info,
                barcode=barcode,
            )
        )

    entities.append(DhlNextDeliverySensor(coordinator=coordinator, user_info=user_info))
    entities.append(
        DhlEnRouteToPickupPointSensor(coordinator=coordinator, user_info=user_info)
    )
    entities.append(
        DhlAwaitingPickupSensor(coordinator=coordinator, user_info=user_info)
    )
    entities.append(
        DhlDeliveredParcelsSensor(coordinator=coordinator, user_info=user_info)
    )
    entities.append(DhlLastUpdateSensor(coordinator=coordinator, user_info=user_info))

    # Outgoing — single summary sensor for active, single summary sensor for
    # delivered. Each merges the sent-shipments coordinator's own data with
    # the main coordinator's return parcels.
    entities.append(
        DhlSentShipmentsSensor(
            coordinator=coordinator,
            sent_coordinator=sent_coordinator,
            user_info=user_info,
        )
    )
    entities.append(
        DhlOutgoingDeliveredSensor(
            coordinator=coordinator,
            sent_coordinator=sent_coordinator,
            user_info=user_info,
        )
    )

    async_add_entities(entities)


class DhlIncomingParcelsSensor(CoordinatorEntity[DhlCoordinator], SensorEntity):
    """Summary sensor reporting the count of active incoming DHL parcels.

    Spawns a per-parcel :class:`DhlParcelSensor` whenever a new barcode
    appears, and removes the per-parcel sensor from the entity registry
    when its barcode drops out of the coordinator data. Doing the removal
    here (synchronously, via the registry) instead of having the per-parcel
    sensor self-remove from inside its own ``_handle_coordinator_update``
    avoids the race where ``async_remove(force_remove=True)`` competes with
    the coordinator-listener cleanup and leaves a ghost entity behind.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "incoming_parcels"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_attribution = ATTRIBUTION
    _unrecorded_attributes = frozenset({"parcels"})

    def __init__(
        self,
        coordinator: DhlCoordinator,
        user_info: dict[str, Any],
        async_add_entities: AddEntitiesCallback,
        known_barcodes: set[str] | None = None,
    ) -> None:
        """Initialise the summary sensor."""
        super().__init__(coordinator)
        self._user_info = user_info
        self._async_add_entities = async_add_entities
        user_id: str = user_info.get("userId", "")
        self._attr_unique_id = f"{user_id}_incoming_parcels"
        self._attr_device_info = build_device_info(user_info)
        self._known_barcodes: set[str] = known_barcodes or set()

    # ------------------------------------------------------------------
    # SensorEntity interface
    # ------------------------------------------------------------------

    @property
    def native_value(self) -> int:
        """Return the number of active parcels."""
        return len(self.coordinator.data or [])

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the full list of active parcels as an attribute."""
        return {"parcels": self.coordinator.data or []}

    # ------------------------------------------------------------------
    # Coordinator update hook
    # ------------------------------------------------------------------

    def _handle_coordinator_update(self) -> None:
        """Spawn per-parcel sensors for new barcodes, remove stale ones."""
        current_barcodes: set[str] = {
            p.get("barcode", "") for p in (self.coordinator.data or [])
        }

        new_barcodes = current_barcodes - self._known_barcodes
        if new_barcodes:
            self._async_add_entities(
                DhlParcelSensor(
                    coordinator=self.coordinator,
                    user_info=self._user_info,
                    barcode=barcode,
                )
                for barcode in new_barcodes
            )

        removed_barcodes = self._known_barcodes - current_barcodes
        if removed_barcodes:
            registry = er.async_get(self.hass)
            user_id: str = self._user_info.get("userId", "")
            for barcode in removed_barcodes:
                entity_id = registry.async_get_entity_id(
                    "sensor", DOMAIN, f"{user_id}_{barcode}"
                )
                if entity_id:
                    registry.async_remove(entity_id)

        self._known_barcodes = current_barcodes
        super()._handle_coordinator_update()


class DhlParcelSensor(CoordinatorEntity[DhlCoordinator], SensorEntity):
    """Per-parcel sensor reporting the status of a single incoming DHL shipment."""

    _attr_has_entity_name = True
    _attr_translation_key = "parcel"
    _attr_attribution = ATTRIBUTION
    _unrecorded_attributes = frozenset({"raw", "history"})

    def __init__(
        self,
        coordinator: DhlCoordinator,
        user_info: dict[str, Any],
        barcode: str,
    ) -> None:
        """Initialise the per-parcel sensor."""
        super().__init__(coordinator)
        self._user_info = user_info
        self._barcode = barcode
        user_id: str = user_info.get("userId", "")
        self._attr_unique_id = f"{user_id}_{barcode}"
        self._attr_translation_placeholders = {"barcode": barcode}
        self._attr_device_info = build_device_info(user_info)

    # ------------------------------------------------------------------
    # SensorEntity interface
    # ------------------------------------------------------------------

    def _get_parcel(self) -> dict[str, Any] | None:
        """Find this sensor's parcel in the coordinator data."""
        for parcel in self.coordinator.data or []:
            if parcel.get("barcode") == self._barcode:
                return parcel
        return None

    @property
    def native_value(self) -> str | None:
        """Return the parcel status string."""
        parcel = self._get_parcel()
        return parcel.get("status") if parcel else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the full parcel dict as attributes."""
        parcel = self._get_parcel()
        return dict(parcel) if parcel else {}


class DhlSentShipmentsSensor(CoordinatorEntity[DhlCoordinator], SensorEntity):
    """Summary sensor reporting the count of active outgoing DHL parcels.

    Merges two sources into one "outgoing" list, mirroring how PostNL
    treats outgoing parcels as a single concept regardless of how they
    became outgoing:
    - ``sent_coordinator.data`` — shipments the account holder registered
      as sender via DHL directly. Almost always empty for a webshop
      return, since the account holder isn't its sender of record.
    - ``coordinator.returning`` — return parcels, filtered out of the same
      receiver-parcel-api list as incoming parcels (``isReturn: true``).
      This is the data that actually populates this sensor in practice.

    Backed by ``CoordinatorEntity[DhlCoordinator]`` for the main coordinator
    and additionally subscribes to ``sent_coordinator`` in
    ``async_added_to_hass`` so an update from either source refreshes the
    sensor. No per-shipment sensors are created — all data is available on
    this single entity.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "outgoing_parcels"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_attribution = ATTRIBUTION
    _unrecorded_attributes = frozenset({"parcels"})

    def __init__(
        self,
        coordinator: DhlCoordinator,
        sent_coordinator: DhlSentShipmentsCoordinator,
        user_info: dict[str, Any],
    ) -> None:
        """Initialise the outgoing parcels sensor."""
        super().__init__(coordinator)
        self._sent_coordinator = sent_coordinator
        self._user_info = user_info
        user_id: str = user_info.get("userId", "")
        self._attr_unique_id = f"{user_id}_outgoing_parcels"
        self._attr_device_info = build_device_info(user_info)

    async def async_added_to_hass(self) -> None:
        """Subscribe to the sent-shipments coordinator as well.

        This entity reads from both coordinators, but ``CoordinatorEntity``
        only subscribes to the one passed to ``super().__init__``. Without
        this, updates that only touch the sent-shipments coordinator would
        not refresh the sensor until the main coordinator happened to poll.
        """
        await super().async_added_to_hass()
        self.async_on_remove(
            self._sent_coordinator.async_add_listener(self.async_write_ha_state)
        )

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Opt in to in-place entity_id changes; nothing here is keyed on it."""
        super().async_entity_id_changed(old_entity_id)  # type: ignore[misc]

    # ------------------------------------------------------------------
    # SensorEntity interface
    # ------------------------------------------------------------------

    def _parcels(self) -> list[dict]:
        """Return active own-sender shipments and return parcels, merged and sorted."""
        combined = list(self._sent_coordinator.data or []) + list(
            self.coordinator.returning
        )
        return sort_parcels_by_ts(combined, "planned_from")

    @property
    def native_value(self) -> int:
        """Return the number of active outgoing parcels."""
        return len(self._parcels())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the full list of active outgoing parcels as an attribute."""
        return {"parcels": self._parcels()}


class DhlOutgoingDeliveredSensor(CoordinatorEntity[DhlCoordinator], SensorEntity):
    """Summary sensor reporting the count of delivered outgoing DHL parcels.

    Merges ``sent_coordinator.delivered`` (delivered own-sender shipments —
    in practice almost always empty) with ``coordinator.delivered_outgoing``
    (completed returns, the data that actually populates this sensor).
    See :class:`DhlSentShipmentsSensor` for why both sources feed a single
    "outgoing" concept.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "outgoing_delivered_parcels"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_attribution = ATTRIBUTION
    _unrecorded_attributes = frozenset({"parcels"})

    def __init__(
        self,
        coordinator: DhlCoordinator,
        sent_coordinator: DhlSentShipmentsCoordinator,
        user_info: dict[str, Any],
    ) -> None:
        """Initialise the delivered outgoing parcels sensor."""
        super().__init__(coordinator)
        self._sent_coordinator = sent_coordinator
        self._user_info = user_info
        user_id: str = user_info.get("userId", "")
        self._attr_unique_id = f"{user_id}_outgoing_delivered_parcels"
        self._attr_device_info = build_device_info(user_info)

    async def async_added_to_hass(self) -> None:
        """Subscribe to the sent-shipments coordinator as well.

        See :meth:`DhlSentShipmentsSensor.async_added_to_hass`.
        """
        await super().async_added_to_hass()
        self.async_on_remove(
            self._sent_coordinator.async_add_listener(self.async_write_ha_state)
        )

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Opt in to in-place entity_id changes; nothing here is keyed on it."""
        super().async_entity_id_changed(old_entity_id)  # type: ignore[misc]

    def _parcels(self) -> list[dict]:
        """Return delivered own-sender shipments and returns, merged and sorted."""
        combined = list(self._sent_coordinator.delivered or []) + list(
            self.coordinator.delivered_outgoing
        )
        return sort_parcels_by_ts(combined, "delivered_at", descending=True)

    @property
    def native_value(self) -> int:
        """Return the number of delivered outgoing parcels."""
        return len(self._parcels())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the full list of delivered outgoing parcels as an attribute."""
        return {"parcels": self._parcels()}


class DhlNextDeliverySensor(CoordinatorEntity[DhlCoordinator], SensorEntity):
    """Sensor reporting the earliest expected delivery datetime across all active parcels.

    State is a timezone-aware datetime (device class TIMESTAMP), which allows
    HA automations to trigger relative to the expected delivery time, e.g.
    "notify me 1 hour before the next delivery".

    Returns ``None`` (unavailable) when there are no active parcels or none
    have a known delivery time indication.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "next_delivery"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_attribution = ATTRIBUTION

    def __init__(
        self,
        coordinator: DhlCoordinator,
        user_info: dict[str, Any],
    ) -> None:
        """Initialise the next delivery sensor."""
        super().__init__(coordinator)
        self._user_info = user_info
        user_id: str = user_info.get("userId", "")
        self._attr_unique_id = f"{user_id}_next_delivery"
        self._attr_device_info = build_device_info(user_info)

    def _delivery_moments(self) -> list[tuple[datetime, dict]]:
        """Return (datetime, parcel) pairs for parcels with a known ``planned_from``."""
        result: list[tuple[datetime, dict]] = []
        now = dt_util.utcnow()
        for parcel in self.coordinator.data or []:
            moment_str = parcel.get("planned_from")
            if not moment_str:
                continue
            try:
                dt = datetime.fromisoformat(moment_str)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=UTC)
                end = datetime.fromisoformat(parcel.get("planned_to") or moment_str)
                if end.tzinfo is None:
                    end = end.replace(tzinfo=UTC)
            except ValueError:
                _LOGGER.debug("Could not parse delivery moment: %s", moment_str)
                continue
            if end < now:
                continue
            result.append((dt, parcel))
        return result

    @property
    def native_value(self) -> datetime | None:
        """Return the earliest expected delivery datetime across active parcels."""
        moments = self._delivery_moments()
        return min(dt for dt, _ in moments) if moments else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the barcode, sender, receiver, contents and window of the next delivery."""
        moments = self._delivery_moments()
        if not moments:
            return {}
        _, earliest = min(moments, key=lambda x: x[0])
        return {
            "barcode": earliest.get("barcode"),
            "sender": earliest.get("sender"),
            "receiver": earliest.get("receiver"),
            "contents": earliest.get("contents"),
            "planned_from": earliest.get("planned_from"),
            "planned_to": earliest.get("planned_to"),
        }


class DhlEnRouteToPickupPointSensor(CoordinatorEntity[DhlCoordinator], SensorEntity):
    """Sensor reporting parcels still in transit to a DHL ServicePoint.

    A parcel is counted when its destination ``locationType`` is ``SERVICEPOINT``
    and it has not yet arrived. The filter will be tightened once the exact
    arrived-at-ServicePoint status value is known — for now all ServicePoint-
    destined active parcels are included.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "en_route_to_pickup_point"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_attribution = ATTRIBUTION
    _unrecorded_attributes = frozenset({"parcels"})

    def __init__(
        self,
        coordinator: DhlCoordinator,
        user_info: dict[str, Any],
    ) -> None:
        """Initialise the en-route-to-ServicePoint sensor."""
        super().__init__(coordinator)
        self._user_info = user_info
        user_id: str = user_info.get("userId", "")
        self._attr_unique_id = f"{user_id}_en_route_to_pickup_point"
        self._attr_device_info = build_device_info(user_info)

    def _get_en_route_parcels(self) -> list[dict]:
        """Return active parcels still in transit to a ServicePoint."""
        return [
            p
            for p in (self.coordinator.data or [])
            if p.get("pickup")
            and p.get("status")
            not in (ParcelStatus.AT_PICKUP_POINT, ParcelStatus.RETURNING)
        ]

    @property
    def native_value(self) -> int:
        """Return the number of parcels en route to a ServicePoint."""
        return len(self._get_en_route_parcels())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return details of each parcel en route to a ServicePoint."""
        return {"parcels": self._get_en_route_parcels()}


class DhlAwaitingPickupSensor(CoordinatorEntity[DhlCoordinator], SensorEntity):
    """Sensor reporting the number of parcels waiting to be collected at a ServicePoint.

    A parcel is counted when its destination ``locationType`` is ``SERVICEPOINT``
    and its status is not yet ``COLLECTED_AT_PARCELSHOP``. The full list of
    pending pickup parcels is exposed as an attribute.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "awaiting_pickup"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_attribution = ATTRIBUTION
    _unrecorded_attributes = frozenset({"parcels"})

    def __init__(
        self,
        coordinator: DhlCoordinator,
        user_info: dict[str, Any],
    ) -> None:
        """Initialise the pickup pending sensor."""
        super().__init__(coordinator)
        self._user_info = user_info
        user_id: str = user_info.get("userId", "")
        self._attr_unique_id = f"{user_id}_awaiting_pickup"
        self._attr_device_info = build_device_info(user_info)

    def _get_pickup_parcels(self) -> list[dict]:
        """Return parcels that have arrived at a ServicePoint and are ready for collection."""
        return [
            p
            for p in (self.coordinator.data or [])
            if p.get("status") == ParcelStatus.AT_PICKUP_POINT
        ]

    @property
    def native_value(self) -> int:
        """Return the number of parcels awaiting pickup."""
        return len(self._get_pickup_parcels())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return details of each parcel awaiting pickup."""
        return {"parcels": self._get_pickup_parcels()}


class DhlDeliveredParcelsSensor(CoordinatorEntity[DhlCoordinator], SensorEntity):
    """Sensor reporting recently delivered incoming DHL parcels."""

    _attr_has_entity_name = True
    _attr_translation_key = "delivered_parcels"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_attribution = ATTRIBUTION
    _unrecorded_attributes = frozenset({"parcels"})

    def __init__(
        self,
        coordinator: DhlCoordinator,
        user_info: dict[str, Any],
    ) -> None:
        """Initialise the delivered-parcels sensor."""
        super().__init__(coordinator)
        self._user_info = user_info
        user_id: str = user_info.get("userId", "")
        self._attr_unique_id = f"{user_id}_delivered_parcels"
        self._attr_device_info = build_device_info(user_info)

    @property
    def native_value(self) -> int:
        """Return the number of recently delivered parcels."""
        return len(self.coordinator.delivered)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return details of each recently delivered parcel."""
        return {"parcels": self.coordinator.delivered}


class DhlLastUpdateSensor(CoordinatorEntity[DhlCoordinator], SensorEntity):
    """Diagnostic sensor reporting when DHL was last polled successfully.

    Updates on every successful coordinator refresh, even when no parcel
    value changes — so users can alert on a silently-stale integration
    (e.g. expired auth) that the count sensors would not reveal.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "last_update"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_attribution = ATTRIBUTION

    def __init__(
        self,
        coordinator: DhlCoordinator,
        user_info: dict[str, Any],
    ) -> None:
        """Initialise the last-update diagnostic sensor."""
        super().__init__(coordinator)
        self._user_info = user_info
        user_id: str = user_info.get("userId", "")
        self._attr_unique_id = f"{user_id}_last_update"
        self._attr_device_info = build_device_info(user_info)

    @property
    def native_value(self) -> datetime | None:
        """Return the timestamp of the last successful poll."""
        return self.coordinator.last_success_time
