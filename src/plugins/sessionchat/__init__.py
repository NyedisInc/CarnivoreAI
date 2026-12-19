
from src.plugins.sdk import CplugDefinition, StorageSpec, load_manifest
from src.plugins.sessionchat import routes, store

CPLUG = CplugDefinition(manifest=load_manifest(__file__), router=routes.router, storage=StorageSpec(db="sessionchat.db", migrations=store.MIGRATIONS),
                        on_app_start=routes.ensure_service_on_start, on_app_stop=routes.ensure_service_on_stop)

__all__ = ["CPLUG"]
