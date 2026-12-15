"""Tests for router wiring, global Gemini cloudpickle, and deployment config."""

from __future__ import annotations

import warnings

import cloudpickle
from google.adk.tools.agent_tool import AgentTool
import pytest

import deploy_agent_runtime
from digital_assistant import root_agent
from digital_assistant.agent import MODEL, build_root_agent
from digital_assistant.auth import GcpAuthenticatedFunctionTool
from digital_assistant.config import AgentSettings
from digital_assistant.tools import GITHUB_SCOPES, WORKSPACE_SCOPES


def test_router_sub_agent_structure_and_auth_schemes() -> None:
  settings = AgentSettings(
      project_id="sample-project",
      auth_provider_location="us-central1",
  )
  router = build_root_agent(settings)
  assert router.name == "DigitalAssistant"
  assert not any(isinstance(tool, AgentTool) for tool in router.tools)
  assert isinstance(router.instruction, str)
  assert "politely decline directly without transferring to any sub-agent" in router.instruction
  assert "ONLY handle requests related to GitHub" in router.instruction

  assert len(router.sub_agents) == 2
  sub_agents = {sub.name: sub for sub in router.sub_agents}
  assert set(sub_agents.keys()) == {"GitHubSubAgent", "GoogleWorkspaceSubAgent"}

  assert len(sub_agents["GitHubSubAgent"].tools) == 3
  assert len(sub_agents["GoogleWorkspaceSubAgent"].tools) == 5

  for gh_tool in sub_agents["GitHubSubAgent"].tools:
    assert isinstance(gh_tool, GcpAuthenticatedFunctionTool)
    scheme = gh_tool._credentials_manager._auth_config.auth_scheme
    assert scheme.scopes == list(GITHUB_SCOPES)
    assert scheme.name == (
        "projects/sample-project/locations/us-central1/authProviders/github-provider"
    )

  for ws_tool in sub_agents["GoogleWorkspaceSubAgent"].tools:
    assert isinstance(ws_tool, GcpAuthenticatedFunctionTool)
    scheme = ws_tool._credentials_manager._auth_config.auth_scheme
    assert scheme.scopes == list(WORKSPACE_SCOPES)
    assert scheme.name == (
        "projects/sample-project/locations/us-central1/authProviders/google-workspace-provider"
    )


def test_gemini_model_global_override_and_adk_app_cloudpickle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
  monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-proj")
  monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "us-central1")
  assert MODEL.model == "gemini-3-flash-preview"
  assert MODEL.client_kwargs == {"vertexai": True, "location": "global"}

  unpickled_model = cloudpickle.loads(cloudpickle.dumps(MODEL))
  assert unpickled_model.api_client._api_client.location == "global"
  assert unpickled_model.api_client._api_client.vertexai is True

  with warnings.catch_warnings():
    warnings.simplefilter("error", FutureWarning)
    app = deploy_agent_runtime.AdkApp(agent=root_agent, enable_tracing=True)
    unpickled_app = cloudpickle.loads(cloudpickle.dumps(app))
  assert unpickled_app._tmpl_attrs["agent"].name == "DigitalAssistant"


def test_build_agent_config_and_agentplatform_validation() -> None:
  base = deploy_agent_runtime.build_agent_config(
      project_id="sample-project",
      auth_provider_location="us-central1",
      staging_bucket="gs://sample-project-staging",
  )
  assert base["display_name"] == "DigitalAssistant"
  assert base["extra_packages"] == ["digital_assistant"]
  assert "psc_interface_config" not in base
  assert "HTTPS_PROXY" not in base["env_vars"]
  assert "NO_PROXY" not in base["env_vars"]
  assert base["env_vars"]["GCP_PROJECT_ID"] == "sample-project"
  assert base["env_vars"]["GEMINI_MODEL"] == "gemini-3-flash-preview"
  assert base["env_vars"]["GEMINI_LOCATION"] == "global"
  assert "google-adk==2.15.1" in base["requirements"]
  assert "google-cloud-aiplatform[agent_engines]==2.10.0" in base["requirements"]
  assert "pydantic>=2.13.0,<3.0.0" in base["requirements"]

  with_net = deploy_agent_runtime.build_agent_config(
      project_id="sample-project",
      auth_provider_location="us-central1",
      staging_bucket="gs://sample-project-staging",
      psc_network_attachment=(
          "projects/sample-project/regions/us-central1/networkAttachments/na-1"
      ),
      https_proxy="http://10.0.0.10:3128",
  )
  assert with_net["env_vars"]["HTTPS_PROXY"] == "http://10.0.0.10:3128"
  assert with_net["env_vars"]["NO_PROXY"] == deploy_agent_runtime.DEFAULT_NO_PROXY
  assert deploy_agent_runtime._format_spiffe_member("agents.global.org-1/r/1") == (
      "principal://agents.global.org-1/r/1"
  )
  assert deploy_agent_runtime._format_spiffe_member(
      "principal://agents.global.org-1/r/1"
  ) == "principal://agents.global.org-1/r/1"

  with warnings.catch_warnings():
    warnings.simplefilter("error", FutureWarning)
    validated = deploy_agent_runtime.types.AgentRuntimeConfig.model_validate(
        with_net
    )
  assert validated.psc_interface_config is not None
  assert validated.psc_interface_config.network_attachment == (
      "projects/sample-project/regions/us-central1/networkAttachments/na-1"
  )
