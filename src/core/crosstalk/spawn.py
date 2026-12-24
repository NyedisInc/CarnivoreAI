
from __future__ import annotations

import asyncio
import hashlib
import os
import re
import time
from typing import Any, Literal

import structlog
from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.core.crosstalk import bus, directory, spawn_rules, store
from src.core.flow_data import spawn_links
from src.core.mcp.approvals.cut import cut
from src.core.mcp.caller import AgentCaller
from src.core.mcp.common import ToolError

logger = structlog.get_logger()


class SpawnRequest(BaseModel):
    """Validated owner or MCP request to create one local agent and assign work."""

    model_config = ConfigDict(extra='forbid')

    provider: Literal['claude', 'codex']
    task: str = Field(min_length=1, max_length=19000)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    model: str | None = Field(default=None, min_length=1, max_length=200)
    effort: Literal['low', 'medium', 'high', 'xhigh', 'max'] | None = None
    project: str | None = Field(default=None, min_length=1, max_length=200)
    working_dir: str | None = Field(default=None, min_length=1, max_length=4096)
    worktree: bool = False
    report_back: bool = True
    parent: str | None = Field(default=None, min_length=1, max_length=200)
    peer: str | None = Field(default=None, min_length=1, max_length=128)
    placement: Literal['here', 'auto'] = 'here'
    needs: list[str] = Field(default_factory=list, max_length=8)

    @model_validator(mode='after')
    def _one_folder(self) -> 'SpawnRequest':
        if self.needs and self.placement != 'auto':
            raise ValueError('needs works only with placement auto')
        if self.placement == 'auto' and self.peer is not None:
            raise ValueError('placement auto picks the computer; leave peer out')
        if any(not 0 < len(word) <= 64 for word in self.needs):
            raise ValueError('a need is 1 to 64 characters')
        if self.project is not None and self.working_dir is not None:
            raise ValueError('give only one of project or working_dir')
        if self.model is not None:
            from src.models.model_ids import describe_model_id_rejection, is_valid_model_id
            if not is_valid_model_id(self.model):
                raise ValueError(describe_model_id_rejection(self.model))
        return self


def _sender_key(card: dict) -> str:
    return str(card.get('session_uuid') or card['id'])


async def _folder(body: SpawnRequest, parent: Any | None) -> str:
    from src.core.mcp.write_tools import _project_path

    path = (await _project_path(body.project) if body.project else body.working_dir or
            (parent.session.working_dir if parent else None))
    if not path:
        raise ToolError('the parent has no working directory; give project or working_dir')
    real = os.path.realpath(os.path.expanduser(path))
    if not os.path.isdir(real):
        raise ToolError('working_dir is not an existing directory')
    return real


async def _worktree(path: str, name: str) -> str:
    from src.config import settings
    from src.core import project_worktree

    code, repo, _ = await project_worktree.run_git(['-C', path, 'rev-parse', '--show-toplevel'])
    if code != 0 or not repo:
        raise ToolError('worktree needs a git repository')
    code, branch, _ = await project_worktree.run_git(['-C', repo, 'symbolic-ref', '--quiet', '--short', 'HEAD'])
    if code != 0 or not branch:
        raise ToolError('worktree needs a checked-out branch')
    slug = re.sub(r'[^A-Za-z0-9._-]+', '-', name).strip('-.')[:48] or 'agent'
    target_branch = f'agent/{slug}-{hashlib.sha256(os.urandom(16)).hexdigest()[:8]}'
    root = project_worktree.read_root(settings.auth_config_file)
    try:
        plan = await project_worktree.plan_worktree(repo, branch, target_branch, root=root)
        await project_worktree.create_worktree(plan, root=root)
    except (project_worktree.WorktreeRefused, project_worktree.WorktreeTimeout,
            project_worktree.GitUnavailable) as exc:
        raise ToolError(f'worktree refused: {exc}') from exc
    return plan.path


async def finish_local(view: Any, caller: AgentCaller, body: SpawnRequest, *, parent_id: str | None, parent_epoch: Any, again: Any,
                       created: Any, target_dir: str, task: str, extra: dict | None = None) -> dict:
    from src.core.mcp.protocol import BatchView

    fresh = view.fresh()
    cards = await directory.list_cards(BatchView(view.app.state.session_manager, view.app),
                                       self_tmux=again.tmux_session if again else None,
                                       include_remote=False)
    sender = next((card for card in cards if card['id'] == parent_id), None)
    receiver = next((card for card in cards if card['id'] == created.id), None)
    if (sender is None and not caller.external) or receiver is None:
        raise ToolError(f'session {created.id} started, but the task is pending directory discovery')
    receiver_info = next((info for info in await fresh.fresh().list_session_infos()
                          if info.session.id == created.id), None)
    if receiver_info is None:
        raise ToolError(f'session {created.id} started, but its pane is not listed yet')
    sender_key = caller.current_session_id if caller.external else _sender_key(sender)
    sender_epoch = None if caller.external else parent_epoch
    await asyncio.to_thread(store.grant_contact, sender_key, _sender_key(receiver),
                            sender_epoch, receiver_info.session.tmux_created_epoch, source='spawn')
    message = await bus.send(fresh.fresh(), caller, to=created.id, text=task,
                             expect_reply=body.report_back, owner_approved=True,
                             action='agent_spawn')
    await asyncio.to_thread(
        spawn_links.record_quietly, child_id=created.id, child_uuid=receiver.get('session_uuid'), parent_id=parent_id,
        parent_uuid=None if sender is None else sender.get('session_uuid'),
        parent_kind=spawn_links.KIND_EXTERNAL if caller.external else spawn_links.KIND_SESSION,
        task_message_id=message.get('id') if isinstance(message, dict) else None,
        parent_row_id=None if again is None else again.session_row_id, child_row_id=receiver_info.session_row_id)
    from src.core.crosstalk import spawn_layout
    from src.core import session_change_notice
    layout_status = await spawn_layout.persist(view.app, again, receiver_info) if again else 'external_client'
    session_change_notice.publish(view.app.state, {
        'type': 'agent.spawned', 'parent': parent_id, 'session_id': created.id,
        'name': receiver['name'], 'layout_status': layout_status,
    })
    logger.info('crosstalk_agent_spawned', parent_id=parent_id, session_id=created.id,
                provider=body.provider, worktree=body.worktree, layout_status=layout_status)
    return {'id': created.id, 'parent': parent_id, 'working_dir': target_dir,
            'task_message': message, 'report_back': body.report_back,
            'startup_gate': receiver_info.startup_gate, 'layout_status': layout_status, **(extra or {})}


async def spawn(view: Any, caller: AgentCaller, body: SpawnRequest, *, owner_approved: bool = False) -> dict:
    from src.core.mcp import beast_mode, write_tools
    from src.core.mcp.protocol import BatchView

    if body.parent and not owner_approved:
        raise ToolError('parent is for the owner route only')
    if body.peer is not None:
        from src.core.crosstalk import spawn_remote
        return await spawn_remote.spawn(view, caller, body, owner_approved=owner_approved)
    parent_id = body.parent or caller.current_session_id
    infos = await view.list_session_infos()
    parent = next((info for info in infos if info.session.id == parent_id), None)
    if parent is None and not caller.external:
        raise ToolError('parent session is not a live local pane')
    if parent is not None and not parent.tmux_session:
        raise ToolError('parent session is not a live local pane')
    if parent is not None and not owner_approved and not caller.external and (
            parent.tmux_session != caller.tmux_name or parent.session.id != caller.current_session_id):
        raise ToolError('the authenticated caller is not the parent pane')
    if parent is None and body.project is None and body.working_dir is None:
        raise ToolError('external spawn needs project or working_dir')
    folder = await _folder(body, parent)
    if 'placement' not in body.model_fields_set and 'needs' not in body.model_fields_set:
        from src.core.mcp import place_args
        if await place_args.agent_default_auto(folder):
            body = body.model_copy(update={'placement': 'auto'})
    parent_epoch = parent.session.tmux_created_epoch if parent else None
    from src.config import settings
    from src.core.launch_profiles import self_started
    from src.core.mcp.approvals.launch_words import launch_words
    launch_type = self_started.for_settings(settings, body.provider)
    summary = f"spawn {body.provider}{launch_words(launch_type, folder)} in {folder} for: {cut(body.task, 160)}"
    shown = body.model_dump(exclude_none=True, exclude=None if body.placement == 'auto' else {'placement', 'needs'})
    task = spawn_rules.task_with_report_back(body.task, body.report_back)
    spawn_rules.validate_paste_text(task)
    extra = None
    if body.placement == 'auto':
        from src.core.crosstalk import spawn_remote
        from src.core.mcp import place_args
        auto = await spawn_remote.prepare_auto(view, caller, body, folder)
        if auto.plan.decision == 'remote':
            return await spawn_remote.spawn(view, caller, body, owner_approved=owner_approved, auto=auto)
        summary, shown = place_args.summary_of(auto.plan, summary), place_args.card_args(auto.plan, auto.starter, shown)
        extra = {'placement': auto.plan.wire()}
    if launch_type != body.provider:
        shown = {**shown, 'launch_profile': launch_type}

    async def run(_approved: bool) -> dict:
        from src.api.session_crud_routes import create_session_with_extra
        from src.core.mcp.write_tools import (_create_lock, _created, _created_counts,
                                              _request, _via_route)
        from src.models import CreateSessionRequest

        fresh = view.fresh()
        again = next((info for info in await fresh.list_session_infos() if info.session.id == parent_id), None)
        if parent is not None and (again is None or again.session.tmux_created_epoch != parent_epoch
                                   or again.tmux_session != parent.tmux_session):
            raise ToolError('the parent is now a different pane; nothing was spawned')
        beast = beast_mode.approval_skip('agent_spawn')
        async with _create_lock:
            listed_at = time.monotonic()
            mine, total = _created_counts(await fresh.live_ids_now(), caller, listed_at)
            if mine >= write_tools.MAX_CREATED_PER_AGENT:
                raise ToolError(f'you already have {mine} live sessions you created (limit {write_tools.MAX_CREATED_PER_AGENT})')
            if total >= write_tools.MAX_CREATED_TOTAL:
                raise ToolError(f'{total} agent-created sessions are live (limit {write_tools.MAX_CREATED_TOTAL})')
            target_dir = await _worktree(folder, body.name or body.provider) if body.worktree else folder
            request = CreateSessionRequest(working_dir=target_dir, agent_type=launch_type,
                                           project_name=os.path.basename(target_dir),
                                           label=body.name, model=body.model)
            created = await _via_route(create_session_with_extra(_request(fresh), request,
                                                                 agent_extra_args=spawn_rules.agent_cli_flags(body.provider, body.effort, beast)))
            _created[created.id] = (caller.tmux_name, time.monotonic())
        from src.core.sessions import ghost_mode
        await ghost_mode.mark_ghost(view.app.state, session_id=created.id)
        return await finish_local(view, caller, body, parent_id=parent_id, parent_epoch=parent_epoch, again=again,
                                  created=created, target_dir=target_dir, task=task, extra=extra)

    if owner_approved:
        return await run(True)
    if beast_mode.approval_skip('agent_spawn'):
        return await beast_mode.run_unprompted(caller, 'agent_spawn', lambda: run(True),
                                                target_id=parent_id, target_tmux=parent.tmux_session if parent else '',
                                                summary=summary, args=shown)
    auto_key = {'dedupe_key': place_args.dedupe_key(body.model_dump(exclude_none=True, exclude={'peer'})), 'supersede': True, 'live_arg': place_args.LIVE_ARG} if body.placement == 'auto' else {}
    return await write_tools.park(view, caller, parent_id, parent.tmux_session if parent else '',
                                  'agent_spawn', summary, shown, run, **auto_key)
