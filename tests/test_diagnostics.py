"""Tests for NACEX diagnostics."""

from datetime import timedelta
import json
from unittest.mock import MagicMock

from custom_components.nacex.diagnostics import async_get_config_entry_diagnostics
from custom_components.nacex.parcels import normalize_parcel
from custom_components.nacex.parser import parse_page

from .payloads import DELIVERED_CODE, SIGNER, page_html


async def test_diagnostics_redacts_and_counts(hass):
    """Diagnostics get pasted into public issues — nothing identifying may survive."""
    raw = {
        "trackingNumber": DELIVERED_CODE,
        **parse_page(page_html().decode("iso-8859-1")),
    }
    parcel = normalize_parcel(raw, include_history=True)
    entry = MagicMock()
    entry.options = {"parcels": [{"tracking_code": DELIVERED_CODE}]}
    entry.runtime_data.coordinator.current_tier_minutes = 15
    entry.runtime_data.coordinator.update_interval = timedelta(minutes=15)
    entry.runtime_data.coordinator.data = []
    entry.runtime_data.coordinator.delivered = [parcel]
    entry.runtime_data.coordinator.delivered_codes = {DELIVERED_CODE}

    result = await async_get_config_entry_diagnostics(hass, entry)

    assert result["counts"] == {
        "incoming_active": 0,
        "delivered": 1,
        "skipped_from_fetch": 1,
    }
    assert result["polling"] == {
        "tier_minutes": 15,
        "update_interval_seconds": 900.0,
        "suspended": False,
    }
    delivered = result["delivered"][0]
    assert result["entry_options"]["parcels"][0]["tracking_code"] == "**REDACTED**"
    assert delivered["barcode"] == "**REDACTED**"
    assert delivered["url"] == "**REDACTED**"
    assert delivered["raw"]["shipment"] == "**REDACTED**"
    assert delivered["raw"]["trackingNumber"] == "**REDACTED**"
    assert all(
        scan["location"] in (None, "**REDACTED**") for scan in delivered["raw"]["scans"]
    )
    # the carrier's vocabulary, the dates and the canonical status survive
    assert delivered["status"] == "delivered"
    assert delivered["raw"]["status"] == "Entregado"
    assert delivered["delivered_at"].startswith("2026-09")
    assert all(scan["label"] for scan in delivered["raw"]["scans"])
    dumped = json.dumps(result, default=str)
    for secret in (SIGNER, "12345678", "PLASENCIA"):
        assert secret not in dumped


async def test_diagnostics_reports_suspended_polling(hass):
    """update_interval None (Section 2.1's full stop) must be visible, not just absent."""
    entry = MagicMock()
    entry.options = {"parcels": []}
    entry.runtime_data.coordinator.current_tier_minutes = None
    entry.runtime_data.coordinator.update_interval = None
    entry.runtime_data.coordinator.data = []
    entry.runtime_data.coordinator.delivered = []

    result = await async_get_config_entry_diagnostics(hass, entry)

    assert result["polling"] == {
        "tier_minutes": None,
        "update_interval_seconds": None,
        "suspended": True,
    }
