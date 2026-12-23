#!/bin/bash
# Browse your messages: opens the iMessage Sync archive as chats in the browser.
# Its own file so Backstage and the launcher can show it as its own button.
exec /bin/bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/run.sh" view
