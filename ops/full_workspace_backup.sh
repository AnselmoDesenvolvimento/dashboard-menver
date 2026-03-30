#!/usr/bin/env bash
set -euo pipefail

TS=$(date +%Y%m%d-%H%M%S)
TMP_FILE="/tmp/openclaw-full-$TS.tar.gz"

tar -czf "$TMP_FILE" \
/root/.openclaw/workspace \
/root/.config/gogcli \
/root/.config/rclone

rclone copy "$TMP_FILE" "google-james:Backups/openclaw-full/"
rm "$TMP_FILE"

echo "Backup enviado para google-james:Backups/openclaw-full/openclaw-full-$TS.tar.gz"
