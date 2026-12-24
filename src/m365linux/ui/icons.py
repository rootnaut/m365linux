"""Own line icons (24 px grid, 2 px stroke) and the app logo (pixel-art Tux, assets/m365linux.png)."""

from __future__ import annotations

from functools import cache
from importlib import resources

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from m365linux.domain.types import ServiceId

_PATHS: dict[str, str] = {
    "chat": '<path d="M4 4h13a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H10l-5 4v-4H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z"/>'
    '<path d="M7 9h9M7 12h6"/>',
    "mail": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3.5 7l8.5 6 8.5-6"/>',
    "doc": '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4M9 12h6M9 16h6"/>',
    "grid": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M3 15h18M9 4v16"/>',
    "slides": '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M12 16v4M8 20h8M7 12l3-3 2 2 4-4"/>',
    "cloud": '<path d="M7 19h10a4 4 0 0 0 .6-7.95A6 6 0 0 0 6.2 9.3 4.85 4.85 0 0 0 7 19z"/>',
    "sites": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3.2 3 14.8 0 18M12 3c-3 3.2-3 14.8 0 18"/>',
    "sliders": '<path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1"/>'
    '<circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="18" r="2"/>',
    "shield": '<path d="M12 3l8 3v6c0 4.5-3.4 8-8 9-4.6-1-8-4.5-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
    "logout": '<path d="M14 4h4a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-4M10 8l-4 4 4 4M6 12h10"/>',
    "offline": '<path d="M2 8.5a15 15 0 0 1 20 0M5.5 12a10 10 0 0 1 13 0M9 15.5a5 5 0 0 1 6 0M3 3l18 18"/>',
    "back": '<path d="M19 12H5M11 6l-6 6 6 6"/>',
    "reload": '<path d="M20 12a8 8 0 1 1-2.34-5.66L20 8.5"/><path d="M20 3.5v5h-5"/>',
    # window controls (the window has no system title bar)
    "minimize": '<path d="M6 12h12"/>',
    "maximize": '<rect x="6" y="6" width="12" height="12" rx="1"/>',
    "restore": '<rect x="6" y="9" width="9" height="9" rx="1"/><path d="M9 9V6h9v9h-3"/>',
    "close": '<path d="M7 7l10 10M17 7L7 17"/>',
}

SERVICE_ICON = {
    ServiceId.TEAMS: "chat",
    ServiceId.OUTLOOK: "mail",
    ServiceId.WORD: "doc",
    ServiceId.EXCEL: "grid",
    ServiceId.POWERPOINT: "slides",
    ServiceId.ONEDRIVE: "cloud",
    ServiceId.SHAREPOINT: "sites",
}


def svg(name: str, color: str, filled: bool = False) -> bytes:
    body = _PATHS[name]
    fill = f'fill="{color}" fill-opacity="0.25"' if filled else 'fill="none"'  # filled = the selected app
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" {fill} stroke="{color}" '
        f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    ).encode()


# Desktop scales: each gets a pixmap drawn at its exact pixel size, so Qt never resamples one (blurry at 125%).
SCALES = (1.0, 1.25, 1.5, 1.75, 2.0, 2.25, 2.5, 3.0)


def _render(data: bytes, size: int, ratio: float) -> QPixmap:
    r = QSvgRenderer(QByteArray(data))
    px = round(size * ratio)
    img = QImage(px, px, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r.render(p, QRectF(0, 0, px, px))
    p.end()
    pm = QPixmap.fromImage(img)
    pm.setDevicePixelRatio(px / size)
    return pm


def pixmap(name: str, color: str, size: int, ratio: float) -> QPixmap:
    """One icon drawn straight from its vector at the screen's exact scale: no copy picked and resampled."""
    return _render(svg(name, color), size, ratio)


@cache
def icon(name: str, color: str, active_color: str | None = None, size: int = 20) -> QIcon:
    ic = QIcon()
    off = svg(name, color)
    on = svg(name, active_color, filled=True) if active_color else off
    for ratio in SCALES:
        ic.addPixmap(_render(off, size, ratio), QIcon.Mode.Normal, QIcon.State.Off)
        ic.addPixmap(_render(on, size, ratio), QIcon.Mode.Normal, QIcon.State.On)
    return ic


@cache
def _logo() -> QImage:
    return QImage.fromData(resources.files("m365linux.ui").joinpath("assets/m365linux.png").read_bytes())


def logo_pixmap(size: int, ratio: float = 2.0) -> QPixmap:
    px = round(size * ratio)
    pm = QPixmap.fromImage(
        _logo().scaled(px, px, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    )
    pm.setDevicePixelRatio(px / size)
    return pm


def logo_icon() -> QIcon:
    ic = QIcon()
    for s in (16, 24, 32, 48, 64, 128, 256):
        ic.addPixmap(logo_pixmap(s, 1.0))
    return ic


_ALERT_COLOR = {ServiceId.TEAMS: "#5B5FC7", ServiceId.OUTLOOK: "#0F6CBD"}


def _logo_image(s: int) -> QImage:
    img = _logo().scaled(s, s, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


def alert_image(service: ServiceId, s: int, dot: float = 0.6) -> QImage:
    """The logo with the service's glyph on a coloured dot (``dot`` of the width, bottom right), so a Teams alert
    looks unlike an Outlook one."""
    img = _logo_image(s)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    d = s * dot
    circle = QRectF(s - d, s - d, d, d)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(_ALERT_COLOR.get(service, "#C42B1C")))
    p.drawEllipse(circle)
    glyph = svg(SERVICE_ICON.get(service, "doc"), "#FFFFFF")
    QSvgRenderer(QByteArray(glyph)).render(p, circle.adjusted(d * 0.2, d * 0.2, -d * 0.2, -d * 0.2))
    p.end()
    return img


def _tray_image(mail: bool, unread: int, s: int) -> QImage:
    dot = 0.5 if mail and unread else 0.6  # both: half the height each, so they don't overlap
    img = alert_image(ServiceId.OUTLOOK, s, dot) if mail else _logo_image(s)
    if unread:
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        d = s * dot
        circle = QRectF(s - d, 0, d, d)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#C42B1C"))
        p.drawEllipse(circle)
        text = str(unread) if unread < 10 else "9+"
        font = QFont()
        font.setBold(True)
        font.setPixelSize(max(1, round(d * (0.8 if len(text) == 1 else 0.6))))
        p.setFont(font)
        p.setPen(QColor("#FFFFFF"))
        p.drawText(circle, Qt.AlignmentFlag.AlignCenter, text)
        p.end()
    return img


def tray_icon(mail: bool, unread: int) -> QIcon:
    """The tray while the window is closed: Teams' unread number top right, the Outlook glyph bottom right."""
    ic = QIcon()
    for s in (16, 24, 32, 48, 64, 128):
        ic.addPixmap(QPixmap.fromImage(_tray_image(mail, unread, s)))
    return ic


@cache
def alert_icon(service: ServiceId) -> QIcon:
    """A pop-up's icon: ``alert_image`` at the sizes a tray asks for."""
    ic = QIcon()
    for s in (16, 24, 32, 48, 64, 128):
        ic.addPixmap(QPixmap.fromImage(alert_image(service, s)))
    return ic
