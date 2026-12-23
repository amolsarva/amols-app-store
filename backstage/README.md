# 🎛️ Backstage: Amol's Mac App Store, on your Mac

**Get the apps, run them, and keep everything running behind your Mac's back healthy.**

## The App Store (added 2026-12-08, v1.6)

The first item in the sidebar, and where Backstage opens. It lists every public app from
[amolsarva.com/scripts](https://amolsarva.com/scripts), grouped into **Mac apps & scripts**, **Chrome
extensions** and **Web apps**, with search and a Mac / Chrome / Web filter. Pick one:

- **Mac tools**: *Add to My scripts* (one click; it then runs from Backstage with live output and
  history), *Open in Backstage* once added, *Show in Finder*. On a Mac without the source it offers *Get*.
- **Chrome extensions**: *Show folder* or *Download*, and *Open Chrome extensions* for Load unpacked.
- **Web apps**: they open right in Backstage's built-in browser, or in your default browser.

The right side is a small browser (back, forward, reload, address bar, open in your browser) showing the
selected app's page, or the whole store website. Downloads hand off to your default browser.

The catalog is `supporting-files/catalog/store.json`, generated from every `tool.json` by
`build_catalog.py` and published to `amolsarva.com/downloads/store.json`. Backstage reads the local copy
when this Mac has the source, otherwise the published one.

## Behind the counter

Backstage is a menu-bar + window app (SwiftUI) that lists every background job (your LaunchAgents,
global agents and daemons, plists that aren't loaded, crontab) and explains what each does. It spots
crash loops, missing scripts and jobs pointing into iCloud, and can load, unload, restart or reveal them.
It also keeps a shelf of **your own scripts**: run them with live output, arguments and run history,
or search the whole Mac for scripts you forgot you wrote.

```bash
./build.sh           # builds and installs ~/Applications/Backstage.app (Command Line Tools only, no Xcode)
./build.sh --pkg     # also builds an installer package for another Mac
~/Applications/Backstage.app/Contents/MacOS/Backstage --report   # plain-text health report (great for AIs)
~/Applications/Backstage.app/Contents/MacOS/Backstage --open "WhatsApp sync"   # open straight to a tool's page
```

Your notes and script shelf live in `scripts.json`, `job-notes.json` and `run-history.json` next to the
source. They're personal, so they're git-ignored and stay on your Macs (any AI assistant can read and
update them too). Build products go to `~/Library/Caches/backstage-build`, not your synced folders.

## New Mac setup (added 2026-09-24)

The sidebar's **New Mac setup** screen checks this Mac against `setup.json` (Command Line Tools, Homebrew, helper tools, apps, background jobs, git guards) and offers a Fix button per item: `brew install`, an install script, or Terminal for steps that need your password. It opens by itself the first time Backstage runs on a Mac, and has a "start at login" switch plus a Mac Migrator card. Terminal check: `Backstage --setup`.

`setup.json` item types. check: `command`, `app`, `path`, `agent`, `xcode-clt`. fix: `brew`, `script` (path relative to `root/`), `terminal`, `url`, `note`.

`scripts.json` and `run-history.json` now store paths as `~/...`, so they work when usernames differ between Macs (amol vs MrAnonymous).

## When "Update now" does nothing (added 2026-10-21)

If the app bundle is owned by `root` — which is what opening the old `.pkg` installer left behind —
nothing can replace it, so the update stops before it starts. Backstage now says so in red in the
update bar (and `build.sh` fails immediately, before compiling) instead of leaving a grey one-liner.
The one-time fix, from Terminal:

```bash
sudo chown -R "$(whoami)":staff ~/Applications/Backstage.app
```

## Topics in the sidebar (added 2026-12-23, v1.8)

Your scripts are grouped by topic: Messages, Outreach campaigns, Contacts & data, Photos, audio & video, Storage &
cleanup, Mac health, Home & gadgets, Experiments, Code & publishing. Click a heading to open or close it; Backstage
remembers. Topics holding a favorite start open. Searching looks inside all of them.

The topic comes from the tool's `section` in its `tool.json`, so a new tool files itself. To move one, use
**Customize ▸ Topic** (stored as `topic` in `scripts.json`).

## Tool pages

Each of your scripts gets a page with its own colour and icon, big buttons (**Run now/Open**, **View results**, **Set up this Mac**, **Fix problems**; buttons a tool doesn't use are hidden), a live console while it runs, the background job that runs it automatically, its notes as a short list, and recent runs. Paths, custom arguments and source code sit under **Under the hood**. Everything editable (name, description, notes, what each button runs) is in **Customize**.
