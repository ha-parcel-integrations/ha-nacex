"""Diagnostics support for the NACEX parcel tracker integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import NACEXConfigEntry

# Diagnostics are pasted into public issues, so redact anything that
# identifies a person, an address or a specific parcel. Over-redacting is
# cheap; under-redacting leaks a user's home address into a GitHub thread.
#
# The signer's name never reaches a parcel dict, so what is redacted here is
# what the integration does hold: the code, the depot towns and the free text
# of a note. Status labels and dates stay readable on purpose: they are what
# an unrecognised-status report needs.
TO_REDACT = {
    # canonical fields we publish ourselves
    "tracking_code",
    "barcode",
    "sender",
    "receiver",
    "contents",
    "url",
    "pickup_point",
    # parsed page fields
    "trackingNumber",
    "shipment",
    "location",
    "note",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: NACEXConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for the NACEX config entry."""
    coordinator = entry.runtime_data.coordinator

    return {
        "entry_options": async_redact_data(dict(entry.options), TO_REDACT),
        "counts": {
            "incoming_active": len(coordinator.data or []),
            "delivered": len(coordinator.delivered or []),
            "skipped_from_fetch": len(coordinator.delivered_codes),
        },
        "polling": {
            "tier_minutes": coordinator.current_tier_minutes,
            "update_interval_seconds": (
                coordinator.update_interval.total_seconds()
                if coordinator.update_interval
                else None
            ),
            "suspended": coordinator.update_interval is None,
        },
        "incoming": async_redact_data(coordinator.data or [], TO_REDACT),
        "delivered": async_redact_data(coordinator.delivered or [], TO_REDACT),
    }
