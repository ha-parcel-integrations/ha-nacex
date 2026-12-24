"""Reader for the NACEX result page.

The page is mostly site chrome, so only three places are read: the shipment
summary table, the delivery block and the scan table. Anything else, including
the service menu's clock-like strings, is ignored. The reader fails closed:
a page that is neither a result nor the carrier's not-found notice raises
:class:`NACEXParseError` instead of yielding a partial parcel.

The second line of the delivered scan names the person who signed for the
parcel; it is never read into the result. The same goes for every free-text
line of a "no status" note.
"""

from __future__ import annotations

from datetime import date
from html.parser import HTMLParser
import re
from typing import Any

NOT_FOUND_MARKER = "No existe ningún albarán"
DELIVERY_HEADING = "FECHA DE ENTREGA"

_MONTHS = {
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
}
_DATE_RE = re.compile(r"^(\d{1,2}) ([a-zñ]+) (\d{4})$")
_PAREN_RE = re.compile(r"\s*\([^()]*\)\s*$")
_VOID_TAGS = frozenset(
    {"br", "hr", "img", "input", "link", "meta", "area", "base", "col", "wbr"}
)
_IGNORED_TEXT_TAGS = frozenset({"script", "style"})
# Labels whose second line is free text rather than a place.
_NOTE_LABELS = frozenset({"sin estado"})
# A delivered scan's second line names whoever signed, so every delivered
# variant is private, not only the plain label.
_PRIVATE_PREFIX = "entregado"


class NACEXParseError(Exception):
    """Raised when the page does not have the expected shape."""


def clean_text(value: str) -> str:
    """Collapse whitespace (including non-breaking spaces) to single spaces."""
    return re.sub(r"\s+", " ", value.replace("\xa0", " ")).strip()


def label_key(label: str | None) -> str:
    """Return a scan label without its trailing agency code, case-folded."""
    return _PAREN_RE.sub("", clean_text(label or "")).casefold()


def normalize_shipment(value: str) -> str:
    """Return the page's ``Envío`` value as ``AAAA/NNNNNNNN`` when it fits."""
    match = re.match(r"^(\d{3,4})\s*[/-]\s*(\d{8,10})$", clean_text(value))
    return f"{match.group(1).zfill(4)}/{match.group(2)}" if match else clean_text(value)


def parse_spanish_date(text: str | None) -> date | None:
    """Parse ``25 septiembre 2026``, or ``None`` when it does not fit."""
    match = _DATE_RE.match(clean_text(text or "").casefold())
    if not match or match.group(2) not in _MONTHS:
        return None
    try:
        return date(int(match.group(3)), _MONTHS[match.group(2)], int(match.group(1)))
    except ValueError:
        return None


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.has_summary = False
        self.has_history = False
        self.summary_rows: list[list[str]] = []
        self.notice_parts: list[str] = []
        self.heading_parts: list[str] = []
        self.fecha_blocks: list[list[tuple[str, str]]] = []
        self.scans: list[dict[str, Any]] = []
        self._ignored = 0
        self._divs: list[frozenset[str]] = []
        self._table: str | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._cell_class = ""
        self._inline: list[str] = []
        self._date_text: str | None = None
        self._label_parts: list[str] = []
        self._rest_parts: list[str] = []
        self._label_done = False

    def handle_starttag(self, tag, attrs):
        if tag in _IGNORED_TEXT_TAGS:
            self._ignored += 1
            return
        values = dict(attrs)
        classes = set((values.get("class") or "").split())
        if tag == "div":
            roles = set()
            if "Z3" in classes:
                roles.add("z3")
            if "sg_fondo_estado" in classes:
                roles.add("fondo")
            if "fecha_entrega" in classes:
                roles.add("fecha")
                self.fecha_blocks.append([])
            self._divs.append(frozenset(roles))
        elif tag == "table":
            if values.get("id") == "tabla_estado":
                self._table = "summary"
                self.has_summary = True
            elif values.get("id") == "table_historico":
                self._table = "history"
                self.has_history = True
        elif tag == "tr" and self._table:
            self._close_cell()
            self._close_row()
            self._row = []
        elif tag in ("td", "th") and self._table:
            self._close_cell()
            self._cell = []
            self._cell_class = values.get("class") or ""
            self._label_parts = []
            self._rest_parts = []
            self._label_done = False
            self._inline = []
        elif tag in ("b", "span", "font"):
            self._inline.append(tag)
        elif tag == "br":
            self._text(" ")

    def handle_startendtag(self, tag, attrs):
        if tag in _VOID_TAGS:
            self.handle_starttag(tag, attrs)
        else:
            self.handle_starttag(tag, attrs)
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in _IGNORED_TEXT_TAGS:
            self._ignored = max(0, self._ignored - 1)
        elif tag == "div":
            if self._divs:
                self._divs.pop()
        elif tag == "table":
            self._close_cell()
            self._close_row()
            self._table = None
        elif tag == "tr":
            self._close_cell()
            self._close_row()
        elif tag in ("td", "th"):
            self._close_cell()
        elif tag in ("b", "span", "font"):
            if tag in self._inline:
                self._inline.reverse()
                self._inline.remove(tag)
                self._inline.reverse()
            if tag == "b" and "b" not in self._inline and self._cell is not None:
                self._label_done = True

    def handle_data(self, data):
        if not self._ignored:
            self._text(data)

    def _text(self, data: str) -> None:
        if self._divs:
            top = self._divs[-1]
            if any("z3" in roles for roles in self._divs):
                self.notice_parts.append(data)
            if "fondo" in top:
                self.heading_parts.append(data)
            if any("fecha" in roles for roles in self._divs) and self.fecha_blocks:
                inline = self._inline[-1] if self._inline else ""
                self.fecha_blocks[-1].append((inline, data))
        if self._cell is not None:
            self._cell.append(data)
            if "desc" in self._cell_class:
                if "b" in self._inline and not self._label_done:
                    self._label_parts.append(data)
                else:
                    self._rest_parts.append(data)

    def _close_cell(self) -> None:
        if self._cell is None:
            return
        text = clean_text("".join(self._cell))
        if self._table == "history":
            if "sg_hist_fecha" in self._cell_class:
                self._date_text = text
            elif "sg_hist_desc" in self._cell_class:
                self._finish_scan()
        elif self._row is not None:
            self._row.append(text)
        self._cell = None
        self._cell_class = ""

    def _close_row(self) -> None:
        if self._row is not None and self._table == "summary":
            self.summary_rows.append(self._row)
        self._row = None

    def _finish_scan(self) -> None:
        label = clean_text("".join(self._label_parts))
        rest = clean_text("".join(self._rest_parts)).lstrip(":").strip()
        if not label:
            return
        key = label_key(label)
        scan: dict[str, Any] = {
            "date": None,
            "date_text": self._date_text,
            "label": label,
            "location": None,
        }
        if key in _NOTE_LABELS:
            scan["note"] = rest or None
        elif not key.startswith(_PRIVATE_PREFIX):
            scan["location"] = rest or None
        parsed = parse_spanish_date(self._date_text)
        scan["date"] = parsed.isoformat() if parsed else None
        self.scans.append(scan)


def _delivery(parser: _PageParser) -> dict[str, str | None] | None:
    if not parser.fecha_blocks:
        return None
    heading = clean_text("".join(parser.heading_parts))
    date_text = time_text = weekday = None
    for block in parser.fecha_blocks:
        span = clean_text(" ".join(t for tag, t in block if tag == "span"))
        font = clean_text(" ".join(t for tag, t in block if tag == "font"))
        if span.casefold().startswith("hora"):
            time_text = font or None
        elif font:
            date_text = font
            weekday = span or None
    return {
        "heading": heading,
        "weekday": weekday,
        "date": date_text,
        "time": time_text,
    }


def parse_page(html: str) -> dict[str, Any] | None:
    """Parse a result page, or return ``None`` for the not-found notice.

    Raises :class:`NACEXParseError` for anything that is neither.
    """
    parser = _PageParser()
    parser.feed(html)
    parser.close()
    if not parser.has_summary and not parser.has_history:
        if NOT_FOUND_MARKER in clean_text("".join(parser.notice_parts)):
            return None
        raise NACEXParseError("no result table")

    summary: dict[str, str] = {}
    for row in parser.summary_rows:
        if len(row) >= 2 and row[0].endswith(":"):
            summary[row[0].rstrip(":").strip().casefold()] = row[1]
    if not summary.get("envío") or not summary.get("estado"):
        raise NACEXParseError("summary missing")

    return {
        "shipment": summary["envío"],
        "status": summary["estado"],
        "delivery": _delivery(parser),
        "scans": parser.scans,
    }
