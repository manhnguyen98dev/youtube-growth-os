"""Desktop runtime entrypoint (Milestone 8). The Windows installer ships this as a PyInstaller sidecar
(`growth-os-backend.exe`) that the Tauri shell starts, supervises and stops.

- Data lives in the user's profile (%LOCALAPPDATA%\\YouTubeGrowthOS), never next to the program files.
- The shell passes a fresh random LOCAL_API_TOKEN on every start; no default token is accepted in desktop mode.
- The database is migrated to the latest schema before the API starts (a backup is taken first).
- Binds 127.0.0.1 only.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def bundle_dir() -> Path:
    """Folder holding alembic/ and alembic.ini: the PyInstaller temp dir when frozen, else backend/."""
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))


def default_data_dir() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "YouTubeGrowthOS"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "youtube-growth-os"


def prepare_env() -> Path:
    data = Path(os.environ.get("DATA_DIR") or default_data_dir())
    data.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("DATA_DIR", str(data))
    os.environ.setdefault("LOG_DIR", str(data / "logs"))
    os.environ.setdefault("DATABASE_URL", f"sqlite:///{(data / 'growth_os.db').as_posix()}")
    os.environ.setdefault("APP_ENV", "production")
    token = os.environ.get("LOCAL_API_TOKEN", "")
    if len(token) < 24 or token == "dev-local-token-change-me":
        raise SystemExit("LOCAL_API_TOKEN missing or too short: the desktop shell must pass a random token")
    return data


def migrate() -> None:
    from alembic import command
    from alembic.config import Config

    from app.config import get_settings
    from app.services import maintenance
    if maintenance.sqlite_path() and maintenance.sqlite_path().exists():
        maintenance.backup_now()            # keep a copy from before any schema change
    cfg = Config(str(bundle_dir() / "alembic.ini"))
    cfg.set_main_option("script_location", str(bundle_dir() / "alembic"))
    cfg.attributes["database_url"] = get_settings().database_url
    command.upgrade(cfg, "head")


def _ensure_streams(data: Path) -> None:
    """A windowed (no-console) Windows build has sys.stdout/stderr = None, which crashes uvicorn's logger."""
    if sys.stdout is None or sys.stderr is None:
        (data / "logs").mkdir(parents=True, exist_ok=True)
        f = open(data / "logs" / "backend-console.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stdout or f
        sys.stderr = sys.stderr or f


def _parent_alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return bool(ok) and code.value == 259            # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def watch_parent() -> None:
    """If the desktop shell disappears (crash, force-kill), stop too instead of lingering on the port."""
    pid = int(os.environ.get("GROWTH_OS_PARENT_PID") or 0)
    if not pid:
        return
    import threading
    import time

    def loop() -> None:
        while True:
            time.sleep(3)
            if not _parent_alive(pid):
                os._exit(0)
    threading.Thread(target=loop, name="parent-watch", daemon=True).start()


def main() -> None:
    data = prepare_env()
    _ensure_streams(data)
    from app.config import get_settings
    get_settings.cache_clear()
    migrate()
    watch_parent()
    import uvicorn

    from app.main import app
    s = get_settings()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=s.api_port, log_level="warning", access_log=False))
    app.state.server = server            # lets POST /api/system/shutdown stop it gracefully
    server.run()


if __name__ == "__main__":
    main()
