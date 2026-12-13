from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.security import generate_uuidv7
from app.domain.enums import (
    ApprovalStatus,
    BoardNoteKind,
    CodingTaskStatus,
    CodingTestStatus,
    ConversationChatMode,
    ConversationType,
    JobStatus,
    MemoryEntrySource,
    MemoryEntryStatus,
    MessageSenderType,
    MessageType,
    ParticipantType,
    PermissionPolicy,
    RiskLevel,
    RunStatus,
    RunTriggerType,
    TaskPriority,
    TaskStatus,
    TaskType,
    ToolExecutionStatus,
)
from app.infrastructure.db.base import Base, TimestampMixin, utcnow


class User(Base, TimestampMixin):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_owner: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Project(Base, TimestampMixin):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    owner_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)
    turn_director_provider_connection_id: Mapped[str | None] = mapped_column(
        String(36), nullable=True
    )
    turn_director_model_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    response_style: Mapped[str] = mapped_column(
        String(32), default="warm", server_default="warm", nullable=False
    )
    git_repo_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    git_default_branch: Mapped[str] = mapped_column(
        String(120), default="main", server_default="main", nullable=False
    )
    git_local_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    git_credential_id: Mapped[str | None] = mapped_column(String(36), nullable=True)


class SecretCredential(Base, TimestampMixin):
    __tablename__ = "secret_credentials"
    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_secret_project_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(64), default="api_key", nullable=False)
    encrypted_value: Mapped[str] = mapped_column(Text, nullable=False)


class ProviderConnection(Base, TimestampMixin):
    __tablename__ = "provider_connections"
    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_provider_project_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    provider_type: Mapped[str] = mapped_column(
        String(64), default="openai_compatible", nullable=False
    )
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    credential_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("secret_credentials.id", ondelete="SET NULL"), nullable=True
    )
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class AgentProfile(Base, TimestampMixin):
    __tablename__ = "agent_profiles"
    __table_args__ = (UniqueConstraint("project_id", "slug", name="uq_agent_project_slug"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    avatar_color: Mapped[str] = mapped_column(String(32), default="#38bdf8", nullable=False)
    system_instructions: Mapped[str] = mapped_column(Text, default="", nullable=False)
    provider_connection_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("provider_connections.id", ondelete="SET NULL"), nullable=True
    )
    model_id: Mapped[str] = mapped_column(String(160), default="mock-default", nullable=False)
    talker_model_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    daily_token_budget: Mapped[int | None] = mapped_column(Integer, nullable=True)
    context_window_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_steps: Mapped[int] = mapped_column(Integer, default=16, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    queue_paused: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class AgentMemoryEntry(Base, TimestampMixin):
    __tablename__ = "agent_memory_entries"
    __table_args__ = (UniqueConstraint("agent_id", "key", name="uq_agent_memory_key"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    agent_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    key: Mapped[str] = mapped_column(String(120), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), default=MemoryEntryStatus.APPROVED.value, nullable=False
    )
    source: Mapped[str] = mapped_column(
        String(32), default=MemoryEntrySource.MANUAL.value, nullable=False
    )
    proposed_by_run_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True
    )
    embedding_json: Mapped[list[float] | None] = mapped_column(JSON, nullable=True)


class Conversation(Base, TimestampMixin):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    type: Mapped[str] = mapped_column(
        String(16), default=ConversationType.DIRECT.value, nullable=False
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    instructions: Mapped[str] = mapped_column(Text, default="", nullable=False)
    chat_mode: Mapped[str] = mapped_column(
        String(24), default=ConversationChatMode.NATURAL.value, nullable=False
    )
    coordinator_agent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agent_profiles.id", ondelete="SET NULL"), nullable=True
    )
    allow_agent_to_agent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    max_agent_hops: Mapped[int] = mapped_column(Integer, default=6, nullable=False)
    summary_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_through_message_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    summary_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    summary_through_sequence: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class ConversationMemory(Base, TimestampMixin):
    __tablename__ = "conversation_memories"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    author_type: Mapped[str] = mapped_column(String(16), default="agent", nullable=False)
    author_id: Mapped[str | None] = mapped_column(String(36), nullable=True)


class ConversationAgentCursor(Base):
    __tablename__ = "conversation_agent_cursors"

    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True
    )
    agent_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_profiles.id", ondelete="CASCADE"), primary_key=True
    )
    delivered_through_sequence: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    delivered_summary_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    delivered_facts_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    delivered_memories_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class ConversationParticipant(Base):
    __tablename__ = "conversation_participants"
    __table_args__ = (
        UniqueConstraint(
            "conversation_id",
            "participant_type",
            "participant_id",
            name="uq_conv_participant",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    participant_type: Mapped[str] = mapped_column(
        String(16), default=ParticipantType.AGENT.value, nullable=False
    )
    participant_id: Mapped[str] = mapped_column(String(36), nullable=False)
    modality: Mapped[str] = mapped_column(String(16), default="text", nullable=False)
    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (Index("ix_messages_conversation_seq", "conversation_id", "sequence"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sequence: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reply_to_message_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("messages.id", ondelete="SET NULL"), nullable=True
    )
    sender_type: Mapped[str] = mapped_column(
        String(16), default=MessageSenderType.USER.value, nullable=False
    )
    sender_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    message_type: Mapped[str] = mapped_column(
        String(32), default=MessageType.CHAT.value, nullable=False
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )


class AgentRun(Base, TimestampMixin):
    __tablename__ = "agent_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    conversation_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    parent_run_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    correlation_id: Mapped[str] = mapped_column(
        String(36), default=generate_uuidv7, nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(
        String(32), default=RunStatus.QUEUED.value, nullable=False, index=True
    )
    trigger_type: Mapped[str] = mapped_column(
        String(32), default=RunTriggerType.USER_MESSAGE.value, nullable=False
    )
    depth: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    step_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    input_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    checkpoint_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    result_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cached_input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reasoning_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    ttft_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    provider_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    cancel_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ExecutionEvent(Base):
    __tablename__ = "execution_events"
    __table_args__ = (Index("ix_events_project_id_seq", "project_id", "id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )


class ToolPermission(Base, TimestampMixin):
    __tablename__ = "tool_permissions"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "agent_id",
            "tool_name",
            "action_name",
            name="uq_tool_permission_scope",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tool_name: Mapped[str] = mapped_column(String(120), nullable=False)
    action_name: Mapped[str] = mapped_column(String(120), nullable=False)
    policy: Mapped[str] = mapped_column(
        String(32), default=PermissionPolicy.DENY.value, nullable=False
    )
    constraints_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class ToolExecution(Base, TimestampMixin):
    __tablename__ = "tool_executions"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_tool_execution_idempotency"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_profiles.id", ondelete="CASCADE"), nullable=False
    )
    tool_name: Mapped[str] = mapped_column(String(120), nullable=False)
    action_name: Mapped[str] = mapped_column(String(120), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    risk_level: Mapped[str] = mapped_column(String(16), default=RiskLevel.LOW.value, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), default=ToolExecutionStatus.RUNNING.value, nullable=False
    )
    redacted_args_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    result_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Approval(Base, TimestampMixin):
    __tablename__ = "approvals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tool_execution_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tool_executions.id", ondelete="CASCADE"), nullable=False
    )
    agent_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_profiles.id", ondelete="CASCADE"), nullable=False
    )
    tool_name: Mapped[str] = mapped_column(String(120), nullable=False)
    action_name: Mapped[str] = mapped_column(String(120), nullable=False)
    risk_level: Mapped[str] = mapped_column(
        String(16), default=RiskLevel.HIGH.value, nullable=False
    )
    args_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    redacted_args_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), default=ApprovalStatus.PENDING.value, nullable=False, index=True
    )
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class JobQueueItem(Base, TimestampMixin):
    __tablename__ = "job_queue"
    __table_args__ = (Index("ix_job_queue_status_run_after", "status", "run_after"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    job_type: Mapped[str] = mapped_column(String(64), nullable=False)
    agent_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    priority: Mapped[int] = mapped_column(Integer, default=100, nullable=False, index=True)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default=JobStatus.PENDING.value, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    worker_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    run_after: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint("scope", "idempotency_key", name="uq_idempotency_scope_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    scope: Mapped[str] = mapped_column(String(120), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    response_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class Task(Base, TimestampMixin):
    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    task_type: Mapped[str] = mapped_column(
        String(32), default=TaskType.NORMAL.value, nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(32), default=TaskStatus.PENDING.value, nullable=False, index=True
    )
    priority: Mapped[str] = mapped_column(
        String(16), default=TaskPriority.MEDIUM.value, nullable=False
    )
    assigned_agent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agent_profiles.id", ondelete="SET NULL"), nullable=True
    )
    run_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    conversation_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True
    )
    created_by_type: Mapped[str] = mapped_column(String(16), default="user", nullable=False)
    created_by_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    requires_human: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    question_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    human_response: Mapped[str | None] = mapped_column(Text, nullable=True)
    responded_by_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BoardNote(Base, TimestampMixin):
    __tablename__ = "board_notes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(
        String(24), default=BoardNoteKind.PROGRESS.value, nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    author_type: Mapped[str] = mapped_column(String(16), default="user", nullable=False)
    author_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    run_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True
    )
    task_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True
    )
    conversation_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True
    )


class McpServerConfig(Base, TimestampMixin):
    __tablename__ = "mcp_server_configs"
    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_mcp_project_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    transport: Mapped[str] = mapped_column(String(32), default="streamable_http", nullable=False)
    url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    command: Mapped[str | None] = mapped_column(String(255), nullable=True)
    args_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    env_json: Mapped[dict[str, str]] = mapped_column(JSON, default=dict, nullable=False)
    env_secret_refs_json: Mapped[dict[str, str]] = mapped_column(JSON, default=dict, nullable=False)
    credential_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("secret_credentials.id", ondelete="SET NULL"), nullable=True
    )
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class VoiceSession(Base, TimestampMixin):
    __tablename__ = "voice_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    room_name: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="active", nullable=False, index=True)
    participant_agent_ids_json: Mapped[list[str]] = mapped_column(
        JSON, default=list, nullable=False
    )
    active_speaker_agent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agent_profiles.id", ondelete="SET NULL"), nullable=True
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Routine(Base, TimestampMixin):
    __tablename__ = "routines"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    conversation_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    instruction: Mapped[str] = mapped_column(Text, nullable=False)
    schedule_type: Mapped[str] = mapped_column(String(24), default="interval", nullable=False)
    interval_minutes: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    cron_expression: Mapped[str | None] = mapped_column(String(120), nullable=True)
    timezone: Mapped[str] = mapped_column(String(64), default="UTC", nullable=False)
    run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    disable_after_run: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    fast_mode: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    max_consecutive_failures: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_run_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    webhook_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    webhook_token_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)


class RoutineExecution(Base):
    __tablename__ = "routine_executions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    routine_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("routines.id", ondelete="CASCADE"), nullable=False, index=True
    )
    run_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(32), default="queued", nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class GlobalRoutine(Base, TimestampMixin):
    __tablename__ = "global_routines"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    owner_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    instruction: Mapped[str] = mapped_column(Text, nullable=False)
    schedule_type: Mapped[str] = mapped_column(String(24), default="interval", nullable=False)
    interval_minutes: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    cron_expression: Mapped[str | None] = mapped_column(String(120), nullable=True)
    timezone: Mapped[str] = mapped_column(String(64), default="UTC", nullable=False)
    max_consecutive_failures: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    fast_mode: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class AgentWorktree(Base, TimestampMixin):
    __tablename__ = "agent_worktrees"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    conversation_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True
    )
    run_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True
    )
    branch_name: Mapped[str] = mapped_column(String(160), nullable=False)
    worktree_path: Mapped[str] = mapped_column(String(512), nullable=False)
    base_branch: Mapped[str] = mapped_column(String(120), default="main", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False, index=True)
    change_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    diff_stat: Mapped[str | None] = mapped_column(Text, nullable=True)
    files_changed_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)


class HandoffRule(Base, TimestampMixin):
    __tablename__ = "handoff_rules"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    conversation_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    source_agent_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    target_agent_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_profiles.id", ondelete="CASCADE"), nullable=False
    )
    condition_type: Mapped[str] = mapped_column(String(32), default="always", nullable=False)
    condition_value: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    prompt_template: Mapped[str] = mapped_column(Text, default="", nullable=False)
    requires_approval: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    priority: Mapped[int] = mapped_column(Integer, default=100, nullable=False)


class PushDeviceToken(Base, TimestampMixin):
    __tablename__ = "push_device_tokens"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token: Mapped[str] = mapped_column(String(256), unique=True, nullable=False)
    platform: Mapped[str] = mapped_column(String(32), default="expo", nullable=False)
    device_name: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class ProviderSession(Base, TimestampMixin):
    """Sesión persistente nativa de un CLI (ej. opencode_cli) por (sala, agente)."""

    __tablename__ = "provider_sessions"
    __table_args__ = (
        UniqueConstraint(
            "conversation_id",
            "agent_id",
            "provider_type",
            name="uq_provider_session_conv_agent_provider",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider_type: Mapped[str] = mapped_column(String(64), default="opencode_cli", nullable=False)
    external_session_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    through_sequence: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    model_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    workspace_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)


class SkillPack(Base, TimestampMixin):
    """Skill modular en formato Markdown reutilizable por proyecto o globalmente."""

    __tablename__ = "skill_packs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True
    )
    slug: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), default="custom", nullable=False)
    source_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    content_md: Mapped[str] = mapped_column(Text, default="", nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class AgentSkillLink(Base, TimestampMixin):
    """Vinculación entre un agente y un SkillPack con modo de carga (`always` / `on_demand`)."""

    __tablename__ = "agent_skills"
    __table_args__ = (UniqueConstraint("agent_id", "skill_id", name="uq_agent_skill_link"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    agent_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    skill_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("skill_packs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    load_mode: Mapped[str] = mapped_column(String(24), default="on_demand", nullable=False)


class AgentEpisodicNote(Base, TimestampMixin):
    """Nota episódica diaria consolidada por agente (`YYYY-MM-DD`)."""

    __tablename__ = "agent_episodic_notes"
    __table_args__ = (UniqueConstraint("agent_id", "date_key", name="uq_agent_episodic_date"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    date_key: Mapped[str] = mapped_column(String(10), nullable=False)
    summary_md: Mapped[str] = mapped_column(Text, default="", nullable=False)
    source_run_ids_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    embedding_json: Mapped[list[float] | None] = mapped_column(JSON, nullable=True)


class Workflow(Base, TimestampMixin):
    """Flujo de trabajo visual basado en nodos sobre lienzo."""

    __tablename__ = "workflows"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    template_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    graph_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    next_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    webhook_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    webhook_token_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)


class WorkflowRun(Base, TimestampMixin):
    """Ejecución de un flujo completo o de un nodo individual."""

    __tablename__ = "workflow_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    workflow_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(32), default="queued", nullable=False, index=True)
    trigger_mode: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)
    target_node_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    graph_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    context_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkflowNodeRun(Base, TimestampMixin):
    """Traza por nodo dentro de un `WorkflowRun`."""

    __tablename__ = "workflow_node_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    workflow_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    node_id: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    node_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    agent_run_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True
    )
    approval_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("approvals.id", ondelete="SET NULL"), nullable=True
    )
    input_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    output_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class LibraryDocument(Base, TimestampMixin):
    """Documento indexado en la Biblioteca del proyecto para búsqueda híbrida."""

    __tablename__ = "library_documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), default="upload", nullable=False)
    file_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    mime_type: Mapped[str] = mapped_column(String(120), default="text/plain", nullable=False)
    byte_size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="indexed", nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class LibraryChunk(Base, TimestampMixin):
    """Fragmento de un documento de Biblioteca con embedding opcional para RAG híbrido."""

    __tablename__ = "library_chunks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    document_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("library_documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    token_estimate: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    embedding_json: Mapped[list[float] | None] = mapped_column(JSON, nullable=True)


class ChannelBridgeConfig(Base, TimestampMixin):
    """Configuración del puente bidireccional con Telegram o Discord."""

    __tablename__ = "channel_bridge_configs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    platform: Mapped[str] = mapped_column(String(24), unique=True, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    bot_token_credential_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("secret_credentials.id", ondelete="SET NULL"), nullable=True
    )
    allowed_external_user_ids_json: Mapped[list[str]] = mapped_column(
        JSON, default=list, nullable=False
    )
    default_project_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True
    )
    default_conversation_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True
    )
    notify_approvals: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class ChannelBinding(Base, TimestampMixin):
    """Mapeo explícito entre un chat/canal externo y una sala del proyecto."""

    __tablename__ = "channel_bindings"
    __table_args__ = (
        UniqueConstraint(
            "platform", "external_chat_id", name="uq_channel_binding_platform_chat"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    bridge_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("channel_bridge_configs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    platform: Mapped[str] = mapped_column(String(24), nullable=False)
    external_chat_id: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    external_label: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )


class CoderRepoConfig(Base, TimestampMixin):
    """Preferencias por repositorio local dentro de un proyecto para Modo Coder."""

    __tablename__ = "coder_repo_configs"
    __table_args__ = (
        UniqueConstraint("project_id", "repo_rel_path", name="uq_coder_repo_project_path"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    repo_rel_path: Mapped[str] = mapped_column(String(512), nullable=False)
    default_base_branch: Mapped[str] = mapped_column(
        String(120), default="main", server_default="main", nullable=False
    )
    test_command: Mapped[str | None] = mapped_column(String(512), nullable=True)
    setup_command: Mapped[str | None] = mapped_column(String(512), nullable=True)
    copy_untracked_globs_json: Mapped[list[str]] = mapped_column(
        JSON, default=lambda: [".env", ".env.local"], nullable=False
    )
    auto_bootstrap: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class CodingTask(Base, TimestampMixin):
    """Tarea de código aislada en su propio clon sandbox para Modo Coder."""

    __tablename__ = "coding_tasks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    initial_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    repo_name: Mapped[str] = mapped_column(String(160), nullable=False)
    repo_rel_path: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    base_branch: Mapped[str] = mapped_column(String(120), default="main", nullable=False)
    base_commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    branch_name: Mapped[str] = mapped_column(String(160), nullable=False)
    sandbox_path: Mapped[str] = mapped_column(String(512), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), default=CodingTaskStatus.PREPARING.value, nullable=False, index=True
    )
    current_agent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agent_profiles.id", ondelete="SET NULL"), nullable=True, index=True
    )
    active_run_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True
    )
    provider_connection_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("provider_connections.id", ondelete="SET NULL"), nullable=True
    )
    model_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    reasoning_effort: Mapped[str | None] = mapped_column(String(32), nullable=True)
    test_command: Mapped[str | None] = mapped_column(String(512), nullable=True)
    last_test_status: Mapped[str] = mapped_column(
        String(24), default=CodingTestStatus.NONE.value, nullable=False
    )
    last_test_output: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_test_duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    diff_stat: Mapped[str | None] = mapped_column(Text, nullable=True)
    files_changed_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    change_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_branch_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    bootstrap_log: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class CodingTaskTurn(Base, TimestampMixin):
    """Turno de ejecución dentro de una CodingTask (inicial, redirección, posta o ajuste)."""

    __tablename__ = "coding_task_turns"
    __table_args__ = (
        UniqueConstraint("task_id", "turn_index", name="uq_coding_task_turn_index"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuidv7)
    task_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("coding_tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    turn_index: Mapped[int] = mapped_column(Integer, nullable=False)
    agent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agent_profiles.id", ondelete="SET NULL"), nullable=True, index=True
    )
    run_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    kind: Mapped[str] = mapped_column(String(24), default="initial", nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    model_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    reasoning_effort: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="queued", nullable=False)
    summary_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    steps_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
