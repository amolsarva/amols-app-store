#!/bin/bash
# WhatsApp Sync Plan C: link as a read-only desktop device (scan the QR), capture history, archive it.
bash "$(cd "$(dirname "$0")" && pwd)/run.sh" web
echo; read -r -p "Done. Press Return to close." _
