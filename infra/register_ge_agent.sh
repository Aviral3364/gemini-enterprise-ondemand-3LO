#!/usr/bin/env bash
# Register the deployed Vertex AI Agent Runtime in a Gemini Enterprise App with ZERO static
# root-level authorizations so 3LO triggers strictly on demand per sub-agent tool.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ -f "${REPO_ROOT}/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${REPO_ROOT}/.env"
  set +a
fi

GE_PROJECT_ID="${GE_PROJECT_ID:-${GE_APP_PROJECT_ID:?Set GE_PROJECT_ID or GE_APP_PROJECT_ID}}"
GE_LOCATION="${GE_LOCATION:-${GE_APP_LOCATION:-global}}"
GE_APP_ID="${GE_APP_ID:?Set GE_APP_ID}"
REASONING_ENGINE_RESOURCE="${REASONING_ENGINE_RESOURCE:?Set REASONING_ENGINE_RESOURCE (projects/.../reasoningEngines/...)}"
AGENT_DISPLAY_NAME="${AGENT_DISPLAY_NAME:-Enterprise Router (On-Demand 3LO)}"
AGENT_DESCRIPTION="${AGENT_DESCRIPTION:-Routes GitHub and Google Workspace requests with per-tool on-demand 3-legged OAuth.}"

if [[ "${GE_LOCATION}" == "global" ]]; then
  DISCOVERY_HOST="https://discoveryengine.googleapis.com"
else
  DISCOVERY_HOST="https://${GE_LOCATION}-discoveryengine.googleapis.com"
fi

ENDPOINT="${DISCOVERY_HOST}/v1alpha/projects/${GE_PROJECT_ID}/locations/${GE_LOCATION}/collections/default_collection/engines/${GE_APP_ID}/assistants/default_assistant/agents"
ACCESS_TOKEN="$(gcloud auth print-access-token)"

# Omit authorizationConfig intentionally: root-level authorizations force upfront OAuth before routing.
PAYLOAD="$(
  DISPLAY_NAME="${AGENT_DISPLAY_NAME}" \
  DESCRIPTION="${AGENT_DESCRIPTION}" \
  REASONING_ENGINE="${REASONING_ENGINE_RESOURCE}" \
  python3 -c '
import json, os
print(json.dumps({
    "displayName": os.environ["DISPLAY_NAME"],
    "description": os.environ["DESCRIPTION"],
    "adkAgentDefinition": {
        "provisionedReasoningEngine": {
            "reasoningEngine": os.environ["REASONING_ENGINE"],
        }
    },
}))
'
)"

echo "==> Registering ADK agent in Gemini Enterprise App (${GE_PROJECT_ID}/${GE_LOCATION}/${GE_APP_ID})"
curl -fsS -X POST \
  -H "Authorization: Bearer ${ACCESS_TOKEN}" \
  -H "Content-Type: application/json" \
  -H "X-Goog-User-Project: ${GE_PROJECT_ID}" \
  "${ENDPOINT}" \
  -d "${PAYLOAD}"
echo ""
