
from __future__ import annotations

from dataclasses import replace
from typing import Dict, Optional

from src.core.attention.background_claims import only_servers_run, standing_background_claims
from src.core.attention.manifest_reader import manifest_verdict
from src.core.attention.codex_reader import resolve_codex_evidence
from src.core.attention.evidence import (
    ACTIVITY_HINT_BACKGROUND,
    ALL_STATES,
    FAMILY_CLAUDE,
    FAMILY_CODEX,
    REASON_AMBIGUOUS_PANE,
    REASON_EVIDENCE_DISAGREES,
    REASON_INPUT,
    REASON_NO_EVIDENCE,
    REASON_PANE_DEAD,
    REASON_PERMISSION,
    REASON_QUESTION,
    REASON_QUEUED_REINVOKE,
    REASON_REGISTRY_ABSENT,
    REASON_REGISTRY_STALE,
    REASON_REGISTRY_UNREADABLE,
    REASON_SHAPE_UNRECOGNIZED,
    REASON_NO_AGENT,
    REASON_SHELL_ONLY,
    REASON_STARTING,
    REASON_STREAMING,
    REASON_SUBAGENTS,
    REASON_TOOL,
    STATE_BUSY,
    STATE_DONE_IDLE,
    STATE_NEEDS_USER,
    STATE_UNKNOWN,
    TIER_NONE,
    TIER_PANE,
    TIER_REGISTRY,
    TIER_TMUX,
    TIER_TRANSCRIPT,
    AttentionVerdict,
    Evidence,
)
from src.core.attention.registry_record import (
    REG_ABSENT,
    REG_BUSY,
    REG_IDLE,
    REG_SHAPE_UNRECOGNIZED,
    REG_SHELL,
    REG_STALE,
    REG_WAITING,
)
from src.core.attention.shell_only import FAMILY_SHELL
from src.core.attention.question_part import with_question_hint
from src.core.attention.process_scope import queued_reinvoke_is_current, transcript_predates_process
from src.core.attention.resolve_rest import rest_reading, rest_refused, rung_8_turn_ended, rung_8b_streaming, rung_8c_unmeasured_agent
from src.core.attention.resolve_verdicts import (
    _age_seconds,
    _turn_open_at_eof,
    _turn_at_rest,
    _verdict,
    _busy_unless_resting,
    _blocked_tool_reason,
    _subagents_confirm_running_work,
)
from src.core.session_status import LIVENESS_GONE


SETTLE_SECONDS: float = 1.5


WAITING_INPUT_NEEDED: str = "input needed"
WAITING_PERMISSION_PROMPT: str = "permission prompt"
WAITING_SANDBOX_REQUEST: str = "sandbox request"
WAITING_WORKER_REQUEST: str = "worker request"
WAITING_DIALOG_OPEN: str = "dialog open"

WAITING_REASONS: Dict[str, str] = {
    WAITING_INPUT_NEEDED: REASON_INPUT,
    WAITING_PERMISSION_PROMPT: REASON_PERMISSION,
    WAITING_SANDBOX_REQUEST: REASON_INPUT,
    WAITING_WORKER_REQUEST: REASON_INPUT,
    WAITING_DIALOG_OPEN: REASON_INPUT,
}

_REGISTRY_REFUSAL_REASONS: Dict[str, str] = {
    REG_ABSENT: REASON_REGISTRY_ABSENT,
    REG_STALE: REASON_REGISTRY_STALE,
    REG_SHAPE_UNRECOGNIZED: REASON_SHAPE_UNRECOGNIZED,
}


def resolve_attention(evidence: Evidence) -> AttentionVerdict:
    return with_question_hint(_resolve_rungs(evidence), evidence)


def _rung_pane_gone(evidence: Evidence) -> Optional[AttentionVerdict]:

    if evidence.tmux_liveness == LIVENESS_GONE:
        return _verdict(
            STATE_UNKNOWN,
            REASON_PANE_DEAD,
            TIER_TMUX,
            "tmux measured this pane as gone",
            evidence=evidence,
        )

    return None


def _rung_ambiguous_pane(evidence: Evidence) -> Optional[AttentionVerdict]:
    registry = evidence.registry

    if registry.ambiguous_pane:
        return _verdict(
            STATE_UNKNOWN,
            REASON_AMBIGUOUS_PANE,
            TIER_REGISTRY,
            registry.detail,
            evidence=evidence,
        )

    return None


def _rung_other_family(evidence: Evidence) -> Optional[AttentionVerdict]:
    pane = evidence.pane

    family = evidence.agent_family
    if family is not None and family != FAMILY_CLAUDE:
        if family == FAMILY_CODEX:
            return resolve_codex_evidence(evidence)
        manifest = manifest_verdict(evidence)
        if manifest is not None:
            return manifest
        if pane is not None and pane.shows_dialog:
            reason = (
                REASON_PERMISSION
                if pane.permission_dialog is True
                else REASON_QUESTION
            )
            return _verdict(
                STATE_NEEDS_USER,
                reason,
                TIER_PANE,
                "agent family %s has no registry reader yet; %s"
                % (family, pane.detail),
                evidence=evidence,
                settle=True,
            )
        if family == FAMILY_SHELL and evidence.shell_only is True:
            return _verdict(STATE_UNKNOWN, REASON_SHELL_ONLY, TIER_TMUX,
                            "the pane runs a shell and no agent", evidence=evidence)
        if family == FAMILY_SHELL and evidence.no_agent is True:
            return _verdict(STATE_UNKNOWN, REASON_NO_AGENT, TIER_TMUX,
                            "no pane runs an agent", evidence=evidence)
        return _verdict(
            STATE_UNKNOWN,
            REASON_NO_EVIDENCE,
            TIER_NONE,
            "agent family %s has no registry or transcript reader in this "
            "cut, and the pane showed no dialog" % family,
            evidence=evidence,
        )

    return None


def _rung_blocked_or_dialog(evidence: Evidence, previous_process_only: bool) -> Optional[AttentionVerdict]:
    facts = evidence.transcript
    pane = evidence.pane

    if facts.blocked_on_tool is not None and not previous_process_only:
        return _verdict(
            STATE_NEEDS_USER,
            _blocked_tool_reason(facts.blocked_on_tool),
            TIER_TRANSCRIPT,
            facts.detail,
            evidence=evidence,
            settle=True,
        )

    if pane is not None and pane.shows_dialog:
        reason = (
            REASON_PERMISSION if pane.permission_dialog is True else REASON_QUESTION
        )
        return _verdict(
            STATE_NEEDS_USER,
            reason,
            TIER_PANE,
            pane.detail,
            evidence=evidence,
            settle=True,
        )

    return None


def _rung_queued_reinvoke(evidence: Evidence, previous_process_only: bool) -> Optional[AttentionVerdict]:
    facts = evidence.transcript

    if queued_reinvoke_is_current(evidence) and not previous_process_only:
        return _busy_unless_resting(
            REASON_QUEUED_REINVOKE,
            TIER_TRANSCRIPT,
            facts.detail,
            evidence=evidence,
        )

    return None


def _rung_background_work(evidence: Evidence, previous_process_only: bool) -> Optional[AttentionVerdict]:
    registry = evidence.registry
    facts = evidence.transcript

    trusted_count = (
        facts.pending_background_agents
        if registry.trusts_pending_count
        else None
    )
    trusted_workflows = (
        facts.pending_workflows if registry.trusts_pending_count else None
    )
    open_shells = registry.known and standing_background_claims(evidence) > 0
    agent_work = (
        (trusted_count is not None and trusted_count > 0)
        or (trusted_workflows is not None and trusted_workflows > 0)
        or facts.open_async_agents > 0
    )
    if not previous_process_only and (agent_work or open_shells):
        return _background_hint(
            _busy_unless_resting(REASON_SUBAGENTS, TIER_TRANSCRIPT, facts.detail, evidence=evidence),
            evidence, agent_work,
        )

    parked = None if previous_process_only or only_servers_run(evidence) else evidence.parked_work
    if parked is not None and parked.is_live:
        return _background_hint(
            _busy_unless_resting(REASON_SUBAGENTS, TIER_TRANSCRIPT, parked.detail, evidence=evidence),
            evidence, False,
        )

    return None


def _background_hint(verdict: AttentionVerdict, evidence: Evidence, agent_work: bool) -> AttentionVerdict:
    if verdict.state != STATE_BUSY or verdict.reason != REASON_SUBAGENTS:
        return verdict
    if agent_work or _subagents_confirm_running_work(REASON_SUBAGENTS, evidence):
        return verdict
    if evidence.registry.known and evidence.registry.status == REG_BUSY:
        return verdict
    return replace(verdict, activity_hint=ACTIVITY_HINT_BACKGROUND)


def _rung_registry_waiting(evidence: Evidence) -> Optional[AttentionVerdict]:
    registry = evidence.registry
    pane = evidence.pane

    if registry.known and registry.status == REG_WAITING:
        if (pane is None or pane.permission_dialog is None) and _turn_open_at_eof(
            evidence
        ):
            return _verdict(
                STATE_NEEDS_USER,
                REASON_PERMISSION,
                TIER_TRANSCRIPT,
                "claude reports waiting and the turn is open at the end of "
                "the transcript; the pane could not be read, so this fails "
                "toward the user",
                evidence=evidence,
                settle=True,
            )

        reason = WAITING_REASONS.get(registry.waiting_for or "")
        vetoed = pane is not None and pane.shows_no_dialog
        if reason is not None and not vetoed:
            return _verdict(
                STATE_NEEDS_USER,
                reason,
                TIER_REGISTRY,
                "claude reports waiting for %s" % registry.waiting_for,
                evidence=evidence,
            )

        return _verdict(
            STATE_UNKNOWN,
            REASON_EVIDENCE_DISAGREES,
            TIER_REGISTRY,
            "claude reports waiting for %s and nothing corroborates it"
            % (registry.waiting_for or "an unnamed dialog"),
            evidence=evidence,
        )

    return None


def _rung_registry_busy(evidence: Evidence) -> Optional[AttentionVerdict]:
    registry = evidence.registry
    facts = evidence.transcript

    if registry.known and registry.status == REG_BUSY:
        turn_end_newer = (
            facts.turn_end_at is not None
            and registry.status_updated_at is not None
            and facts.turn_end_at > registry.status_updated_at
        )
        if _turn_at_rest(evidence) and turn_end_newer:
            return _verdict(
                STATE_UNKNOWN,
                REASON_EVIDENCE_DISAGREES,
                TIER_REGISTRY,
                "claude reports busy but the transcript recorded the turn "
                "ending after that status was stamped",
                evidence=evidence,
            )

        streaming = not _turn_open_at_eof(evidence)
        return _busy_unless_resting(
            REASON_STREAMING if streaming else REASON_TOOL,
            TIER_REGISTRY,
            "claude reports busy and the transcript %s"
            % (
                "shows no output since the last turn end"
                if streaming
                else "shows an open turn at its end"
            ),
            evidence=evidence,
        )

    return None



def _rung_registry_rest(evidence: Evidence, previous_process_only: bool) -> Optional[AttentionVerdict]:
    if not (evidence.registry.known and evidence.registry.status in (REG_IDLE, REG_SHELL)):
        return None
    reading = rest_reading(evidence, previous_process_only)
    verdict = rung_8_turn_ended(evidence, previous_process_only, reading)
    if verdict is None:
        verdict = rung_8b_streaming(evidence, reading)
    if verdict is None:
        verdict = rung_8c_unmeasured_agent(evidence, reading)
    return verdict if verdict is not None else rest_refused(evidence, reading)


def _rung_no_registry(evidence: Evidence, previous_process_only: bool) -> Optional[AttentionVerdict]:
    registry = evidence.registry
    facts = evidence.transcript

    if not registry.known:
        if previous_process_only:
            if registry.verdict == REG_ABSENT:
                return _verdict(
                    STATE_UNKNOWN,
                    REASON_STARTING,
                    TIER_REGISTRY,
                    "no claude has registered in this pane since %s, and every "
                    "transcript record predates it, so it describes a process "
                    "that is gone" % evidence.process_floor_at.isoformat()
                    if evidence.process_floor_at is not None
                    else "no claude has registered in this pane yet",
                    evidence=evidence,
                )
        elif (
            facts.pending_background_agents is not None
            and facts.pending_background_agents > 0
        ) or (facts.pending_workflows is not None and facts.pending_workflows > 0):
            return _verdict(
                STATE_BUSY,
                REASON_SUBAGENTS,
                TIER_TRANSCRIPT,
                "no usable registry record; " + facts.detail,
                evidence=evidence,
            )
        return _verdict(
            STATE_UNKNOWN,
            _REGISTRY_REFUSAL_REASONS.get(
                registry.verdict, REASON_REGISTRY_UNREADABLE
            ),
            TIER_REGISTRY,
            registry.detail or "no usable registry record for this session",
            evidence=evidence,
        )

    return None


def _rung_unrecognised_status(evidence: Evidence) -> AttentionVerdict:
    registry = evidence.registry

    return _verdict(
        STATE_UNKNOWN,
        REASON_NO_EVIDENCE,
        TIER_NONE,
        "the registry reports a status this resolver does not recognise: %r"
        % registry.status,
        evidence=evidence,
    )




def _resolve_rungs(evidence: Evidence) -> AttentionVerdict:
    for rung in (_rung_pane_gone, _rung_ambiguous_pane, _rung_other_family):
        verdict = rung(evidence)
        if verdict is not None:
            return verdict
    previous_process_only = transcript_predates_process(evidence)
    for scoped in (_rung_blocked_or_dialog, _rung_queued_reinvoke, _rung_background_work):
        verdict = scoped(evidence, previous_process_only)
        if verdict is not None:
            return verdict
    for rung in (_rung_registry_waiting, _rung_registry_busy):
        verdict = rung(evidence)
        if verdict is not None:
            return verdict
    for scoped in (_rung_registry_rest, _rung_no_registry):
        verdict = scoped(evidence, previous_process_only)
        if verdict is not None:
            return verdict
    return _rung_unrecognised_status(evidence)

RESOLVED_STATES: frozenset = ALL_STATES
