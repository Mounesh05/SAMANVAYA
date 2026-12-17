"""
ProjectCodeConfig — per-project code quality configuration.

Gap Fix #6: formalizes the per-project settings mentioned in the blueprint
but never modelled. Stored in the `project_configs` MongoDB collection.
"""

from typing import List
from pydantic import BaseModel, Field


# Default paths excluded from all analysis to avoid distorting metrics
DEFAULT_EXCLUDED_PATHS: List[str] = [
    "node_modules", "venv", ".venv", "build", "dist",
    "target", "bin", "obj", "__pycache__", "vendor",
    ".git", "generated", ".gradle", ".mvn",
    "coverage", ".nyc_output", "htmlcov",
]

class ProjectCodeConfig(BaseModel):
    """
    Per-project code quality configuration. Collection: `project_configs`.

    Only settings the analysis actually reads live here; older stored documents with
    extra keys (thresholds, build/test commands) still load because extras are ignored.
    """

    project_id: str

    # Paths excluded from analysis
    excluded_paths: List[str] = Field(default_factory=lambda: DEFAULT_EXCLUDED_PATHS.copy())

    # Server-maintained references; approval payloads are held in the evidence store.
    algorithm_requirement_source_ids: List[str] = Field(default_factory=list)
