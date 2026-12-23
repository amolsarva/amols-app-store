import SwiftUI
import AppKit

// The script page: a hero header, big action tiles, a live output console, the background job
// that runs the tool, what it does, run history, and the technical details tucked away at the end.
// Settings live in a sheet ("Customize…") instead of sitting on the page as raw text fields.

// MARK: - Identity (colour + symbol per tool)

enum ScriptLook {
    static let palette: [Color] = [.blue, .purple, .pink, .orange, .teal, .indigo, .mint, .cyan, .green, .red]

    static func tint(_ name: String) -> Color {
        let n = name.lowercased()
        if n.contains("whatsapp") { return .green }
        if n.contains("imessage") || n.contains("message") { return .blue }
        var h: UInt64 = 1469598103934665603
        for b in n.utf8 { h = (h ^ UInt64(b)) &* 1099511628211 }
        return palette[Int(h % UInt64(palette.count))]
    }

    static func symbol(_ name: String) -> String {
        let n = name.lowercased()
        let table: [([String], String)] = [
            (["whatsapp", "imessage", "message", "chat", "sms"], "bubble.left.and.bubble.right.fill"),
            (["release", "publish", "deploy"], "paperplane.fill"),
            (["python", "pyenv"], "chevron.left.forwardslash.chevron.right"),
            (["light", "bulb", "sun", "tasmota"], "lightbulb.fill"),
            (["backup", "sync", "archive"], "arrow.triangle.2.circlepath"),
            (["icloud", "cloud", "drive"], "icloud.fill"),
            (["photo", "png", "jpg", "image", "screenshot"], "photo.fill"),
            (["secret", "key", "audit", "security"], "lock.shield.fill"),
            (["cache", "clean", "evict", "largest", "duplicate", "disk"], "externaldrive.fill"),
            (["contact", "address"], "person.crop.circle.fill"),
            (["voice", "audio", "memo"], "waveform"),
            (["campaign", "invite", "email", "mail"], "envelope.fill"),
            (["install", "setup", "migrat"], "shippingbox.fill"),
            (["cowork", "claude", "ai"], "sparkles"),
        ]
        for (keys, sym) in table where keys.contains(where: { n.contains($0) }) { return sym }
        return "terminal.fill"
    }
}

struct ScriptIcon: View {
    let name: String
    var size: CGFloat = 28
    var body: some View {
        let tint = ScriptLook.tint(name)
        RoundedRectangle(cornerRadius: size * 0.27, style: .continuous)
            .fill(LinearGradient(colors: [tint.opacity(0.95), tint.opacity(0.65)],
                                 startPoint: .topLeading, endPoint: .bottomTrailing))
            .overlay(Image(systemName: ScriptLook.symbol(name))
                .font(.system(size: size * 0.46, weight: .semibold))
                .foregroundStyle(.white))
            .frame(width: size, height: size)
            .shadow(color: tint.opacity(size > 40 ? 0.35 : 0), radius: 8, y: 3)
    }
}

// MARK: - Sidebar row

struct ScriptRow: View {
    let item: ScriptItem
    var body: some View {
        HStack(spacing: 10) {
            ScriptIcon(name: item.displayName, size: 26)
            VStack(alignment: .leading, spacing: 1) {
                HStack(spacing: 4) {
                    Text(item.displayName).font(.body.weight(.medium)).lineLimit(1)
                    if item.entry?.favorite == true {
                        Image(systemName: "star.fill").font(.system(size: 8)).foregroundStyle(.yellow)
                    }
                }
                Text(item.summary.isEmpty ? item.folder : item.summary)
                    .font(.caption).foregroundStyle(.secondary).lineLimit(1)
            }
            Spacer(minLength: 0)
            if let r = item.lastRun, !r.ok {
                Image(systemName: "exclamationmark.circle.fill").foregroundStyle(.red).font(.caption)
                    .help("Last run exited \(r.exitCode)")
            }
        }
        .padding(.vertical, 3)
    }
}

// MARK: - Building blocks

struct Card<Content: View>: View {
    let title: String
    let symbol: String
    var accessory: AnyView? = nil
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Label(title, systemImage: symbol)
                    .font(.headline)
                    .labelStyle(.titleAndIcon)
                Spacer()
                accessory
            }
            content
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(.background.secondary))
        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(.separator.opacity(0.6)))
    }
}

struct Chip: View {
    let text: String
    let symbol: String
    var color: Color = .secondary
    var body: some View {
        Label(text, systemImage: symbol)
            .font(.caption.weight(.medium))
            .foregroundStyle(color)
            .padding(.horizontal, 9).padding(.vertical, 4)
            .background(Capsule().fill(color.opacity(0.12)))
    }
}

struct ActionTile: View {
    let title: String
    let detail: String
    let symbol: String
    let tint: Color
    var primary = false
    var enabled = true
    let action: () -> Void
    @State private var hover = false

    var body: some View {
        Button(action: action) {
            VStack(alignment: .leading, spacing: 10) {
                Image(systemName: symbol)
                    .font(.system(size: 17, weight: .semibold))
                    .foregroundStyle(primary ? tint : .white)
                    .frame(width: 34, height: 34)
                    .background(Circle().fill(primary ? Color.white : tint))
                VStack(alignment: .leading, spacing: 2) {
                    Text(title).font(.headline)
                        .foregroundStyle(primary ? Color.white : Color.primary)
                    Text(detail).font(.caption)
                        .foregroundStyle(primary ? Color.white.opacity(0.85) : Color.secondary)
                        .lineLimit(2, reservesSpace: true)
                        .multilineTextAlignment(.leading)
                }
            }
            .padding(14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                RoundedRectangle(cornerRadius: 14, style: .continuous)
                    .fill(primary ? AnyShapeStyle(LinearGradient(colors: [tint, tint.opacity(0.75)],
                                                                 startPoint: .topLeading, endPoint: .bottomTrailing))
                                  : AnyShapeStyle(.background.secondary))
            )
            .overlay(
                RoundedRectangle(cornerRadius: 14, style: .continuous)
                    .strokeBorder(primary ? Color.clear : (hover ? tint.opacity(0.6) : Color(nsColor: .separatorColor)))
            )
            .shadow(color: primary ? tint.opacity(hover ? 0.45 : 0.25) : .black.opacity(hover ? 0.08 : 0),
                    radius: hover ? 10 : 6, y: 3)
            .scaleEffect(hover && enabled ? 1.015 : 1)
            .contentShape(RoundedRectangle(cornerRadius: 14))
        }
        .buttonStyle(.plain)
        .disabled(!enabled)
        .opacity(enabled ? 1 : 0.45)
        .onHover { h in withAnimation(.easeOut(duration: 0.15)) { hover = h } }
    }
}

// MARK: - Page

struct ScriptDetailView: View {
    @EnvironmentObject var store: JobStore
    @StateObject private var runner = ScriptRunner()
    let item: ScriptItem
    @State private var entry = ScriptEntry(path: "")
    @State private var args = ""
    @State private var pendingRun: PendingRun?
    @State private var editing = false
    @State private var runningLabel = ""

    struct PendingRun: Identifiable {
        let id = UUID()
        let label: String
        let args: String
    }

    var tint: Color { ScriptLook.tint(item.displayName) }
    var dir: String { (item.path as NSString).deletingLastPathComponent }

    /// Background jobs that run this tool: label mentions the tool's folder, or the job's command points into it.
    var relatedJobs: [Job] {
        let slug = (dir as NSString).lastPathComponent.lowercased()
        guard slug.count > 2 else { return [] }
        return store.jobs.filter { j in
            j.label.lowercased().contains(slug)
                || j.program.contains { $0.hasPrefix(dir) || $0.lowercased().contains("/\(slug)/") }
        }
    }

    func start(_ label: String, _ arguments: String) {
        runningLabel = label
        runner.run(item, arguments: arguments) { rec in store.record(rec) }
    }

    func launch() {
        if let app = entry.launchApp, !app.isEmpty {
            let path = PortablePath.expand((app as NSString).expandingTildeInPath)
            if FileManager.default.fileExists(atPath: path) {
                NSWorkspace.shared.open(URL(fileURLWithPath: path))
                return
            }
        }
        start("Launch", entry.launchArgs ?? args)
    }

    func openMonitor() {
        guard let m = entry.monitor, !m.isEmpty else { return }
        let url = m.hasPrefix("http") ? URL(string: m)
                                      : URL(fileURLWithPath: PortablePath.expand((m as NSString).expandingTildeInPath))
        guard let url else { return }
        if let safari = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.apple.Safari") {
            NSWorkspace.shared.open([url], withApplicationAt: safari, configuration: NSWorkspace.OpenConfiguration())
        } else {
            NSWorkspace.shared.open(url)
        }
    }

    // MARK: Header

    var hero: some View {
        HStack(alignment: .top, spacing: 18) {
            ScriptIcon(name: item.displayName, size: 72)
            VStack(alignment: .leading, spacing: 8) {
                HStack(alignment: .firstTextBaseline) {
                    Text(item.displayName).font(.system(size: 28, weight: .bold, design: .rounded))
                    Spacer()
                    Button {
                        entry.favorite.toggle(); store.saveScript(entry)
                    } label: {
                        Image(systemName: entry.favorite ? "star.fill" : "star").font(.title3)
                    }
                    .buttonStyle(.borderless).foregroundStyle(entry.favorite ? Color.yellow : Color.secondary)
                    .help(entry.favorite ? "Remove from favorites" : "Add to favorites")
                    Button { editing = true } label: { Label("Customize", systemImage: "slider.horizontal.3") }
                        .controlSize(.regular)
                        .help("Name, description, and what each button runs")
                }
                if !item.summary.isEmpty {
                    Text(item.summary).font(.title3).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                HStack(spacing: 6) {
                    ForEach(relatedJobs.prefix(1)) { j in
                        Chip(text: j.health == .ok ? "Runs automatically" : "Background job: \(j.health.word)",
                             symbol: j.health == .ok ? "clock.arrow.circlepath" : j.health.symbol,
                             color: j.health == .ok ? .green : j.health.color)
                    }
                    if let r = item.lastRun {
                        Chip(text: "Last run \(relative(r.started))\(r.ok ? "" : " · failed")",
                             symbol: r.ok ? "checkmark.circle" : "xmark.octagon",
                             color: r.ok ? .secondary : .red)
                    }
                    Chip(text: item.kind.label, symbol: "doc.text")
                }
            }
        }
    }

    // MARK: Actions

    var actions: some View {
        let legacy = !entry.hasModes
        let hasLaunch = legacy || entry.launchArgs != nil || (entry.launchApp?.isEmpty == false)
        let opensApp = entry.launchApp?.isEmpty == false
        let busy = runner.running
        return LazyVGrid(columns: [GridItem(.adaptive(minimum: 190), spacing: 12)], spacing: 12) {
            if hasLaunch {
                ActionTile(title: opensApp ? "Open" : "Run now",
                           detail: opensApp ? "Opens in its own window, with all its options."
                                            : "Runs the tool here and shows what it does.",
                           symbol: "play.fill", tint: tint, primary: true, enabled: !busy) { launch() }
            }
            if let m = entry.monitor, !m.isEmpty {
                ActionTile(title: "View results", detail: "The live status page, opened in Safari.",
                           symbol: "chart.line.uptrend.xyaxis", tint: .blue) { openMonitor() }
            }
            if entry.installArgs != nil {
                ActionTile(title: "Set up this Mac", detail: "Installs its background job and helpers. Safe to repeat.",
                           symbol: "arrow.down.circle", tint: .indigo, enabled: !busy) {
                    pendingRun = PendingRun(label: "Set up", args: entry.installArgs ?? "")
                }
            }
            if entry.repairArgs != nil {
                ActionTile(title: "Fix problems", detail: "Checks it and repairs what's broken. Safe to repeat.",
                           symbol: "wrench.and.screwdriver", tint: .orange, enabled: !busy) {
                    pendingRun = PendingRun(label: "Fix", args: entry.repairArgs ?? "")
                }
            }
        }
    }

    // MARK: Console

    @ViewBuilder var console: some View {
        if runner.running || !runner.output.isEmpty {
            VStack(alignment: .leading, spacing: 0) {
                HStack(spacing: 8) {
                    if runner.running {
                        ProgressView().controlSize(.small).tint(.white)
                        Text("\(runningLabel)…").foregroundStyle(.white)
                    } else if let f = runner.finished {
                        Image(systemName: f.ok ? "checkmark.circle.fill" : "xmark.octagon.fill")
                            .foregroundStyle(f.ok ? .green : .red)
                        Text(f.ok ? "\(runningLabel) finished in \(String(format: "%.1f", f.finishedSeconds))s"
                                  : "\(runningLabel) stopped with exit code \(f.exitCode)")
                            .foregroundStyle(.white)
                    }
                    Spacer()
                    if runner.running {
                        Button("Stop", role: .destructive) { runner.stop() }.controlSize(.small)
                    } else {
                        Button { store.copy(runner.output, what: "run output") } label: { Image(systemName: "doc.on.doc") }
                            .buttonStyle(.borderless).foregroundStyle(.white.opacity(0.8)).help("Copy output")
                        if let f = runner.finished {
                            Button { store.openFile(f.logFile) } label: { Image(systemName: "doc.text.magnifyingglass") }
                                .buttonStyle(.borderless).foregroundStyle(.white.opacity(0.8)).help("Open log file")
                        }
                    }
                }
                .font(.callout.weight(.medium))
                .padding(.horizontal, 14).padding(.vertical, 10)
                .background(Color.white.opacity(0.06))
                ScrollViewReader { proxy in
                    ScrollView {
                        Text(runner.output.isEmpty ? "Starting…" : runner.output)
                            .font(.system(size: 11.5, design: .monospaced))
                            .foregroundStyle(Color(red: 0.85, green: 0.95, blue: 0.85))
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .textSelection(.enabled)
                            .padding(14)
                        Color.clear.frame(height: 1).id("end")
                    }
                    .frame(height: 240)
                    .onChange(of: runner.output) { proxy.scrollTo("end", anchor: .bottom) }
                }
            }
            .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Color(white: 0.11)))
            .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
            .transition(.opacity.combined(with: .move(edge: .top)))
        }
    }

    // MARK: Cards

    @ViewBuilder var automationCard: some View {
        let jobs = relatedJobs
        if !jobs.isEmpty {
            Card(title: "Runs automatically", symbol: "clock.arrow.circlepath") {
                ForEach(jobs) { j in
                    Button { store.pendingSelection = .job(j.id) } label: {
                        HStack(spacing: 12) {
                            HealthDot(health: j.health).font(.title3)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(j.schedule == "—" ? j.displayName : j.schedule.prefix(1).capitalized + j.schedule.dropFirst())
                                    .font(.body.weight(.medium))
                                Text("\(j.statusLine) · last activity \(relative(j.lastActivity)) · \(j.label)")
                                    .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                                if let issue = j.issues.sorted(by: { $0.severity > $1.severity }).first {
                                    Text(issue.text).font(.caption).foregroundStyle(issue.severity.color)
                                }
                            }
                            Spacer()
                            Image(systemName: "chevron.right").foregroundStyle(.tertiary)
                        }
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }

    @ViewBuilder var aboutCard: some View {
        let notes = entry.notes.trimmingCharacters(in: .whitespacesAndNewlines)
        if !notes.isEmpty {
            Card(title: "How to use it", symbol: "info.circle",
                 accessory: AnyView(Button("Edit") { editing = true }.buttonStyle(.link))) {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(Array(noteLines(notes).enumerated()), id: \.offset) { _, line in
                        HStack(alignment: .firstTextBaseline, spacing: 8) {
                            Circle().fill(tint).frame(width: 5, height: 5).offset(y: -2)
                            Text(line).fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
                .textSelection(.enabled)
            }
        }
    }

    /// Notes are written as run-on prose ("Launch = …. Install = …."); show one sentence per line.
    func noteLines(_ s: String) -> [String] {
        var out: [String] = []
        var cur = ""
        let chars = Array(s)
        for (i, c) in chars.enumerated() {
            cur.append(c)
            let next = i + 1 < chars.count ? chars[i + 1] : " "
            let after = i + 2 < chars.count ? chars[i + 2] : " "
            if (c == "." || c == "\n") && (next == " " || next == "\n") && (after.isUppercase || after.isNumber || c == "\n") {
                let t = cur.trimmingCharacters(in: .whitespacesAndNewlines)
                if !t.isEmpty { out.append(t) }
                cur = ""
            }
        }
        let t = cur.trimmingCharacters(in: .whitespacesAndNewlines)
        if !t.isEmpty { out.append(t) }
        return out
    }

    var historyCard: some View {
        let runs = store.runs(of: item.path)
        return Card(title: "Recent runs", symbol: "clock") {
            if runs.isEmpty {
                Text("Not run from Backstage yet. Runs started here show up with their log.")
                    .font(.callout).foregroundStyle(.secondary)
            } else {
                VStack(spacing: 0) {
                    ForEach(Array(runs.prefix(8).enumerated()), id: \.element.id) { i, r in
                        HStack(spacing: 10) {
                            Image(systemName: r.ok ? "checkmark.circle.fill" : "xmark.octagon.fill")
                                .foregroundStyle(r.ok ? Color.green : Color.red)
                            Text(r.started.formatted(date: .abbreviated, time: .shortened))
                            Text(relative(r.started)).foregroundStyle(.secondary)
                            Spacer()
                            Text(r.ok ? "\(String(format: "%.1f", r.finishedSeconds))s" : "exit \(r.exitCode)")
                                .font(.callout.monospacedDigit()).foregroundStyle(r.ok ? Color.secondary : Color.red)
                            Button { store.openFile(r.logFile) } label: { Image(systemName: "doc.text") }
                                .buttonStyle(.borderless).help("Open log")
                        }
                        .font(.callout)
                        .padding(.vertical, 7)
                        if i < min(runs.count, 8) - 1 { Divider() }
                    }
                }
            }
        }
    }

    var detailsCard: some View {
        Card(title: "Under the hood", symbol: "gearshape.2") {
            DisclosureGroup {
                VStack(alignment: .leading, spacing: 12) {
                    Grid(alignment: .leading, horizontalSpacing: 14, verticalSpacing: 6) {
                        GridRow { Text("File").foregroundStyle(.secondary)
                            Text(PortablePath.portable(item.path)).font(.callout.monospaced()).textSelection(.enabled) }
                        GridRow { Text("Type").foregroundStyle(.secondary); Text(item.kind.label) }
                        GridRow { Text("Changed").foregroundStyle(.secondary); Text(relative(item.modified)) }
                    }
                    .font(.callout)
                    HStack {
                        Button { store.openFile(item.path) } label: { Label("Open in editor", systemImage: "pencil") }
                        Button { store.reveal(item.path) } label: { Label("Show in Finder", systemImage: "folder") }
                    }
                    HStack {
                        TextField("Arguments, e.g. doctor", text: $args)
                            .textFieldStyle(.roundedBorder).frame(maxWidth: 280)
                        Button("Run with these arguments") { pendingRun = PendingRun(label: "Run", args: args) }
                            .disabled(runner.running)
                    }
                    Text(head(of: item.path))
                        .font(.system(size: 10.5, design: .monospaced))
                        .foregroundStyle(.secondary)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(10)
                        .background(RoundedRectangle(cornerRadius: 8).fill(.quaternary.opacity(0.5)))
                }
                .padding(.top, 8)
            } label: {
                Text("File location, custom arguments and source code").foregroundStyle(.secondary)
            }
        }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                hero
                actions
                console
                automationCard
                aboutCard
                historyCard
                detailsCard
            }
            .padding(28)
            .frame(maxWidth: 980, alignment: .leading)
            .frame(maxWidth: .infinity)
            .animation(.easeOut(duration: 0.2), value: runner.running)
        }
        .background(
            LinearGradient(colors: [tint.opacity(0.10), .clear], startPoint: .top, endPoint: .center)
                .ignoresSafeArea()
        )
        .onAppear {
            entry = store.scriptEntries[item.path]
                ?? ScriptEntry(path: item.path, name: item.name, whatItDoes: item.autoSummary)
            args = entry.defaultArguments
        }
        .sheet(isPresented: $editing) {
            ScriptCustomizeSheet(entry: entry, item: item) { saved in
                entry = saved; store.saveScript(saved)
            } onRemove: {
                store.track(item, on: false)
            }
        }
        .confirmationDialog(pendingRun.map { "\($0.label) \(item.displayName)?" } ?? "",
                            isPresented: Binding(get: { pendingRun != nil }, set: { if !$0 { pendingRun = nil } }),
                            titleVisibility: .visible, presenting: pendingRun) { p in
            Button("\(p.label) now") { start(p.label, p.args) }
        } message: { p in
            Text("Runs on this Mac as you:\n\((item.path as NSString).lastPathComponent)\(p.args.isEmpty ? "" : " " + p.args)")
        }
    }

    func head(of path: String) -> String {
        guard let h = FileHandle(forReadingAtPath: path) else { return "(unreadable)" }
        defer { try? h.close() }
        let d = (try? h.read(upToCount: 4000)) ?? Data()
        return String(decoding: d, as: UTF8.self)
    }
}

// MARK: - Customize sheet

struct ScriptCustomizeSheet: View {
    @Environment(\.dismiss) private var dismiss
    @State var entry: ScriptEntry
    let item: ScriptItem
    let onSave: (ScriptEntry) -> Void
    let onRemove: () -> Void
    @State private var confirmRemove = false

    private var topicChoices: [String] {
        let known = Topic.order + [Topic.other]
        guard let t = entry.topic, !t.isEmpty, !known.contains(t) else { return known }
        return [t] + known
    }

    func mode(_ title: String, _ detail: String, _ value: Binding<String?>, hint: String) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Toggle(isOn: Binding(get: { value.wrappedValue != nil }, set: { value.wrappedValue = $0 ? "" : nil })) {
                VStack(alignment: .leading, spacing: 1) {
                    Text(title)
                    Text(detail).font(.caption).foregroundStyle(.secondary)
                }
            }
            if value.wrappedValue != nil {
                TextField("Arguments (blank = none)", text: Binding(get: { value.wrappedValue ?? "" },
                                                                   set: { value.wrappedValue = $0 }),
                          prompt: Text(hint))
            }
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                ScriptIcon(name: entry.name.isEmpty ? item.displayName : entry.name, size: 36)
                VStack(alignment: .leading) {
                    Text("Customize").font(.title3.bold())
                    Text((item.path as NSString).lastPathComponent).font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
            }
            .padding(18)
            Form {
                Section("About") {
                    TextField("Name", text: $entry.name)
                    Picker("Topic", selection: Binding(get: { entry.topic ?? "" },
                                                       set: { entry.topic = $0.isEmpty ? nil : $0 })) {
                        Text("Automatic").tag("")
                        ForEach(topicChoices, id: \.self) { Text($0).tag($0) }
                    }
                    TextField("What it does", text: $entry.whatItDoes, axis: .vertical).lineLimit(2...4)
                    TextField("How to use it", text: $entry.notes, axis: .vertical).lineLimit(3...8)
                }
                Section {
                    mode("Run now / Open", "The big button.", $entry.launchArgs, hint: "e.g. now")
                    TextField("Open this instead (app or .command)",
                              text: Binding(get: { entry.launchApp ?? "" }, set: { entry.launchApp = $0.isEmpty ? nil : $0 }),
                              prompt: Text("~/Applications/Tool.app"))
                    mode("Set up this Mac", "Installs jobs and helpers.", $entry.installArgs, hint: "e.g. install")
                    mode("Fix problems", "Checks and repairs.", $entry.repairArgs, hint: "e.g. doctor")
                    TextField("View results (file or https:// link)",
                              text: Binding(get: { entry.monitor ?? "" }, set: { entry.monitor = $0.isEmpty ? nil : $0 }),
                              prompt: Text("~/path/INDEX.md"))
                } header: {
                    Text("Buttons")
                } footer: {
                    Text("Each button runs the script with the arguments you type. Turned-off buttons are hidden.")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Section("Advanced") {
                    TextField("Default custom arguments", text: $entry.defaultArguments)
                }
            }
            .formStyle(.grouped)
            HStack {
                Button("Remove from Backstage…", role: .destructive) { confirmRemove = true }
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("Save") { onSave(entry); dismiss() }.keyboardShortcut(.defaultAction)
            }
            .padding(16)
        }
        .frame(width: 560, height: 640)
        .confirmationDialog("Remove \(item.displayName) from Backstage?", isPresented: $confirmRemove) {
            Button("Remove", role: .destructive) { onRemove(); dismiss() }
        } message: {
            Text("The script itself stays where it is. You can add it back from “Find scripts on this Mac”.")
        }
    }
}
