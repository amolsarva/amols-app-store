#!/bin/bash
# WhatsApp Sync Plan B: back up the plugged-in iPhone, then archive its full WhatsApp history.
bash "$(cd "$(dirname "$0")" && pwd)/run.sh" iphone-backup
echo; read -r -p "Done. Press Return to close." _
