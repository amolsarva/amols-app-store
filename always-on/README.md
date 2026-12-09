# Always-On
Turn a Mac into an unattended agent server.
```
zsh always-on.sh            # install everything (asks for password once)
zsh always-on.sh status
zsh always-on.sh attach claude   # Ctrl-b d to detach
zsh always-on.sh uninstall
```

**Heads-up:** the agents run with approvals and sandbox off, as your user, so they can reach everything your account can (keychain, tokens, files). Best on a spare Mac or a dedicated macOS user. Auto-login after a reboot needs FileVault off.
