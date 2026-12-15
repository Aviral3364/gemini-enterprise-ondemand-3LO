"""Shared 3LO authentication wrappers and proxy-aware HTTP helpers."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from google.adk.auth.auth_credential import AuthCredential
from google.adk.auth.auth_tool import AuthConfig
from google.adk.auth.credential_manager import CredentialManager
from google.adk.integrations.agent_identity.gcp_auth_provider import GcpAuthProvider
from google.adk.integrations.agent_identity.gcp_auth_provider_scheme import GcpAuthProviderScheme
from google.adk.tools.authenticated_function_tool import AuthenticatedFunctionTool
from google.adk.tools.tool_context import ToolContext
import httpx
from typing_extensions import override

from .config import AgentSettings, load_settings

DEFAULT_HTTP_TIMEOUT_S = 15.0
MAX_ERROR_BODY_CHARS = 300


def ensure_gcp_auth_provider_registered() -> None:
  """Registers GcpAuthProvider on CredentialManager if absent in this worker."""
  # Agent Runtime workers unpickle tools without re-running module import hooks.
  if (
      CredentialManager._auth_provider_registry.get_provider(
          GcpAuthProviderScheme
      )
      is None
  ):
    CredentialManager.register_auth_provider(GcpAuthProvider())


ensure_gcp_auth_provider_registered()


class GcpAuthenticatedFunctionTool(AuthenticatedFunctionTool):
  """AuthenticatedFunctionTool that guarantees GcpAuthProvider registration per worker."""

  @override
  async def run_async(
      self, *, args: dict[str, Any], tool_context: ToolContext
  ) -> Any:
    ensure_gcp_auth_provider_registered()
    return await super().run_async(args=args, tool_context=tool_context)


def extract_access_token(credential: AuthCredential | None) -> str:
  """Extracts a Bearer access token from an ADK AuthCredential (empty if None or unset)."""
  if credential is None:
    return ""
  if (
      credential.http
      and credential.http.credentials
      and credential.http.credentials.token
  ):
    return credential.http.credentials.token
  if credential.oauth2 and credential.oauth2.access_token:
    return credential.oauth2.access_token
  return ""


def pending_oauth_response(provider_id: str) -> dict[str, str]:
  """Builds the standard pending-consent response for an unauthorized 3LO tool."""
  return {
      "status": "PENDING_USER_OAUTH",
      "message": f"Waiting for user to authorize {provider_id}.",
  }


def build_auth_config(
    provider_id: str,
    scopes: Sequence[str],
    settings: AgentSettings | None = None,
) -> AuthConfig:
  """Builds an ADK AuthConfig targeting a Google Cloud Auth Manager 3LO provider."""
  resolved_settings = load_settings() if settings is None else settings
  return AuthConfig(
      auth_scheme=GcpAuthProviderScheme(
          name=resolved_settings.auth_provider_resource(provider_id),
          scopes=list(scopes),
      )
  )


def create_http_client(timeout_s: float = DEFAULT_HTTP_TIMEOUT_S) -> httpx.Client:
  """Creates an httpx Client that honors HTTPS_PROXY and NO_PROXY for PSC-I routing."""
  # Default trust_env=True routes external SaaS via Squid while NO_PROXY keeps Google APIs direct.
  return httpx.Client(timeout=timeout_s)


def _execute_request_json(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    headers: Mapping[str, str],
    params: Mapping[str, Any] | None = None,
    json_body: Mapping[str, Any] | None = None,
) -> tuple[Any, dict[str, Any] | None]:
  # Return structured errors instead of raising so the LLM handles 4xx/5xx and proxy failures cleanly.
  try:
    response = client.request(
        method, url, headers=headers, params=params, json=json_body
    )
    response.raise_for_status()
    return response.json(), None
  except httpx.HTTPStatusError as exc:
    return None, {
        "status": "ERROR",
        "http_status": exc.response.status_code,
        "message": exc.response.text[:MAX_ERROR_BODY_CHARS],
    }
  except httpx.RequestError as exc:
    return None, {
        "status": "ERROR",
        "message": str(exc),
    }


def request_json(
    method: str,
    url: str,
    *,
    access_token: str,
    extra_headers: Mapping[str, str] | None = None,
    params: Mapping[str, Any] | None = None,
    json_body: Mapping[str, Any] | None = None,
    client: httpx.Client | None = None,
) -> tuple[Any, dict[str, Any] | None]:
  """Sends an authenticated JSON HTTP request, returning `(payload, error_dict)`.

  Args:
    method: HTTP verb (e.g. 'GET', 'POST').
    url: Target REST endpoint URL.
    access_token: OAuth Bearer access token injected into Authorization header.
    extra_headers: Optional additional HTTP headers merged with Authorization.
    params: Optional query string parameters.
    json_body: Optional JSON request body.
    client: Optional existing httpx.Client to reuse across multiple calls; when
      None, a temporary proxy-aware client is opened and closed.

  Returns:
    Tuple of `(parsed_json, None)` on HTTP 2xx, or `(None, error_dict)` on HTTP
    or network error.
  """
  headers = {"Authorization": f"Bearer {access_token}"}
  if extra_headers:
    headers.update(extra_headers)

  if client is not None:
    return _execute_request_json(
        client, method, url, headers=headers, params=params, json_body=json_body
    )
  with create_http_client() as managed_client:
    return _execute_request_json(
        managed_client,
        method,
        url,
        headers=headers,
        params=params,
        json_body=json_body,
    )
