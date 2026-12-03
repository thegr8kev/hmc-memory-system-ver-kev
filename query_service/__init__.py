"""Local HTTP text-query service, deterministic question resolver, and demo seeding."""

from .resolver import OBJECT_VOCABULARY, canonicalize_object_id, extract_object_ids, resolve_locate_target
from .seed import seed_demo_data
from .semantic_recall import AliasStore, SemanticRecallResolver, VectorRecallPlugin
from .server import QueryHTTPServer, create_server
from .service import DEFAULT_SCOPE, QueryService

__all__ = [
    "AliasStore",
    "DEFAULT_SCOPE",
    "OBJECT_VOCABULARY",
    "QueryHTTPServer",
    "QueryService",
    "SemanticRecallResolver",
    "VectorRecallPlugin",
    "canonicalize_object_id",
    "create_server",
    "extract_object_ids",
    "resolve_locate_target",
    "seed_demo_data",
]
