import AppKit
import SwiftUI

// MARK: - Amol's own Mac apps (Dunbar, Gossip, Rally, Volley …): install and update them from the store
//
// An app is here when catalog/external.json has `kind: mac-app`. Its DMG on amolsarva.com is downloaded,
// checked (sha256, signature, bundle id, version) and copied over every copy this Mac has. Nothing is
// ever downgraded, and a running app is never replaced: Rally may be halfway through a campaign.

@MainActor
final class MacApps: ObservableObject {
    static let shared = MacApps()

    enum State: Equatable {
        case notInstalled
        case update(from: String)
        case current(String)
        case newer(String)   // built on this Mac, ahead of what is published
    }

    struct Failure: LocalizedError { let errorDescription: String? }

    /// Set by AppCatalog each time the catalog loads.
    @Published var apps: [StoreApp] = [] { didSet { refresh() } }
    @Published private(set) var states: [String: State] = [:]
    @Published private(set) var busy: String?
    @Published private(set) var errors: [String: String] = [:]

    var updates: [StoreApp] {
        apps.filter { if case .update = state($0) { return true } else { return false } }
    }

    private init() {
        // Apps built or moved outside Backstage show up when you come back to it.
        NotificationCenter.default.addObserver(forName: NSApplication.didBecomeActiveNotification, object: nil, queue: .main) { _ in
            Task { @MainActor in MacApps.shared.refresh() }
        }
    }

    func state(_ a: StoreApp) -> State { states[a.id] ?? .notInstalled }

    func refresh() {
        var out: [String: State] = [:]
        for a in apps {
            guard let have = Self.copies(a).map({ $0.version }).min(by: { AppVersion.compare($0, $1) < 0 }) else { continue }
            switch AppVersion.compare(have, a.version ?? have) {
            case -1: out[a.id] = .update(from: have)
            case 1: out[a.id] = .newer(have)
            default: out[a.id] = .current(have)
            }
        }
        states = out
    }

    /// Every installed copy, recognized by bundle id, so an unrelated app with the same name is left alone.
    static func copies(_ a: StoreApp) -> [(path: String, version: String)] {
        ["/Applications", Scanner.home + "/Applications"].compactMap { dir in
            let path = "\(dir)/\(a.name).app"
            guard let info = NSDictionary(contentsOfFile: path + "/Contents/Info.plist"),
                  info["CFBundleIdentifier"] as? String == a.bundleId else { return nil }
            return (path, info["CFBundleShortVersionString"] as? String ?? "0")
        }
    }

    func open(_ a: StoreApp) {
        if let c = Self.copies(a).first { NSWorkspace.shared.open(URL(fileURLWithPath: c.path)) }
    }

    func updateAll() { Task { for a in updates { await install(a) } } }

    /// Installs or updates one app. Returns what went wrong, or nil.
    @discardableResult
    func install(_ a: StoreApp) async -> String? {
        guard busy == nil else { return "Another app is being installed. Try again in a moment." }
        busy = a.id
        errors[a.id] = nil
        defer { busy = nil; refresh() }
        do { try await Self.fetchAndInstall(a) } catch { errors[a.id] = error.localizedDescription }
        return errors[a.id]
    }

    private static func fetchAndInstall(_ a: StoreApp) async throws {
        guard let id = a.bundleId, let sha = a.sha256, let version = a.version,
              let url = URL(string: a.getUrl), url.scheme == "https", url.host == AppStoreBrand.site.host,
              !a.name.contains("/"), !a.name.hasPrefix(".") else {
            throw Failure(errorDescription: "The store entry for \(a.name) is incomplete.")
        }
        func checkNotRunning() throws {
            if !NSRunningApplication.runningApplications(withBundleIdentifier: id).isEmpty {
                throw Failure(errorDescription: "\(a.name) is open. Quit it, then try again.")
            }
        }
        try checkNotRunning()
        let (tmp, resp) = try await URLSession.shared.download(from: url)
        defer { try? FileManager.default.removeItem(at: tmp) }
        guard (resp as? HTTPURLResponse)?.statusCode == 200 else {
            throw Failure(errorDescription: "\(a.name) \(version) isn't on amolsarva.com yet.")
        }
        try checkNotRunning()

        let fm = FileManager.default
        var folders = copies(a).map { ($0.path as NSString).deletingLastPathComponent }
        if folders.isEmpty {
            folders = [fm.isWritableFile(atPath: "/Applications") ? "/Applications" : Scanner.home + "/Applications"]
        }
        for f in folders where fm.fileExists(atPath: "\(f)/\(a.name).app") && !copies(a).contains(where: { $0.path == "\(f)/\(a.name).app" }) {
            throw Failure(errorDescription: "\(f) already has a different app called \(a.name).")
        }
        let backup = Scanner.home + "/Library/Caches/Backstage-previous-apps"
        try await run(installScript, [tmp.path, sha.lowercased(), a.name, id, version, backup] + folders)
    }

    /// $1 dmg  $2 sha256  $3 name  $4 bundle id  $5 version  $6 backup folder  $7… folders to install into
    nonisolated static let installScript = #"""
    set -euo pipefail
    dmg=$1 sha=$2 name=$3 id=$4 version=$5 backup=$6; shift 6
    fail() { echo "$*" >&2; exit 1; }
    plist() { /usr/libexec/PlistBuddy -c "Print :$1" "$app/Contents/Info.plist"; }
    [ "$(shasum -a 256 "$dmg" | cut -d' ' -f1)" = "$sha" ] || fail "The download doesn't match the store's checksum, so it wasn't installed."
    mount=$(mktemp -d)
    trap 'hdiutil detach "$mount" -quiet 2>/dev/null || hdiutil detach "$mount" -force -quiet 2>/dev/null || true; rmdir "$mount" 2>/dev/null || true' EXIT
    hdiutil attach -quiet -nobrowse -readonly -mountpoint "$mount" "$dmg" || fail "The disk image wouldn't open."
    app="$mount/$name.app"
    codesign --verify --deep --strict "$app" || fail "The app's signature is broken, so it wasn't installed."
    [ "$(plist CFBundleIdentifier)" = "$id" ] || fail "The disk image holds a different app."
    [ "$(plist CFBundleShortVersionString)" = "$version" ] || fail "The disk image holds a different version than the store says."
    mkdir -p "$backup"
    for dir in "$@"; do
      mkdir -p "$dir"; new="$dir/.$name.new"; old="$backup/$name.app"
      rm -rf "$new"; ditto "$app" "$new" || fail "Couldn't write to $dir."
      if [ -d "$dir/$name.app" ]; then
        rm -rf "$old"; mv "$dir/$name.app" "$old" || { rm -rf "$new"; fail "Couldn't replace $dir/$name.app."; }
        mv "$new" "$dir/$name.app" || { mv "$old" "$dir/$name.app"; fail "Couldn't install into $dir; the old version is back."; }
      else
        mv "$new" "$dir/$name.app"
      fi
    done
    """#

    private static func run(_ script: String, _ args: [String]) async throws {
        try await Task.detached {
            let p = Process()
            p.executableURL = URL(fileURLWithPath: "/bin/bash")
            p.arguments = ["-c", script, "install"] + args
            let pipe = Pipe()
            p.standardOutput = pipe; p.standardError = pipe
            try p.run()
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            p.waitUntilExit()
            guard p.terminationStatus == 0 else {
                let last = String(decoding: data, as: UTF8.self).split(separator: "\n").last.map(String.init)
                throw Failure(errorDescription: last ?? "The install stopped (exit \(p.terminationStatus)).")
            }
        }.value
    }
}

// MARK: - Views

struct MacAppActions: View {
    @ObservedObject var mac = MacApps.shared
    let app: StoreApp

    var body: some View {
        let state = mac.state(app)
        if mac.busy == app.id {
            ProgressView().controlSize(.small)
            Text("Installing…").foregroundStyle(.secondary)
        } else {
            switch state {
            case .notInstalled: installButton("Install")
            case .update: installButton("Update to \(app.version ?? "the latest")")
            case .current, .newer: EmptyView()
            }
            if state != .notInstalled {
                Button { mac.open(app) } label: { Label("Open", systemImage: "play.circle") }
            }
        }
        Button { openExternal(app.infoUrl) } label: { Label("Web page", systemImage: "safari") }
    }

    func installButton(_ title: String) -> some View {
        Button { Task { await mac.install(app) } } label: { Label(title, systemImage: "arrow.down.circle") }
            .buttonStyle(.borderedProminent).disabled(mac.busy != nil)
    }
}

struct MacAppStatus: View {
    @ObservedObject var mac = MacApps.shared
    let app: StoreApp

    var body: some View {
        if let e = mac.errors[app.id] {
            Label(e, systemImage: "exclamationmark.triangle.fill").font(.callout).foregroundStyle(.red).textSelection(.enabled)
        } else {
            Text(line).font(.caption).foregroundStyle(.secondary)
        }
    }

    var line: String {
        switch mac.state(app) {
        case .notInstalled: return "Not on this Mac. The store has \(app.version ?? "it")."
        case .update(let v): return "This Mac has \(v). macOS may ask for the app's permissions again after an update."
        case .current(let v): return "Up to date (\(v))."
        case .newer(let v): return "This Mac has \(v), newer than the store's \(app.version ?? "copy"). Backstage leaves it alone."
        }
    }
}

/// Sidebar row under "My apps".
struct MacAppRow: View {
    @ObservedObject var mac = MacApps.shared
    let app: StoreApp

    var body: some View {
        HStack(spacing: 8) {
            Text(app.icon).font(.title3).frame(width: 26)
            VStack(alignment: .leading, spacing: 2) {
                Text(app.name).lineLimit(1)
                Text(detail).font(.caption).foregroundStyle(.secondary).lineLimit(1)
            }
            Spacer(minLength: 4)
            if mac.busy == app.id { ProgressView().controlSize(.small) }
            else if case .update = mac.state(app) { Badge(text: "UPDATE", color: .orange) }
        }
        .padding(.vertical, 2)
    }

    var detail: String {
        switch mac.state(app) {
        case .notInstalled: return "Not installed"
        case .update(let v): return "\(v), store has \(app.version ?? "newer")"
        case .current(let v): return "\(v), up to date"
        case .newer(let v): return "\(v), ahead of the store"
        }
    }
}

struct MacAppBadge: View {
    @ObservedObject var mac = MacApps.shared
    let app: StoreApp

    var body: some View {
        switch mac.state(app) {
        case .notInstalled: EmptyView()
        case .update: Badge(text: "UPDATE", color: .orange)
        case .current, .newer: Badge(text: "INSTALLED", color: .blue)
        }
    }
}

/// Sits in the sidebar above Backstage's own update bar. Hidden when every app is current.
struct MacAppUpdateBar: View {
    @ObservedObject var mac = MacApps.shared

    var body: some View {
        let updates = mac.updates
        if !updates.isEmpty {
            VStack(alignment: .leading, spacing: 4) {
                Label("App updates: \(updates.map(\.name).joined(separator: ", "))", systemImage: "arrow.down.app.fill")
                    .font(.caption.weight(.medium)).foregroundStyle(.blue)
                Button(mac.busy == nil ? "Update all" : "Updating…") { mac.updateAll() }
                    .buttonStyle(.borderedProminent).controlSize(.small).disabled(mac.busy != nil)
                ForEach(updates) { a in
                    if let e = mac.errors[a.id] {
                        Text(e).font(.caption).foregroundStyle(.red).fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
        }
    }
}
