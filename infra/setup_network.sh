#!/usr/bin/env bash
# Provision single-subnet VPC, PSC-I Network Attachment, Cloud NAT, internal Squid egress proxy,
# deny-all egress firewall, and GCS staging bucket for Vertex AI Agent Runtime.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ -f "${REPO_ROOT}/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${REPO_ROOT}/.env"
  set +a
fi

PROJECT_ID="${GCP_PROJECT_ID:?Set GCP_PROJECT_ID in .env or environment}"
REGION="${GCP_LOCATION:-us-central1}"
ZONE="${PROXY_ZONE:-${REGION}-a}"
VPC_NAME="${VPC_NAME:-vpc-ondemand3lo-secure}"
SUBNET_NAME="${SUBNET_NAME:-subnet-agent-${REGION}}"
SUBNET_RANGE="${SUBNET_RANGE:-10.10.0.0/24}"
NETWORK_ATTACHMENT_NAME="${NETWORK_ATTACHMENT_NAME:-na-agent-runtime}"
NAT_IP_NAME="${NAT_IP_NAME:-ip-nat-egress}"
ROUTER_NAME="${ROUTER_NAME:-cr-ondemand3lo}"
NAT_NAME="${NAT_NAME:-nat-ondemand3lo}"
PROXY_SA_NAME="${PROXY_SA_NAME:-sa-egress-proxy}"
PROXY_VM_NAME="${PROXY_VM_NAME:-vm-egress-proxy}"
STAGING_BUCKET="${STAGING_BUCKET:-gs://${PROJECT_ID}-agent-staging}"
ALLOWED_EGRESS_DOMAINS="${ALLOWED_EGRESS_DOMAINS:-api.github.com}"

echo "==> Enabling required APIs in ${PROJECT_ID}"
gcloud services enable \
  compute.googleapis.com \
  aiplatform.googleapis.com \
  discoveryengine.googleapis.com \
  agentidentity.googleapis.com \
  agentidentitycredentials.googleapis.com \
  calendar-json.googleapis.com \
  drive.googleapis.com \
  gmail.googleapis.com \
  --project="${PROJECT_ID}"

echo "==> Creating custom VPC, private subnet, and PSC Network Attachment"
gcloud compute networks create "${VPC_NAME}" \
  --project="${PROJECT_ID}" \
  --subnet-mode=custom

# Private Google Access lets internal-only VMs reach Google APIs without external IPs.
gcloud compute networks subnets create "${SUBNET_NAME}" \
  --project="${PROJECT_ID}" \
  --network="${VPC_NAME}" \
  --region="${REGION}" \
  --range="${SUBNET_RANGE}" \
  --enable-private-ip-google-access

# ACCEPT_MANUAL prevents unauthorized producer tenants from attaching to this consumer subnet.
gcloud compute network-attachments create "${NETWORK_ATTACHMENT_NAME}" \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --subnets="${SUBNET_NAME}" \
  --connection-preference=ACCEPT_MANUAL

echo "==> Creating static NAT IP, Cloud Router, and Cloud NAT"
gcloud compute addresses create "${NAT_IP_NAME}" \
  --project="${PROJECT_ID}" \
  --region="${REGION}"

gcloud compute routers create "${ROUTER_NAME}" \
  --project="${PROJECT_ID}" \
  --network="${VPC_NAME}" \
  --region="${REGION}"

gcloud compute routers nats create "${NAT_NAME}" \
  --project="${PROJECT_ID}" \
  --router="${ROUTER_NAME}" \
  --region="${REGION}" \
  --nat-custom-subnet-ip-ranges="${SUBNET_NAME}" \
  --nat-external-ip-pool="${NAT_IP_NAME}" \
  --enable-logging

echo "==> Creating egress proxy service account and firewall rules"
gcloud iam service-accounts create "${PROXY_SA_NAME}" \
  --project="${PROJECT_ID}" \
  --display-name="Agent Runtime Egress Proxy SA"

PROXY_SA_EMAIL="${PROXY_SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:${PROXY_SA_EMAIL}" \
  --role="roles/logging.logWriter" \
  --quiet

gcloud compute firewall-rules create fw-allow-psc-to-proxy \
  --project="${PROJECT_ID}" \
  --network="${VPC_NAME}" \
  --direction=INGRESS \
  --priority=1000 \
  --action=ALLOW \
  --rules=tcp:3128 \
  --source-ranges="${SUBNET_RANGE}" \
  --target-tags=egress-proxy

# 35.235.240.0/20 is Google's IAP TCP forwarding range for SSH without public IPs.
gcloud compute firewall-rules create fw-allow-iap-ssh-proxy \
  --project="${PROJECT_ID}" \
  --network="${VPC_NAME}" \
  --direction=INGRESS \
  --priority=1000 \
  --action=ALLOW \
  --rules=tcp:22 \
  --source-ranges=35.235.240.0/20 \
  --target-tags=egress-proxy

# Port 80 is temporary for Debian apt-get install squid and is dropped after verification.
gcloud compute firewall-rules create fw-allow-proxy-egress \
  --project="${PROJECT_ID}" \
  --network="${VPC_NAME}" \
  --direction=EGRESS \
  --priority=1000 \
  --action=ALLOW \
  --rules=tcp:443,tcp:80,udp:53,tcp:53 \
  --target-tags=egress-proxy \
  --destination-ranges=0.0.0.0/0

gcloud compute firewall-rules create fw-deny-all-egress \
  --project="${PROJECT_ID}" \
  --network="${VPC_NAME}" \
  --direction=EGRESS \
  --priority=65534 \
  --action=DENY \
  --rules=all \
  --destination-ranges=0.0.0.0/0

echo "==> Creating internal-only Shielded Squid egress proxy VM"
STARTUP_SCRIPT="$(cat <<EOF
#!/usr/bin/env bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y squid
cat > /etc/squid/squid.conf <<'SQUIDCONF'
http_port 3128
acl localnet src ${SUBNET_RANGE} 127.0.0.1/32
acl SSL_ports port 443
acl CONNECT method CONNECT
acl allowed_domains dstdomain ${ALLOWED_EGRESS_DOMAINS}
http_access deny !SSL_ports
http_access allow localnet CONNECT allowed_domains
http_access deny all
access_log stdio:/var/log/squid/access.log
SQUIDCONF
systemctl enable squid
systemctl restart squid
EOF
)"

# --no-address and Shielded VM flags satisfy compute.vmExternalIpAccess and requireShieldedVm org policies.
gcloud compute instances create "${PROXY_VM_NAME}" \
  --project="${PROJECT_ID}" \
  --zone="${ZONE}" \
  --machine-type=e2-micro \
  --subnet="${SUBNET_NAME}" \
  --no-address \
  --image-family=debian-12 \
  --image-project=debian-cloud \
  --shielded-secure-boot \
  --shielded-vtpm \
  --shielded-integrity-monitoring \
  --service-account="${PROXY_SA_EMAIL}" \
  --tags=egress-proxy \
  --metadata="startup-script=${STARTUP_SCRIPT}"

PROXY_IP="$(gcloud compute instances describe "${PROXY_VM_NAME}" \
  --project="${PROJECT_ID}" \
  --zone="${ZONE}" \
  --format='value(networkInterfaces[0].networkIP)')"

# PSC Interface NICs cannot carry GCE tags, so VPC-wide deny-all egress blocks them unless explicitly allowed to the proxy IP.
gcloud compute firewall-rules create fw-allow-psc-egress-to-proxy \
  --project="${PROJECT_ID}" \
  --network="${VPC_NAME}" \
  --direction=EGRESS \
  --priority=1000 \
  --action=ALLOW \
  --rules=tcp:3128 \
  --destination-ranges="${PROXY_IP}/32" \
  --quiet

echo "==> Waiting for Squid to initialize on ${PROXY_VM_NAME}"
squid_ready=false
for _ in $(seq 1 24); do
  # Check our custom allowlist config so we do not match Debian's initial default squid start.
  if gcloud compute ssh "${PROXY_VM_NAME}" \
    --project="${PROJECT_ID}" \
    --zone="${ZONE}" \
    --tunnel-through-iap \
    --command="grep -q allowed_domains /etc/squid/squid.conf && systemctl is-active --quiet squid" 2>/dev/null; then
    squid_ready=true
    break
  fi
  sleep 10
done
if [[ "${squid_ready}" != "true" ]]; then
  echo "Error: Squid did not become ready on ${PROXY_VM_NAME} within 240s." >&2
  exit 1
fi

echo "==> Verifying Squid allowlist (api.github.com -> 200, example.com -> 403)"
gcloud compute ssh "${PROXY_VM_NAME}" \
  --project="${PROJECT_ID}" \
  --zone="${ZONE}" \
  --tunnel-through-iap \
  --command="echo -n 'api.github.com: '; curl -x http://127.0.0.1:3128 -s -o /dev/null -w '%{http_code}\n' https://api.github.com/zen; echo -n 'example.com: '; curl -x http://127.0.0.1:3128 -s -o /dev/null -w '%{http_code}\n' https://example.com"

echo "==> Tightening proxy egress firewall (dropping TCP 80)"
gcloud compute firewall-rules update fw-allow-proxy-egress \
  --project="${PROJECT_ID}" \
  --rules=tcp:443,udp:53,tcp:53

echo "==> Creating GCS staging bucket (${STAGING_BUCKET})"
gcloud storage buckets create "${STAGING_BUCKET}" \
  --project="${PROJECT_ID}" \
  --location="${REGION}" \
  --uniform-bucket-level-access \
  --public-access-prevention || true

NAT_IP="$(gcloud compute addresses describe "${NAT_IP_NAME}" \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --format='value(address)')"
NA_PATH="projects/${PROJECT_ID}/regions/${REGION}/networkAttachments/${NETWORK_ATTACHMENT_NAME}"

echo ""
echo "Network provisioning complete. Add to .env:"
echo "  PSC_NETWORK_ATTACHMENT=${NA_PATH}"
echo "  HTTPS_PROXY=http://${PROXY_IP}:3128"
echo "  # Static Cloud NAT egress IP: ${NAT_IP}"
