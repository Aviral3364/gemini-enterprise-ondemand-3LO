#!/usr/bin/env bash
# Grant required IAM roles on the Agent Runtime project for:
#   1. Vertex AI Service Agent (PSC-I Network Attachment attachment)
#   2. Cross-project Gemini Enterprise Discovery Engine Service Agent
#   3. Deployed Agent Runtime SPIFFE AGENT_IDENTITY (Auth Manager Token Vault access)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ -f "${REPO_ROOT}/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${REPO_ROOT}/.env"
  set +a
fi

AGENT_PROJECT_ID="${AGENT_PROJECT_ID:-${GCP_PROJECT_ID:?Set AGENT_PROJECT_ID or GCP_PROJECT_ID}}"
AGENT_PROJECT_NUMBER="${AGENT_PROJECT_NUMBER:?Set AGENT_PROJECT_NUMBER}"
GE_PROJECT_NUMBER="${GE_PROJECT_NUMBER:?Set GE_PROJECT_NUMBER}"
AGENT_SPIFFE_IDENTITY="${AGENT_SPIFFE_IDENTITY:-}"

echo "==> Ensuring Vertex AI service identity exists in ${AGENT_PROJECT_ID}"
gcloud beta services identity create \
  --service=aiplatform.googleapis.com \
  --project="${AGENT_PROJECT_ID}"

VERTEX_SA="service-${AGENT_PROJECT_NUMBER}@gcp-sa-aiplatform.iam.gserviceaccount.com"
RE_SA="service-${AGENT_PROJECT_NUMBER}@gcp-sa-aiplatform-re.iam.gserviceaccount.com"
GE_SA="service-${GE_PROJECT_NUMBER}@gcp-sa-discoveryengine.iam.gserviceaccount.com"

# Network Admin lets Vertex AI attach producer PSC interfaces to the consumer Network Attachment.
echo "==> Granting roles/compute.networkAdmin to Vertex AI Service Agent"
gcloud projects add-iam-policy-binding "${AGENT_PROJECT_ID}" \
  --member="serviceAccount:${VERTEX_SA}" \
  --role="roles/compute.networkAdmin" \
  --quiet

# Reasoning Engine SA is created lazily on first deploy; bind if already present.
gcloud projects add-iam-policy-binding "${AGENT_PROJECT_ID}" \
  --member="serviceAccount:${RE_SA}" \
  --role="roles/compute.networkAdmin" \
  --quiet 2>/dev/null || true

# Cross-project Gemini Enterprise invocation + 3LO token finalization permissions.
echo "==> Granting cross-project Discovery Engine Service Agent roles"
for role in roles/discoveryengine.serviceAgent roles/aiplatform.user roles/agentidentity.user; do
  gcloud projects add-iam-policy-binding "${AGENT_PROJECT_ID}" \
    --member="serviceAccount:${GE_SA}" \
    --role="${role}" \
    --quiet
done

if [[ -n "${AGENT_SPIFFE_IDENTITY}" ]]; then
  if [[ "${AGENT_SPIFFE_IDENTITY}" != principal://* ]]; then
    AGENT_SPIFFE_IDENTITY="principal://${AGENT_SPIFFE_IDENTITY}"
  fi
  # Grants the deployed agent's SPIFFE principal Token Vault access and Gemini model invocation.
  echo "==> Granting roles/agentidentity.user and roles/aiplatform.user to AGENT_SPIFFE_IDENTITY"
  for role in roles/agentidentity.user roles/aiplatform.user; do
    gcloud projects add-iam-policy-binding "${AGENT_PROJECT_ID}" \
      --member="${AGENT_SPIFFE_IDENTITY}" \
      --role="${role}" \
      --quiet
  done
else
  echo "Note: AGENT_SPIFFE_IDENTITY is unset. Wait ~60s for IAM propagation before deploying, then re-run with AGENT_SPIFFE_IDENTITY set."
fi
