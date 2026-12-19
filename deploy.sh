#!/usr/bin/env bash
# Deploy one agent folder to Cloud Run and print its live URL.
# Usage: ./deploy.sh agents/my_agent [extra adk options, e.g. --a2a or --env KEY=VALUE]
set -euo pipefail
cd "$(dirname "$0")"

AGENT_DIR="${1:?Usage: ./deploy.sh agents/<your_agent> [--a2a]}"
shift
[ -f "$AGENT_DIR/agent.py" ] || { echo "$AGENT_DIR has no agent.py"; exit 1; }
set -a; source .env; set +a

NAME=$(basename "$AGENT_DIR")
SERVICE=$(echo "$NAME" | tr '_' '-')
REGION="${GOOGLE_CLOUD_LOCATION:-asia-south1}"

# Cost guard: scales to zero when idle and never runs more than 2 small instances,
# so a day of testing stays well inside the $5 credit.
adk deploy cloud_run \
  --project "$GOOGLE_CLOUD_PROJECT" --region "$REGION" \
  --service_name "$SERVICE" --with_ui "$@" \
  --env GOOGLE_GENAI_USE_ENTERPRISE=0 \
  "$AGENT_DIR" \
  -- --allow-unauthenticated --min-instances=0 --max-instances=2 --memory=512Mi \
     --set-secrets=GOOGLE_API_KEY=GOOGLE_API_KEY:latest

URL=$(gcloud run services describe "$SERVICE" --region "$REGION" --format='value(status.url)')
echo
echo "Your agent is live: $URL"
echo "Open it, pick \"$NAME\" in the top-left, and say hi."
