"""Unit tests for GitHub 3LO tools."""

from __future__ import annotations

from collections.abc import Callable

from google.adk.auth.auth_credential import (
    AuthCredential,
    AuthCredentialTypes,
    HttpAuth,
    HttpCredentials,
    OAuth2Auth,
)
import httpx
import pytest

from digital_assistant import auth
from digital_assistant.tools import github_tools


def _http_cred(token: str = "gh-tok") -> AuthCredential:
  return AuthCredential(
      auth_type=AuthCredentialTypes.HTTP,
      http=HttpAuth(scheme="bearer", credentials=HttpCredentials(token=token)),
  )


def _oauth2_cred(token: str = "gh-tok") -> AuthCredential:
  return AuthCredential(
      auth_type=AuthCredentialTypes.OAUTH2,
      oauth2=OAuth2Auth(access_token=token),
  )


def _patch_client(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx.Request], httpx.Response],
) -> None:
  transport = httpx.MockTransport(handler)
  monkeypatch.setattr(
      auth,
      "create_http_client",
      lambda timeout_s=auth.DEFAULT_HTTP_TIMEOUT_S: httpx.Client(
          transport=transport, timeout=timeout_s
      ),
  )


def test_list_my_repos(monkeypatch: pytest.MonkeyPatch) -> None:
  assert github_tools.list_my_repos(None)["status"] == "PENDING_USER_OAUTH"

  def handler(request: httpx.Request) -> httpx.Response:
    assert str(request.url) == "https://api.github.com/user/repos?sort=updated&per_page=4"
    assert request.headers["Authorization"] == "Bearer gh-tok"
    assert request.headers["Accept"] == "application/vnd.github+json"
    return httpx.Response(
        200,
        json=[{
            "full_name": "octocat/demo",
            "description": "Demo repo",
            "private": True,
            "default_branch": "main",
            "updated_at": "2026-06-01T00:00:00Z",
            "html_url": "https://github.com/octocat/demo",
        }],
    )

  _patch_client(monkeypatch, handler)
  result = github_tools.list_my_repos(_http_cred("gh-tok"), max_results=4)
  assert result["status"] == "SUCCESS"
  assert result["repos"][0]["full_name"] == "octocat/demo"
  assert result["repos"][0]["private"] is True


def test_list_repo_commits(monkeypatch: pytest.MonkeyPatch) -> None:
  assert (
      github_tools.list_repo_commits(None, "octocat", "demo")["status"]
      == "PENDING_USER_OAUTH"
  )

  def handler(request: httpx.Request) -> httpx.Response:
    assert str(request.url) == "https://api.github.com/repos/octocat/demo/commits?per_page=5"
    assert request.headers["Authorization"] == "Bearer gh-tok"
    return httpx.Response(
        200,
        json=[{
            "sha": "abcdef1234567890",
            "html_url": "https://github.com/octocat/demo/commit/abcdef1",
            "commit": {
                "message": "feat: add 3lo tool\n\nbody text",
                "author": {"name": "Octocat", "date": "2026-06-01T01:00:00Z"},
            },
        }],
    )

  _patch_client(monkeypatch, handler)
  result = github_tools.list_repo_commits(
      _oauth2_cred("gh-tok"), "octocat", "demo", max_results=5
  )
  assert result["status"] == "SUCCESS"
  assert result["commits"][0]["sha"] == "abcdef1"
  assert result["commits"][0]["message"] == "feat: add 3lo tool"


def test_list_repo_issues(monkeypatch: pytest.MonkeyPatch) -> None:
  assert (
      github_tools.list_repo_issues(None, "octocat", "demo")["status"]
      == "PENDING_USER_OAUTH"
  )

  def handler(request: httpx.Request) -> httpx.Response:
    assert (
        str(request.url)
        == "https://api.github.com/repos/octocat/demo/issues?state=closed&per_page=3"
    )
    assert request.headers["Authorization"] == "Bearer gh-tok"
    return httpx.Response(
        200,
        json=[{
            "number": 42,
            "title": "Fix egress proxy",
            "state": "closed",
            "user": {"login": "octocat"},
            "created_at": "2026-06-01T02:00:00Z",
            "html_url": "https://github.com/octocat/demo/issues/42",
        }],
    )

  _patch_client(monkeypatch, handler)
  result = github_tools.list_repo_issues(
      _http_cred("gh-tok"), "octocat", "demo", state="closed", max_results=3
  )
  assert result["status"] == "SUCCESS"
  assert result["issues"][0]["number"] == 42
  assert result["issues"][0]["is_pull_request"] is False


def test_github_tool_returns_structured_error_on_http_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
  _patch_client(
      monkeypatch,
      lambda _req: httpx.Response(404, text='{"message":"Not Found"}'),
  )
  result = github_tools.list_repo_commits(_http_cred(), "octocat", "missing")
  assert result["status"] == "ERROR"
  assert result["http_status"] == 404
