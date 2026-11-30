"""Programmatic `alembic upgrade head` (used by tests, seed and the desktop launcher)."""
from __future__ import annotations

from alembic import command
from alembic.config import Config

from app.config import BACKEND_DIR


def upgrade(database_url: str | None = None) -> None:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    if database_url:
        cfg.attributes["database_url"] = database_url
    command.upgrade(cfg, "head")


if __name__ == "__main__":
    upgrade()
    print("Database is at head revision.")
