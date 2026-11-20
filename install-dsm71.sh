#!/bin/sh
# Builds and starts Home Air on Synology DSM 7.1 (Docker package). Run as root from Task Scheduler.
cd "$(dirname "$0")" || exit 1
{
  echo "=== $(date) ==="
  if [ ! -f .env ] || ! grep -q '^APP_PASSWORD=..*' .env; then
    echo "Stopped: set APP_PASSWORD in the .env file first."; exit 1
  fi
  docker-compose -f docker-compose.yml -f docker-compose.dsm71.yml up -d --build && echo "Home Air is running on port 8765."
} > install-log.txt 2>&1
