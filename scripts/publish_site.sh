#!/usr/bin/env bash
# Builds the public site, checks the build, and commits it to a checkout of the repository that
# GitHub Pages serves. It does not push: publishing stays a separate, deliberate step.
set -euo pipefail
target=${1:?usage: scripts/publish_site.sh CHECKOUT}
root=$(cd "$(dirname "$0")/.." && pwd)
target=$(cd "$target" && pwd)
[[ -d $target/.git && $target != "$root" ]] || { echo "$target is not a separate checkout" >&2; exit 1; }
[[ -z $(git -C "$target" status --porcelain) ]] || { echo "$target has uncommitted changes" >&2; exit 1; }
[[ -z $(git -C "$root" status --porcelain -- web) ]] || { echo "commit the changes in web/ first" >&2; exit 1; }

cd "$root/web"
npm run build:public
for file in index.html evidence.json lab/minilm-q8.onnx lab/banking-minilm.bin lab/vocabulary.txt; do
  [[ -s dist-public/$file ]] || { echo "the build lacks $file; run scripts/lab_assets.py" >&2; exit 1; }
done
node_modules/.bin/vite preview --mode public --outDir dist-public --port 5303 --strictPort --base /demo/ & server=$!
trap 'kill $server' EXIT
until curl -sf -o /dev/null http://localhost:5303/demo/; do sleep 0.3; kill -0 $server; done
SITE_URL=http://localhost:5303/demo/ npx playwright test -c smoke.config.ts

# What the build does not contain must survive --delete.
rsync -a --delete --exclude .git --exclude .github --exclude README.md --exclude .nojekyll dist-public/ "$target/"
mkdir -p "$target/.github/workflows" "$target/.github/smoke/smoke"
cp "$root/infra/site/README.md" "$target/"
cp "$root/infra/site/availability.yml" "$target/.github/workflows/"
cp smoke.config.ts "$root/infra/site/package.json" "$target/.github/smoke/"
cp smoke/site.spec.ts "$target/.github/smoke/smoke/"
git -C "$target" add -A
git -C "$target" commit -m "Publish build of $(git -C "$root" rev-parse --short HEAD)"
echo "Committed. Publish: git -C $target push. Roll back: git -C $target revert HEAD && git -C $target push"
