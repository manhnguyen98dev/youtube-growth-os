"""Workspace <-> YouTube channel mapping (OAuth account + explicitly chosen channel)."""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import Conflict, NotFound
from app.integrations.youtube import YouTubeGateway
from app.models import AuthorizationStatus, ChannelAuthorization, YouTubeAccount
from app.services.scope import active_authorization, get_workspace


def connect_channel(session: Session, gw: YouTubeGateway, *, workspace_id: int,
                    account_subject: str, channel_id: str) -> ChannelAuthorization:
    """Bind a workspace to ONE channel the account is authorized for.

    The caller must name the channel explicitly; we never default to the account's
    first/primary channel, because one Google login can own several brand channels.
    """
    get_workspace(session, workspace_id)
    account = gw.get_account(account_subject)
    match = next((c for c in account.channels if c.channel_id == channel_id), None)
    if match is None:
        raise NotFound(f"Channel {channel_id} is not authorized for this account")

    if active_authorization(session, workspace_id) is not None:
        raise Conflict("Workspace already has an active channel. Disconnect it first.", code="workspace_already_connected")
    taken = session.scalar(select(ChannelAuthorization).where(
        ChannelAuthorization.youtube_channel_id == channel_id,
        ChannelAuthorization.status == AuthorizationStatus.active))
    if taken is not None:
        raise Conflict("This YouTube channel is already mapped to another workspace.", code="channel_already_mapped")

    provider = "mock" if gw.is_mock else "google"
    acct = session.scalar(select(YouTubeAccount).where(
        YouTubeAccount.provider == provider, YouTubeAccount.google_subject == account.subject))
    if acct is None:
        acct = YouTubeAccount(provider=provider, google_subject=account.subject, display_label=account.label,
                              is_mock=gw.is_mock,
                              token_ref=None if gw.is_mock else f"wincred:GrowthOS/youtube/{account.subject}")
        session.add(acct)
        session.flush()

    auth = ChannelAuthorization(
        workspace_id=workspace_id, youtube_account_id=acct.id, youtube_channel_id=match.channel_id,
        channel_title=match.title, scopes=list(account.scopes), is_mock=gw.is_mock,
        verified_at=datetime.now(UTC),
    )
    session.add(auth)
    session.commit()
    return auth


def disconnect_channel(session: Session, *, workspace_id: int) -> None:
    auth = active_authorization(session, workspace_id)
    if auth is None:
        raise NotFound("Workspace has no active channel")
    auth.status = AuthorizationStatus.revoked
    auth.revoked_at = datetime.now(UTC)
    session.commit()
