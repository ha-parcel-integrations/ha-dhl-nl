"""The device every entity of this integration belongs to.

One place, because sensors, the button and the calendar must all land on the
*same* device entry. It used to be defined three times — once per platform —
with the button and calendar docstrings noting that they mirrored the sensor's
copy, which is exactly the kind of duplication that drifts.
"""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceEntryType
from homeassistant.helpers.entity import DeviceInfo

from .const import DOMAIN

ATTRIBUTION = "Data provided by DHL"


def build_device_info(user_info: dict[str, Any]) -> DeviceInfo:
    """Return a DeviceInfo dict shared by all sensors for this account.

    The account is left out of the name: every Home Assistant user can read
    it in friendly names and entity ids, not just admins.
    """
    user_id: str = user_info.get("userId", "")
    return DeviceInfo(
        identifiers={(DOMAIN, user_id)},
        name="DHL account",
        manufacturer="DHL",
        entry_type=DeviceEntryType.SERVICE,
        configuration_url="https://my.dhlecommerce.nl",
    )
