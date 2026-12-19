#!/usr/bin/env bash
# Track 2: deploy the helper with an A2A endpoint, then deploy the lead pointing at it.
# Usage: ./deploy_a2a.sh [helper_dir] [lead_dir]
set -euo pipefail
cd "$(dirname "$0")"

HELPER_DIR="${1:-agents/a2a_helper}"
LEAD_DIR="${2:-agents/a2a_lead}"
set -a; source .env; set +a
REGION="${GOOGLE_CLOUD_LOCATION:-asia-south1}"
HELPER=$(basename "$HELPER_DIR")
HELPER_SERVICE=$(echo "$HELPER" | tr '_' '-')

# The agent card has to carry the helper's public URL, which only exists after the
# first deploy. So: deploy, read the URL, write it into agent.json, deploy again.
./deploy.sh "$HELPER_DIR" --a2a
HELPER_URL=$(gcloud run services describe "$HELPER_SERVICE" --region "$REGION" --format='value(status.url)')
python3 - "$HELPER_DIR/agent.json" "$HELPER_URL/a2a/$HELPER" <<'EOF'
import json, sys
path, url = sys.argv[1], sys.argv[2]
card = json.load(open(path))
card["url"] = url
json.dump(card, open(path, "w"), indent=2)
EOF
./deploy.sh "$HELPER_DIR" --a2a

CARD="$HELPER_URL/a2a/$HELPER/.well-known/agent-card.json"
./deploy.sh "$LEAD_DIR" --env "HELPER_CARD_URL=$CARD"
echo "Helper card: $CARD"
