"""SQLAlchemy models. Every workspace-owned table carries workspace_id (ADR-0002)."""

import os
import time
import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, deferred, mapped_column

from ovas_api.db import Base


def uuid7() -> uuid.UUID:
    """Time-ordered UUID (RFC 9562 v7): 48-bit Unix ms timestamp, then random bits."""
    ms = time.time_ns() // 1_000_000
    raw = bytearray(ms.to_bytes(6, "big") + os.urandom(10))
    raw[6] = (raw[6] & 0x0F) | 0x70
    raw[8] = (raw[8] & 0x3F) | 0x80
    return uuid.UUID(bytes=bytes(raw))


class IdMixin:
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Workspace(IdMixin, Base):
    __tablename__ = "workspaces"
    name: Mapped[str] = mapped_column(String(200))
    open_signup: Mapped[bool] = mapped_column(Boolean, default=True)
    # Voice FR-7: days a session recording survives before retention expires it.
    recording_retention_days: Mapped[int] = mapped_column(Integer, default=30)


class User(IdMixin, Base):
    __tablename__ = "users"
    email: Mapped[str] = mapped_column(String(320), unique=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    display_name: Mapped[str] = mapped_column(String(200), default="")


class Membership(IdMixin, Base):
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("workspace_id", "user_id"),)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(20))  # "owner" | "member"


class UserSession(IdMixin, Base):
    """A signed-in browser. The cookie holds a random token; only its SHA-256 is stored."""

    __tablename__ = "user_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LoginFailure(IdMixin, Base):
    """One row per failed sign-in, keyed by `email:<addr>` and `ip:<addr>` (MVP FR-3)."""

    __tablename__ = "login_failures"
    __table_args__ = (Index("ix_login_failures_key_created", "key", "created_at"),)
    key: Mapped[str] = mapped_column(String(400))


class Agent(IdMixin, Base):
    """An agent and its single editable draft (product FR-4). Versions: agent_versions."""

    __tablename__ = "agents"
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    draft: Mapped[dict] = mapped_column(JSONB)
    draft_revision: Mapped[int] = mapped_column(Integer, default=1)
    live_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AgentVersion(IdMixin, Base):
    """An immutable published snapshot of a draft (MVP FR-11). A trigger rejects updates."""

    __tablename__ = "agent_versions"
    __table_args__ = (UniqueConstraint("agent_id", "number"),)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"))
    number: Mapped[int] = mapped_column(Integer)
    message: Mapped[str] = mapped_column(Text)
    author_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    spec: Mapped[dict] = mapped_column(JSONB)
    # Copies of the workspace tools this version uses, by tool id (spec/tools FR-12).
    tool_snapshot: Mapped[dict] = mapped_column(JSONB, default=dict)


class LlmProvider(IdMixin, Base):
    """The workspace's OpenAI-compatible LLM endpoint (MVP FR-21). One per workspace."""

    __tablename__ = "llm_providers"
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), unique=True
    )
    base_url: Mapped[str] = mapped_column(String(500))
    default_model: Mapped[str] = mapped_column(String(200))
    reasoning_effort: Mapped[str | None] = mapped_column(String(20), nullable=True)
    api_key_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)


class Session(IdMixin, Base):
    """One conversation with an agent, and the exact spec it ran (MVP FR-20)."""

    __tablename__ = "sessions"
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), index=True
    )
    version_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    draft_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    mode: Mapped[str] = mapped_column(String(10), default="text")
    channel: Mapped[str] = mapped_column(String(20), default="console")
    end_user_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    spec: Mapped[dict] = mapped_column(JSONB)
    # The tool definitions this session runs with, by tool id (draft: copied at start).
    tools: Mapped[dict] = mapped_column(JSONB, default=dict)
    variables: Mapped[dict] = mapped_column(JSONB, default=dict)
    usage: Mapped[dict] = mapped_column(JSONB, default=dict)
    outcome: Mapped[str | None] = mapped_column(String(100), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SessionEvent(IdMixin, Base):
    __tablename__ = "session_events"
    __table_args__ = (UniqueConstraint("session_id", "seq"),)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column(Integer)
    type: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict] = mapped_column(JSONB)


class Recording(IdMixin, Base):
    """The server-side WAV of one voice session, user+agent mixed (voice FR-7).

    ``path`` is relative to ``settings.recordings_dir`` (volume-relative, spec
    §7); ``expires_at`` is derived from the workspace retention setting at
    upload. Deleting the session deletes the row through the FK cascade, and
    the session route removes the file at the same moment (AC-8).
    """

    __tablename__ = "recordings"
    __table_args__ = (Index("ix_recordings_expires_at", "expires_at"),)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE"), index=True
    )
    format: Mapped[str] = mapped_column(String(10), default="wav")
    byte_size: Mapped[int] = mapped_column("bytes", BigInteger)
    path: Mapped[str] = mapped_column(String(500))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


EMBEDDING_DIM = 384


class KnowledgeSource(IdMixin, Base):
    """An uploaded document in the workspace knowledge base (MVP FR-15)."""

    __tablename__ = "knowledge_sources"
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(300))
    mime: Mapped[str] = mapped_column(String(100))
    byte_size: Mapped[int] = mapped_column("bytes", BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    # pending -> indexing -> ready | failed
    status: Mapped[str] = mapped_column(String(20), default="pending")
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    content: Mapped[bytes] = deferred(mapped_column(LargeBinary))


class KnowledgeChunk(IdMixin, Base):
    __tablename__ = "knowledge_chunks"
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_sources.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))


class Job(IdMixin, Base):
    """Background work run by the API's in-process worker (indexing, later memory extraction)."""

    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_status_created", "status", "created_at"),)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(50))
    payload: Mapped[dict] = mapped_column(JSONB)
    # pending -> running -> done | failed
    status: Mapped[str] = mapped_column(String(20), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Memory(IdMixin, Base):
    """A durable fact about one end user of one agent (MVP FR-16)."""

    __tablename__ = "memories"
    __table_args__ = (Index("ix_memories_agent_user", "agent_id", "end_user_id"),)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"))
    end_user_id: Mapped[str] = mapped_column(String(200))
    fact: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sessions.id", ondelete="SET NULL"), nullable=True
    )


class Secret(IdMixin, Base):
    """A write-only value tools reference as {{secrets.NAME}} (spec/tools FR-1, ADR-0019)."""

    __tablename__ = "secrets"
    __table_args__ = (UniqueConstraint("workspace_id", "name"),)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(64))
    value_encrypted: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Tool(IdMixin, Base):
    """A workspace tool; `definition` is an ovas_core.tools.WebhookTool (spec/tools FR-2)."""

    __tablename__ = "tools"
    __table_args__ = (UniqueConstraint("workspace_id", "name"),)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(64))
    definition: Mapped[dict] = mapped_column(JSONB)
    sample: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    template: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AssistantThread(IdMixin, Base):
    """One user's conversation with the builder assistant about one agent (assistant FR-10)."""

    __tablename__ = "assistant_threads"
    __table_args__ = (UniqueConstraint("agent_id", "user_id"),)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # interviewing -> planned -> editing (spec/builder-assistant FR-2, FR-3)
    state: Mapped[str] = mapped_column(String(20), default="editing")
    messages: Mapped[list] = mapped_column(JSONB, default=list)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AssistantProposal(IdMixin, Base):
    """A set of graph operations and the draft they produce, awaiting review (ADR-0021)."""

    __tablename__ = "assistant_proposals"
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    thread_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("assistant_threads.id", ondelete="CASCADE"), index=True
    )
    base_revision: Mapped[int] = mapped_column(Integer)
    ops: Mapped[list] = mapped_column(JSONB)
    spec: Mapped[dict] = mapped_column(JSONB)
    issues: Mapped[list] = mapped_column(JSONB, default=list)
    summary: Mapped[list] = mapped_column(JSONB, default=list)
    drafted_tools: Mapped[list] = mapped_column(JSONB, default=list)
    # open -> accepted | rejected | stale
    status: Mapped[str] = mapped_column(String(20), default="open")
    accepted_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)


class OAuthApp(IdMixin, Base):
    """A workspace's own OAuth client for one provider (spec/integrations FR-1, ADR-0022)."""

    __tablename__ = "oauth_apps"
    __table_args__ = (UniqueConstraint("workspace_id", "provider"),)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(20))  # ovas_core.tools.ConnectionProvider
    client_id: Mapped[str] = mapped_column(String(500))
    # AES-GCM (ovas_api.crypto); write-only, serialised as {"set": true|false}.
    client_secret_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Connection(IdMixin, Base):
    """The workspace's signed-in account at a provider; tokens never leave the API (FR-2, FR-3)."""

    __tablename__ = "connections"
    __table_args__ = (UniqueConstraint("workspace_id", "provider"),)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(20))
    account: Mapped[str] = mapped_column(String(320), default="")
    scopes: Mapped[list] = mapped_column(JSONB, default=list)
    # AES-GCM (ovas_api.crypto).
    access_token_encrypted: Mapped[str] = mapped_column(Text)
    refresh_token_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    # None: the access token does not expire.
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # connected | needs_reconnect
    status: Mapped[str] = mapped_column(String(20), default="connected")
    connected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class OAuthState(IdMixin, Base):
    """A sign-in in progress: the signed `state` carries `nonce`; deleted when used (NFR-1)."""

    __tablename__ = "oauth_states"
    nonce: Mapped[str] = mapped_column(String(64), unique=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column(String(20))
    # PKCE code verifier, AES-GCM encrypted; None for providers without PKCE (Notion).
    verifier_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Scenario(IdMixin, Base):
    """A scripted caller behaviour a test run drives one agent through (voice/evals)."""

    __tablename__ = "scenarios"
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    # text | voice
    mode: Mapped[str] = mapped_column(String(10), default="text")
    caller: Mapped[dict] = mapped_column(JSONB)
    checks: Mapped[list] = mapped_column(JSONB, default=list)
    audio_presets: Mapped[list] = mapped_column(JSONB, default=list)
    caller_voice_id: Mapped[str | None] = mapped_column(String(100), nullable=True)


class EvalRun(IdMixin, Base):
    """One execution of a set of scenarios against one agent version or draft."""

    __tablename__ = "eval_runs"
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), index=True
    )
    version_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    draft_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    scenario_ids: Mapped[list] = mapped_column(JSONB)
    repeats: Mapped[int] = mapped_column(Integer)
    # queued | running | done | cancelled | failed
    status: Mapped[str] = mapped_column(String(12), default="queued")
    started_by: Mapped[str] = mapped_column(String(200), default="")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class EvalResult(IdMixin, Base):
    """One repeat of one scenario inside one run (voice/evals)."""

    __tablename__ = "eval_results"
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    eval_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("eval_runs.id", ondelete="CASCADE"), index=True
    )
    scenario_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("scenarios.id", ondelete="CASCADE"), index=True
    )
    repeat: Mapped[int] = mapped_column(Integer)
    preset: Mapped[str | None] = mapped_column(String(20), nullable=True)
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sessions.id", ondelete="SET NULL"), nullable=True
    )
    # passed | failed | errored
    status: Mapped[str] = mapped_column(String(10), default="passed")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    checks: Mapped[list] = mapped_column(JSONB, default=list)
    heard: Mapped[list | None] = mapped_column(JSONB, nullable=True)
