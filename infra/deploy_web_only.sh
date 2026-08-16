#!/usr/bin/env bash
# infra/deploy_web_only.sh — standalone static-dashboard deploy (infra/web-only.yaml).
#
# WHAT THIS DOES:
#   1. Deploys infra/web-only.yaml (a private S3 bucket + OAC-restricted CloudFront
#      distribution + security-headers policy + SPA-routing fallback). No SAM Transform, no
#      packaging step needed — it's plain CloudFormation resources, deployed with
#      `aws cloudformation deploy`.
#   2. Builds web/ with VITE_MOCK=1 (in-memory fixture data, no backend calls, visible "DEMO"
#      badge in the UI so the dashboard is honestly labelled).
#   3. Syncs web/dist to the stack's S3 bucket and invalidates the CloudFront cache.
#
# WHAT THIS DOES NOT DO (out of scope by design — see infra/web-only.yaml's Description):
#   - No Lambda (api or agent), no API Gateway/Function URL, no Bedrock IAM grants, no SSM
#     SecureString parameters, no AWS::Budgets alarm. Those live only in infra/template.yaml
#     and require a provisioned CockroachDB Cloud cluster + pre-created SSM secrets that do
#     not exist yet. This script/template cannot and does not touch that stack.
#   - No custom domain / ACM certificate — the distribution uses the default
#     *.cloudfront.net certificate.
#
# GATED: this script performs real, cost-incurring/resource-creating AWS API calls
# (CloudFormation stack create/update, S3 PutObject, CloudFront CreateInvalidation). Per repo
# convention (see infra/deploy_web.sh), it requires an explicit human go-ahead before running
# — it is committed so the deploy is one reviewed script, not hand-typed commands under time
# pressure, NOT so it can be run unattended.
#
# Usage (after explicit go-ahead):
#   STACK_NAME=dejaview-web AWS_REGION=us-east-1 ./infra/deploy_web_only.sh
set -euo pipefail

STACK_NAME="${STACK_NAME:-dejaview-web}"
AWS_REGION="${AWS_REGION:-us-east-1}"
STAGE="${STAGE:-demo}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "==> [1/5] Validating infra/web-only.yaml (dry run, no resources touched)"
sam validate --lint -t "$REPO_ROOT/infra/web-only.yaml" --region "$AWS_REGION"

echo "==> [2/5] Deploying infra/web-only.yaml as stack '$STACK_NAME' ($AWS_REGION, stage=$STAGE)"
aws cloudformation deploy \
  --template-file "$REPO_ROOT/infra/web-only.yaml" \
  --stack-name "$STACK_NAME" \
  --region "$AWS_REGION" \
  --parameter-overrides "Stage=$STAGE" \
  --tags Project=dejaview Component=web-only ManagedBy=cloudformation \
  --no-fail-on-empty-changeset

bucket=$(aws cloudformation describe-stacks --stack-name "$STACK_NAME" --region "$AWS_REGION" \
  --query "Stacks[0].Outputs[?OutputKey=='WebBucketName'].OutputValue" --output text)
distribution_id=$(aws cloudformation describe-stacks --stack-name "$STACK_NAME" --region "$AWS_REGION" \
  --query "Stacks[0].Outputs[?OutputKey=='CloudFrontDistributionId'].OutputValue" --output text)
domain=$(aws cloudformation describe-stacks --stack-name "$STACK_NAME" --region "$AWS_REGION" \
  --query "Stacks[0].Outputs[?OutputKey=='CloudFrontDomainName'].OutputValue" --output text)

if [[ -z "$bucket" || -z "$distribution_id" || -z "$domain" ]]; then
  echo "ERROR: one or more required stack outputs were empty — did the deploy succeed?" >&2
  exit 1
fi

echo "==> Web bucket      : $bucket"
echo "==> CloudFront dist : $distribution_id"
echo "==> Dashboard URL   : https://$domain"

echo "==> [3/5] Building web/ in mock mode (VITE_MOCK=1 — fixture data only, no backend, DEMO badge visible)"
(
  cd "$REPO_ROOT/web"
  VITE_MOCK=1 npm run build
)

echo "==> [4/5] Syncing web/dist to s3://$bucket (deleting stale objects, cache-friendly headers)"
aws s3 sync "$REPO_ROOT/web/dist" "s3://$bucket" --region "$AWS_REGION" --delete \
  --cache-control "public,max-age=31536000,immutable" --exclude "index.html"
# index.html must NOT be long-cached (it's the SPA entry point + points at hashed asset
# names) — sync it separately with no-cache so a redeploy is visible immediately.
aws s3 cp "$REPO_ROOT/web/dist/index.html" "s3://$bucket/index.html" --region "$AWS_REGION" \
  --cache-control "no-cache,no-store,must-revalidate"

echo "==> [5/5] Invalidating CloudFront cache"
aws cloudfront create-invalidation --distribution-id "$distribution_id" --paths "/*" --region "$AWS_REGION"

echo "==> Done. Dashboard: https://$domain"
echo "==> Verify: curl -sI https://$domain/ | head -20"
echo "==> Verify deep link: curl -sI https://$domain/incidents/incident-b-checkout-pool-live | head -1"
echo
echo "==> Teardown (run when the demo is over):"
echo "    # WebBucket has VersioningConfiguration: Enabled, so a plain 'aws s3 rm --recursive'"
echo "    # leaves noncurrent versions/delete-markers behind and the stack delete will fail on"
echo "    # a non-empty bucket. Purge every version first, THEN let CloudFormation delete the"
echo "    # (now-empty) bucket itself — do not call s3api delete-bucket manually, it races the"
echo "    # stack's own deletion of the same resource."
echo "    aws s3api list-object-versions --bucket $bucket --region $AWS_REGION \\"
echo "      --output json --query '{Objects: Versions[].{Key:Key,VersionId:VersionId}}' > /tmp/versions.json"
echo "    aws s3api list-object-versions --bucket $bucket --region $AWS_REGION \\"
echo "      --output json --query '{Objects: DeleteMarkers[].{Key:Key,VersionId:VersionId}}' > /tmp/markers.json"
echo "    [[ \$(jq '.Objects | length' /tmp/versions.json) -gt 0 ]] && aws s3api delete-objects --bucket $bucket --region $AWS_REGION --delete file:///tmp/versions.json"
echo "    [[ \$(jq '.Objects | length' /tmp/markers.json) -gt 0 ]] && aws s3api delete-objects --bucket $bucket --region $AWS_REGION --delete file:///tmp/markers.json"
echo "    aws cloudformation delete-stack --stack-name $STACK_NAME --region $AWS_REGION"
echo "    aws cloudformation wait stack-delete-complete --stack-name $STACK_NAME --region $AWS_REGION"
