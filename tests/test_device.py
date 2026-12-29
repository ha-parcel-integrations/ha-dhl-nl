"""Tests for the shared device info."""

from custom_components.dhl_nl.device import build_device_info


def test_account_details_stay_out_of_the_device_name():
    info = build_device_info({"userId": "u1", "email": "user@example.com"})
    assert info["name"] == "DHL account"
