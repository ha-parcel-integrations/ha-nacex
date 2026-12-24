"""Synthetic NACEX payloads shared by the test modules.

Every value is invented: the waybills, depots and the signer's name are not
real. ``page_html`` renders a result page the way the carrier does (chrome,
service menu, three result elements), ISO-8859-1 encoded, so the client and
the reader are tested on bytes rather than on pre-decoded text.
"""

from __future__ import annotations

ACTIVE_CODE = "0833/99999999"
DELIVERED_CODE = "0833/12345678"
SIGNER = "ANA EJEMPLO"

NOT_FOUND_HTML = (
    "<html><body><div class='Z3'><div class='nx-row'><h2>Formulario</h2>"
    "<div class='t9'>No existe ningún albarán introducido en el sistema "
    "cumpliendo los criterios especificados.<br>Consulte con su agencia."
    "</div></div></div></body></html>"
).encode("iso-8859-1")

NO_TABLES_HTML = (
    "<html><body><div class='Z3'><p>Servicio no disponible</p></div></body></html>"
).encode("iso-8859-1")

_MENU = (
    "<ul class='menu'><li>Nacex 8:30 H</li><li>Nacex 10:00 H</li>"
    "<li>Nacex 19:00 H</li></ul><script>var x = '12:34';</script>"
)


def scan_group(date_text: str, *scans: str) -> str:
    """One dated heading followed by its scan rows."""
    rows = "".join(f'<tr><td class="sg_hist_desc"> {scan}</td></tr>' for scan in scans)
    return f'<tr><td colspan="2" class="sg_hist_fecha">{date_text}</td></tr>{rows}'


DELIVERED_GROUPS = [
    scan_group(
        "25 septiembre 2026",
        f"<font class='fuente_titulo_green'><b>Entregado</b></font><br>1011 - {SIGNER}",
        "<b>En reparto</b><br>1011 - PLASENCIA",
    ),
    scan_group("24 septiembre 2026", "<b>Solución de entrega concertada</b>"),
    scan_group(
        "22 septiembre 2026",
        "<b>Sin estado</b>: EXISTE KILOMETRAJE",
        "<b>Ausente</b>",
        "<b>En reparto</b><br>1011 - PLASENCIA",
        "<b>En tránsito</b><br>9028 - PLATMADRID",
    ),
    scan_group(
        "21 septiembre 2026",
        "<b>En tránsito</b><br>0833 - IGUALADA",
        "<b>Notificado</b><br>IGUALADA",
        "<b>Aceptada</b><br>0001 - WEB",
        "<b>Notificado</b><br>IGUALADA",
    ),
]


def page_html(
    code: str = DELIVERED_CODE,
    status: str = "Entregado",
    groups: list[str] | None = None,
    delivery: tuple[str, str, str, str] | None = (
        "FECHA DE ENTREGA",
        "viernes",
        "25/09",
        "17:02",
    ),
) -> bytes:
    """Render a result page. ``delivery`` is (heading, weekday, date, clock)."""
    block = ""
    if delivery:
        heading, weekday, day, clock = delivery
        block = (
            f'<div class="sg_fondo_estado">{heading}<br>'
            f'<div class="text_capitalize fecha_entrega"> <div> <span>{weekday}'
            f'</span><br><font size="+1"> {day}</font> </div> </div> '
            '<div class="div_hr_vertical"><hr></div>'
            '<div class="fecha_entrega"> <div> <span>Hora entrega</span><br>'
            f'<font size="+1"> {clock}</font> </div> </div></div>'
        )
    rows = "".join(DELIVERED_GROUPS if groups is None else groups)
    html = (
        f"<html><body>{_MENU}"
        '<table id="tabla_estado">'
        f'<tr><td style="text-align:right">Envío:</td><td><b>{code}</b></td></tr>'
        '<tr><td style="text-align:right">Estado:</td><td>'
        f'<font class="fuente_titulo_green">{status}</font></td></tr>'
        "<tr><td>&nbsp;</td><td>¡Gracias por confiar en NACEX!</td></tr></table>"
        f"{block}"
        f'<div id="div_estados"><table id="table_historico">{rows}</table></div>'
        "<p>La huella de carbono: 0.3 KgCO2e</p></body></html>"
    )
    return html.encode("iso-8859-1")


def scan(label: str, date: str, location: str | None = None) -> dict:
    """One parsed scan, as the reader returns it."""
    return {"date": date, "date_text": None, "label": label, "location": location}


def delivered_sample(code: str = DELIVERED_CODE) -> dict:
    """A parsed delivered shipment, scans newest first."""
    return {
        "trackingNumber": code,
        "shipment": code,
        "status": "Entregado",
        "delivery": {
            "heading": "FECHA DE ENTREGA",
            "weekday": "viernes",
            "date": "25/09",
            "time": "17:02",
        },
        "scans": [
            scan("Entregado", "2026-09-25"),
            scan("En reparto", "2026-09-25", "1011 - PLASENCIA"),
            scan("En tránsito", "2026-09-22", "9028 - PLATMADRID"),
            scan("Aceptada", "2026-09-21", "0001 - WEB"),
            scan("Notificado", "2026-09-21", "IGUALADA"),
        ],
    }


def active_sample(code: str = ACTIVE_CODE) -> dict:
    """A shipment out for delivery, without a delivery block."""
    return {
        "trackingNumber": code,
        "shipment": code,
        "status": "En reparto",
        "delivery": None,
        "scans": [
            scan("En reparto", "2026-09-25", "1011 - PLASENCIA"),
            scan("En tránsito", "2026-09-22", "9028 - PLATMADRID"),
            scan("Notificado", "2026-09-21", "IGUALADA"),
        ],
    }


def pickup_sample(code: str = ACTIVE_CODE) -> dict:
    """A shipment waiting at a pickup point."""
    sample = active_sample(code)
    sample["status"] = "Disponible en punto NACEX"
    sample["scans"].insert(
        0, scan("Disponible en punto NACEX", "2026-09-26", "1011 - PLASENCIA")
    )
    return sample
