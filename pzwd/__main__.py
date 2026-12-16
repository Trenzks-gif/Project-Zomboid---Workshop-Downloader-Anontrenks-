"""Entry point:  python -m pzwd"""
import sys


def main() -> int:
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        print("PySide6 is not installed. Run:  pip install -r requirements.txt", file=sys.stderr)
        return 1
    from .config import Settings
    from .constants import APP_NAME
    from .manager import DownloadManager
    from .ui.common import QSS, AppContext
    from .ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyleSheet(QSS)
    settings = Settings.load()
    manager = DownloadManager(lambda: settings)
    ctx = AppContext(settings, manager)
    win = MainWindow(ctx)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
