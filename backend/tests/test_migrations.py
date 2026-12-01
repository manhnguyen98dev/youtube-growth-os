from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect

from app import db as dbmod
from app.db import Base

EXPECTED = {"workspaces", "workspace_settings", "youtube_accounts", "channel_authorizations", "video_packages",
            "video_versions", "approval_requests", "approval_events", "publishing_jobs", "jobs", "app_settings",
            "alembic_version", "keyword_candidates", "keyword_sources", "keyword_search_audits", "keyword_search_results", "vidiq_keyword_metrics", "yt_channels", "channel_snapshots", "yt_videos", "video_snapshots", "discovery_runs",
            "discovery_queries", "competitor_watchlists", "competitors", "market_briefs", "audience_insights",
            "youtube_quota_ledger", "channel_plans", "content_ideas", "launch_checklist_items",
            "production_templates", "production_projects", "production_stages", "production_tasks",
            "production_assets", "production_qa_runs", "comment_runs", "comment_records", "comment_clusters", "reply_drafts",
            "own_video_metrics", "learning_insights"}


def test_upgrade_from_empty_creates_all_tables(db_url):
    assert EXPECTED <= set(inspect(dbmod.get_engine()).get_table_names())


def test_models_and_migrations_agree(db_url):
    with dbmod.get_engine().connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == [], diff


def test_every_channel_table_has_workspace_scope(db_url):
    insp = inspect(dbmod.get_engine())
    for t in ["workspace_settings", "channel_authorizations", "video_packages", "video_versions",
              "approval_requests", "approval_events", "publishing_jobs", "jobs", "discovery_runs",
              "discovery_queries", "competitor_watchlists", "competitors", "market_briefs", "audience_insights", "keyword_candidates", "keyword_sources",
              "keyword_search_audits", "keyword_search_results", "vidiq_keyword_metrics", "channel_plans", "content_ideas", "launch_checklist_items",
              "production_templates", "production_projects", "production_stages", "production_tasks",
              "production_assets", "production_qa_runs"]:
        assert "workspace_id" in {c["name"] for c in insp.get_columns(t)}, t


def test_downgrade_to_base_and_back(db_url):
    from alembic import command
    from alembic.config import Config
    from app.config import BACKEND_DIR
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.attributes["database_url"] = db_url
    dbmod.get_engine().dispose()
    command.downgrade(cfg, "base")
    assert set(inspect(dbmod.init_engine(db_url)).get_table_names()) <= {"alembic_version"}
    dbmod.get_engine().dispose()
    command.upgrade(cfg, "head")
    assert EXPECTED <= set(inspect(dbmod.init_engine(db_url)).get_table_names())
