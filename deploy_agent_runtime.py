"""Deploy `EnterpriseRouterAgent` to Vertex AI Agent Runtime with `AGENT_IDENTITY`.

Provisions a cryptographic SPIFFE Agent Identity:
  principal://agents.global.org-{ORG_ID}.system.id.goog/resources/aiplatform/projects/{PROJECT_NUMBER}/locations/{LOCATION}/reasoningEngines/{ENGINE_ID}

Optional PSC-I + egress proxy routing is enabled when `PSC_NETWORK_ATTACHMENT`
and `HTTPS_PROXY` are set in `.env`.
"""

import os
from pathlib import Path
import sys
from typing import Any

from dotenv import load_dotenv

CURRENT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(CURRENT_DIR))

# Load .env before importing root_agent so GcpAuthProviderScheme names resolve GCP_PROJECT_ID.
load_dotenv(CURRENT_DIR / ".env")

import agentplatform
from agentplatform import types
from agentplatform.frameworks.adk import AdkApp

from enterprise_router_agent.agent import root_agent

DEFAULT_NO_PROXY = "googleapis.com,169.254.169.254,metadata.google.internal"
DEFAULT_GEMINI_MODEL = "gemini-3-flash-preview"
DEFAULT_GEMINI_LOCATION = "global"

PINNED_RUNTIME_REQUIREMENTS = [
    "google-cloud-aiplatform[agent_engines]==2.10.0",
    "google-adk==2.15.1",
    "google-cloud-agentidentitycredentials==0.1.2",
    "google-cloud-iamconnectorcredentials==0.1.2",
    "cloudpickle==3.1.2",
    "pydantic>=2.13.0,<3.0.0",
    "httpx==0.28.1",
]


def _format_spiffe_member(effective_identity: str) -> str:
    # Vertex AI may return effective_identity without the principal:// prefix required by IAM bindings.
    if effective_identity.startswith("principal://"):
        return effective_identity
    return f"principal://{effective_identity}"


def build_agent_config(
    *,
    project_id: str,
    auth_provider_location: str,
    staging_bucket: str,
    github_auth_provider: str = "github-provider",
    google_workspace_auth_provider: str = "google-workspace-provider",
    gemini_model: str = DEFAULT_GEMINI_MODEL,
    gemini_location: str = DEFAULT_GEMINI_LOCATION,
    psc_network_attachment: str = "",
    https_proxy: str = "",
    no_proxy: str = DEFAULT_NO_PROXY,
) -> dict[str, Any]:
    """Builds the Vertex AI Agent Runtime config dict from environment values."""
    env_vars: dict[str, str] = {
        "GCP_PROJECT_ID": project_id,
        "AUTH_PROVIDER_LOCATION": auth_provider_location,
        "GOOGLE_WORKSPACE_AUTH_PROVIDER": google_workspace_auth_provider,
        "GITHUB_AUTH_PROVIDER": github_auth_provider,
        "GEMINI_MODEL": gemini_model or DEFAULT_GEMINI_MODEL,
        "GEMINI_LOCATION": gemini_location or DEFAULT_GEMINI_LOCATION,
    }
    if https_proxy:
        # Keep Google APIs on direct internal paths while external SaaS traffic exits via the PSC-I proxy.
        env_vars["HTTPS_PROXY"] = https_proxy
        env_vars["NO_PROXY"] = no_proxy or DEFAULT_NO_PROXY

    agent_config: dict[str, Any] = {
        "display_name": "enterprise-router-on-demand-3lo",
        "description": (
            "Single Root Agent with GitHubSubAgent (GitHub 3LO) "
            "and GoogleWorkspaceSubAgent (Google 3LO)"
        ),
        "identity_type": types.IdentityType.AGENT_IDENTITY,
        "staging_bucket": staging_bucket,
        "requirements": list(PINNED_RUNTIME_REQUIREMENTS),
        "extra_packages": ["enterprise_router_agent"],
        "env_vars": env_vars,
    }
    if psc_network_attachment:
        agent_config["psc_interface_config"] = {
            "network_attachment": psc_network_attachment,
        }
    return agent_config


def deploy_agent_with_identity() -> None:
    project_id = os.environ.get("GCP_PROJECT_ID", "").strip()
    if not project_id:
        sys.exit("Error: GCP_PROJECT_ID must be set in .env or environment.")

    location = (
        os.environ.get("GCP_LOCATION", "").strip()
        or os.environ.get("AUTH_PROVIDER_LOCATION", "").strip()
        or "us-central1"
    )
    auth_provider_location = (
        os.environ.get("AUTH_PROVIDER_LOCATION", "").strip() or location
    )
    staging_bucket = (
        os.environ.get("STAGING_BUCKET", "").strip()
        or os.environ.get("AGENT_STAGING_BUCKET", "").strip()
        or f"gs://{project_id}-agent-staging"
    )
    existing_engine_id = (
        os.environ.get("EXISTING_ENGINE_ID", "").strip()
        or os.environ.get("REASONING_ENGINE_ID", "").strip()
    )
    psc_network_attachment = os.environ.get("PSC_NETWORK_ATTACHMENT", "").strip()
    https_proxy = os.environ.get("HTTPS_PROXY", "").strip()
    no_proxy = os.environ.get("NO_PROXY", DEFAULT_NO_PROXY).strip()
    github_auth_provider = os.environ.get(
        "GITHUB_AUTH_PROVIDER", "github-provider"
    ).strip()
    google_workspace_auth_provider = os.environ.get(
        "GOOGLE_WORKSPACE_AUTH_PROVIDER", "google-workspace-provider"
    ).strip()
    gemini_model = (
        os.environ.get("GEMINI_MODEL", "").strip() or DEFAULT_GEMINI_MODEL
    )
    gemini_location = (
        os.environ.get("GEMINI_LOCATION", "").strip() or DEFAULT_GEMINI_LOCATION
    )

    # Bind SDK defaults to target project rather than ambient gcloud config.
    os.environ["GOOGLE_CLOUD_PROJECT"] = project_id
    os.environ["GOOGLE_CLOUD_LOCATION"] = location
    os.environ["GOOGLE_CLOUD_QUOTA_PROJECT"] = project_id

    print("==================================================================")
    print(" Deploying EnterpriseRouterAgent to Vertex AI Agent Runtime")
    print(f" Project:  {project_id}")
    print(f" Location: {location}")
    print(" Identity: AGENT_IDENTITY (SPIFFE principal)")
    if psc_network_attachment:
        print(f" PSC-I:    {psc_network_attachment}")
    if https_proxy:
        print(f" Proxy:    {https_proxy}")
    print("==================================================================")

    agentplatform.init(project=project_id, location=location, staging_bucket=staging_bucket)

    # v1beta1 is required for AGENT_IDENTITY provisioning.
    client = agentplatform.Client(
        project=project_id,
        location=location,
        http_options=dict(api_version="v1beta1"),
    )

    adk_app = AdkApp(agent=root_agent, enable_tracing=True)

    from google.cloud import storage

    bucket_name = staging_bucket.replace("gs://", "").strip("/")
    storage_client = storage.Client(project=project_id)
    bucket = storage_client.bucket(bucket_name)
    if not bucket.exists():
        print(f"Creating staging bucket gs://{bucket_name} in {location}...")
        storage_client.create_bucket(bucket, location=location)

    # Package enterprise_router_agent from the repo root so imports resolve at top level.
    os.chdir(CURRENT_DIR)

    agent_config = build_agent_config(
        project_id=project_id,
        auth_provider_location=auth_provider_location,
        staging_bucket=staging_bucket,
        github_auth_provider=github_auth_provider,
        google_workspace_auth_provider=google_workspace_auth_provider,
        gemini_model=gemini_model,
        gemini_location=gemini_location,
        psc_network_attachment=psc_network_attachment,
        https_proxy=https_proxy,
        no_proxy=no_proxy,
    )

    if existing_engine_id:
        engine_name = (
            f"projects/{project_id}/locations/{location}"
            f"/reasoningEngines/{existing_engine_id}"
        )
        print(f"Updating existing Reasoning Engine in-place: {engine_name}")
        remote_agent = client.runtimes.update(
            name=engine_name,
            agent=adk_app,
            config=agent_config,
        )
    else:
        remote_agent = client.runtimes.create(
            agent=adk_app,
            config=agent_config,
        )

    resource_name = remote_agent.api_resource.name
    print("\n✓ Agent deployed successfully!")
    print(f"  Reasoning Engine Resource Name: {resource_name}")
    effective_identity = getattr(
        remote_agent.api_resource.spec, "effective_identity", None
    )
    if effective_identity:
        spiffe_member = _format_spiffe_member(effective_identity)
        print(f"  Agent Identity (SPIFFE ID):     {spiffe_member}")
        print("\nNext Step (IAM Binding for Auth Manager Token Vault & Gemini):")
        print(
            "  Grant roles/agentidentity.user and roles/aiplatform.user to the "
            f"SPIFFE ID above on {project_id} "
            f"(Auth Providers: {google_workspace_auth_provider}, {github_auth_provider})."
        )


if __name__ == "__main__":
    deploy_agent_with_identity()
