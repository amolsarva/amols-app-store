#!/bin/zsh
# Always-On: turn this Mac into an unattended agent server.
# Usage: always-on.sh [install|deps|power|status|attach claude|codex|uninstall]   (no arg = install)
set -e
DIR="${0:A:h}"; LABEL=com.amol.always-on
HOMEDIR="$HOME/Library/Application Support/always-on"   # run outside iCloud (evicted files break launchd)
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"; LOGS="$HOME/Library/Logs/always-on"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

deps() {
  echo "== Dependencies =="
  command -v brew >/dev/null || /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
  brew update; for p in tmux node; do brew list $p >/dev/null 2>&1 && brew upgrade $p || brew install $p; done
  npm install -g @anthropic-ai/claude-code@latest @openai/codex@latest
  echo "claude $(claude --version 2>/dev/null) | codex $(codex --version 2>/dev/null)"
}
power() {
  echo "== Power (password needed) =="
  sudo pmset -a sleep 0 disksleep 0 autorestart 1 womp 1 powernap 0 displaysleep 15
  sudo pmset -a tcpkeepalive 1 2>/dev/null || true
  pmset -g | grep -E "autorestart|^ sleep|disksleep"
  echo "== Auto-login =="
  if fdesetup isactive 2>/dev/null | grep -q true; then
    echo "!! FileVault is ON. macOS will not auto-login after a reboot; the Mac will sit at the unlock screen."
    echo "   To go fully unattended: System Settings > Privacy & Security > FileVault > Turn Off, then rerun 'power'."
  else
    AL=$(defaults read /Library/Preferences/com.apple.loginwindow autoLoginUser 2>/dev/null || true)
    [[ "$AL" == "$USER" ]] && echo "Auto-login already set for $USER." || {
      echo "Opening Users & Groups: set 'Automatically log in as' = $USER."; open "x-apple.systempreferences:com.apple.Users-Groups-Settings.extension"; }
  fi
}
agent() {
  echo "== Background agent =="
  mkdir -p "$HOMEDIR" "$LOGS" "${PLIST:h}" "$HOME/.config/always-on"
  cp "$DIR/supervisor.sh" "$HOMEDIR/supervisor.sh"; chmod +x "$HOMEDIR/supervisor.sh"
  [[ -f "$HOME/.config/always-on/config" ]] || printf 'ALWAYSON_WORKDIR="$HOME/agent-work"\nALWAYSON_CLAUDE=1\nALWAYSON_CODEX=1\n' > "$HOME/.config/always-on/config"
  cat > "$PLIST" <<P
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
 <key>Label</key><string>$LABEL</string>
 <key>ProgramArguments</key><array><string>/bin/zsh</string><string>$HOMEDIR/supervisor.sh</string></array>
 <key>RunAtLoad</key><true/><key>KeepAlive</key><true/><key>ThrottleInterval</key><integer>30</integer>
 <key>StandardOutPath</key><string>$LOGS/out.log</string><key>StandardErrorPath</key><string>$LOGS/err.log</string>
</dict></plist>
P
  launchctl bootout gui/$(id -u)/$LABEL 2>/dev/null || true
  launchctl bootstrap gui/$(id -u) "$PLIST"; sleep 3; status
  echo "First time only: run 'claude' and 'codex' once in Terminal to sign in."
}
status() {
  launchctl print gui/$(id -u)/$LABEL 2>/dev/null | grep -E "state =|pid =" || echo "agent: not loaded"
  tmux ls 2>/dev/null || echo "tmux: no sessions"
  pmset -g | grep -E "autorestart|^ sleep" ; fdesetup status 2>/dev/null
  tail -3 "$LOGS/out.log" 2>/dev/null || true
}
case "${1:-install}" in
  install) deps; power; agent;;
  deps) deps;; power) power;; agent|repair) agent;; status) status;;
  attach) exec tmux attach -t "${2:-claude}";;
  uninstall) launchctl bootout gui/$(id -u)/$LABEL 2>/dev/null || true; trash "$PLIST" 2>/dev/null || mv "$PLIST" ~/.Trash/
             tmux kill-session -t claude 2>/dev/null; tmux kill-session -t codex 2>/dev/null
             echo "Agent removed. To restore sleep: sudo pmset -a sleep 10 autorestart 0";;
  *) echo "usage: $0 [install|deps|power|agent|status|attach claude|codex|uninstall]";;
esac
