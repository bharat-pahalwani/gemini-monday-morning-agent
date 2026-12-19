#!/usr/bin/env bash
# One-time setup for your Google Cloud project. Safe to run again.
set -euo pipefail
cd "$(dirname "$0")"

[ -f .env ] || { echo "No .env found. Run: cp .env.example .env  and fill it in."; exit 1; }
set -a; source .env; set +a
: "${GOOGLE_CLOUD_PROJECT:?Set GOOGLE_CLOUD_PROJECT in .env}"
: "${GOOGLE_API_KEY:?Set GOOGLE_API_KEY in .env}"
[[ "$GOOGLE_API_KEY" == paste-* ]] && { echo "Put your real Gemini API key in .env first."; exit 1; }

echo "==> Using project $GOOGLE_CLOUD_PROJECT"
gcloud config set project "$GOOGLE_CLOUD_PROJECT" >/dev/null

echo "==> Turning on the services we need (takes a minute the first time)"
gcloud services enable run.googleapis.com cloudbuild.googleapis.com \
  artifactregistry.googleapis.com secretmanager.googleapis.com

PROJECT_NUMBER=$(gcloud projects describe "$GOOGLE_CLOUD_PROJECT" --format='value(projectNumber)')
SA="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"

echo "==> Letting Cloud Build build your agent"
gcloud projects add-iam-policy-binding "$GOOGLE_CLOUD_PROJECT" \
  --member="serviceAccount:$SA" --role="roles/cloudbuild.builds.builder" --condition=None >/dev/null

echo "==> Storing your Gemini API key as a secret (never inside your code)"
if gcloud secrets describe GOOGLE_API_KEY >/dev/null 2>&1; then
  printf '%s' "$GOOGLE_API_KEY" | gcloud secrets versions add GOOGLE_API_KEY --data-file=- >/dev/null
else
  printf '%s' "$GOOGLE_API_KEY" | gcloud secrets create GOOGLE_API_KEY --data-file=- >/dev/null
fi
gcloud secrets add-iam-policy-binding GOOGLE_API_KEY \
  --member="serviceAccount:$SA" --role="roles/secretmanager.secretAccessor" >/dev/null

echo
echo "All set! Now deploy an agent:  ./deploy.sh agents/my_agent"
