"""Launch the MagnaLog desktop application."""

import sys

from PyQt6.QtWidgets import QApplication

from magnalog.container import ApplicationContainer


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("MagnaLog")
    container = ApplicationContainer()
    viewmodel = container.viewmodel()
    try:
        window = container.window()
        window.show()
        return app.exec()
    finally:
        viewmodel.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
