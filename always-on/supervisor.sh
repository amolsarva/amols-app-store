#!/bin/zsh
# Always-On supervisor. Started by LaunchAgent com.amol.always-on (KeepAlive).
# Keeps two tmux sessions alive: "claude" and "codex", both with approvals/sandbox OFF.
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$HOME/.npm-global/bin:/usr/bin:/bin:/usr/sbin:/sbin"
CONF="$HOME/.config/always-on/config"; [[ -f $CONF ]] && source "$CONF"
WORK="${ALWAYSON_WORKDIR:-$HOME/agent-work}"; mkdir -p "$WORK"
caffeinate -dimsu -w $$ &                      # no idle/system/disk sleep while we live
ensure() { # name, command
  tmux has-session -t "$1" 2>/dev/null && return
  echo "$(date '+%F %T') starting $1"
  tmux new-session -d -s "$1" -c "$WORK" "$2; echo '[exited, restarting in 10s]'; sleep 10"
}
while true; do
  [[ "${ALWAYSON_CLAUDE:-1}" == 1 ]] && command -v claude >/dev/null && ensure claude "claude --dangerously-skip-permissions"
  [[ "${ALWAYSON_CODEX:-1}"  == 1 ]] && command -v codex  >/dev/null && ensure codex  "codex --dangerously-bypass-approvals-and-sandbox"
  sleep 30
done
