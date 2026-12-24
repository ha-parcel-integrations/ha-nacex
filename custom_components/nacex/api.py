"""NACEX public tracking client.

The contract the coordinator relies on:

* ``async_get_parcel`` returns the raw per-parcel dict on success,
* returns ``None`` when the carrier says the shipment is unknown (a normal,
  expected state, never an error),
* raises :class:`NACEXApiError` for anything else, with ``status_code`` set on
  a non-2xx response and ``retry_after`` set when a 429's ``Retry-After``
  header could be parsed as seconds,
* lets ``aiohttp.ClientError`` propagate untouched.
"""

from __future__ import annotations

import logging
from typing import Any

import aiohttp

from .const import TRACKING_API_URL
from .parcels import NEW_ISSUE_URL
from .parser import NACEXParseError, normalize_shipment, parse_page

_LOGGER = logging.getLogger(__name__)


class NACEXApiError(Exception):
    """Raised when a NACEX API call returns an unexpected response."""

    def __init__(
        self,
        detail: str,
        *,
        status_code: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        """Store the status code and the ``Retry-After`` header, if any."""
        super().__init__(f"NACEX API request failed: {detail}")
        self.detail = detail
        self.status_code = status_code
        self.retry_after = retry_after


_warned: set[str] = set()


def _warn_once(kind: str) -> None:
    """Log an unexpected page once per session, with the report link."""
    if kind in _warned:
        return
    _warned.add(kind)
    _LOGGER.warning(
        "Unexpected NACEX tracking page (%s) — help us support it. Open an "
        "issue and paste this line: %s",
        kind,
        NEW_ISSUE_URL,
    )


_HEADERS = {"Accept-Language": "es-ES,es;q=0.9"}


class NACEXApiClient:
    """Client for the public NACEX tracking page.

    No authentication: the lookup is keyed on agency and waybill. An unknown
    shipment still answers HTTP 200, with a notice instead of the result.
    """

    def __init__(self, session: aiohttp.ClientSession) -> None:
        """Initialise the client with an aiohttp session."""
        self._session = session

    async def async_get_parcel(self, tracking_code: str) -> dict[str, Any] | None:
        """Fetch one shipment's tracking page.

        ``tracking_code`` is ``AAAA/NNNNNNNN``. Returns the parsed record, or
        ``None`` when the carrier reports the shipment as unknown. A page that
        cannot be read, or one for another shipment, raises
        :class:`NACEXApiError`; network errors propagate as
        ``aiohttp.ClientError``.
        """
        agency, _, waybill = tracking_code.partition("/")
        url = TRACKING_API_URL.format(agency=agency, waybill=waybill)
        async with self._session.get(url, headers=_HEADERS) as response:
            if response.status == 429:
                retry_after_header = response.headers.get("Retry-After")
                try:
                    retry_after = (
                        float(retry_after_header) if retry_after_header else None
                    )
                except ValueError:
                    retry_after = None  # an HTTP-date, not seconds
                raise NACEXApiError(
                    "HTTP 429", status_code=429, retry_after=retry_after
                )
            if response.status != 200:
                raise NACEXApiError(
                    f"HTTP {response.status}", status_code=response.status
                )
            body = await response.read()

        # The page is ISO-8859-1 and says so only in a meta tag; decoding is
        # explicit so autodetection can never mangle the accents.
        html = body.decode("iso-8859-1")
        try:
            parsed = parse_page(html)
        except NACEXParseError as err:
            _warn_once(str(err))
            raise NACEXApiError(f"unexpected page ({err})") from err
        if parsed is None:
            return None
        if normalize_shipment(parsed["shipment"]) != tracking_code:
            _warn_once("shipment mismatch")
            raise NACEXApiError("shipment does not match the request")
        return {"trackingNumber": tracking_code, **parsed}
