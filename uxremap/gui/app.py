"""Start the window."""
from __future__ import annotations

import os
import sys

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QMessageBox

from ..generator import UnsupportedConfig
from .main_window import MainWindow
from ..data_version import peek_device_id
from ..model import load_device
from .first_run import choose_device
from .first_start import settle
from .polish import install_tooltip_wrapping
from .session import open_session
from .start_context import RealMachine, SandboxMachine, profiles_exist


def run(practice: bool, program: str = None, sandbox: str = None, scenario: str = "new-user") -> int:
    QGuiApplication.setDesktopFileName("uxremap")           # the window's class, as xremap will see it
    app = QApplication(sys.argv[:1])
    app.setApplicationName("UXremap")
    install_tooltip_wrapping(app)
    ctx = SandboxMachine(sandbox, scenario, program) if sandbox else RealMachine(program)
    live, closed = settle(ctx)                              # install, permissions, a start outside systemd
    if closed:
        return 0
    device_id = None
    if not profiles_exist(ctx):
        device = choose_device(ctx.data_dir)
        if device is None:
            return 0
        device_id = device.id
    else:
        try:
            device = load_device(peek_device_id(os.path.join(ctx.data_dir, "profiles.json")), ctx.data_dir)
        except (OSError, ValueError, KeyError) as e:        # nothing is written; the person's files stay as they are
            QMessageBox.critical(None, "UXremap", f"UXremap cannot read its profiles ({e}). Nothing was changed.")
            return 2
    if live is None:                                        # a service to make, or a config of their own
        live, closed = settle(ctx, device)
        if closed or live is None:
            return 0
    try:
        session = open_session(practice=practice, device_id=device_id, program=program, data_dir=ctx.data_dir,
                               sandbox=sandbox, live=live)
    except UnsupportedConfig as e:
        QMessageBox.critical(None, "UXremap", "UXremap cannot read its own config file:\n\n• " + "\n• ".join(e.reasons))
        return 2
    except RuntimeError as e:
        QMessageBox.critical(None, "UXremap", str(e))
        return 1
    except (ValueError, KeyError) as e:                     # UXremap's own files cannot be read: nothing is written
        QMessageBox.critical(None, "UXremap", f"UXremap cannot read its profiles ({e}). Nothing was changed.")
        return 2
    win = MainWindow(session)                               # start-up notes go to its status line
    win.show()
    return app.exec()
