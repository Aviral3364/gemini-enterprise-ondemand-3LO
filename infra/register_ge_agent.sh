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

post_agent() {
  local token="$1"
  local resp_file="$2"
  curl -sS -o "${resp_file}" -w '%{http_code}' -X POST \
    -H "Authorization: Bearer ${token}" \
    -H "Content-Type: application/json" \
    -H "X-Goog-User-Project: ${GE_PROJECT_ID}" \
    "${ENDPOINT}" \
    -d "${PAYLOAD}"
}

echo "==> Registering ADK agent in Gemini Enterprise App (${GE_PROJECT_ID}/${GE_LOCATION}/${GE_APP_ID})"
RESP_FILE="$(mktemp)"
trap 'rm -f "${RESP_FILE}"' EXIT

TOKEN_SOURCE="gcloud"
ACCESS_TOKEN="${ACCESS_TOKEN:-$(gcloud auth print-access-token 2>/dev/null || true)}"
if [[ -z "${ACCESS_TOKEN}" ]]; then
  TOKEN_SOURCE="adc"
  ACCESS_TOKEN="$(gcloud auth application-default print-access-token)"
fi

HTTP_CODE="$(post_agent "${ACCESS_TOKEN}" "${RESP_FILE}")"
# CBA/mTLS gcloud tokens can return 401/403 on REST curl; retry with ADC when available.
if [[ "${TOKEN_SOURCE}" == "gcloud" && ( "${HTTP_CODE}" == "401" || "${HTTP_CODE}" == "403" ) ]]; then
  ADC_TOKEN="$(gcloud auth application-default print-access-token 2>/dev/null || true)"
  if [[ -n "${ADC_TOKEN}" ]]; then
    echo "    Retrying with application-default credentials (HTTP ${HTTP_CODE} with gcloud token)..."
    HTTP_CODE="$(post_agent "${ADC_TOKEN}" "${RESP_FILE}")"
  fi
fi

cat "${RESP_FILE}"
echo ""
if [[ ! "${HTTP_CODE}" =~ ^2 ]]; then
  echo "Error: Agent registration failed with HTTP ${HTTP_CODE}." >&2
  exit 1
fi
