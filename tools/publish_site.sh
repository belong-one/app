#!/bin/sh
# Publish belong.one from this computer, the way CI's site job does (.github/workflows/ci.yml), for when GitHub
# Actions can't run: builds site/ from origin/main as it is on GitHub (never this folder's own changes, so merge
# first) and replaces the public repo belong-one/website with one commit, as the work account, over HTTPS with gh's
# sign-in. Never edit belong-one/website by hand; each publish replaces it.
#   sh tools/publish_site.sh
set -eu
cd "$(dirname "$0")/.."
git fetch -q origin main
sha=$(git rev-parse --short origin/main)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
git archive origin/main | tar -x -C "$tmp"
(cd "$tmp" && python3 tools/build_site.py --out _site)
cd "$tmp/_site"
touch .nojekyll
git init -q -b main
git config user.name kktsuper
git config user.email 305319783+kktsuper@users.noreply.github.com
git config credential.helper '!gh auth git-credential'
git add -A
git commit -q -m "The website, built from belong-one/app at $sha"
git push -q --force https://github.com/belong-one/website.git main
echo "Published belong.one from main ($sha)."
