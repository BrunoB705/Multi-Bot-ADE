from __future__ import annotations

from enum import StrEnum


class AgentObservableStatus(StrEnum):
    IDLE = "idle"
    THINKING = "thinking"
    WORKING = "working"
    WAITING_FOR_INPUT = "waiting_for_input"
    AWAITING_APPROVAL = "awaiting_approval"
    IN_CALL = "in_call"
    FAILED = "failed"
    DISABLED = "disabled"


class ConversationType(StrEnum):
    DIRECT = "direct"
    GROUP = "group"


class ConversationChatMode(StrEnum):
    NATURAL = "natural"
    GUIDED_DEBATE = "guided_debate"


class ProjectResponseStyle(StrEnum):
    WARM = "warm"
    DIRECT = "direct"
    DETAILED = "detailed"


class WorktreeStatus(StrEnum):
    ACTIVE = "active"
    MERGED = "merged"
    DISCARDED = "discarded"


class HandoffConditionType(StrEnum):
    ALWAYS = "always"
    KEYWORD_MATCH = "keyword_match"
    APPROVED = "approved"
    ON_CHANGES = "on_changes"


class ParticipantType(StrEnum):
    USER = "user"
    AGENT = "agent"


class MessageSenderType(StrEnum):
    USER = "user"
    AGENT = "agent"
    SYSTEM = "system"


class MessageType(StrEnum):
    CHAT = "chat"
    PROGRESS_ACK = "progress_ack"
    RESULT = "result"
    ERROR = "error"


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    AWAITING_INPUT = "awaiting_input"
    AWAITING_SUBRUN = "awaiting_subrun"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class RunTriggerType(StrEnum):
    USER_MESSAGE = "user_message"
    MENTION = "mention"
    ENTRY_ROUTER = "entry_router"
    AGENT_REPLY = "agent_reply"
    AGENT_MENTION = "agent_mention"
    AGENT_DIRECTOR = "agent_director"
    DELEGATION = "delegation"
    MANUAL_TASK = "manual_task"
    SCHEDULED_ROUTINE = "scheduled_routine"
    WORKFLOW_NODE = "workflow_node"


class WorkflowRunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class WorkflowNodeRunStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class PermissionPolicy(StrEnum):
    DENY = "deny"
    ALLOW_AUTO = "allow_auto"
    REQUIRE_APPROVAL = "require_approval"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


class ToolExecutionStatus(StrEnum):
    PENDING_APPROVAL = "pending_approval"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    PERMISSION_DENIED = "permission_denied"
    REJECTED = "rejected"


class JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    DEAD = "dead"


class TaskType(StrEnum):
    NORMAL = "normal"
    HUMAN_INPUT_REQUEST = "human_input_request"
    APPROVAL_LINK = "approval_link"


class TaskStatus(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    AWAITING_INPUT = "awaiting_input"
    AWAITING_APPROVAL = "awaiting_approval"
    DONE = "done"
    BLOCKED = "blocked"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TaskPriority(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"


class BoardNoteKind(StrEnum):
    FINDING = "finding"
    DECISION = "decision"
    BLOCKER = "blocker"
    PROGRESS = "progress"


class MemoryEntryStatus(StrEnum):
    APPROVED = "approved"
    PENDING = "pending"


class MemoryEntrySource(StrEnum):
    MANUAL = "manual"
    AGENT_PROPOSAL = "agent_proposal"


class CodingTaskStatus(StrEnum):
    PREPARING = "preparing"
    QUEUED = "queued"
    RUNNING = "running"
    READY_FOR_REVIEW = "ready_for_review"
    IN_QA = "in_qa"
    BRANCH_PUBLISHED = "branch_published"
    FAILED = "failed"
    DISCARDED = "discarded"


class CodingTestStatus(StrEnum):
    NONE = "none"
    RUNNING = "running"
    PASSED = "passed"
    FAILED = "failed"


VALID_RUN_TRANSITIONS: dict[RunStatus, set[RunStatus]] = {
    RunStatus.QUEUED: {RunStatus.RUNNING, RunStatus.CANCELLED},
    RunStatus.RUNNING: {
        RunStatus.AWAITING_APPROVAL,
        RunStatus.AWAITING_INPUT,
        RunStatus.AWAITING_SUBRUN,
        RunStatus.COMPLETED,
        RunStatus.FAILED,
        RunStatus.CANCELLED,
    },
    RunStatus.AWAITING_APPROVAL: {
        RunStatus.QUEUED,
        RunStatus.RUNNING,
        RunStatus.CANCELLED,
        RunStatus.FAILED,
    },
    RunStatus.AWAITING_INPUT: {RunStatus.QUEUED, RunStatus.CANCELLED, RunStatus.FAILED},
    RunStatus.AWAITING_SUBRUN: {RunStatus.QUEUED, RunStatus.CANCELLED, RunStatus.FAILED},
    RunStatus.COMPLETED: set(),
    RunStatus.FAILED: set(),
    RunStatus.CANCELLED: set(),
}


def can_transition_run(current: RunStatus, target: RunStatus) -> bool:
    return target in VALID_RUN_TRANSITIONS.get(current, set())


def derive_agent_status(
    *,
    is_enabled: bool,
    active_run_statuses: list[RunStatus],
    last_run_failed: bool = False,
    in_call: bool = False,
) -> AgentObservableStatus:
    """Deriva de forma determinista el estado visible de un agente."""
    if not is_enabled:
        return AgentObservableStatus.DISABLED
    if in_call:
        return AgentObservableStatus.IN_CALL
    if RunStatus.AWAITING_APPROVAL in active_run_statuses:
        return AgentObservableStatus.AWAITING_APPROVAL
    if RunStatus.AWAITING_INPUT in active_run_statuses:
        return AgentObservableStatus.WAITING_FOR_INPUT
    if RunStatus.RUNNING in active_run_statuses or RunStatus.AWAITING_SUBRUN in active_run_statuses:
        return AgentObservableStatus.WORKING
    if RunStatus.QUEUED in active_run_statuses:
        return AgentObservableStatus.THINKING
    if last_run_failed:
        return AgentObservableStatus.FAILED
    return AgentObservableStatus.IDLE


# Proveedores con motor CLI persistente (sesión nativa por sala+agente).
OPENCODE_CLI_PROVIDER_TYPE = "opencode_cli"
GEMINI_ACP_PROVIDER_TYPE = "gemini_acp"
ANTIGRAVITY_ACP_PROVIDER_TYPE = "antigravity_acp"
CLAUDE_CODE_CLI_PROVIDER_TYPE = "claude_code_cli"
CODEX_CLI_PROVIDER_TYPE = "codex_cli"
ACP_PROVIDER_TYPES: tuple[str, ...] = (
    GEMINI_ACP_PROVIDER_TYPE,
    ANTIGRAVITY_ACP_PROVIDER_TYPE,
)
CLI_PROVIDER_TYPES: tuple[str, ...] = (
    OPENCODE_CLI_PROVIDER_TYPE,
    GEMINI_ACP_PROVIDER_TYPE,
    ANTIGRAVITY_ACP_PROVIDER_TYPE,
    CLAUDE_CODE_CLI_PROVIDER_TYPE,
    CODEX_CLI_PROVIDER_TYPE,
)
