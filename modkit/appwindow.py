"""The Mod Builder page in a window of its own, using pywebview.

pywebview is optional: without it, or where the system has no usable web view, run()
returns False and the caller opens the page in the browser instead.
"""

from . import debuglog

CLOSE_WARNING = "The Mod Builder is still working. Closing it now will stop it part-way. Close it anyway?"


class Api:
    """What the page can call as window.pywebview.api (names starting with _ stay private)."""

    def __init__(self):
        self._window = None

    def pick_folder(self, start=""):
        """The folder the user picks, or "" if they cancel."""
        import webview

        # 20 is FileDialog.FOLDER; before pywebview 6 the same number is FOLDER_DIALOG.
        kind = webview.FileDialog.FOLDER if hasattr(webview, "FileDialog") else 20
        picked = self._window.create_file_dialog(kind, directory=start or "")
        return picked[0] if picked else ""


def run(url, busy=lambda: False):
    """Show `url` until the window is closed. False if no window could be opened.

    `busy` says whether closing would interrupt something; the user is then asked first."""
    try:
        import webview
    except ImportError:
        return False

    usable = []

    def initialized(renderer):
        # Windows without the WebView2 runtime falls back to Internet Explorer's engine,
        # which can't run the page. Returning False stops the window from opening.
        usable.append(renderer != "mshtml")
        return usable[-1]

    def closing(window):
        window.confirm_close = bool(busy())

    try:
        api = Api()
        api._window = webview.create_window(
            "Bookworm Adventures Mod Builder", url, js_api=api, width=1200, height=860, min_size=(720, 520)
        )
        api._window.events.initialized += initialized
        api._window.events.closing += closing
        webview.start(localization={"global.quitConfirmation": CLOSE_WARNING})
    except Exception:  # noqa: BLE001 - no GTK/Qt, a broken .NET, ...: the browser still works
        debuglog.record("the app window could not be opened; using the browser")
        return False
    return bool(usable and usable[-1])
