#!/usr/bin/env bash
# Create Google Cloud Auth Manager 3LO Auth Providers (github-provider and google-workspace-provider).
# Reads OAuth Client IDs and Secrets strictly from environment variables (never commit secrets).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ -f "${REPO_ROOT}/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${REPO_ROOT}/.env"
  set +a
fi

PROJECT_ID="${GCP_PROJECT_ID:?Set GCP_PROJECT_ID in .env or environment}"
LOCATION="${AUTH_PROVIDER_LOCATION:-${GCP_LOCATION:-us-central1}}"
GITHUB_PROVIDER_ID="${GITHUB_AUTH_PROVIDER:-github-provider}"
WORKSPACE_PROVIDER_ID="${GOOGLE_WORKSPACE_AUTH_PROVIDER:-google-workspace-provider}"
# Out-of-the-box Gemini Enterprise App continue URI; replace only for custom UIs.
DEFAULT_CONTINUE_URI="${DEFAULT_CONTINUE_URI:-https://vertexaisearch.cloud.google.com/validateUserId}"

ACCESS_TOKEN="$(gcloud auth print-access-token)"
API_BASE="https://agentidentity.googleapis.com/v1beta/projects/${PROJECT_ID}/locations/${LOCATION}/authProviders"

create_provider() {
  local provider_id="$1"
  local client_id="$2"
  local client_secret="$3"
  local auth_url="$4"
  local token_url="$5"
  local enable_pkce="$6"

  local payload
  payload="$(
    CLIENT_ID="${client_id}" \
    CLIENT_SECRET="${client_secret}" \
    AUTH_URL="${auth_url}" \
    TOKEN_URL="${token_url}" \
    CONTINUE_URI="${DEFAULT_CONTINUE_URI}" \
    ENABLE_PKCE="${enable_pkce}" \
    python3 -c '
import json, os
oauth = {
    "clientId": os.environ["CLIENT_ID"],
    "clientSecret": os.environ["CLIENT_SECRET"],
    "authorizationUrl": os.environ["AUTH_URL"],
    "tokenUrl": os.environ["TOKEN_URL"],
    "defaultContinueUri": os.environ["CONTINUE_URI"],
}
if os.environ["ENABLE_PKCE"] == "true":
    oauth["enablePkce"] = True
print(json.dumps({"authProviderTypeParams": {"threeLeggedOauth": oauth}}))
'
  )"

  echo "==> Creating Auth Provider: ${provider_id} (${LOCATION})"
  local resp_file http_code
  resp_file="$(mktemp)"
  http_code="$(curl -sS -o "${resp_file}" -w '%{http_code}' -X POST \
    -H "Authorization: Bearer ${ACCESS_TOKEN}" \
    -H "Content-Type: application/json" \
    -H "X-Goog-User-Project: ${PROJECT_ID}" \
    "${API_BASE}?authProviderId=${provider_id}" \
    -d "${payload}")"

  if [[ "${http_code}" =~ ^2 ]]; then
    echo "    Created ${provider_id} (HTTP ${http_code})."
  else
    echo "    API returned HTTP ${http_code}:" >&2
    cat "${resp_file}" >&2
    echo "" >&2
    echo "    Fallback: create '${provider_id}' in Cloud Console -> Agent Registry -> Identity -> + Add auth provider (OAuth 3-legged) with Default Continue URI: ${DEFAULT_CONTINUE_URI}" >&2
  fi
  rm -f "${resp_file}"

  echo "    Register this callback URL in your OAuth app:"
  echo "      https://agentidentitycredentials.googleapis.com/v1/projects/${PROJECT_ID}/locations/${LOCATION}/authProviders/${provider_id}/oauthcallback"
}

if [[ -n "${GITHUB_OAUTH_CLIENT_ID:-}" && -n "${GITHUB_OAUTH_CLIENT_SECRET:-}" ]]; then
  create_provider \
    "${GITHUB_PROVIDER_ID}" \
    "${GITHUB_OAUTH_CLIENT_ID}" \
    "${GITHUB_OAUTH_CLIENT_SECRET}" \
    "https://github.com/login/oauth/authorize" \
    "https://github.com/login/oauth/access_token" \
    "false"
else
  echo "Skipping ${GITHUB_PROVIDER_ID}: set GITHUB_OAUTH_CLIENT_ID and GITHUB_OAUTH_CLIENT_SECRET to create via REST."
fi

if [[ -n "${GOOGLE_OAUTH_CLIENT_ID:-}" && -n "${GOOGLE_OAUTH_CLIENT_SECRET:-}" ]]; then
  create_provider \
    "${WORKSPACE_PROVIDER_ID}" \
    "${GOOGLE_OAUTH_CLIENT_ID}" \
    "${GOOGLE_OAUTH_CLIENT_SECRET}" \
    "https://accounts.google.com/o/oauth2/v2/auth" \
    "https://oauth2.googleapis.com/token" \
    "true"
else
  echo "Skipping ${WORKSPACE_PROVIDER_ID}: set GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET to create via REST."
fi
