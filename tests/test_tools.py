"""Unit tests for EnterpriseRouterAgent tools, proxy behavior, routing, and deploy config."""

from __future__ import annotations

import importlib
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs

import cloudpickle

from google.adk.auth.auth_credential import (
    AuthCredential,
    AuthCredentialTypes,
    HttpAuth,
    HttpCredentials,
    OAuth2Auth,
)
from google.adk.tools.agent_tool import AgentTool
import httpx
import pytest

import deploy_agent_runtime
from enterprise_router_agent import agent as agent_module
from enterprise_router_agent import tools as tools_module


def _http_cred(token: str = "test-http-token") -> AuthCredential:
  return AuthCredential(
      auth_type=AuthCredentialTypes.HTTP,
      http=HttpAuth(
          scheme="bearer",
          credentials=HttpCredentials(token=token),
      ),
  )


def _oauth2_cred(token: str = "test-oauth2-token") -> AuthCredential:
  return AuthCredential(
      auth_type=AuthCredentialTypes.OAUTH2,
      oauth2=OAuth2Auth(access_token=token),
  )


def _patch_httpx(monkeypatch: pytest.MonkeyPatch, handler: Any) -> None:
  transport = httpx.MockTransport(handler)
  monkeypatch.setattr(
      tools_module,
      "_http_client",
      lambda: httpx.Client(transport=transport, timeout=15.0),
  )


def test_extract_access_token_variants() -> None:
  assert tools_module._extract_access_token(None) == ""
  assert tools_module._extract_access_token(_http_cred("tok-1")) == "tok-1"
  assert tools_module._extract_access_token(_oauth2_cred("tok-2")) == "tok-2"
  empty_oauth = AuthCredential(
      auth_type=AuthCredentialTypes.OAUTH2,
      oauth2=OAuth2Auth(),
  )
  assert tools_module._extract_access_token(empty_oauth) == ""


def test_get_google_user_info_success_and_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
  ctx = SimpleNamespace(user_id="alice@example.com")
  pending = tools_module.get_google_user_info(ctx, credential=None)
  assert pending["status"] == "PENDING_USER_OAUTH"

  def handler(request: httpx.Request) -> httpx.Response:
    assert str(request.url) == "https://www.googleapis.com/oauth2/v3/userinfo"
    assert request.headers["Authorization"] == "Bearer g-token"
    return httpx.Response(200, json={"email": "alice@example.com", "name": "Alice"})

  _patch_httpx(monkeypatch, handler)
  res = tools_module.get_google_user_info(ctx, credential=_http_cred("g-token"))
  assert res == {
      "status": "SUCCESS",
      "user_id": "alice@example.com",
      "profile": {"email": "alice@example.com", "name": "Alice"},
  }


def test_list_upcoming_events(monkeypatch: pytest.MonkeyPatch) -> None:
  assert tools_module.list_upcoming_events(None)["status"] == "PENDING_USER_OAUTH"

  def handler(request: httpx.Request) -> httpx.Response:
    assert request.url.path == "/calendar/v3/calendars/primary/events"
    assert request.headers["Authorization"] == "Bearer cal-tok"
    qs = parse_qs(request.url.query.decode())
    assert qs["maxResults"] == ["3"]
    assert qs["singleEvents"] == ["true"]
    assert qs["orderBy"] == ["startTime"]
    return httpx.Response(
        200,
        json={
            "items": [{
                "id": "evt-1",
                "summary": "Design Review",
                "start": {"dateTime": "2026-06-01T10:00:00Z"},
                "end": {"dateTime": "2026-06-01T10:30:00Z"},
                "location": "Room A",
                "htmlLink": "https://calendar.google.com/event?eid=1",
            }]
        },
    )

  _patch_httpx(monkeypatch, handler)
  res = tools_module.list_upcoming_events(_oauth2_cred("cal-tok"), max_results=3)
  assert res["status"] == "SUCCESS"
  assert len(res["events"]) == 1
  assert res["events"][0]["summary"] == "Design Review"


def test_create_calendar_event(monkeypatch: pytest.MonkeyPatch) -> None:
  assert (
      tools_module.create_calendar_event(
          None, "Sync", "2026-06-01T10:00:00Z", "2026-06-01T10:30:00Z"
      )["status"]
      == "PENDING_USER_OAUTH"
  )

  def handler(request: httpx.Request) -> httpx.Response:
    assert request.method == "POST"
    assert request.url.path == "/calendar/v3/calendars/primary/events"
    assert request.headers["Authorization"] == "Bearer cal-tok"
    return httpx.Response(
        200,
        json={
            "id": "evt-2",
            "summary": "Sync",
            "start": {"dateTime": "2026-06-01T10:00:00Z"},
            "end": {"dateTime": "2026-06-01T10:30:00Z"},
            "htmlLink": "https://calendar.google.com/event?eid=2",
        },
    )

  _patch_httpx(monkeypatch, handler)
  res = tools_module.create_calendar_event(
      _http_cred("cal-tok"),
      summary="Sync",
      start_iso="2026-06-01T10:00:00Z",
      end_iso="2026-06-01T10:30:00Z",
      description="Weekly sync",
  )
  assert res["status"] == "SUCCESS"
  assert res["event"]["id"] == "evt-2"


def test_search_drive_files(monkeypatch: pytest.MonkeyPatch) -> None:
  assert tools_module.search_drive_files(None, "roadmap")["status"] == "PENDING_USER_OAUTH"

  def handler(request: httpx.Request) -> httpx.Response:
    assert request.url.path == "/drive/v3/files"
    assert request.headers["Authorization"] == "Bearer drv-tok"
    qs = parse_qs(request.url.query.decode())
    assert "Q3\\'s roadmap" in qs["q"][0]
    assert qs["pageSize"] == ["2"]
    return httpx.Response(
        200,
        json={
            "files": [{
                "id": "file-1",
                "name": "Q3's roadmap.gdoc",
                "mimeType": "application/vnd.google-apps.document",
                "webViewLink": "https://drive.google.com/file/d/file-1",
            }]
        },
    )

  _patch_httpx(monkeypatch, handler)
  res = tools_module.search_drive_files(
      _http_cred("drv-tok"), query="Q3's roadmap", max_results=2
  )
  assert res["status"] == "SUCCESS"
  assert res["files"][0]["id"] == "file-1"

  def list_handler(request: httpx.Request) -> httpx.Response:
    qs = parse_qs(request.url.query.decode())
    assert qs["q"] == ["trashed = false"]
    return httpx.Response(200, json={"files": []})

  _patch_httpx(monkeypatch, list_handler)
  empty_res = tools_module.search_drive_files(_http_cred("drv-tok"))
  assert empty_res["status"] == "SUCCESS"
  assert empty_res["files"] == []


def test_search_emails(monkeypatch: pytest.MonkeyPatch) -> None:
  assert tools_module.search_emails(None, "incident")["status"] == "PENDING_USER_OAUTH"

  def handler(request: httpx.Request) -> httpx.Response:
    assert request.headers["Authorization"] == "Bearer mail-tok"
    if request.url.path == "/gmail/v1/users/me/messages":
      return httpx.Response(200, json={"messages": [{"id": "m-101"}]})
    if request.url.path == "/gmail/v1/users/me/messages/m-101":
      return httpx.Response(
          200,
          json={
              "id": "m-101",
              "snippet": "Deployment succeeded",
              "payload": {
                  "headers": [
                      {"name": "subject", "value": "Deploy Alert"},
                      {"name": "FROM", "value": "ci@example.com"},
                      {"name": "date", "value": "Mon, 1 Jun 2026 10:00:00 +0000"},
                  ]
              },
          },
      )
    return httpx.Response(404)

  _patch_httpx(monkeypatch, handler)
  res = tools_module.search_emails(_http_cred("mail-tok"), query="deploy", max_results=5)
  assert res["status"] == "SUCCESS"
  assert res["messages"] == [{
      "id": "m-101",
      "subject": "Deploy Alert",
      "from": "ci@example.com",
      "date": "Mon, 1 Jun 2026 10:00:00 +0000",
      "snippet": "Deployment succeeded",
  }]

  def default_list_handler(request: httpx.Request) -> httpx.Response:
    assert request.url.path == "/gmail/v1/users/me/messages"
    qs = parse_qs(request.url.query.decode())
    assert "q" not in qs
    return httpx.Response(200, json={"messages": []})

  _patch_httpx(monkeypatch, default_list_handler)
  default_res = tools_module.search_emails(_http_cred("mail-tok"))
  assert default_res == {"status": "SUCCESS", "query": "", "messages": []}


def test_list_my_repos(monkeypatch: pytest.MonkeyPatch) -> None:
  assert tools_module.list_my_repos(None)["status"] == "PENDING_USER_OAUTH"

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

  _patch_httpx(monkeypatch, handler)
  res = tools_module.list_my_repos(_http_cred("gh-tok"), max_results=4)
  assert res["status"] == "SUCCESS"
  assert res["repos"][0]["full_name"] == "octocat/demo"
  assert res["repos"][0]["private"] is True


def test_list_repo_commits(monkeypatch: pytest.MonkeyPatch) -> None:
  assert tools_module.list_repo_commits(None, "octocat", "demo")["status"] == "PENDING_USER_OAUTH"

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

  _patch_httpx(monkeypatch, handler)
  res = tools_module.list_repo_commits(_oauth2_cred("gh-tok"), "octocat", "demo", max_results=5)
  assert res["status"] == "SUCCESS"
  assert res["commits"][0]["sha"] == "abcdef1"
  assert res["commits"][0]["message"] == "feat: add 3lo tool"


def test_list_repo_issues(monkeypatch: pytest.MonkeyPatch) -> None:
  assert tools_module.list_repo_issues(None, "octocat", "demo")["status"] == "PENDING_USER_OAUTH"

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

  _patch_httpx(monkeypatch, handler)
  res = tools_module.list_repo_issues(
      _http_cred("gh-tok"), "octocat", "demo", state="closed", max_results=3
  )
  assert res["status"] == "SUCCESS"
  assert res["issues"][0]["number"] == 42
  assert res["issues"][0]["is_pull_request"] is False


def test_http_client_respects_https_proxy_and_no_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
  monkeypatch.setenv("HTTPS_PROXY", "http://10.0.0.10:3128")
  monkeypatch.setenv("NO_PROXY", "googleapis.com,169.254.169.254,metadata.google.internal")

  with tools_module._http_client() as client:
    github_transport = client._transport_for_url(httpx.URL("https://api.github.com/user/repos"))
    google_transport = client._transport_for_url(httpx.URL("https://www.googleapis.com/oauth2/v3/userinfo"))
    assert github_transport is not client._transport
    assert google_transport is client._transport


def test_router_sub_agent_structure_and_auth_schemes() -> None:
  root = agent_module.root_agent
  assert root.name == "EnterpriseRouterAgent"
  assert not any(isinstance(t, AgentTool) for t in root.tools)

  assert len(root.sub_agents) == 2
  sub_agents = {sa.name: sa for sa in root.sub_agents}
  assert set(sub_agents.keys()) == {
      "GitHubSubAgent",
      "GoogleWorkspaceSubAgent",
  }

  assert len(sub_agents["GitHubSubAgent"].tools) == 3
  assert len(sub_agents["GoogleWorkspaceSubAgent"].tools) == 5

  for gh_tool in sub_agents["GitHubSubAgent"].tools:
    assert isinstance(gh_tool, tools_module.GcpAuthenticatedFunctionTool)
    decl = gh_tool._get_declaration()
    assert decl is not None
    props = (
        (decl.parameters.properties if decl.parameters else None)
        or (decl.parameters_json_schema or {}).get("properties", {})
    )
    assert "credential" not in props
    scheme = gh_tool._credentials_manager._auth_config.auth_scheme
    assert scheme.scopes == ["read:user", "repo"]

  for ws_tool in sub_agents["GoogleWorkspaceSubAgent"].tools:
    assert isinstance(ws_tool, tools_module.GcpAuthenticatedFunctionTool)
    decl = ws_tool._get_declaration()
    assert decl is not None
    props = (
        (decl.parameters.properties if decl.parameters else None)
        or (decl.parameters_json_schema or {}).get("properties", {})
    )
    assert "credential" not in props
    scheme = ws_tool._credentials_manager._auth_config.auth_scheme
    assert scheme.scopes == [
        "openid",
        "https://www.googleapis.com/auth/userinfo.email",
        "https://www.googleapis.com/auth/calendar.events",
        "https://www.googleapis.com/auth/drive.readonly",
        "https://www.googleapis.com/auth/gmail.readonly",
    ]


def test_auth_provider_resource_env_driven(monkeypatch: pytest.MonkeyPatch) -> None:
  monkeypatch.setenv("GCP_PROJECT_ID", "demo-project")
  monkeypatch.setenv("AUTH_PROVIDER_LOCATION", "europe-west4")
  monkeypatch.setenv("GOOGLE_WORKSPACE_AUTH_PROVIDER", "custom-ws-provider")
  monkeypatch.setenv("GITHUB_AUTH_PROVIDER", "custom-gh-provider")
  reloaded = importlib.reload(tools_module)
  try:
    assert reloaded._auth_provider_resource(reloaded.GOOGLE_WORKSPACE_AUTH_PROVIDER) == (
        "projects/demo-project/locations/europe-west4/authProviders/custom-ws-provider"
    )
    assert reloaded._auth_provider_resource(reloaded.GITHUB_AUTH_PROVIDER) == (
        "projects/demo-project/locations/europe-west4/authProviders/custom-gh-provider"
    )
  finally:
    monkeypatch.delenv("GCP_PROJECT_ID", raising=False)
    monkeypatch.delenv("AUTH_PROVIDER_LOCATION", raising=False)
    monkeypatch.delenv("GOOGLE_WORKSPACE_AUTH_PROVIDER", raising=False)
    monkeypatch.delenv("GITHUB_AUTH_PROVIDER", raising=False)
    importlib.reload(tools_module)


def test_http_status_and_request_errors_return_structured_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
  def not_found_handler(request: httpx.Request) -> httpx.Response:
    return httpx.Response(404, text='{"message":"Not Found"}')

  _patch_httpx(monkeypatch, not_found_handler)
  err_res = tools_module.list_repo_commits(_http_cred("gh-tok"), "octocat", "missing")
  assert err_res["status"] == "ERROR"
  assert err_res["http_status"] == 404
  assert "Not Found" in err_res["message"]

  def timeout_handler(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectTimeout("proxy timed out", request=request)

  _patch_httpx(monkeypatch, timeout_handler)
  net_res = tools_module.list_my_repos(_http_cred("gh-tok"))
  assert net_res["status"] == "ERROR"
  assert "http_status" not in net_res
  assert "proxy timed out" in net_res["message"]


def test_blank_env_vars_fall_back_to_gcp_location_and_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
  monkeypatch.setenv("GCP_PROJECT_ID", " demo-proj ")
  monkeypatch.setenv("GCP_LOCATION", "asia-south1")
  monkeypatch.setenv("AUTH_PROVIDER_LOCATION", "   ")
  monkeypatch.setenv("GOOGLE_WORKSPACE_AUTH_PROVIDER", "")
  monkeypatch.setenv("GITHUB_AUTH_PROVIDER", "  ")
  reloaded = importlib.reload(tools_module)
  try:
    assert reloaded.PROJECT_ID == "demo-proj"
    assert reloaded.AUTH_PROVIDER_LOCATION == "asia-south1"
    assert reloaded.GOOGLE_WORKSPACE_AUTH_PROVIDER == "google-workspace-provider"
    assert reloaded.GITHUB_AUTH_PROVIDER == "github-provider"
  finally:
    for var in (
        "GCP_PROJECT_ID",
        "GCP_LOCATION",
        "AUTH_PROVIDER_LOCATION",
        "GOOGLE_WORKSPACE_AUTH_PROVIDER",
        "GITHUB_AUTH_PROVIDER",
    ):
      monkeypatch.delenv(var, raising=False)
    importlib.reload(tools_module)


def test_gemini_model_global_override_and_cloudpickle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
  monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-proj")
  monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "us-central1")
  model = agent_module.MODEL
  assert model.model == "gemini-3-flash-preview"
  assert model.client_kwargs == {"vertexai": True, "location": "global"}

  unpickled_model = cloudpickle.loads(cloudpickle.dumps(model))
  assert unpickled_model.api_client._api_client.location == "global"
  assert unpickled_model.api_client._api_client.vertexai is True

  app = deploy_agent_runtime.AdkApp(agent=agent_module.root_agent, enable_tracing=True)
  unpickled_app = cloudpickle.loads(cloudpickle.dumps(app))
  assert unpickled_app._tmpl_attrs["agent"].name == "EnterpriseRouterAgent"


def test_build_agent_config_with_and_without_psc_and_proxy() -> None:
  base = deploy_agent_runtime.build_agent_config(
      project_id="sample-project",
      auth_provider_location="us-central1",
      staging_bucket="gs://sample-project-staging",
  )
  assert "psc_interface_config" not in base
  assert "HTTPS_PROXY" not in base["env_vars"]
  assert "NO_PROXY" not in base["env_vars"]
  assert base["env_vars"]["GCP_PROJECT_ID"] == "sample-project"
  assert base["env_vars"]["GEMINI_MODEL"] == "gemini-3-flash-preview"
  assert base["env_vars"]["GEMINI_LOCATION"] == "global"

  with_net = deploy_agent_runtime.build_agent_config(
      project_id="sample-project",
      auth_provider_location="us-central1",
      staging_bucket="gs://sample-project-staging",
      psc_network_attachment="projects/sample-project/regions/us-central1/networkAttachments/na-1",
      https_proxy="http://10.0.0.10:3128",
  )
  assert with_net["psc_interface_config"] == {
      "network_attachment": "projects/sample-project/regions/us-central1/networkAttachments/na-1"
  }
  assert with_net["env_vars"]["HTTPS_PROXY"] == "http://10.0.0.10:3128"
  assert with_net["env_vars"]["NO_PROXY"] == deploy_agent_runtime.DEFAULT_NO_PROXY
  assert "google-adk==2.15.1" in base["requirements"]
  assert "google-cloud-aiplatform[agent_engines]==2.10.0" in base["requirements"]
  assert "pydantic>=2.13.0,<3.0.0" in base["requirements"]
  assert deploy_agent_runtime._format_spiffe_member("agents.global.org-1/r/1") == (
      "principal://agents.global.org-1/r/1"
  )
  assert deploy_agent_runtime._format_spiffe_member("principal://agents.global.org-1/r/1") == (
      "principal://agents.global.org-1/r/1"
  )
  # Verify config validates cleanly against agentplatform's AgentRuntimeConfig schema.
  validated = deploy_agent_runtime.types.AgentRuntimeConfig.model_validate(with_net)
  assert validated.psc_interface_config is not None
  assert validated.psc_interface_config.network_attachment == (
      "projects/sample-project/regions/us-central1/networkAttachments/na-1"
  )
