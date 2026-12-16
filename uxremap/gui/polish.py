"""Small touches for the whole app: tooltips wrapped to short lines, and a Save button that pulses gently.

Tooltips: one event filter on the application wraps every tooltip as it is shown, whatever set it
(a widget, a list item), so no call site can forget. Lines are at most WIDTH characters.
Pulse: between the button's own colour and the desktop's highlight, about every two seconds; a steady
highlight instead when the desktop has animations turned off.
"""
from __future__ import annotations

import configparser
import os
import textwrap

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QVariantAnimation
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractItemView, QApplication, QStyle, QToolTip

WIDTH = 60
PULSE_MS = 2000


def wrap(text: str, width: int = WIDTH) -> str:
    """Each paragraph (a line of its own) broken at spaces into lines of at most `width` characters."""
    if not text or text.lstrip().startswith("<"):
        return text                                        # rich text wraps itself
    return "\n".join(textwrap.fill(p, width, break_long_words=True, break_on_hyphens=False) if p.strip() else p
                     for p in text.split("\n"))


class TooltipWrapper(QObject):
    def eventFilter(self, obj, event):
        if event.type() != QEvent.ToolTip:
            return False
        text = ""
        parent = obj.parent()
        if isinstance(parent, QAbstractItemView) and obj is parent.viewport():
            index = parent.indexAt(event.pos())
            text = index.data(3) if index.isValid() else ""          # Qt.ToolTipRole
        if not text and hasattr(obj, "toolTip"):
            text = obj.toolTip()
        if not text:
            return False
        QToolTip.showText(event.globalPos(), wrap(str(text)), obj)
        return True


_wrapper = None


def install_tooltip_wrapping(app: QApplication) -> None:
    global _wrapper
    if _wrapper is None:
        _wrapper = TooltipWrapper(app)
        app.installEventFilter(_wrapper)


def animations_off(kdeglobals: str = None) -> bool:
    """KDE's 'Animation speed: instant' (AnimationDurationFactor=0), or a style that turns animation off."""
    path = kdeglobals or os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "kdeglobals")
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        cp.read(path, encoding="utf-8")
        if float(cp.get("KDE", "AnimationDurationFactor", fallback="1")) == 0:
            return True
    except (configparser.Error, ValueError, OSError):
        pass
    app = QApplication.instance()
    return bool(app) and app.style().styleHint(QStyle.SH_Widget_Animation_Duration) == 0


class Pulse:
    """Makes a button glow while on(); off() puts it back exactly as it was."""

    def __init__(self, button, steady: bool = None):
        self.button = button
        self.steady = animations_off() if steady is None else steady
        self.anim = QVariantAnimation(button)
        self.anim.setStartValue(0.0)
        self.anim.setKeyValueAt(0.5, 1.0)
        self.anim.setEndValue(0.0)
        self.anim.setDuration(PULSE_MS)
        self.anim.setLoopCount(-1)
        self.anim.setEasingCurve(QEasingCurve.InOutSine)
        self.anim.valueChanged.connect(self._paint)
        self.running = False
        self._colours()

    def _colours(self):
        """The desktop's colours for this button, read from the colour scheme, never from the button: once a
        colour is painted on, Qt reports it as the button's own, and the fade would climb and stick (2026-12-15)."""
        pal = QApplication.palette(self.button)
        self.base, self.hi = pal.button().color(), pal.highlight().color()
        self.text, self.hi_text = pal.buttonText().color(), pal.highlightedText().color()

    def _paint(self, t: float):
        base, hi = self.base, self.hi
        mix = QColor.fromRgbF(*(b + (h - b) * t for b, h in zip(base.getRgbF()[:3], hi.getRgbF()[:3])))
        text = self.hi_text if t > 0.5 else self.text
        self.button.setStyleSheet(f"QPushButton {{ background-color: {mix.name()}; color: {text.name()}; }}")

    def on(self):
        if self.running:
            return
        self.running = True
        self._colours()                                     # the colour scheme may have changed since
        if self.steady:
            self._paint(1.0)
        else:
            self.anim.start()

    def off(self):
        if not self.running:
            return
        self.running = False
        self.anim.stop()
        self.button.setStyleSheet("")
