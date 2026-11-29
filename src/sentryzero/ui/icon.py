"""The app icon, logo D: an orange corner frame, a white person and an orange REC dot, on a transparent background."""

from __future__ import annotations

from PIL import Image, ImageDraw

from sentryzero.ui import theme

_SUPERSAMPLE = 4
_FRAME_STROKE = 5.0
_PERSON_STROKE = 4.5
_FRAME_CORNERS = (
    ((16, 32), (16, 16), (32, 16)),
    ((68, 16), (84, 16), (84, 32)),
    ((84, 68), (84, 84), (68, 84)),
    ((32, 84), (16, 84), (16, 68)),
)
_HEAD_CENTRE = (48.0, 39.7)
_HEAD_RADIUS = 10.2
_SHOULDERS = ((25.9, 78.8), (27.6, 56.7), (68.4, 56.7), (70.1, 78.8))
_REC_CENTRE = (71.0, 30.0)
_REC_RADIUS = 4.5
_CURVE_POINTS = 64


def _bezier(points, count):
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = points
    out = []
    for i in range(count):
        t = i / (count - 1)
        u = 1 - t
        a, b, c, d = u**3, 3 * u * u * t, 3 * u * t * t, t**3
        out.append((a * x0 + b * x1 + c * x2 + d * x3, a * y0 + b * y1 + c * y2 + d * y3))
    return out


def render_icon(size: int = 256) -> Image.Image:
    """Draw logo D at `size` px (RGBA, transparent background) from a 100-unit square."""
    big = size * _SUPERSAMPLE
    unit = big / 100
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    def px(point):
        return (point[0] * unit, point[1] * unit)

    def dot(centre, radius, fill):
        cx, cy = px(centre)
        r = radius * unit
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=fill)

    def stroke(points, width, fill):
        pts = [px(p) for p in points]
        d.line(pts, fill=fill, width=round(width * unit), joint="curve")
        for p in (points[0], points[-1]):  # round caps
            dot(p, width / 2, fill)

    for corner in _FRAME_CORNERS:
        stroke(corner, _FRAME_STROKE, theme.ORANGE)
        dot(corner[1], _FRAME_STROKE / 2, theme.ORANGE)  # round join

    cx, cy = px(_HEAD_CENTRE)
    outer = (_HEAD_RADIUS + _PERSON_STROKE / 2) * unit
    d.ellipse((cx - outer, cy - outer, cx + outer, cy + outer), outline=theme.FG, width=round(_PERSON_STROKE * unit))

    stroke(_bezier(_SHOULDERS, _CURVE_POINTS), _PERSON_STROKE, theme.FG)
    dot(_REC_CENTRE, _REC_RADIUS, theme.ORANGE)
    return img.resize((size, size), Image.LANCZOS)
