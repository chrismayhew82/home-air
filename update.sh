#!/bin/sh
# Keeps Home Air up to date from GitHub. Run by a Task Scheduler task (as root) every 10 minutes.
# Does nothing unless a newer version has been published. Your .env and app data are never touched.
REPO="chrismayhew82/home-air"
DIR="/volume1/docker/home-air"
LOG="$DIR/update-log.txt"
cd "$DIR" || exit 1

latest=$(curl -fsS -H "Accept: application/vnd.github.sha" "https://api.github.com/repos/$REPO/commits/main") || exit 0
current=$(cat .deployed-version 2>/dev/null)
[ -n "$latest" ] && [ "$latest" != "$current" ] || exit 0

{
  echo "=== $(date) updating to ${latest%"${latest#???????}"} ==="
  tmp=$(mktemp -d) || exit 1
  if curl -fsSL "https://codeload.github.com/$REPO/tar.gz/$latest" | tar -xz -C "$tmp" --strip-components=1; then
    cp -R "$tmp"/. "$DIR"/                     # .env is not in GitHub, so it is never overwritten
    if docker-compose -f docker-compose.yml -f docker-compose.dsm71.yml up -d --build; then
      echo "$latest" > .deployed-version
      echo "Home Air is running the new version."
    else
      echo "Build failed. The previous version keeps running."
    fi
  else
    echo "Download failed. Will try again next time."
  fi
  rm -rf "$tmp"
} >> "$LOG" 2>&1
tail -n 200 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
