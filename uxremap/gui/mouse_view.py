"""The picture of the mouse, laid out the way G HUB does it: a dot on each button, its label in a column
beside the picture, and a line from one to the other. On the setup screen the dots can be dragged."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from .capture import pretty

CHIP_W, CHIP_H = 92, 28         # a label in the main window
SETUP_W, SETUP_H = 112, 40      # a two-line label on the setup screen
LANE = 44                       # room between a label column and the picture, for the lines
DOT_R = 5
GRAB_R = 11                     # how near a dot a press must be to take it
DRAWING_ASPECT = 0.9            # width / height of the placeholder drawing
DEFAULT_LABEL = {"BTN_LEFT": "Click", "BTN_RIGHT": "Right click", "BTN_MIDDLE": "Wheel click",
                 "XUPSCROLL": "Scroll up", "XDOWNSCROLL": "Scroll down", "BTN_SIDE": "Back", "BTN_EXTRA": "Forward"}


def spread(ys, heights, gap, lo, hi):
    """Centres for blocks of labels in a column: they keep the order of their dots and never overlap.
    Push down, then pull up; lo and hi bound the column. A block is one label, or a stacked pair."""
    out, n = list(ys), len(ys)
    need = lambda i: (heights[i - 1] + heights[i]) / 2 + gap
    for i in range(n):
        out[i] = max(out[i], lo + heights[0] / 2 if i == 0 else out[i - 1] + need(i))
    for i in range(n - 1, -1, -1):
        out[i] = min(out[i], hi - heights[-1] / 2 if i == n - 1 else out[i + 1] - need(i + 1))
    if n and out[0] - heights[0] / 2 < lo:                    # more labels than room: start at the top
        out[0] = lo + heights[0] / 2
        for i in range(1, n):
            out[i] = out[i - 1] + need(i)
    return out


class MouseView(QWidget):
    selected = Signal(str)          # control id
    assign_requested = Signal(str)  # control id (double-click)
    moved = Signal(str)             # control id, after a dot was dragged (setup screen only)
    placed = Signal(float, float)   # a spot clicked while placing a new button (setup screen only)

    def __init__(self, device, parent=None, editable=False):
        super().__init__(parent)
        self.device = device
        self.profile = None
        self.desktop = None
        self.current = None
        self.locked = set()         # control ids that cannot be changed in the shown profile
        self.editable = editable    # the setup screen: dots can be dragged
        self.placing = False        # the next click on the picture places a new button
        self.labeler = None         # the setup screen's own label text: c -> (line 1, line 2)
        self._drag = None           # the control whose dot is being dragged
        self._pixmap, self._pixmap_path = None, None
        self.glow = None            # a control that was just pressed: drawn with a halo for a moment
        self._glow_n = 0
        self.claims = {}            # signal -> (their action, everywhere?, where in words): the person's own config
        self.setMinimumSize(560, 460)
        self.setMouseTracking(True)

    def set_device(self, device):
        self.device = device
        self.update()

    def pixmap(self):
        path = self.device.picture_path() if self.device else ""
        if path != self._pixmap_path:
            self._pixmap_path = path
            pm = QPixmap(path) if path else QPixmap()
            self._pixmap = None if pm.isNull() else pm
        return self._pixmap

    def show_profile(self, profile, desktop, locked):
        self.profile, self.desktop, self.locked = profile, desktop, set(locked)
        self.update()

    def select(self, control_id):
        self.current = control_id
        self.update()

    def flash(self, control_id, ms: int = 1500):
        """Light a control up for a moment (a button was just pressed)."""
        self.glow, self._glow_n = control_id, self._glow_n + 1
        n = self._glow_n
        self.update()
        QTimer.singleShot(ms, lambda: self._unglow(n))

    def _unglow(self, n):
        if n == self._glow_n:                       # a newer press keeps its own halo
            self.glow = None
            self.update()

    def set_claims(self, claims: dict):
        self.claims = dict(claims)
        self.update()

    # ---- geometry
    def _box(self) -> QRectF:
        m = 10
        return QRectF(m, m, self.width() - 2 * m, self.height() - 2 * m)

    def _chip_size(self):
        return (SETUP_W, SETUP_H) if self.labeler else (CHIP_W, CHIP_H)

    def _area(self) -> QRectF:
        """Where the picture is drawn, between the two label columns; dots are fractions of this rectangle."""
        cw, _ = self._chip_size()
        mid = self._box().adjusted(cw + LANE, 0, -(cw + LANE), 0)
        if mid.width() <= 0 or mid.height() <= 0:
            return self._box()
        pm = self.pixmap()
        aspect = pm.width() / pm.height() if pm is not None else DRAWING_ASPECT
        w = min(mid.width(), mid.height() * aspect)              # the whole picture, never stretched
        h = w / aspect
        return QRectF(mid.center().x() - w / 2, mid.center().y() - h / 2, w, h)

    def _members(self, c) -> list:
        """The buttons stacked at c's spot, top first (just c when it is not in a group)."""
        return [m for m in self.device.controls if m.group == c.group] if c.group else [c]

    def _anchor(self, c) -> QPointF:
        a, head = self._area(), self._members(c)[0]
        return QPointF(a.x() + (head.x if head.x is not None else 0.5) * a.width(),
                       a.y() + (head.y if head.y is not None else 0.5) * a.height())

    def _units(self) -> list:
        """Blocks of labels: a single button, or a group's buttons stacked top first."""
        seen, out = set(), []
        for c in self.device.controls:
            if c.id in seen:
                continue
            members = self._members(c)
            seen.update(m.id for m in members)
            out.append(members)
        return out

    def _layout(self) -> dict:
        """control id -> the rectangle of its label. Left-half buttons label on the left, the rest on the right.
        A group's labels sit together, top button on top, centred on their shared dot."""
        box, a = self._box(), self._area()
        cw, ch = self._chip_size()
        gap, inner = 6, 4                                   # between blocks, and between labels inside a block
        out = {}
        sides = {True: [], False: []}
        for unit in self._units():
            sides[self._anchor(unit[0]).x() < a.center().x()].append(unit)
        for left, units in sides.items():
            # level dots: the one nearer the column takes the upper label, so no line runs through another dot
            units.sort(key=lambda u: (round(self._anchor(u[0]).y()), self._anchor(u[0]).x() if left else -self._anchor(u[0]).x()))
            heights = [len(u) * ch + (len(u) - 1) * inner for u in units]
            ys = spread([self._anchor(u[0]).y() for u in units], heights, gap, box.top(), box.bottom())
            x0 = a.left() - LANE - cw if left else a.right() + LANE
            for u, y, h in zip(units, ys, heights):
                top = y - h / 2
                for i, c in enumerate(u):
                    out[c.id] = QRectF(x0, top + i * (ch + inner), cw, ch)
        return out

    def _control(self, cid):
        return next(c for c in self.device.controls if c.id == cid)

    def _chip(self, c) -> QRectF:
        return self._layout()[c.id]

    def _fraction(self, pos):
        a = self._area()
        fx = (pos.x() - a.x()) / a.width() if a.width() else 0.5
        fy = (pos.y() - a.y()) / a.height() if a.height() else 0.5
        return min(1.0, max(0.0, fx)), min(1.0, max(0.0, fy))

    def _dot_at(self, pos):
        best, near = None, GRAB_R
        for c in self.device.controls:
            d = math.dist((pos.x(), pos.y()), (self._anchor(c).x(), self._anchor(c).y()))
            if d <= near and (best is None or d < near):             # a stacked pair: the top button
                best, near = c, d
        return best

    def _control_at(self, pos):
        c = self._dot_at(pos)
        if c is not None:
            return c
        rects = self._layout()
        return next((c for c in self.device.controls if rects[c.id].contains(pos)), None)

    # ---- what a label says
    def label_for(self, c):
        """(text, dimmed). Dimmed means: not set in this profile, this is what it falls back to."""
        claim = self.claims.get(c.signal)
        if claim and claim[1]:                      # set by the person's own config in every window: theirs wins
            return claim[0], False
        act = self.profile.assignments.get(c.signal) if self.profile else None
        if act is not None:
            return pretty(act), False
        if self.profile is not None and self.profile.kind != "desktop" and self.desktop is not None:
            fallback = self.desktop.assignments.get(c.signal)
            if fallback is not None:
                return pretty(fallback), True
        return DEFAULT_LABEL.get(c.signal, "not set"), True

    # ---- painting
    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pal = self.palette()
        a = self._area()
        line = QPen(pal.mid().color(), 1.2)

        def pt(x, y):
            return QPointF(a.x() + x * a.width(), a.y() + y * a.height())

        pm = self.pixmap()
        if pm is not None:
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawPixmap(a, pm, QRectF(pm.rect()))
        else:
            self._draw_outline(p, pt, line, pal)
        if self.placing:
            p.setPen(QPen(pal.highlight().color(), 2, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(a.adjusted(-4, -4, 4, 4))

        rects = self._layout()
        ink = QColor(pal.text().color())
        faint = QColor(ink)
        faint.setAlphaF(0.55)
        hi = pal.highlight().color()
        order = sorted(self.device.controls, key=lambda c: c.id == self.current)    # the selected one on top
        for c in order:                                                    # the lines
            r, dot, sel = rects[c.id], self._anchor(c), c.id == self.current
            left = r.center().x() < dot.x()
            start = QPointF(r.right() if left else r.left(), r.center().y())
            sign = 1 if left else -1
            p.setPen(QPen(hi if sel else faint, 2 if sel else 1.1))
            members = self._members(c)
            if len(members) > 1:                                           # a Y: one arm per label, one stem to the dot
                block = [rects[m.id] for m in members]
                fork = QPointF(start.x() + sign * LANE * 0.62, (block[0].center().y() + block[-1].center().y()) / 2)
                p.drawPolyline([start, QPointF(start.x() + sign * 6, start.y()), fork, dot])
            else:
                p.drawPolyline([start, QPointF(start.x() + sign * LANE * 0.45, start.y()), dot])
        dots = {}
        for c in order:                                                    # the dots, one per spot
            head = self._members(c)[0].id
            dots[head] = dots.get(head, False) or c.id == self.current
        for head, sel in dots.items():
            p.setPen(QPen(QColor(20, 20, 20), 1))
            p.setBrush(hi if sel else QColor(236, 236, 236))
            rr = DOT_R + (2 if sel else 0)
            p.drawEllipse(self._anchor(self._control(head)), rr, rr)

        font = QFont(self.font())
        font.setPointSizeF(max(8.0, font.pointSizeF() - 1))
        small = QFont(font)
        small.setPointSizeF(max(7.0, font.pointSizeF() - 1))
        for c in order:                                                    # the labels
            r = rects[c.id]
            if self.labeler:
                text, sub = self.labeler(c)
                dimmed = False
            else:
                (text, dimmed), sub = self.label_for(c), ""
                claim = self.claims.get(c.signal)
                if claim:
                    sub = "your config" if claim[1] else f"your config: {claim[2]}"
            is_sel, is_locked = c.id == self.current, c.id in self.locked
            if c.id == self.glow:                                          # just pressed: a halo around it
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(hi, 4))
                p.drawRoundedRect(r.adjusted(-5, -5, 5, 5), 10, 10)
            fill = hi if is_sel else pal.base().color()
            if is_locked and not is_sel:
                fill = pal.window().color()
            p.setBrush(fill)
            p.setPen(QPen(hi if is_sel else pal.mid().color(), 2 if is_sel else 1))
            p.drawRoundedRect(r, 7, 7)
            col = pal.highlightedText().color() if is_sel else pal.text().color()
            if (dimmed or is_locked) and not is_sel:
                col = QColor(col)
                col.setAlphaF(0.55)
            p.setPen(col)
            f = QFont(font)
            f.setItalic(dimmed and not is_sel)
            p.setFont(f)
            top = r.adjusted(4, 0, -4, -12) if sub else r.adjusted(4, 0, -4, 0)
            p.drawText(top, Qt.AlignCenter, p.fontMetrics().elidedText(text, Qt.ElideRight, int(r.width() - 8)))
            if sub:
                p.setFont(small)
                sc = QColor(col)
                sc.setAlphaF(0.75)
                p.setPen(sc)
                p.drawText(r.adjusted(4, 14, -4, -2), Qt.AlignCenter,
                           p.fontMetrics().elidedText(sub, Qt.ElideRight, int(r.width() - 8)))
        p.end()

    def _draw_outline(self, p, pt, line, pal):
        """A placeholder drawing of the G604 seen from above, not a picture of it: the two index buttons on the
        left edge, and the thumb shelf to the left with its six buttons where they really are."""
        def rect(x0, y0, x1, y1, r=6):
            path = QPainterPath()
            path.addRoundedRect(QRectF(pt(x0, y0), pt(x1, y1)), r, r)
            p.drawPath(path)

        body = QPainterPath()
        body.moveTo(pt(0.42, 0.06))
        body.cubicTo(pt(0.55, 0.01), pt(0.80, 0.02), pt(0.88, 0.10))
        body.cubicTo(pt(0.97, 0.20), pt(0.96, 0.60), pt(0.90, 0.78))
        body.cubicTo(pt(0.84, 0.97), pt(0.50, 0.99), pt(0.42, 0.80))
        body.cubicTo(pt(0.36, 0.60), pt(0.34, 0.20), pt(0.42, 0.06))
        p.setPen(line)
        p.setBrush(pal.alternateBase())
        p.drawPath(body)
        p.drawLine(pt(0.61, 0.03), pt(0.61, 0.42))                       # the split between the two main buttons
        p.drawLine(pt(0.38, 0.42), pt(0.93, 0.42))
        g604 = self.device is not None and self.device.id == "g604"     # its index buttons and six thumb spots
        small = QFont(self.font())
        small.setPointSizeF(max(7.0, small.pointSizeF() - 2))
        if g604:
            p.setBrush(pal.base())
            rect(0.355, 0.10, 0.385, 0.185, 4)                           # the two index buttons on the left edge
            rect(0.35, 0.21, 0.38, 0.295, 4)
        p.setBrush(pal.alternateBase())
        rect(0.015, 0.44, 0.405, 0.82, 14)                               # the thumb shelf
        if g604:
            p.setBrush(pal.base())
            for cx in (0.115, 0.30):                                      # outer column, inner column
                for cy in (0.52, 0.63, 0.74):                             # front to rear
                    rect(cx - 0.09, cy - 0.047, cx + 0.09, cy + 0.047, 6)
        p.setFont(small)
        p.setPen(pal.placeholderText().color())
        if g604:
            p.drawText(QRectF(pt(0.02, 0.31), pt(0.33, 0.36)), Qt.AlignCenter, "index buttons")
        p.drawText(QRectF(pt(0.015, 0.825), pt(0.405, 0.87)), Qt.AlignCenter, "thumb buttons" if g604 else "side")

    # ---- mouse
    def mousePressEvent(self, e):
        if self.placing:
            if e.button() == Qt.LeftButton and self._area().contains(e.position()):
                self.placing = False
                self.update()
                self.placed.emit(*self._fraction(e.position()))
            return
        c = self._control_at(e.position())
        if c is not None:
            self.current = c.id
            self.selected.emit(c.id)
            if self.editable and e.button() == Qt.LeftButton:
                self._drag = self._dot_at(e.position())
            self.update()

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            fx, fy = self._fraction(e.position())
            for m in self._members(self._drag):                          # a stacked pair moves together
                m.x, m.y = fx, fy
            self.update()
            return
        c = self._control_at(e.position())
        tip = c.name if c else ""
        if c is not None and self.editable and self._dot_at(e.position()) is c:
            tip += " — drag the dot onto its button"
        self.setToolTip(tip)
        self.setCursor(Qt.OpenHandCursor if self.editable and self._dot_at(e.position()) else Qt.ArrowCursor)

    def mouseReleaseEvent(self, e):
        if self._drag is not None:
            c = self._drag
            self._drag = None
            self.moved.emit(c.id)

    def mouseDoubleClickEvent(self, e):
        c = self._control_at(e.position())
        if c is not None and c.id not in self.locked:
            self.assign_requested.emit(c.id)
