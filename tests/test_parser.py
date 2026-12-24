"""Tests for the result-page reader."""

import json

import pytest

from custom_components.nacex.parser import (
    NACEXParseError,
    label_key,
    normalize_shipment,
    parse_page,
    parse_spanish_date,
)

from .payloads import (
    DELIVERED_CODE,
    NO_TABLES_HTML,
    NOT_FOUND_HTML,
    SIGNER,
    page_html,
    scan_group,
)


def _parse(body: bytes):
    return parse_page(body.decode("iso-8859-1"))


def test_parses_the_delivered_page():
    page = _parse(page_html())
    assert page["shipment"] == DELIVERED_CODE
    assert page["status"] == "Entregado"
    assert page["delivery"] == {
        "heading": "FECHA DE ENTREGA",
        "weekday": "viernes",
        "date": "25/09",
        "time": "17:02",
    }
    labels = [(s["date"], s["label"]) for s in page["scans"]]
    assert labels[0] == ("2026-09-25", "Entregado")
    assert labels[1] == ("2026-09-25", "En reparto")
    assert labels[-1] == ("2026-09-21", "Notificado")
    assert len(labels) == 11


def test_the_signer_is_never_read():
    page = _parse(page_html())
    assert SIGNER not in json.dumps(page, ensure_ascii=False)
    delivered = page["scans"][0]
    assert delivered["label"] == "Entregado"
    assert delivered["location"] is None


def test_a_no_status_note_is_a_note_not_a_location():
    page = _parse(page_html())
    note = next(s for s in page["scans"] if s["label"] == "Sin estado")
    assert note["location"] is None
    assert note["note"] == "EXISTE KILOMETRAJE"


def test_locations_keep_their_agency_prefix():
    page = _parse(page_html())
    assert page["scans"][1]["location"] == "1011 - PLASENCIA"


def test_a_scan_without_a_second_line_has_no_location():
    page = _parse(page_html())
    assert next(s for s in page["scans"] if s["label"] == "Ausente")["location"] is None


def test_the_service_menu_clock_is_not_a_delivery_time():
    page = _parse(page_html(delivery=None))
    assert page["delivery"] is None


def test_an_in_flight_page_without_the_block():
    groups = [scan_group("25 septiembre 2026", "<b>En reparto</b><br>1011 - X")]
    page = _parse(page_html(status="En reparto", groups=groups, delivery=None))
    assert page["status"] == "En reparto"
    assert page["delivery"] is None
    assert len(page["scans"]) == 1


def test_a_page_with_a_different_heading_keeps_its_text():
    page = _parse(page_html(delivery=("ENTREGA PREVISTA", "sábado", "26/09", "10:00")))
    assert page["delivery"]["heading"] == "ENTREGA PREVISTA"


def test_an_unparsable_date_leaves_the_scan_undated():
    groups = [scan_group("tomorrow-ish", "<b>En reparto</b>")]
    page = _parse(page_html(groups=groups))
    assert page["scans"][0]["date"] is None
    assert page["scans"][0]["date_text"] == "tomorrow-ish"


def test_not_found_notice_is_none():
    assert _parse(NOT_FOUND_HTML) is None


def test_a_page_with_neither_table_nor_notice_is_a_failure():
    with pytest.raises(NACEXParseError):
        _parse(NO_TABLES_HTML)


def test_a_summary_without_status_is_a_failure():
    body = b'<table id="tabla_estado"><tr><td>Env\xedo:</td><td>0833/12345678</td></tr></table>'
    with pytest.raises(NACEXParseError):
        _parse(body)


def test_tolerates_unclosed_markup_and_stray_end_tags():
    html = (
        "</div><table id='tabla_estado'><tr><td>Envío:<td>0833/12345678"
        "<tr><td>Estado:<td><font>En reparto</font></table>"
        "<table id='table_historico'><tr><td class='sg_hist_fecha'>1 enero 2027"
        "<tr><td class='sg_hist_desc'><b>En reparto</b><br>9 - X<tr><td class='sg_hist_desc'>no label</table>"
        "<img src='x'/><input/><span/>"
    )
    page = parse_page(html)
    assert page["status"] == "En reparto"
    assert page["scans"][0]["date"] == "2027-01-01"
    assert page["scans"][0]["location"] == "9 - X"
    assert len(page["scans"]) == 1


def test_helpers():
    assert label_key("En tránsito (9028)") == "en tránsito"
    assert label_key(None) == ""
    assert parse_spanish_date("1 enero 2027").isoformat() == "2027-01-01"
    assert parse_spanish_date("31 febrero 2027") is None
    assert parse_spanish_date("1 foo 2027") is None
    assert parse_spanish_date(None) is None
    assert normalize_shipment("833-12345678") == "0833/12345678"
    assert normalize_shipment(" odd ") == "odd"


def test_a_delivered_variant_drops_the_second_line_too():
    body = page_html(
        groups=[
            scan_group(
                "25 septiembre 2026",
                f"<b>Entregado en NACEX.shop</b><br>1011 - {SIGNER}",
                "<b>En reparto</b><br>1011 - PLASENCIA",
            )
        ]
    )
    record = _parse(body)
    assert record["scans"][0]["location"] is None
    assert SIGNER not in json.dumps(record)
