
from typing import Optional
from pydantic import BaseModel, Field, field_validator
from .model_ids import describe_model_id_rejection, is_valid_model_id
from .terminal_dims import TermCols, TermRows



class WorktreeSpec(BaseModel):
    """Start the session in a NEW git worktree of the repository ``working_dir`` names (issue #2727).

    ``branch`` is the new branch; ``base_branch`` the one it starts from (None: the repository's current branch);
    ``setup`` runs the repository's approved ``.carnivore/worktree.json`` setup steps; ``copy`` names files from that
    file's copy list to copy in. Local computers only.
    """
    branch: str = Field(..., min_length=1, max_length=200, description="The new branch the worktree checks out")
    base_branch: Optional[str] = Field(None, max_length=200, description="The branch it starts from")
    setup: bool = Field(False, description="Run the approved setup steps")
    copy_files: list[str] = Field(default_factory=list, alias="copy", max_length=50,
                                  description="Files from the repository's copy list to copy in")

    model_config = {"populate_by_name": True}


class CreateSessionRequest(BaseModel):
    """Request model for creating a new session."""
    working_dir: Optional[str] = Field(
        None,
        description="Override working directory (defaults to configured path)"
    )
    auto_start_claude: bool = Field(
        True,
        description="Auto-launch claude-code CLI"
    )
    copy_templates: bool = Field(
        False,
        description="Copy template files to working directory"
    )
    project_name: Optional[str] = Field(
        None,
        description="Optional human-readable project display name"
    )
    peer_creator_project_uid: Optional[str] = Field(
        None,
        pattern=r"^(?:[0-9a-f]{32})?$",
        description="Agent creator project UID on a paired launch; empty when the creator has no known project.",
    )
    story_ref: Optional[str] = Field(
        None,
        max_length=200,
        description="Optional argent work item id (project, feature or story) the session serves; "
                    "absent means unassigned. Only the Launch picker sends it."
    )
    label: Optional[str] = Field(
        None,
        description="Name for the new session; also passed to claude as --name"
    )
    project_parent_dir: Optional[str] = Field(
        None,
        description="The folder a new project or agent lives in, used as-is"
    )
    cols: Optional[TermCols] = Field(
        None,
        description="Client-measured terminal columns (xterm cell grid width)"
    )
    rows: Optional[TermRows] = Field(
        None,
        description="Client-measured terminal rows (xterm cell grid height)"
    )
    agent_type: Optional[str] = Field(
        None,
        description="Agent CLI to launch ('claude' | 'codex' | 'hermes' | 'openclaw' | a configured wrapper id); overrides project default",
    )
    model: Optional[str] = Field(
        None,
        description="OpenRouter model id; None launches Claude directly via 'cld'",
    )
    host_key: Optional[str] = Field(
        None,
        description="hosts.key of the machine to run on; omitted or 'local' is this machine",
    )

    account_id: Optional[str] = Field(
        None,
        description=(
            "a claude account id on this computer (GET /launch/accounts); the agent launches on it "
            "instead of the active account. Omit to use the active account"
        ),
    )
    account_pinned: bool = Field(
        False,
        description="With account_id: true saves it as this agent's account (every later restart and wake uses it)",
    )

    opening_prompt: Optional[str] = Field(
        None,
        description="First prompt for a claude or codex session (max 8 KiB); never re-sent on restart",
    )

    @field_validator("opening_prompt")
    @classmethod
    def _validate_opening_prompt(cls, v: Optional[str]) -> Optional[str]:
        from .blueprints import check_opening_prompt

        return check_opening_prompt(v)

    worktree: Optional[WorktreeSpec] = Field(
        None, description="Start in a new git worktree of the repository working_dir names (local only)")

    disposable: bool = Field(
        False,
        description="Launch as a disposable scratch session (auto-mints /tmp/carnivore-scratch-<id> when working_dir is omitted and cleans it up on destroy)",
    )

    @field_validator("model")
    @classmethod
    def _validate_model_id(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        if not is_valid_model_id(v):
            raise ValueError(describe_model_id_rejection(v))
        return v


class CommandRequest(BaseModel):
    """Request model for sending a command."""
    command: str = Field(..., description="Command to execute in the session")


class SetUnreadRequest(BaseModel):
    """Request body for ``PATCH /sessions/{session_name}/unread``.

    feat/hook-driven-status - the manual "mark unread for followup"
    control. ``session_name`` in the URL is the literal tmux session name
    (same convention as ``/sessions/{session_name}/theme``), not a
    session_id, so it works for attachable-but-not-live sessions too.
    """
    unread: bool = Field(
        ..., description="True to mark unread for followup, False to clear"
    )


class ForkSessionResponse(BaseModel):
    """Response for ``POST /sessions/{session_name}/fork``.

    ``lineage_recorded`` is its own field rather than folded into
    ``success`` on purpose. The tmux session can be created successfully
    and the lineage stamp still fail to land - the fork EXISTS and works
    either way, it just is not linked to its parent in the tree. Reporting
    that as an outright failure would be wrong (the user has a working
    forked session) and reporting it as an unqualified success would hide
    a real gap. It is the third outcome, given its own field.
    """
    success: bool = True
    session: dict = Field(default_factory=dict)
    parent_session_id: Optional[int] = None
    lineage_recorded: bool = False
    detail: Optional[str] = None


class RenameSessionRequest(BaseModel):
    """Request body for ``PATCH /api/v1/sessions/{session_id}/name``.

    ``new_name`` is a LABEL, not a tmux session name. It is validated by
    ``session_label.validate_label``, which accepts anything printable -
    spaces, punctuation, mixed case, non-ASCII - and refuses only what
    cannot be rendered: empty, over 200 characters, or carrying a control
    character such as a newline.

    The strict ``[A-Za-z0-9_-]`` charset this used to carry existed
    because the value was handed straight to ``tmux rename-session``. It
    no longer is: the endpoint writes ``sessions.title`` and the tmux
    name never moves, which is what stops a rename from splitting one
    session into two rows.
    """
    new_name: str = Field(
        ...,
        description=(
            "New session label (1-200 chars, any printable text "
            "including spaces)"
        ),
    )
