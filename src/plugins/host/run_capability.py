
from __future__ import annotations

from typing import Any, Dict, List, Optional

from src.core.runs.service import PLUGIN_PREFIX, RunRefused, RunService
from src.core.runs.store import RunRecord


class RunCapabilityError(Exception):

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code


class Runs:

    def __init__(self, cplug_id: str, app_state: Any) -> None:
        self._starter = f"{PLUGIN_PREFIX}{cplug_id}"
        self._app_state = app_state

    def _service(self) -> RunService:
        service = getattr(self._app_state, "run_service", None)
        if service is None:
            raise RunCapabilityError("not_ready", "run terminals are not ready yet")
        return service

    def _shape(self, service: RunService, run: RunRecord) -> Dict[str, Any]:
        from src.api.run_routes import shape  # noqa: PLC0415

        return shape(service, run).model_dump(mode="json")

    async def _own(self, service: RunService, run_id: str) -> RunRecord:
        try:
            run = await service.get(run_id)
        except RunRefused as exc:
            raise RunCapabilityError(exc.code, exc.detail) from exc
        if run.started_by != self._starter:
            raise RunCapabilityError("unknown_run", "no such run")
        return run

    async def start(self, command: str, working_dir: str, label: Optional[str] = None) -> Dict[str, Any]:
        service = self._service()
        try:
            run = await service.start(command=command, working_dir=working_dir, started_by=self._starter, label=label)
        except RunRefused as exc:
            raise RunCapabilityError(exc.code, exc.detail) from exc
        return self._shape(service, run)

    async def get(self, run_id: str) -> Dict[str, Any]:
        service = self._service()
        return self._shape(service, await self._own(service, run_id))

    async def list(self, limit: int = 50) -> List[Dict[str, Any]]:
        service = self._service()
        try:
            runs = await service.list(limit=max(1, min(int(limit), 500)), started_by=self._starter)
        except RunRefused as exc:
            raise RunCapabilityError(exc.code, exc.detail) from exc
        return [self._shape(service, r) for r in runs]

    async def stop(self, run_id: str) -> Dict[str, Any]:
        service = self._service()
        await self._own(service, run_id)
        try:
            return self._shape(service, await service.stop(run_id))
        except RunRefused as exc:
            raise RunCapabilityError(exc.code, exc.detail) from exc
