#!/usr/bin/env bash
# Update the bot from GitHub and rebuild/restart it when there are new commits.
#
#   ./deploy.sh           deploy only if origin/main has new commits (cron-friendly: silent otherwise)
#   ./deploy.sh --force   rebuild and restart regardless
#
# With no new commits it still starts the container if it is not running (stopped, removed,
# or left down after a reboot). Create a file named PAUSED here to keep it down on purpose.
#
# Cron (every 5 minutes):
#   */5 * * * * /home/discordbot/ArkCalculateBot/deploy.sh >> /home/discordbot/ArkCalculateBot/deploy.log 2>&1
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"

BRANCH="${DEPLOY_BRANCH:-main}"

if docker compose version >/dev/null 2>&1; then
    compose=(docker compose)
else
    compose=(docker-compose)
fi

mkdir -p state
# Settings and timers live here: keep them private to this user
chmod 700 state
[[ -f .env ]] && chmod 600 .env

# A failed fetch (network not up yet) must not skip the running check below.
git fetch --quiet origin "$BRANCH" || echo "$(date -Is) git fetch failed"
local_rev="$(git rev-parse HEAD)"
remote_rev="$(git rev-parse "origin/$BRANCH")"

if [[ "${1:-}" != "--force" && "$local_rev" == "$remote_rev" ]]; then
    if [[ ! -e PAUSED && -z "$("${compose[@]}" ps -q --status running)" ]]; then
        echo "$(date -Is) not running: starting it"
        "${compose[@]}" up -d
    fi
    exit 0
fi

echo "$(date -Is) deploying ${remote_rev:0:7}: $(git log -1 --format=%s "$remote_rev")"
git merge --ff-only --quiet "origin/$BRANCH"
"${compose[@]}" up -d --build --remove-orphans
docker image prune -f >/dev/null
echo "$(date -Is) done"
