
from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, Request

from src.api import peer_auth
from src.api.auth import require_auth
from src.core.federation import peer_fanout, peer_ledger
from src.core.provider_ledger import poller
from src.models.account_switch import RunningElsewhere

router = APIRouter(tags=["provider-ledger"])


@router.get("/provider-ledger/summary", response_model=peer_ledger.LedgerSummary,
            dependencies=[Depends(peer_auth.require_peer_sessions)])
async def get_ledger_summary() -> peer_ledger.LedgerSummary:
    """This Mac's accounts as a summary: no credential, no pointer, no email. Answered from memory."""
    return peer_ledger.summary_of(poller.snapshot())


@router.get("/provider-ledger/peers", response_model=peer_ledger.PeersLedger, dependencies=[Depends(require_auth)])
async def get_peers_ledger() -> peer_ledger.PeersLedger:
    """Every paired Mac's ledger summary, asked at request time; an account this Mac holds too is ``shared``."""
    answers = await peer_fanout.ask_peers("/provider-ledger/summary", peer_auth.open_db)
    return peer_ledger.merge(poller.snapshot(), answers)


@router.get("/provider-ledger/switch/running/summary", response_model=List[RunningElsewhere],
            dependencies=[Depends(peer_auth.require_peer_sessions)])
async def get_running_summary(request: Request) -> List[RunningElsewhere]:
    """THIS computer's running sessions on an account other than its active one (#3626): what the owner's providers page lists
    under this computer's name. Local rows only, never a third computer's; tmux names, labels, statuses and account ids, no token."""
    from src.api.provider_ledger_routes import _running_elsewhere

    return await _running_elsewhere(request)
