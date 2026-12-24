"""Canonical parcel shape, status mapping and list helpers.

Everything in this module is a **pure function** — no I/O, no Home Assistant
objects beyond the config entry's options. That is deliberate: it keeps the
carrier-specific mapping (which you rewrite per carrier) apart from the
coordinator (which is nearly identical everywhere), and it makes the mapping
trivially unit-testable without spinning up HA.

Two things here are carrier-specific: :data:`_STATUS_MAP` and
:func:`normalize_parcel`. Everything else is suite-wide machinery.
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
    TRACKING_URL,
    ParcelStatus,
)
from .parser import DELIVERY_HEADING, clean_text, label_key

_LOGGER = logging.getLogger(__name__)

# Where users report a status we do not map yet. Rewritten by the bootstrap
# script; it must point at the carrier's own repo so the log line is
# copy-pasteable straight into a new issue.
#
# The ``?template=`` parameter matters: without it the link opens a blank form,
# and the report comes back missing the version and the log line we need.
NEW_ISSUE_URL = (
    "https://github.com/ha-parcel-integrations/ha-nacex/issues/new"
    "?template=unrecognised_status.yml"
)

_ZONE = ZoneInfo("Europe/Madrid")

# Keys are scan labels as ``label_key`` returns them. ``notificado`` is mapped
# only for its oldest occurrence and ``sin estado`` is a note, not a movement;
# both are handled in :func:`_walk`.
_STATUS_MAP: dict[str, ParcelStatus] = {
    "notificado": ParcelStatus.REGISTERED,
    "aceptada": ParcelStatus.IN_TRANSIT,
    "en tránsito": ParcelStatus.IN_TRANSIT,
    "solución de entrega concertada": ParcelStatus.IN_TRANSIT,
    "solución de entrega en punto": ParcelStatus.IN_TRANSIT,
    "cambio de dirección": ParcelStatus.IN_TRANSIT,
    "en reparto": ParcelStatus.OUT_FOR_DELIVERY,
    "disponible en punto nacex": ParcelStatus.AT_PICKUP_POINT,
    "ausente": ParcelStatus.PROBLEM,
    "contacta con agencia": ParcelStatus.PROBLEM,
    "solucionado sin ok": ParcelStatus.PROBLEM,
    "entregado": ParcelStatus.DELIVERED,
}
_NO_STATUS_LABELS = frozenset({"sin estado"})
# Mapped without a parcel of our own behind them, so each asks once for
# confirmation. Empty the set as real parcels settle the labels.
_UNCONFIRMED_LABELS = frozenset(
    {
        "solución de entrega en punto",
        "cambio de dirección",
        "disponible en punto nacex",
        "contacta con agencia",
        "solucionado sin ok",
    }
)
# A home delivery rerouted to a pickup point.
_PICKUP_ROUTE_LABELS = frozenset({"solución de entrega en punto"})

# Keys already warned about, so each is logged once per HA session. Only the
# label or key is ever logged, never a value from the page.
_unmapped_statuses_logged: set[str] = set()
_unconfirmed_labels_logged: set[str] = set()
_page_shapes_logged: set[str] = set()


def _warn_unconfirmed_label(key: str, mapped: ParcelStatus) -> None:
    """Ask once for confirmation of a mapping no tracked parcel has shown."""
    if key in _unconfirmed_labels_logged:
        return
    _unconfirmed_labels_logged.add(key)
    _LOGGER.warning(
        "NACEX reported '%s', which this integration reads as '%s'. No parcel "
        "tracked here has shown that label yet — please confirm it looks "
        "right: %s",
        key,
        mapped.value,
        NEW_ISSUE_URL,
    )


def _warn_page_shape(kind: str) -> None:
    """Log an unexpected part of the tracking page once, with the issue link."""
    if kind in _page_shapes_logged:
        return
    _page_shapes_logged.add(kind)
    _LOGGER.warning(
        "Unexpected NACEX tracking page (%s) — help us support it. Open an "
        "issue and paste this line: %s",
        kind,
        NEW_ISSUE_URL,
    )


def _warn_unmapped_status(key: str, reported: str = "unknown") -> None:
    """Log an unrecognised label or key once, with a copy-paste issue link."""
    if key in _unmapped_statuses_logged:
        return
    _unmapped_statuses_logged.add(key)
    _LOGGER.warning(
        "Unrecognised NACEX status — help us map it. Open an issue "
        "and paste this line: %s\n  status=%s → reported as '%s'",
        NEW_ISSUE_URL,
        key,
        reported,
    )


def _walk(labels: list[str]) -> tuple[list[ParcelStatus | None], ParcelStatus | None]:
    """Map scan labels, oldest first, to per-scan statuses and the running one.

    ``Sin estado`` and any ``Notificado`` after the first keep the running
    status and carry none of their own; an unmapped label warns and does the
    same.
    """
    statuses: list[ParcelStatus | None] = []
    running: ParcelStatus | None = None
    notified = False
    for label in labels:
        key = label_key(label)
        mapped = _STATUS_MAP.get(key)
        if key in _NO_STATUS_LABELS:
            mapped = None
        elif key == "notificado":
            first, notified = not notified, True
            mapped = ParcelStatus.REGISTERED if first and running is None else None
        elif mapped is None:
            _warn_unmapped_status(clean_text(label) or "(empty)")
        elif key in _UNCONFIRMED_LABELS:
            _warn_unconfirmed_label(key, mapped)
        statuses.append(mapped)
        if mapped is not None:
            running = mapped
    return statuses, running


def map_parcel_status(
    summary: str | None, running: ParcelStatus | None = None
) -> ParcelStatus:
    """Map the summary label, else the newest mappable scan, else ``unknown``.

    ``running`` is the status the scans leave behind. A summary that is a
    no-status note or a repeated ``Notificado`` keeps it; an unmapped summary
    warns once.
    """
    key = label_key(summary)
    if not key:
        return ParcelStatus.UNKNOWN
    if key in _NO_STATUS_LABELS:
        return running or ParcelStatus.UNKNOWN
    if key == "notificado":
        return running or ParcelStatus.REGISTERED
    mapped = _STATUS_MAP.get(key)
    if mapped is not None:
        if key in _UNCONFIRMED_LABELS:
            _warn_unconfirmed_label(key, mapped)
        return mapped
    _warn_unmapped_status(
        clean_text(summary or ""), (running or ParcelStatus.UNKNOWN).value
    )
    return running or ParcelStatus.UNKNOWN


def parse_iso(value: str | None) -> datetime | None:
    """Parse an ISO 8601 string to an aware datetime, or ``None`` on failure.

    Naive values are treated as UTC so a list always sorts without crashing on
    a mixed set.
    """
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def to_iso_timestamp(value: Any) -> str | None:
    """Return an ISO 8601 string for an API timestamp field.

    Numbers are treated as **epoch milliseconds** — the common case for the
    consumer APIs in this suite. Strings pass through untouched; their
    consumers are guarded by :func:`parse_iso`. Adjust the numeric branch if
    your carrier stamps in seconds.
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value / 1000, tz=UTC).isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    return str(value)


def format_dimensions(
    length: float | None, width: float | None, height: float | None
) -> dict[str, Any] | None:
    """Return the canonical ``dimensions`` dict, or ``None`` when incomplete.

    Units contract: **centimetres**, with ``text`` pre-formatted as
    ``"L x W x H cm"`` (integer values, lowercase ``x``) so dashboards can show
    a dimension without doing their own formatting. Convert before calling if
    the carrier reports millimetres or inches.
    """
    if length is None or width is None or height is None:
        return None
    return {
        "length": length,
        "width": width,
        "height": height,
        "text": f"{round(length)} x {round(width)} x {round(height)} cm",
    }


def build_history(
    events: list | None, *, max_events: int = HISTORY_MAX_EVENTS
) -> list[dict]:
    """Build the canonical ``history`` list from dated scans.

    Each entry is ``{timestamp, status, raw_status}``, top-level (not under
    ``raw``). Scans carry a date but no clock, so a timestamp is a bare date
    unless the scan supplies a full one. ``events`` arrive oldest first in the
    page's own order, which is kept: re-sorting would compare a bare date with
    the delivered scan's full moment and could put the delivery before the
    same day's earlier scans.
    """
    entries = [
        {
            "timestamp": event.get("timestamp"),
            "status": event.get("status"),
            "raw_status": event.get("raw_status"),
        }
        for event in events or []
        if parse_iso(event.get("timestamp")) is not None
    ]
    return entries[-max_events:]


def tracking_url(tracking_code: str | None) -> str | None:
    """Construct the consumer tracking deep-link for a parcel."""
    if not tracking_code:
        return None
    agency, _, waybill = tracking_code.partition("/")
    return TRACKING_URL.format(agency=agency, waybill=waybill)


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


def _delivered_at(raw: dict, scans: list[dict]) -> str | None:
    """The delivery moment: the delivered scan's date plus the block's clock.

    The block prints ``25/09`` without a year, so the date comes from the
    delivered scan's heading.
    """
    scan_date = next(
        (
            scan.get("date")
            for scan in scans
            if label_key(scan.get("label")) == "entregado" and scan.get("date")
        ),
        None,
    )
    if not scan_date:
        return None
    block = raw.get("delivery") or {}
    clock = None
    if clean_text(block.get("heading") or "").upper() == DELIVERY_HEADING:
        try:
            clock = time.fromisoformat(block.get("time") or "")
        except ValueError:
            clock = None
    day = date.fromisoformat(scan_date)
    return datetime.combine(day, clock or time.min, tzinfo=_ZONE).isoformat()


def normalize_parcel(raw: dict, *, include_history: bool = False) -> dict:
    """Return a carrier-agnostic parcel dict with the payload under ``raw``.

    ``raw["scans"]`` is newest first, as the page renders it. The delivered
    scan's second line is never part of the record.
    """
    tracking_code = raw.get("trackingNumber")
    scans = [scan for scan in raw.get("scans") or [] if isinstance(scan, dict)]
    chronological = list(reversed(scans))
    scan_statuses, running = _walk([scan.get("label") or "" for scan in chronological])

    summary = raw.get("status")
    status = map_parcel_status(summary, running)
    delivered = status is ParcelStatus.DELIVERED
    delivered_at = _delivered_at(raw, scans) if delivered else None
    event_statuses = [*scan_statuses, status]
    block = raw.get("delivery")
    if block and clean_text(block.get("heading") or "").upper() != DELIVERY_HEADING:
        _warn_page_shape("delivery block heading")
    rerouted = any(
        label_key(scan.get("label")) in _PICKUP_ROUTE_LABELS for scan in scans
    )

    events = []
    for scan, scan_status in zip(chronological, scan_statuses, strict=True):
        timestamp = scan.get("date")
        if timestamp is None:
            _warn_page_shape("scan date")
        if delivered_at and scan_status is ParcelStatus.DELIVERED:
            timestamp = delivered_at
        events.append(
            {
                "timestamp": timestamp,
                "status": scan_status,
                "raw_status": scan.get("label"),
            }
        )

    return {
        "carrier": "NACEX",
        "barcode": tracking_code,
        "sender": None,
        "receiver": None,
        "contents": None,
        "status": status,
        "raw_status": summary or None,
        "delivered": delivered,
        "delivered_at": delivered_at,
        "planned_from": None,
        "planned_to": None,
        "pickup": is_pickup(rerouted or None, status, event_statuses),
        "pickup_point": None,
        "url": tracking_url(tracking_code),
        "weight": None,
        "dimensions": None,
        "history": build_history(events) if include_history else None,
        "raw": raw,
    }


def sort_parcels_by_ts(
    parcels: list[dict], key_field: str, *, descending: bool = False
) -> list[dict]:
    """Return normalised parcels sorted by the ISO timestamp at ``key_field``.

    The suite's sort contract: incoming/outgoing ascending on ``planned_from``,
    delivered descending on ``delivered_at``. Parcels whose value is missing or
    unparseable always sort to the end, regardless of ``descending``.
    """
    with_ts: list[tuple[datetime, dict]] = []
    without_ts: list[dict] = []
    for parcel in parcels:
        parsed = parse_iso(parcel.get(key_field))
        if parsed is None:
            without_ts.append(parcel)
        else:
            with_ts.append((parsed, parcel))
    with_ts.sort(key=lambda item: item[0], reverse=descending)
    return [parcel for _, parcel in with_ts] + without_ts


def apply_delivered_filter(parcels: list[dict], entry: ConfigEntry) -> list[dict]:
    """Trim the delivered list per the entry's retention option.

    ``parcels`` must already be sorted newest-first. ``days`` keeps deliveries
    from the last N days (an unparseable ``delivered_at`` is kept rather than
    silently dropped); the ``parcels`` type keeps the N most recent. Parcels
    stay *tracked* either way — this only controls what the delivered sensor
    shows.
    """
    options = entry.options
    filter_type = options.get(CONF_DELIVERED_FILTER_TYPE, DEFAULT_DELIVERED_FILTER_TYPE)
    amount = int(
        options.get(CONF_DELIVERED_FILTER_AMOUNT, DEFAULT_DELIVERED_FILTER_AMOUNT)
    )
    if filter_type == "days":
        cutoff = datetime.now(UTC) - timedelta(days=amount)
        return [
            parcel
            for parcel in parcels
            if (parsed := parse_iso(parcel.get("delivered_at"))) is None
            or parsed >= cutoff
        ]
    return parcels[:amount]
