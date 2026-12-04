"""Persistent GitHub repository configuration for a Samanvaya project."""

from pydantic import BaseModel, Field, field_validator


class DeveloperBranchMapping(BaseModel):
    """Maps one Samanvaya employee to a verified GitHub branch."""

    employee_id: str
    github_username: str
    branch: str


class GitHubProjectConfig(BaseModel):
    """Repository and verified developer branch settings for a project."""

    project_id: str
    repository_owner: str
    repository_name: str
    repository_url: str
    default_branch: str
    developer_mappings: list[DeveloperBranchMapping] = Field(default_factory=list)

    @field_validator("developer_mappings")
    @classmethod
    def one_mapping_per_person(cls, mappings):
        # AI evaluation needs each employee and each GitHub account bound exactly once.
        for key in ("employee_id", "github_username"):
            values = [getattr(m, key).strip().casefold() for m in mappings]
            if len(set(values)) != len(values):
                raise ValueError(f"Each {key.replace('_', ' ')} can be mapped only once")
        return mappings
