"""Tests for settings loading, 3LO auth wrappers, and proxy-aware HTTP helpers."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from google.adk.auth.auth_credential import (
    AuthCredential,
    AuthCredentialTypes,
    HttpAuth,
    HttpCredentials,
    OAuth2Auth,
)
from google.adk.auth.credential_manager import CredentialManager
from google.adk.integrations.agent_identity.gcp_auth_provider_scheme import GcpAuthProviderScheme
import httpx
import pytest

from digital_assistant import auth
from digital_assistant import config


def _http_cred(token: str = "test-http-token") -> AuthCredential:
  return AuthCredential(
      auth_type=AuthCredentialTypes.HTTP,
      http=HttpAuth(scheme="bearer", credentials=HttpCredentials(token=token)),
  )


def _oauth2_cred(token: str = "test-oauth2-token") -> AuthCredential:
  return AuthCredential(
      auth_type=AuthCredentialTypes.OAUTH2,
      oauth2=OAuth2Auth(access_token=token),
  )


def test_load_settings_defaults_and_blank_fallbacks() -> None:
  settings = config.load_settings({
      "GCP_PROJECT_ID": " demo-proj ",
      "GCP_LOCATION": "asia-south1",
      "AUTH_PROVIDER_LOCATION": "   ",
      "GOOGLE_WORKSPACE_AUTH_PROVIDER": "",
      "GITHUB_AUTH_PROVIDER": "  ",
      "GEMINI_MODEL": "",
      "GEMINI_LOCATION": " ",
  })
  assert settings.project_id == "demo-proj"
  assert settings.auth_provider_location == "asia-south1"
  assert settings.google_workspace_auth_provider == "google-workspace-provider"
  assert settings.github_auth_provider == "github-provider"
  assert settings.gemini_model == "gemini-3-flash-preview"
  assert settings.gemini_location == "global"


def test_auth_provider_resource_resolution() -> None:
  settings = config.AgentSettings(
      project_id="demo-project",
      auth_provider_location="europe-west4",
      google_workspace_auth_provider="custom-ws-provider",
      github_auth_provider="custom-gh-provider",
  )
  assert settings.auth_provider_resource(settings.google_workspace_auth_provider) == (
      "projects/demo-project/locations/europe-west4/authProviders/custom-ws-provider"
  )
  full_path = "projects/other/locations/us-central1/authProviders/prebuilt"
  assert settings.auth_provider_resource(full_path) == full_path
  assert config.auth_provider_resource("custom-gh-provider", settings=settings) == (
      "projects/demo-project/locations/europe-west4/authProviders/custom-gh-provider"
  )


def test_extract_access_token_variants() -> None:
  assert auth.extract_access_token(None) == ""
  assert auth.extract_access_token(_http_cred("tok-1")) == "tok-1"
  assert auth.extract_access_token(_oauth2_cred("tok-2")) == "tok-2"
  empty_oauth = AuthCredential(
      auth_type=AuthCredentialTypes.OAUTH2,
      oauth2=OAuth2Auth(),
  )
  assert auth.extract_access_token(empty_oauth) == ""


def test_gcp_authenticated_tool_strips_credential_and_reregisters_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
  def sample_tool(credential: AuthCredential | None, query: str = "") -> dict[str, str]:
    return {"query": query, "token": auth.extract_access_token(credential)}

  wrapped = auth.GcpAuthenticatedFunctionTool(
      func=sample_tool,
      auth_config=auth.build_auth_config(
          "github-provider",
          ("read:user",),
          settings=config.AgentSettings(project_id="demo-proj"),
      ),
  )
  decl = wrapped._get_declaration()
  assert decl is not None
  props = (
      (decl.parameters.properties if decl.parameters else None)
      or (decl.parameters_json_schema or {}).get("properties", {})
  )
  assert "credential" not in props
  assert "query" in props

  # Simulate a fresh unpickled Agent Runtime worker with an empty provider registry.
  registry = CredentialManager._auth_provider_registry
  original_providers = dict(registry._providers)
  registry._providers.clear()
  try:
    assert registry.get_provider(GcpAuthProviderScheme) is None

    async def fake_get_cred(_tool_context: object) -> AuthCredential:
      return _http_cred("worker-tok")

    monkeypatch.setattr(
        wrapped._credentials_manager, "get_auth_credential", fake_get_cred
    )
    result = asyncio.run(
        wrapped.run_async(
            args={"query": "hello"},
            tool_context=SimpleNamespace(),  # type: ignore[arg-type]
        )
    )
    assert result == {"query": "hello", "token": "worker-tok"}
    assert registry.get_provider(GcpAuthProviderScheme) is not None
  finally:
    registry._providers.clear()
    registry._providers.update(original_providers)


def test_request_json_http_status_and_request_errors() -> None:
  def not_found(_request: httpx.Request) -> httpx.Response:
    return httpx.Response(404, text='{"message":"Not Found"}')

  with httpx.Client(transport=httpx.MockTransport(not_found)) as client:
    payload, err = auth.request_json(
        "GET",
        "https://api.github.com/repos/octocat/missing",
        access_token="gh-tok",
        client=client,
    )
  assert payload is None
  assert err is not None
  assert err["status"] == "ERROR"
  assert err["http_status"] == 404
  assert "Not Found" in err["message"]

  def timeout_handler(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectTimeout("proxy timed out", request=request)

  with httpx.Client(transport=httpx.MockTransport(timeout_handler)) as client:
    payload, err = auth.request_json(
        "GET",
        "https://api.github.com/user/repos",
        access_token="gh-tok",
        client=client,
    )
  assert payload is None
  assert err is not None
  assert err["status"] == "ERROR"
  assert "http_status" not in err
  assert "proxy timed out" in err["message"]


def test_create_http_client_respects_https_proxy_and_no_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
  monkeypatch.setenv("HTTPS_PROXY", "http://10.0.0.10:3128")
  monkeypatch.setenv("NO_PROXY", config.DEFAULT_NO_PROXY)

  with auth.create_http_client() as client:
    github_transport = client._transport_for_url(
        httpx.URL("https://api.github.com/user/repos")
    )
    google_transport = client._transport_for_url(
        httpx.URL("https://www.googleapis.com/oauth2/v3/userinfo")
    )
    assert github_transport is not client._transport
    assert google_transport is client._transport
