import sys
import ctypes

if sys.platform == 'win32':
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        # shcore is unavailable on older Windows; fall back to legacy API.
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass

import os
import argparse
from dotenv import load_dotenv

import config

# Load the app-managed .env (next to the exe / source) first, then also honor a
# .env in the current working directory. load_dotenv does not override values
# that are already set, so the first one wins.
load_dotenv(config.ENV_PATH)
load_dotenv()

from app.db.database import init_db, seed_data_if_needed
from app.ui.main_window import MainWindow


def _handle_startup_crash(exc: BaseException) -> None:
    """A launch that dies silently is the biggest funnel leak on desktop: the
    user sees nothing (frozen builds have no console) and just gives up. Count
    it anonymously (exception class + location only — never message text) and
    show a minimal dialog so the failure is at least visible and reportable."""
    try:
        from app import telemetry
        telemetry.track_error("startup", exc)
        telemetry.flush(timeout=3.0)
    except Exception:
        pass
    try:
        import tkinter as tk
        from tkinter import messagebox
        import traceback
        root = tk.Tk()
        root.withdraw()
        detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        messagebox.showerror(
            "MedVoiceTrainer could not start",
            "MedVoiceTrainer hit an error while starting up.\n\n"
            "Please report this so it can be fixed"
            + (f" (https://github.com/{config.GITHUB_REPO}/issues)" if config.GITHUB_REPO else "")
            + ":\n\n" + detail[-1200:],
        )
        root.destroy()
    except Exception:
        pass


def main():
    parser = argparse.ArgumentParser(description="MedVoiceTrainer")
    parser.add_argument("--dev", action="store_true", help="Enable mock/dev mode")
    args = parser.parse_args()

    dev_mode = args.dev

    try:
        init_db()
        seed_data_if_needed()

        # A report queued last run may still be waiting if the app closed (or
        # the network was down) before delivery finished — retry it now rather
        # than silently abandoning it (UI-13 / INF-06).
        try:
            from app.reporting import worker as _report_worker
            _report_worker.retry_pending_reports_async()
        except Exception:
            pass

        # Phase 0 — localization + anonymous telemetry. Both are best-effort and
        # must never block startup, so failures here are swallowed and the app
        # proceeds in English with telemetry disabled.
        from app.db.queries import get_setting, set_setting
        try:
            from app import i18n
            i18n.init_from_settings(get_setting)
        except Exception:
            pass
        try:
            from app import telemetry
            telemetry.init(get_setting, set_setting, dev_mode=dev_mode)
            telemetry.track("app_launch")
        except Exception:
            pass
        try:
            # Ledger LOG-22. Until this line runs, every provider call outside a
            # finished session announces itself into a no-op sink.
            from app.analysis import api_cost_recorder
            api_cost_recorder.install()
        except Exception:
            pass

        app = MainWindow(dev_mode=dev_mode)
    except Exception as exc:
        _handle_startup_crash(exc)
        raise
    app.run()


if __name__ == "__main__":
    main()
