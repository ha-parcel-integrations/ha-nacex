"""Tests for the pure parcel-mapping helpers.

These need no Home Assistant instance — the whole point of keeping
``parcels.py`` free of I/O is that the carrier-specific mapping (the part you
rewrite per carrier) can be tested as plain functions.
"""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.nacex.const import (
    CAPABILITIES,
    CONF_DELIVERED_FILTER_AMOUNT,
    CONF_DELIVERED_FILTER_TYPE,
    DOMAIN,
    KNOWN_CAPABILITIES,
    PENDING_CAPABILITIES,
    ParcelStatus,
)
from custom_components.nacex.parcels import (
    apply_delivered_filter,
    build_history,
    format_dimensions,
    is_pickup,
    map_parcel_status,
    normalize_parcel,
    parse_iso,
    planned_for_status,
    planned_window,
    sort_parcels_by_ts,
    to_iso_timestamp,
    tracking_url,
)

from .payloads import active_sample, delivered_sample, pickup_sample, scan

# ---------------------------------------------------------------------------
# map_parcel_status / map_event_status
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Aceptada", ParcelStatus.IN_TRANSIT),
        ("En tránsito", ParcelStatus.IN_TRANSIT),
        ("En tránsito (9028)", ParcelStatus.IN_TRANSIT),
        ("Solución de entrega concertada", ParcelStatus.IN_TRANSIT),
        ("Solución de entrega en punto", ParcelStatus.IN_TRANSIT),
        ("Cambio de dirección", ParcelStatus.IN_TRANSIT),
        ("En reparto", ParcelStatus.OUT_FOR_DELIVERY),
        ("Disponible en punto NACEX", ParcelStatus.AT_PICKUP_POINT),
        ("Ausente", ParcelStatus.PROBLEM),
        ("Contacta con agencia", ParcelStatus.PROBLEM),
        ("Solucionado sin OK", ParcelStatus.PROBLEM),
        ("Entregado", ParcelStatus.DELIVERED),
        ("ENTREGADO", ParcelStatus.DELIVERED),
    ],
)
def test_map_parcel_status_known(label, expected):
    assert map_parcel_status(label) == expected


def test_map_parcel_status_missing_is_unknown():
    assert map_parcel_status(None) == ParcelStatus.UNKNOWN
    assert map_parcel_status("") == ParcelStatus.UNKNOWN


def test_a_lone_notificado_is_registered():
    assert map_parcel_status("Notificado") == ParcelStatus.REGISTERED


def test_sin_estado_and_a_later_notificado_keep_the_running_status():
    assert (
        map_parcel_status("Sin estado", ParcelStatus.OUT_FOR_DELIVERY)
        == ParcelStatus.OUT_FOR_DELIVERY
    )
    assert (
        map_parcel_status("Notificado", ParcelStatus.IN_TRANSIT)
        == ParcelStatus.IN_TRANSIT
    )
    assert map_parcel_status("Sin estado") == ParcelStatus.UNKNOWN


def test_unmapped_summary_is_unknown_without_history():
    assert map_parcel_status("Devuelto al remitente") == ParcelStatus.UNKNOWN


def test_unmapped_summary_uses_the_running_status(caplog):
    status = map_parcel_status("Devuelto al remitente", ParcelStatus.IN_TRANSIT)
    assert status == ParcelStatus.IN_TRANSIT
    assert "Devuelto al remitente" in caplog.text


def test_unmapped_status_warns_only_once(caplog):
    assert map_parcel_status("Teletransportado") == ParcelStatus.UNKNOWN
    assert map_parcel_status("Teletransportado") == ParcelStatus.UNKNOWN
    assert caplog.text.count("Teletransportado") == 1
    assert "unrecognised_status.yml" in caplog.text


def _page_status(labels_newest_first, summary):
    raw = active_sample()
    raw["status"] = summary
    raw["scans"] = [scan(label, "2026-09-25") for label in labels_newest_first]
    return normalize_parcel(raw)["status"]


def test_the_oldest_notificado_is_registered_and_a_later_one_changes_nothing():
    # newest first: En tránsito, then a second Notificado, then the first one
    scans = ["Notificado", "En tránsito", "Notificado"]
    assert _page_status(scans, "Notificado") == ParcelStatus.IN_TRANSIT
    assert _page_status(["Notificado"], "Notificado") == ParcelStatus.REGISTERED


def test_sin_estado_keeps_the_status_before_it():
    scans = ["Sin estado", "En reparto", "Notificado"]
    assert _page_status(scans, "Sin estado") == ParcelStatus.OUT_FOR_DELIVERY


def test_a_notificado_after_a_movement_does_not_reset_to_registered():
    """The page repeats Notificado late in the day; band ordering must hold."""
    scans = ["Notificado", "En reparto", "Aceptada", "Notificado"]
    assert _page_status(scans, "Notificado") == ParcelStatus.OUT_FOR_DELIVERY


def test_an_unmapped_summary_falls_back_to_the_newest_mappable_scan(caplog):
    scans = ["Etiqueta nueva", "Sin estado", "En reparto", "Notificado"]
    assert _page_status(scans, "Etiqueta nueva") == ParcelStatus.OUT_FOR_DELIVERY
    assert "Etiqueta nueva" in caplog.text
    assert "unrecognised_status.yml" in caplog.text


# ---------------------------------------------------------------------------
# timestamp helpers
# ---------------------------------------------------------------------------


def test_parse_iso_handles_z_naive_and_garbage():
    assert parse_iso("2026-04-29T13:12:42Z").tzinfo is not None
    # A naive value is assumed UTC so mixed lists still sort.
    assert parse_iso("2026-04-29T13:12:42").tzinfo == UTC
    assert parse_iso("not-a-date") is None
    assert parse_iso(None) is None


def test_to_iso_timestamp_converts_epoch_milliseconds():
    assert to_iso_timestamp(1784203767167) == "2026-07-16T12:09:27.167000+00:00"
    assert to_iso_timestamp("2026-04-29T13:12:42Z") == "2026-04-29T13:12:42Z"
    assert to_iso_timestamp(None) is None
    assert to_iso_timestamp(10**20) is None  # out of range -> None, never raises


def test_format_dimensions_rounds_the_text():
    assert format_dimensions(27.9, 5.1, 27.9)["text"] == "28 x 5 x 28 cm"


def test_format_dimensions_needs_all_three_axes():
    assert format_dimensions(30, 20, 10) == {
        "length": 30,
        "width": 20,
        "height": 10,
        "text": "30 x 20 x 10 cm",
    }
    assert format_dimensions(30, None, 10) is None


# ---------------------------------------------------------------------------
# build_history
# ---------------------------------------------------------------------------


def _event(timestamp, status=None, raw_status="x"):
    return {"timestamp": timestamp, "status": status, "raw_status": raw_status}


def test_build_history_is_oldest_to_newest_and_stable_within_a_day():
    history = build_history(
        [
            _event("2026-09-21", ParcelStatus.REGISTERED, "a"),
            _event("2026-09-22", ParcelStatus.IN_TRANSIT, "b"),
            _event("2026-09-22", ParcelStatus.OUT_FOR_DELIVERY, "c"),
        ]
    )
    assert [entry["raw_status"] for entry in history] == ["a", "b", "c"]


def test_build_history_caps_to_max_events():
    events = [_event(f"2026-09-{day:02d}") for day in range(1, 26)]
    assert len(build_history(events, max_events=20)) == 20


def test_build_history_handles_missing_and_undated():
    assert build_history(None) == []
    assert build_history([_event(None), _event("not-a-date")]) == []


def test_normalize_history_orders_the_page_oldest_first():
    history = normalize_parcel(delivered_sample(), include_history=True)["history"]
    assert [entry["raw_status"] for entry in history] == [
        "Notificado",
        "Aceptada",
        "En tránsito",
        "En reparto",
        "Entregado",
    ]
    assert [entry["status"] for entry in history] == [
        ParcelStatus.REGISTERED,
        ParcelStatus.IN_TRANSIT,
        ParcelStatus.IN_TRANSIT,
        ParcelStatus.OUT_FOR_DELIVERY,
        ParcelStatus.DELIVERED,
    ]
    assert history[-1]["timestamp"] == "2026-09-25T17:02:00+02:00"
    assert history[0]["timestamp"] == "2026-09-21"


def test_history_leaves_unmapped_and_noted_scans_without_a_status(caplog):
    raw = active_sample()
    raw["scans"].insert(0, scan("Sin estado", "2026-09-25"))
    raw["scans"].insert(0, scan("Etiqueta nueva", "2026-09-25"))
    history = normalize_parcel(raw, include_history=True)["history"]
    assert [entry["status"] for entry in history[-2:]] == [None, None]
    assert "Etiqueta nueva" in caplog.text


# ---------------------------------------------------------------------------
# normalize_parcel — the canonical contract
# ---------------------------------------------------------------------------

CANONICAL_KEYS = [
    "carrier",
    "barcode",
    "sender",
    "receiver",
    "contents",
    "status",
    "raw_status",
    "delivered",
    "delivered_at",
    "planned_from",
    "planned_to",
    "pickup",
    "pickup_point",
    "url",
    "weight",
    "dimensions",
    "history",
    "raw",
]


def test_normalize_publishes_exactly_the_canonical_keys():
    """The aggregator and cross-carrier dashboards depend on this key set."""
    assert list(normalize_parcel(delivered_sample())) == CANONICAL_KEYS


def test_capabilities_are_known_values():
    """A typo here would silently misreport this carrier on the docs site."""
    assert CAPABILITIES <= KNOWN_CAPABILITIES
    assert PENDING_CAPABILITIES <= KNOWN_CAPABILITIES


def test_a_capability_is_never_both_populated_and_pending():
    """The docs site would have to pick one; "awaiting data" must not hide a confirmed field."""
    assert not CAPABILITIES & PENDING_CAPABILITIES


def test_capabilities_match_what_normalize_parcel_actually_returns():
    """Every declared CAPABILITIES entry must come true somewhere in a sample."""
    delivered = normalize_parcel(delivered_sample())
    active = normalize_parcel(active_sample())
    pickup = normalize_parcel(pickup_sample())
    with_history = normalize_parcel(delivered_sample(), include_history=True)

    if "weight" in CAPABILITIES:
        assert delivered["weight"] is not None
    if "dimensions" in CAPABILITIES:
        assert delivered["dimensions"] is not None
    if "delivery_window" in CAPABILITIES:
        assert active["planned_from"] is not None or active["planned_to"] is not None
    if "pickup_point" in CAPABILITIES:
        assert pickup["pickup_point"] is not None
    if "url" in CAPABILITIES:
        assert delivered["url"] is not None
    if "history" in CAPABILITIES:
        assert with_history["history"] is not None
    if "contents" in CAPABILITIES:
        assert any(
            parcel["contents"] is not None for parcel in (delivered, active, pickup)
        )


def test_unconfirmed_fields_stay_none_until_a_parcel_shows_them():
    assert {"delivery_window", "pickup_point"} == PENDING_CAPABILITIES
    for raw in (delivered_sample(), active_sample(), pickup_sample()):
        parcel = normalize_parcel(raw)
        assert parcel["planned_from"] is None
        assert parcel["planned_to"] is None
        assert parcel["pickup_point"] is None
        assert parcel["sender"] is None
        assert parcel["receiver"] is None
        assert parcel["weight"] is None
        assert parcel["dimensions"] is None


def test_normalize_delivered_parcel():
    parcel = normalize_parcel(delivered_sample())
    assert parcel["carrier"] == "NACEX"
    assert parcel["barcode"] == "0833/12345678"
    assert parcel["status"] == ParcelStatus.DELIVERED
    assert parcel["raw_status"] == "Entregado"
    assert parcel["delivered"] is True
    assert parcel["delivered_at"] == "2026-09-25T17:02:00+02:00"
    assert parcel["url"] == (
        "https://www.nacex.es/seguimientoDetalle.do?agencia_origen=0833"
        "&numero_albaran=12345678&estado=1&internacional=0&externo=N"
        "&usr=null&pas=null"
    )
    assert parcel["history"] is None  # opt-in, default off


def test_delivered_at_takes_its_year_from_the_scan_not_the_block():
    raw = delivered_sample()
    raw["scans"][0]["date"] = "2027-01-02"
    raw["delivery"]["date"] = "02/01"
    assert normalize_parcel(raw)["delivered_at"] == "2027-01-02T17:02:00+01:00"


def test_delivered_at_is_the_date_when_the_block_has_no_clock():
    raw = delivered_sample()
    raw["delivery"]["time"] = None
    assert normalize_parcel(raw)["delivered_at"] == "2026-09-25T00:00:00+02:00"


def test_an_unexpected_delivery_heading_warns_and_drops_the_clock(caplog):
    raw = delivered_sample()
    raw["delivery"]["heading"] = "ENTREGA PREVISTA"
    parcel = normalize_parcel(raw)
    assert parcel["delivered_at"] == "2026-09-25T00:00:00+02:00"
    assert parcel["planned_from"] is None
    assert "delivery block heading" in caplog.text
    assert "unrecognised_status.yml" in caplog.text


def test_delivered_without_a_delivered_scan_has_no_delivered_at():
    raw = delivered_sample()
    raw["scans"] = raw["scans"][1:]
    parcel = normalize_parcel(raw)
    assert parcel["delivered"] is True
    assert parcel["delivered_at"] is None


def test_normalize_active_parcel():
    parcel = normalize_parcel(active_sample())
    assert parcel["status"] == ParcelStatus.OUT_FOR_DELIVERY
    assert parcel["delivered"] is False
    assert parcel["delivered_at"] is None
    assert parcel["pickup"] is False


def test_normalize_pickup_parcel():
    parcel = normalize_parcel(pickup_sample())
    assert parcel["status"] == ParcelStatus.AT_PICKUP_POINT
    assert parcel["pickup"] is True
    assert parcel["pickup_point"] is None


def test_normalize_keeps_pickup_after_collection():
    raw = pickup_sample()
    raw["status"] = "Entregado"
    raw["scans"].insert(0, scan("Entregado", "2026-09-27"))
    parcel = normalize_parcel(raw)
    assert parcel["delivered"] is True
    assert parcel["pickup"] is True


def test_normalize_pending_placeholder():
    """A tracked-but-not-yet-scanned code still yields a full parcel dict."""
    parcel = normalize_parcel({"trackingNumber": "0833/10000001"})
    assert parcel["status"] == ParcelStatus.UNKNOWN
    assert parcel["delivered"] is False
    assert parcel["raw_status"] is None
    assert parcel["history"] is None


def test_normalize_keeps_raw_payload():
    raw = active_sample()
    assert normalize_parcel(raw)["raw"] is raw


def test_a_return_is_unknown_with_a_warning_until_its_wording_is_seen(caplog):
    raw = active_sample()
    raw["status"] = "Devolución al remitente"
    raw["scans"] = []
    assert normalize_parcel(raw)["status"] == ParcelStatus.UNKNOWN
    assert "Devolución al remitente" in caplog.text


# ---------------------------------------------------------------------------
# sort_parcels_by_ts
# ---------------------------------------------------------------------------


def test_sort_parcels_ascending_puts_unparseable_last():
    parcels = [
        {"barcode": "a", "planned_from": "2026-05-02T10:00:00Z"},
        {"barcode": "b", "planned_from": None},
        {"barcode": "c", "planned_from": "2026-05-01T10:00:00Z"},
    ]
    ordered = [p["barcode"] for p in sort_parcels_by_ts(parcels, "planned_from")]
    assert ordered == ["c", "a", "b"]


def test_sort_parcels_descending_still_puts_unparseable_last():
    parcels = [
        {"barcode": "a", "delivered_at": "2026-05-02T10:00:00Z"},
        {"barcode": "b", "delivered_at": "nonsense"},
        {"barcode": "c", "delivered_at": "2026-05-01T10:00:00Z"},
    ]
    ordered = [
        p["barcode"]
        for p in sort_parcels_by_ts(parcels, "delivered_at", descending=True)
    ]
    assert ordered == ["a", "c", "b"]


# ---------------------------------------------------------------------------
# apply_delivered_filter
# ---------------------------------------------------------------------------


def _entry(filter_type: str, amount: int) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        options={
            CONF_DELIVERED_FILTER_TYPE: filter_type,
            CONF_DELIVERED_FILTER_AMOUNT: amount,
        },
        unique_id=DOMAIN,
    )


def _delivered_pair() -> list[dict]:
    now = datetime.now(UTC)
    return [
        {"barcode": "RECENT", "delivered_at": (now - timedelta(days=1)).isoformat()},
        {"barcode": "OLD", "delivered_at": (now - timedelta(days=30)).isoformat()},
    ]


def test_delivered_filter_by_days():
    kept = apply_delivered_filter(_delivered_pair(), _entry("days", 7))
    assert [p["barcode"] for p in kept] == ["RECENT"]


def test_delivered_filter_by_count():
    parcels = _delivered_pair()
    assert apply_delivered_filter(parcels, _entry("parcels", 1)) == parcels[:1]


def test_delivered_filter_keeps_unparseable_timestamp():
    """Better to show a parcel with a broken date than to silently drop it."""
    parcels = [{"barcode": "WEIRD", "delivered_at": "nonsense"}]
    assert apply_delivered_filter(parcels, _entry("days", 7)) == parcels


_AMS = ZoneInfo("Europe/Amsterdam")


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (
            "2026-04-29T13:00:00+02:00",
            "2026-04-29T15:00:00+02:00",
            ("2026-04-29T13:00:00+02:00", "2026-04-29T15:00:00+02:00"),
        ),
        (
            "2026-04-29T13:00:00+02:00",
            None,
            ("2026-04-29T13:00:00+02:00", "2026-04-29T23:59:59+02:00"),
        ),
        (
            "2026-04-29T13:00:00+02:00",
            "2026-04-29T13:00:00+02:00",
            ("2026-04-29T13:00:00+02:00", "2026-04-29T23:59:59+02:00"),
        ),
        (
            "2026-04-29T13:00:00",
            None,
            ("2026-04-29T13:00:00+02:00", "2026-04-29T23:59:59+02:00"),
        ),
        (
            "2026-04-29",
            None,
            ("2026-04-29T00:00:00+02:00", "2026-04-29T23:59:59+02:00"),
        ),
        (
            date(2026, 4, 29),
            date(2026, 4, 29),
            ("2026-04-29T00:00:00+02:00", "2026-04-29T23:59:59+02:00"),
        ),
        (
            "2026-04-29",
            "2026-05-01",
            ("2026-04-29T00:00:00+02:00", "2026-05-01T23:59:59+02:00"),
        ),
        (
            "2026-04-29T15:00:00+02:00",
            "2026-04-29T13:00:00+02:00",
            ("2026-04-29T13:00:00+02:00", "2026-04-29T15:00:00+02:00"),
        ),
        (
            None,
            "2026-04-29T13:00:00+02:00",
            ("2026-04-29T13:00:00+02:00", "2026-04-29T23:59:59+02:00"),
        ),
        (
            datetime(2026, 4, 29, 13, 0),
            datetime(2026, 4, 29, 15, 0),
            ("2026-04-29T13:00:00+02:00", "2026-04-29T15:00:00+02:00"),
        ),
        (
            "2026-04-29T23:30:00Z",
            None,
            ("2026-04-29T23:30:00Z", "2026-04-30T23:59:59+02:00"),
        ),
        (
            "2026-04-29T13:00:00+02:00",
            "2026-04-29",
            ("2026-04-29T13:00:00+02:00", "2026-04-29T23:59:59+02:00"),
        ),
        (
            "2026-04-29",
            "2026-04-28T10:00:00+02:00",
            ("2026-04-28T10:00:00+02:00", "2026-04-29T23:59:59+02:00"),
        ),
        (
            "2026-04-29T23:59:59+02:00",
            None,
            ("2026-04-29T23:59:59+02:00", None),
        ),
        (None, None, (None, None)),
        ("garbage", None, (None, None)),
        (12, 13, (None, None)),
    ],
)
def test_planned_window_shapes(start, end, expected):
    assert planned_window(start, end, zone=_AMS) == expected


@pytest.mark.parametrize(
    "status",
    [ParcelStatus.AT_PICKUP_POINT, ParcelStatus.RETURNING, ParcelStatus.DELIVERED],
)
def test_planned_for_status_empties_the_window(status):
    assert planned_for_status(status, "a", "b") == (None, None)


def test_planned_for_status_keeps_the_window_otherwise():
    for status in (
        ParcelStatus.REGISTERED,
        ParcelStatus.IN_TRANSIT,
        ParcelStatus.OUT_FOR_DELIVERY,
        ParcelStatus.PROBLEM,
        ParcelStatus.UNKNOWN,
    ):
        assert planned_for_status(status, "a", "b") == ("a", "b")


def test_is_pickup_sources():
    assert is_pickup(True, ParcelStatus.IN_TRANSIT) is True
    assert is_pickup(None, ParcelStatus.AT_PICKUP_POINT) is True
    assert is_pickup(None, ParcelStatus.DELIVERED, [None, ParcelStatus.AT_PICKUP_POINT])
    assert is_pickup(False, ParcelStatus.IN_TRANSIT, [ParcelStatus.IN_TRANSIT]) is False
    assert is_pickup(None, ParcelStatus.DELIVERED) is False


def test_tracking_url_needs_a_code():
    assert tracking_url(None) is None
    assert tracking_url("") is None


def test_an_undated_scan_warns_once(caplog):
    raw = active_sample()
    raw["scans"][0]["date"] = None
    normalize_parcel(raw)
    normalize_parcel(raw)
    assert caplog.text.count("scan date") == 1


# ---------------------------------------------------------------------------
# review follow-ups
# ---------------------------------------------------------------------------


def test_history_keeps_page_order_for_an_early_delivery():
    """A delivery before 02:00 Madrid time must still be the newest event."""
    raw = delivered_sample()
    raw["delivery"]["time"] = "01:15"
    history = normalize_parcel(raw, include_history=True)["history"]
    assert history[-1]["raw_status"] == "Entregado"
    assert history[-2]["raw_status"] == "En reparto"


def test_history_keeps_page_order_without_a_clock():
    raw = delivered_sample()
    raw["delivery"] = None
    history = normalize_parcel(raw, include_history=True)["history"]
    assert [event["raw_status"] for event in history][-2:] == [
        "En reparto",
        "Entregado",
    ]


def test_in_flight_delivery_block_heading_warns_once(caplog):
    raw = active_sample()
    raw["delivery"] = {
        "heading": "FECHA PREVISTA",
        "weekday": "viernes",
        "date": "25/09",
        "time": None,
    }
    normalize_parcel(raw)
    normalize_parcel(raw)
    hits = [r for r in caplog.records if "delivery block heading" in r.getMessage()]
    assert len(hits) == 1
    assert "reported as" not in hits[0].getMessage()


def test_unconfirmed_label_asks_for_confirmation_once(caplog):
    raw = active_sample()
    raw["status"] = "Contacta con agencia"
    raw["scans"].insert(0, scan("Contacta con agencia", "2026-09-25", "1011 - X"))
    assert normalize_parcel(raw)["status"] is ParcelStatus.PROBLEM
    normalize_parcel(raw)
    hits = [r for r in caplog.records if "please confirm" in r.getMessage()]
    assert len(hits) == 1
    assert "contacta con agencia" in hits[0].getMessage()


def test_confirmed_labels_do_not_ask_for_confirmation(caplog):
    normalize_parcel(delivered_sample(), include_history=True)
    assert not [r for r in caplog.records if "please confirm" in r.getMessage()]


def test_reroute_to_a_pickup_point_sets_pickup():
    raw = active_sample()
    raw["status"] = "Solución de entrega en punto"
    raw["scans"].insert(
        0, scan("Solución de entrega en punto", "2026-09-25", "1011 - PLASENCIA")
    )
    parcel = normalize_parcel(raw)
    assert parcel["status"] is ParcelStatus.IN_TRANSIT
    assert parcel["pickup"] is True
