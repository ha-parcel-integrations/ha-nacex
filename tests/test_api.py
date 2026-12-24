"""Tests for the NACEX client."""

from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from custom_components.nacex.api import NACEXApiClient, NACEXApiError

from .payloads import DELIVERED_CODE, NO_TABLES_HTML, NOT_FOUND_HTML, SIGNER, page_html


def _session(status: int, body: bytes = b"", headers: dict | None = None) -> MagicMock:
    response = AsyncMock()
    response.status = status
    response.headers = headers or {}
    response.read = AsyncMock(return_value=body)
    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=response)
    ctx.__aexit__ = AsyncMock(return_value=False)
    session = MagicMock()
    session.get = MagicMock(return_value=ctx)
    return session


async def test_get_parcel_returns_the_parsed_record():
    session = _session(200, page_html())
    parcel = await NACEXApiClient(session).async_get_parcel(DELIVERED_CODE)

    assert parcel["trackingNumber"] == DELIVERED_CODE
    assert parcel["status"] == "Entregado"
    assert SIGNER not in str(parcel)
    url = session.get.call_args[0][0]
    assert "agencia_origen=0833&numero_albaran=12345678&estado=1" in url
    assert "User-Agent" not in session.get.call_args.kwargs["headers"]


async def test_the_body_is_decoded_as_latin_1():
    groups = [
        '<tr><td class="sg_hist_fecha">1 enero 2027</td></tr>'
        '<tr><td class="sg_hist_desc"><b>Solución de entrega</b></td></tr>'
    ]
    body = page_html(groups=groups)
    assert "Solución".encode("iso-8859-1") in body
    parcel = await NACEXApiClient(_session(200, body)).async_get_parcel(DELIVERED_CODE)
    assert parcel["scans"][0]["label"] == "Solución de entrega"


async def test_get_parcel_returns_none_when_not_found():
    client = NACEXApiClient(_session(200, NOT_FOUND_HTML))
    assert await client.async_get_parcel("0833/99999990") is None


async def test_a_page_with_neither_table_nor_notice_raises():
    client = NACEXApiClient(_session(200, NO_TABLES_HTML))
    with pytest.raises(NACEXApiError) as err:
        await client.async_get_parcel(DELIVERED_CODE)
    assert err.value.status_code is None


async def test_unexpected_pages_warn_once_with_the_report_link(caplog):
    for _ in range(2):
        with pytest.raises(NACEXApiError):
            await NACEXApiClient(_session(200, NO_TABLES_HTML)).async_get_parcel(
                DELIVERED_CODE
            )
    assert caplog.text.count("Unexpected NACEX tracking page") == 1
    assert "unrecognised_status.yml" in caplog.text


async def test_a_mismatching_shipment_raises_without_values():
    client = NACEXApiClient(_session(200, page_html(code="0833/11111111")))
    with pytest.raises(NACEXApiError) as err:
        await client.async_get_parcel(DELIVERED_CODE)
    assert "11111111" not in str(err.value)


@pytest.mark.parametrize("status", [500, 503])
async def test_server_errors_raise_with_the_status(status):
    client = NACEXApiClient(_session(status))
    with pytest.raises(NACEXApiError) as err:
        await client.async_get_parcel(DELIVERED_CODE)
    assert err.value.status_code == status


async def test_429_carries_retry_after():
    client = NACEXApiClient(_session(429, headers={"Retry-After": "120"}))
    with pytest.raises(NACEXApiError) as err:
        await client.async_get_parcel(DELIVERED_CODE)
    assert err.value.status_code == 429
    assert err.value.retry_after == 120.0


async def test_429_without_a_usable_retry_after():
    for headers in ({}, {"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}):
        client = NACEXApiClient(_session(429, headers=headers))
        with pytest.raises(NACEXApiError) as err:
            await client.async_get_parcel(DELIVERED_CODE)
        assert err.value.retry_after is None


async def test_get_parcel_propagates_network_error():
    session = MagicMock()
    session.get = MagicMock(side_effect=aiohttp.ClientError("boom"))
    with pytest.raises(aiohttp.ClientError):
        await NACEXApiClient(session).async_get_parcel(DELIVERED_CODE)
