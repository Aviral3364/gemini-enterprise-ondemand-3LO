# On-Demand 3-Legged OAuth for Multi-Agent Systems in Gemini Enterprise

A modular, production-patterned multi-agent **Google ADK** assistant (`DigitalAssistant`) deployed to **Agent Runtime (Gemini Enterprise Agent Platform)** with cryptographic **`AGENT_IDENTITY` (SPIFFE)**, registered in the native **Gemini Enterprise App** with **per-tool on-demand 3-legged OAuth (3LO)** via **Google Cloud Auth Manager Token Vault**, and isolated behind **Private Service Connect Interface (PSC-I) + single-subnet allowlisted egress networking**.

> **Attribution:** Built as a modular extension on top of Neeraj Agrawal's `EnterpriseRouterAgent` pattern (`03_adk_agent_oauth/`) from [gemini-enterprise-custom-ui-auth](https://github.com/MagnIeeT/gemini-enterprise-custom-ui-auth) and companion Google Developers Blog post, [How to handle user, connector, and agent auth in Gemini Enterprise with a custom UI](https://developers.googleblog.com/en/how-to-handle-user-connector-and-agent-auth-in-gemini-enterprise-with-a-custom-ui/). See [NOTICE](NOTICE) for full credit. For Custom UI integration (`:streamAssist` + `:validateUserAuthorization`), refer directly to Neeraj's repository.

---

## Architecture

![On-Demand 3LO Multi-Agent Architecture in Gemini Enterprise](docs/diagrams/01_multi_agent_on_demand_3lo_architecture.png)

### Static Root-Level 3LO vs. On-Demand Sub-Agent 3LO

| Dimension | Static Root-Level 3LO | On-Demand Sub-Agent 3LO (This Repo) |
| :--- | :--- | :--- |
| **Consent timing** | Upfront before turn 1 for every provider | Lazily, only when routed to a specialist |
| **Missing SaaS accounts** | Blocked until all providers are authorized | Sign in only to systems actually queried |
| **Agent registration** | Static root authorization attached | Zero static root auth; auth declared per tool |
| **User trust & least privilege** | Requests broad access to unused systems upfront | Requests access only when the user sees why in context |
| **Adding a specialist** | Forces re-authorization for all users | Prompts only users who invoke the new specialist |

### How On-Demand 3LO Works

| Component | Design Choice | Why |
| :--- | :--- | :--- |
| **Root Router** (`DigitalAssistant`) | Native ADK `sub_agents` (`transfer_to_agent`) | `AgentTool` runs specialists in an isolated loop and swallows `adk_request_credential` interrupts; native `sub_agents` bubbles them up to Gemini Enterprise so inline consent cards render. |
| **Gemini Enterprise Registration** | Zero static root `authorizationConfig` | Root authorizations force upfront OAuth for every tool before routing. Omitting them triggers consent only for the invoked specialist's provider. |
| **Tools** (`GcpAuthenticatedFunctionTool`) | Wraps `AuthenticatedFunctionTool` + `GcpAuthProviderScheme` | Re-registers `GcpAuthProvider()` on deserialized Agent Runtime workers and strips `credential` from LLM tool schemas. |
| **Identity** (`AGENT_IDENTITY`) | Cryptographic SPIFFE principal | Authenticates the running agent to Google Cloud Auth Manager Token Vault (`roles/agentidentity.user`) while downstream SaaS APIs enforce the signed-in user's delegated 3LO scopes. |

### Sub-Agents & OAuth Providers

1. **`GitHubSubAgent`** (`github-provider`, scopes: `read:user`, `repo`):
   - `list_my_repos`, `list_repo_commits`, `list_repo_issues` (GitHub REST API)
2. **`GoogleWorkspaceSubAgent`** (`google-workspace-provider`, scopes: `openid`, `userinfo.email`, `calendar.events`, `drive.readonly`, `gmail.readonly`):
   - `get_google_user_info`, `list_upcoming_events`, `create_calendar_event`, `search_drive_files`, `search_emails`

---

## Secure Single-Subnet Network Topology

![Secure Single-Subnet Network & Cloud Topology](docs/diagrams/02_network_and_cloud_topology.png)

- **PSC-I (`psc_interface_config`):** Connects the Google-managed Agent Runtime directly to a consumer Network Attachment (`ACCEPT_MANUAL`) inside a single private subnet (`--enable-private-ip-google-access`, zero public IPs).
- **FQDN Allowlist Proxy:** `vm-egress-proxy` (internal-only Shielded Debian VM running Squid on TCP `3128`) permits HTTPS `CONNECT` exclusively to `api.github.com`; `fw-allow-psc-egress-to-proxy` allows untagged PSC Interface NICs egress only to `<PROXY_IP>/32:3128` while `fw-deny-all-egress` (priority `65534`) blocks all other egress.
- **Cloud NAT + Static IP:** External SaaS egress exits through Cloud NAT on a deterministic static IP for enterprise firewall allowlisting.
- **Direct Google API Path:** `NO_PROXY=googleapis.com,169.254.169.254,metadata.google.internal` keeps Gemini, Auth Manager, and Google Workspace traffic on Google's private network instead of hairpinning through the proxy.

---

## Repository Layout

```text
.
├── NOTICE                                  # Upstream attribution to Neeraj Agrawal
├── .env.example                            # Parameterized environment template (no secrets)
├── pyproject.toml                          # Package metadata, pytest, and ruff configuration
├── requirements.txt                        # Pinned ADK / Agent Runtime dependencies + pytest
├── deploy_agent_runtime.py                 # Deploys DigitalAssistant with AGENT_IDENTITY + PSC-I
├── digital_assistant/
│   ├── __init__.py                         # Exports root_agent
│   ├── config.py                           # Frozen AgentSettings dataclass and global Gemini model factory
│   ├── auth.py                             # GcpAuthenticatedFunctionTool, token extraction, proxy-aware HTTP
│   ├── agent.py                            # DigitalAssistant wiring GitHub + Workspace sub_agents
│   ├── tools/
│   │   ├── __init__.py                     # Re-exports wrapped 3LO tool instances and scopes
│   │   ├── github_tools.py                 # GitHub REST tools (repos, commits, issues)
│   │   └── workspace_tools.py              # Google Workspace tools (userinfo, Calendar, Drive, Gmail)
│   └── sub_agents/
│       ├── __init__.py                     # Exports GitHubSubAgent and GoogleWorkspaceSubAgent
│       ├── github_agent.py                 # GitHubSubAgent definition
│       └── workspace_agent.py              # GoogleWorkspaceSubAgent definition
├── infra/
│   ├── setup_network.sh                    # APIs, VPC, subnet, Network Attachment, NAT, Squid proxy, bucket
│   ├── grant_iam.sh                        # Vertex AI SA, cross-project GE SA, and SPIFFE AGENT_IDENTITY IAM
│   ├── setup_auth_providers.sh             # Auth Manager 3LO providers (defaultContinueUri -> GE validateUserId)
│   └── register_ge_agent.sh                # Registers ADK agent in Gemini Enterprise (zero static root auth)
├── tests/
│   ├── test_auth.py                        # Settings, token extraction, worker re-registration, proxy routing
│   ├── test_github_tools.py                # Mocked GitHub tool and error-handling tests
│   ├── test_workspace_tools.py             # Mocked Calendar, Drive, Gmail, and userinfo tool tests
│   └── test_agent_wiring.py                # Sub-agent routing, global Gemini cloudpickle, and deploy config
└── docs/diagrams/                          # Publication-grade Vector SVGs + high-DPI PNGs
```

---

## Prerequisites

- **Google Cloud project** with billing enabled for Agent Runtime, Auth Manager, and VPC networking.
- **Gemini Enterprise App** (in the same project or another project within the same Google Cloud organization) with `roles/discoveryengine.admin` to register the agent.
- **OAuth 2.0 Apps:**
  - A **GitHub OAuth App** (Developer Settings → OAuth Apps).
  - A **Google Cloud OAuth 2.0 Web Client** (APIs & Services → Credentials, with Calendar, Drive, and Gmail APIs enabled).
- **Local tooling:** Python 3.11+ and the `gcloud` CLI authenticated with permissions to provision infrastructure and deploy Agent Runtime.

---

## Quickstart

### 1. Local Environment & Unit Tests

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Fill in your project IDs, project numbers, and Gemini Enterprise App ID in .env

python3 -m pytest -v
```

### 2. Provision Network, Proxy & Pre-Deploy IAM

```bash
# Enable APIs, create single-subnet VPC, PSC Network Attachment, Cloud NAT, Squid proxy, and staging bucket
bash infra/setup_network.sh

# Add printed PSC_NETWORK_ATTACHMENT and HTTPS_PROXY values to .env, then grant pre-deploy IAM
bash infra/grant_iam.sh
```

### 3. Configure 3LO Auth Providers

Export your GitHub and Google OAuth client credentials in your shell (or `.env`, which is gitignored) and create both providers with `defaultContinueUri=https://vertexaisearch.cloud.google.com/validateUserId`:

```bash
bash infra/setup_auth_providers.sh
```

Register each printed `https://agentidentitycredentials.googleapis.com/v1/.../oauthcallback` URL as an authorized redirect URI in your GitHub OAuth App and Google Cloud OAuth Client.

### 4. Deploy Agent Runtime & Bind SPIFFE Identity

```bash
python3 deploy_agent_runtime.py
```

Copy the printed `Reasoning Engine Resource Name` (`REASONING_ENGINE_RESOURCE`) and `Agent Identity (SPIFFE ID)` (`AGENT_SPIFFE_IDENTITY`) into `.env`, then grant Token Vault access and register the agent in Gemini Enterprise:

```bash
bash infra/grant_iam.sh
bash infra/register_ge_agent.sh
```

---

## 3-Turn Demo in Gemini Enterprise

Open your Gemini Enterprise App and select **Digital Assistant (On-Demand 3LO)**:

1. **Turn 1 — GitHub only:**
   > *"List my 5 most recently updated GitHub repositories."*
   - Routes to `GitHubSubAgent`. Prompts **only** for `github-provider` 3LO consent; `google-workspace-provider` is never requested.
2. **Turn 2 — Google Workspace only:**
   > *"Show my next 5 upcoming Google Calendar events and search Gmail for recent deployment updates."*
   - Routes to `GoogleWorkspaceSubAgent`. Prompts **only** for `google-workspace-provider` 3LO consent.
3. **Turn 3 — Cross-system synthesis (zero prompts):**
   > *"Check open issues in `<owner>/<repo>` on GitHub and schedule a 30-minute triage meeting on my Google Calendar tomorrow at 10:00 AM UTC."*
   - Reuses both vaulted tokens silently from Google Cloud Auth Manager Token Vault with no additional OAuth popups.

---

## Key Implementation Notes

- **Wire specialists via `sub_agents`, not `AgentTool`:** Native sub-agents preserve `adk_request_credential` interrupts inside the root invocation stream so Gemini Enterprise renders inline consent cards.
- **PSC-I NICs do not carry VM network tags:** When enforcing a VPC-wide `DENY` egress rule (`fw-deny-all-egress`), you must include a dedicated egress rule (`fw-allow-psc-egress-to-proxy`) allowing TCP `3128` to the proxy's internal IP without requiring source tags.
- **Fresh Vertex AI service identity IAM propagation:** On a brand-new project, wait ~60 seconds after running `gcloud beta services identity create --service=aiplatform.googleapis.com` and granting `roles/compute.networkAdmin` before running `deploy_agent_runtime.py`.

---

## Disclaimer

This repository is provided as a reference sample for educational and architectural demonstration purposes and is not an officially supported Google product. Never commit `.env` files or OAuth client secrets.
