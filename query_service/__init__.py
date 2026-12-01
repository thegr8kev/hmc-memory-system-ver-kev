"""Local HTTP text-query service, deterministic question resolver, and demo seeding."""

from .resolver import OBJECT_VOCABULARY, extract_object_ids, resolve_locate_target
from .seed import seed_demo_data
from .server import QueryHTTPServer, create_server
from .service import DEFAULT_SCOPE, QueryService

__all__ = [
    "DEFAULT_SCOPE",
    "OBJECT_VOCABULARY",
    "QueryHTTPServer",
    "QueryService",
    "create_server",
    "extract_object_ids",
    "resolve_locate_target",
    "seed_demo_data",
]
