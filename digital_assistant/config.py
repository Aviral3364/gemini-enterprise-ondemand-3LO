"""Typed runtime settings and model factory for DigitalAssistant."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import os

from google.adk.models import Gemini

DEFAULT_AUTH_PROVIDER_LOCATION = "us-central1"
DEFAULT_GITHUB_AUTH_PROVIDER = "github-provider"
DEFAULT_WORKSPACE_AUTH_PROVIDER = "google-workspace-provider"
DEFAULT_GEMINI_MODEL = "gemini-3-flash-preview"
DEFAULT_GEMINI_LOCATION = "global"
DEFAULT_NO_PROXY = "googleapis.com,169.254.169.254,metadata.google.internal"


@dataclass(frozen=True)
class AgentSettings:
  """Immutable runtime configuration loaded from environment variables.

  Attributes:
    project_id: Workload GCP project hosting Auth Providers and Agent Runtime.
    auth_provider_location: Regional location of Auth Manager providers.
    github_auth_provider: Short ID or full resource name for GitHub 3LO.
    google_workspace_auth_provider: Short ID or full resource name for Workspace 3LO.
    gemini_model: Publisher model name used by the router and sub-agents.
    gemini_location: Vertex AI inference endpoint location (e.g. 'global').
  """

  project_id: str
  auth_provider_location: str = DEFAULT_AUTH_PROVIDER_LOCATION
  github_auth_provider: str = DEFAULT_GITHUB_AUTH_PROVIDER
  google_workspace_auth_provider: str = DEFAULT_WORKSPACE_AUTH_PROVIDER
  gemini_model: str = DEFAULT_GEMINI_MODEL
  gemini_location: str = DEFAULT_GEMINI_LOCATION

  def auth_provider_resource(self, provider_id: str) -> str:
    """Resolves a short provider ID to its full Auth Manager resource name."""
    if provider_id.startswith("projects/"):
      return provider_id
    return (
        f"projects/{self.project_id}/locations/{self.auth_provider_location}"
        f"/authProviders/{provider_id}"
    )


def _env_value(env: Mapping[str, str], key: str) -> str:
  return env.get(key, "").strip()


def load_settings(env: Mapping[str, str] | None = None) -> AgentSettings:
  """Loads stripped AgentSettings from `env` (or `os.environ` when None)."""
  source = os.environ if env is None else env
  # Match deploy_agent_runtime.py fallback order so pickled schemes align with runtime env vars.
  auth_location = (
      _env_value(source, "AUTH_PROVIDER_LOCATION")
      or _env_value(source, "GCP_LOCATION")
      or DEFAULT_AUTH_PROVIDER_LOCATION
  )
  return AgentSettings(
      project_id=_env_value(source, "GCP_PROJECT_ID"),
      auth_provider_location=auth_location,
      github_auth_provider=(
          _env_value(source, "GITHUB_AUTH_PROVIDER")
          or DEFAULT_GITHUB_AUTH_PROVIDER
      ),
      google_workspace_auth_provider=(
          _env_value(source, "GOOGLE_WORKSPACE_AUTH_PROVIDER")
          or DEFAULT_WORKSPACE_AUTH_PROVIDER
      ),
      gemini_model=_env_value(source, "GEMINI_MODEL") or DEFAULT_GEMINI_MODEL,
      gemini_location=(
          _env_value(source, "GEMINI_LOCATION") or DEFAULT_GEMINI_LOCATION
      ),
  )


def auth_provider_resource(
    provider_id: str,
    settings: AgentSettings | None = None,
) -> str:
  """Returns the full Auth Manager resource path for `provider_id`."""
  resolved_settings = load_settings() if settings is None else settings
  return resolved_settings.auth_provider_resource(provider_id)


def build_gemini_model(settings: AgentSettings | None = None) -> Gemini:
  """Builds a Vertex AI Gemini model overriding the regional Agent Runtime location."""
  resolved_settings = load_settings() if settings is None else settings
  # Override regional Agent Runtime location so Gemini 3 preview models route to the global endpoint.
  return Gemini(
      model=resolved_settings.gemini_model,
      client_kwargs={
          "vertexai": True,
          "location": resolved_settings.gemini_location,
      },
  )
