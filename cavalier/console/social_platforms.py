"""Platform adapters for GitHub and Hugging Face views backed by persona config."""

from __future__ import annotations

from typing import Any

from ..bridge.github_tools import github_list_repos
from ..bridge.hf_tools import hf_account_overview, hf_local_inventory
from ..core.config import CavalierConfig


def get_github_repos(config: CavalierConfig, limit: int = 25) -> dict[str, Any]:
    owner = str(config.persona.get("github_owner") or "")
    return github_list_repos(owner, limit=limit, gh_bin=config.gh_bin)


def get_hf_overview(config: CavalierConfig) -> dict[str, Any]:
    owner = str(config.persona.get("hf_owner") or "")
    return hf_account_overview(owner, token_file=config.hf_token_file)


def get_hf_local(config: CavalierConfig) -> dict[str, Any]:
    return hf_local_inventory(config.hf_export_dir, config.hf_cache_dir)
