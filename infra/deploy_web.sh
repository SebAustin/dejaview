#!/usr/bin/env bash
# infra/deploy_web.sh — phase 2 of the DejaView deploy (PLAN.md §2.4, §5).
#
# NOT RUN BY THIS PREPARATION PASS. This script performs real, cost-incurring/resource-
# mutating AWS calls (S3 PutObject, CloudFront CreateInvalidation) and therefore requires
# the same explicit user go-ahead as `sam deploy` — see DEPLOYMENT.md "Gated production
# deploy". It is committed here so the deploy is a single reviewed script, not hand-typed
# commands under time pressure.
#
# Prerequisite: the SAM stack (infra/template.yaml) is already deployed — this script reads
# its CloudFormation outputs (WebBucketName, CloudFrontDistributionId, ApiFunctionUrl) to
# know WHERE to publish and WHAT API URL to bake into the build. That's the ordering
# dependency called out in PLAN.md §2.4/DEPLOYMENT.md: Lambda deploy must happen first.
#
# Usage:
#   STACK_NAME=dejaview-dev AWS_REGION=us-east-1 ./infra/deploy_web.sh
set -euo pipefail

STACK_NAME="${STACK_NAME:?set STACK_NAME to the deployed SAM stack name, e.g. dejaview-dev}"
AWS_REGION="${AWS_REGION:-us-east-1}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "==> Reading stack outputs from ${STACK_NAME} (${AWS_REGION})"
api_url=$(aws cloudformation describe-stacks --stack-name "$STACK_NAME" --region "$AWS_REGION" \
  --query "Stacks[0].Outputs[?OutputKey=='ApiFunctionUrl'].OutputValue" --output text)
bucket=$(aws cloudformation describe-stacks --stack-name "$STACK_NAME" --region "$AWS_REGION" \
  --query "Stacks[0].Outputs[?OutputKey=='WebBucketName'].OutputValue" --output text)
distribution_id=$(aws cloudformation describe-stacks --stack-name "$STACK_NAME" --region "$AWS_REGION" \
  --query "Stacks[0].Outputs[?OutputKey=='CloudFrontDistributionId'].OutputValue" --output text)
domain=$(aws cloudformation describe-stacks --stack-name "$STACK_NAME" --region "$AWS_REGION" \
  --query "Stacks[0].Outputs[?OutputKey=='CloudFrontDomainName'].OutputValue" --output text)

if [[ -z "$api_url" || -z "$bucket" || -z "$distribution_id" ]]; then
  echo "ERROR: one or more required stack outputs were empty — is the stack fully deployed?" >&2
  exit 1
fi

api_url="${api_url%/}" # trim trailing slash — VITE_API_BASE_URL has no trailing slash (web/.env.example)

echo "==> API Function URL : $api_url"
echo "==> Web bucket        : $bucket"
echo "==> CloudFront dist   : $distribution_id"
echo "==> Dashboard URL     : https://$domain"

api_key="${VITE_API_KEY:?set VITE_API_KEY to the same value stored in SSM /dejaview/<stage>/api_key}"

echo "==> Building web/ with production env (VITE_MOCK=0, live API URL baked in)"
(
  cd "$REPO_ROOT/web"
  VITE_MOCK=0 VITE_API_BASE_URL="$api_url" VITE_API_KEY="$api_key" npm run build
)

echo "==> Syncing web/dist to s3://$bucket (deleting stale objects, cache-friendly headers)"
aws s3 sync "$REPO_ROOT/web/dist" "s3://$bucket" --region "$AWS_REGION" --delete \
  --cache-control "public,max-age=31536000,immutable" --exclude "index.html"
# index.html must NOT be long-cached (it's the SPA entry point + points at hashed asset
# names) — sync it separately with no-cache so a redeploy is visible immediately.
aws s3 cp "$REPO_ROOT/web/dist/index.html" "s3://$bucket/index.html" --region "$AWS_REGION" \
  --cache-control "no-cache,no-store,must-revalidate"

echo "==> Invalidating CloudFront cache (PLAN.md §2.4: CreateInvalidation on redeploy)"
aws cloudfront create-invalidation --distribution-id "$distribution_id" --paths "/*" --region "$AWS_REGION"

echo "==> Done. Dashboard: https://$domain"
