#!/bin/sh
# Send main to the demo VM from this computer, the way CI's deploy job does (.github/workflows/ci.yml), for when
# GitHub Actions can't run. It sends origin/main as it is on GitHub, never this folder's own changes, so merge first.
# Needs the deploy key (~/.ssh/belong_deploy, or BELONG_DEPLOY_KEY) and gh signed in to belong-one. The key can only
# run belong-update on the VM (deploy/allow-deploys.sh): it replaces the app's code and restarts it.
#   sh tools/deploy.sh
set -eu
cd "$(dirname "$0")/.."
key="${BELONG_DEPLOY_KEY:-$HOME/.ssh/belong_deploy}"
[ -f "$key" ] || { echo "No deploy key at $key." >&2; exit 1; }
git fetch -q origin main
host=$(gh variable get VM_HOST --repo belong-one/app)
known=$(mktemp)
trap 'rm -f "$known"' EXIT
gh variable get VM_KNOWN_HOSTS --repo belong-one/app > "$known"
echo "Sending main ($(git rev-parse --short origin/main)) to $host"
git archive --format=tar.gz origin/main | ssh -i "$key" -o IdentitiesOnly=yes -o BatchMode=yes \
  -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$known" "deploy@$host"
