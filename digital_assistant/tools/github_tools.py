"""GitHub REST API tools protected by per-tool on-demand GitHub 3LO."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from google.adk.auth.auth_credential import AuthCredential

from ..auth import (
    GcpAuthenticatedFunctionTool,
    build_auth_config,
    extract_access_token,
    pending_oauth_response,
    request_json,
)
from ..config import AgentSettings, load_settings

GITHUB_SCOPES: tuple[str, ...] = ("read:user", "repo")
GITHUB_API_HEADERS: Mapping[str, str] = MappingProxyType({
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
})


def list_my_repos(
    credential: AuthCredential | None,
    max_results: int = 10,
) -> dict[str, Any]:
  """Lists the authenticated user's GitHub repositories sorted by recent update.

  Args:
    credential: User OAuth credential injected by GcpAuthenticatedFunctionTool.
    max_results: Maximum number of repositories to return.
  """
  access_token = extract_access_token(credential)
  if not access_token:
    return pending_oauth_response(load_settings().github_auth_provider)

  payload, error = request_json(
      "GET",
      "https://api.github.com/user/repos",
      access_token=access_token,
      extra_headers=GITHUB_API_HEADERS,
      params={"sort": "updated", "per_page": max_results},
  )
  if error:
    return error

  repos = [
      {
          "full_name": repository.get("full_name"),
          "description": repository.get("description") or "",
          "private": bool(repository.get("private", False)),
          "default_branch": repository.get("default_branch", ""),
          "updated_at": repository.get("updated_at", ""),
          "html_url": repository.get("html_url", ""),
      }
      for repository in payload
  ]
  return {"status": "SUCCESS", "repos": repos}


def list_repo_commits(
    credential: AuthCredential | None,
    owner: str,
    repo: str,
    max_results: int = 10,
) -> dict[str, Any]:
  """Lists recent commits for a GitHub repository.

  Args:
    credential: User OAuth credential injected by GcpAuthenticatedFunctionTool.
    owner: Repository owner (user or organization login).
    repo: Repository name.
    max_results: Maximum number of commits to return.
  """
  access_token = extract_access_token(credential)
  if not access_token:
    return pending_oauth_response(load_settings().github_auth_provider)

  payload, error = request_json(
      "GET",
      f"https://api.github.com/repos/{owner}/{repo}/commits",
      access_token=access_token,
      extra_headers=GITHUB_API_HEADERS,
      params={"per_page": max_results},
  )
  if error:
    return error

  commits = []
  for commit_entry in payload:
    commit_info = commit_entry.get("commit") or {}
    author_info = commit_info.get("author") or {}
    message_lines = (commit_info.get("message") or "").splitlines()
    commits.append({
        "sha": (commit_entry.get("sha") or "")[:7],
        "message": message_lines[0] if message_lines else "",
        "author": author_info.get("name", ""),
        "date": author_info.get("date", ""),
        "html_url": commit_entry.get("html_url", ""),
    })
  return {"status": "SUCCESS", "repo": f"{owner}/{repo}", "commits": commits}


def list_repo_issues(
    credential: AuthCredential | None,
    owner: str,
    repo: str,
    state: str = "open",
    max_results: int = 10,
) -> dict[str, Any]:
  """Lists issues for a GitHub repository.

  Args:
    credential: User OAuth credential injected by GcpAuthenticatedFunctionTool.
    owner: Repository owner (user or organization login).
    repo: Repository name.
    state: Issue state filter ('open', 'closed', or 'all').
    max_results: Maximum number of issues to return.
  """
  access_token = extract_access_token(credential)
  if not access_token:
    return pending_oauth_response(load_settings().github_auth_provider)

  payload, error = request_json(
      "GET",
      f"https://api.github.com/repos/{owner}/{repo}/issues",
      access_token=access_token,
      extra_headers=GITHUB_API_HEADERS,
      params={"state": state, "per_page": max_results},
  )
  if error:
    return error

  issues = [
      {
          "number": issue_item.get("number"),
          "title": issue_item.get("title", ""),
          "state": issue_item.get("state", ""),
          "author": (issue_item.get("user") or {}).get("login", ""),
          "created_at": issue_item.get("created_at", ""),
          "is_pull_request": "pull_request" in issue_item,
          "html_url": issue_item.get("html_url", ""),
      }
      for issue_item in payload
  ]
  return {
      "status": "SUCCESS",
      "repo": f"{owner}/{repo}",
      "state": state,
      "issues": issues,
  }


def build_github_tools(
    settings: AgentSettings | None = None,
) -> tuple[GcpAuthenticatedFunctionTool, ...]:
  """Wraps all GitHub functions with the configured GitHub 3LO AuthConfig."""
  resolved_settings = load_settings() if settings is None else settings
  return tuple(
      GcpAuthenticatedFunctionTool(
          func=tool_fn,
          auth_config=build_auth_config(
              resolved_settings.github_auth_provider,
              GITHUB_SCOPES,
              settings=resolved_settings,
          ),
      )
      for tool_fn in (list_my_repos, list_repo_commits, list_repo_issues)
  )


GITHUB_TOOLS = build_github_tools()
list_my_repos_tool, list_repo_commits_tool, list_repo_issues_tool = GITHUB_TOOLS
