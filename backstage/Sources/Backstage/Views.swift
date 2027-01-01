import SwiftUI
import AppKit

struct HealthDot: View {
    let health: Health
    var body: some View { Image(systemName: health.symbol).foregroundStyle(health.color) }
}

func relative(_ d: Date?) -> String {
    guard let d else { return "never" }
    let f = RelativeDateTimeFormatter()
    f.unitsStyle = .short
    return f.localizedString(for: d, relativeTo: Date())
}

enum Selection: Hashable {
    case store
    case app(String)   // one of my Mac apps, by its store id
    case scripts, jobs, maintenance
    case overview
    case setup
    case discover
    case script(String)
    case job(String)
    case recipes
    case recipe(String)
}

// MARK: - Dashboard

struct DashboardView: View {
    @EnvironmentObject var store: JobStore
    @EnvironmentObject var catalog: AppCatalog
    @State private var selection: Selection? = .overview
    @State private var search = ""

    private var destination: Binding<Selection?> {
        Binding(get: {
            switch selection {
            case .script, .discover: return .scripts
            case .job: return .jobs
            case .recipe: return .recipes
            case .app: return .store
            default: return selection
            }
        }, set: { selection = $0 })
    }

    var body: some View {
        NavigationSplitView {
            List(selection: destination) {
                Label("Home", systemImage: "house").tag(Selection.overview)
                Section("Workspace") {
                    Label("Scripts", systemImage: "terminal").tag(Selection.scripts)
                    Label("Recipes", systemImage: "list.bullet.clipboard").tag(Selection.recipes)
                    Label("Background jobs", systemImage: "waveform.path.ecg").tag(Selection.jobs)
                }
                Section("Manage") {
                    Label("App Store", systemImage: "bag").tag(Selection.store)
                    Label("Mac setup", systemImage: "checklist").tag(Selection.setup)
                    Label("Updates", systemImage: "arrow.down.circle").tag(Selection.maintenance)
                }
            }
            .listStyle(.sidebar)
            .navigationTitle("Backstage")
            .navigationSplitViewColumnWidth(min: 175, ideal: 200, max: 260)
        } detail: {
            switch selection {
            case .maintenance:
                Form {
                    Section("Mac apps") { MacUpdateSummary() }
                    Section("Backstage") { UpdateBar() }
                }.formStyle(.grouped).navigationTitle("Updates")
            case .scripts:
                List {
                    ForEach(Topic.groups(store.trackedScripts.filter {
                        search.isEmpty || [$0.displayName, $0.path, $0.summary].contains { $0.localizedCaseInsensitiveContains(search) }
                    }, catalog: catalog.apps)) { group in
                        Section(group.name) {
                            ForEach(group.items) { item in
                                Button { selection = .script(item.path) } label: { ScriptRow(item: item) }.buttonStyle(.plain)
                            }
                        }
                    }
                }.searchable(text: $search, prompt: "Search scripts")
                .navigationTitle("Scripts")
                .toolbar { Button("Find scripts on this Mac") { selection = .discover; store.discover() } }
            case .jobs:
                List {
                    Toggle("Include vendor and system jobs", isOn: $store.showVendor)
                    ForEach(JobSource.allCases, id: \.self) { source in
                        let jobs = store.visibleJobs.filter { $0.source == source && (search.isEmpty || $0.displayName.localizedCaseInsensitiveContains(search) || $0.program.joined(separator: " ").localizedCaseInsensitiveContains(search)) }
                        if !jobs.isEmpty {
                            Section(source.rawValue) {
                                ForEach(jobs) { job in
                                    Button { selection = .job(job.id) } label: { JobRow(job: job) }.buttonStyle(.plain)
                                }
                            }
                        }
                    }
                }.searchable(text: $search, prompt: "Search jobs").navigationTitle("Background jobs")
            case .store: AppStoreView()
            case .app(let id): AppStoreView(start: id).id(id)
            case .setup: SetupView(select: { selection = $0 })
            case .discover: DiscoverView()
            case .recipes: RecipesListView(select: { selection = $0 })
            case .recipe(let id):
                if let r = store.recipes.first(where: { $0.id == id }) {
                    RecipeDetailView(recipeID: r.id).id(id)
                } else { ContentUnavailableView("Recipe not found", systemImage: "questionmark.folder") }
            case .script(let path):
                if let item = store.scripts.first(where: { $0.path == path }) {
                    ScriptDetailView(item: item).id(path)
                } else { ContentUnavailableView("Script not found", systemImage: "questionmark.folder") }
            case .job(let id):
                if let job = store.jobs.first(where: { $0.id == id }) {
                    JobDetailView(job: job).id(id)
                } else { ContentUnavailableView("Job not found", systemImage: "questionmark.folder") }
            default: OverviewView(select: { selection = $0 })
            }
        }
        .toolbar {
            ToolbarItemGroup {
                if let parent = destination.wrappedValue, parent != selection {
                    Button { selection = parent } label: { Label("Back to collection", systemImage: "chevron.left") }
                }
                Button { store.refresh(); store.rebuildScripts() } label: { Label("Refresh", systemImage: "arrow.clockwise") }
                    .help("Rescan background jobs and reload scripts")
            }
        }
        .onChange(of: selection) { _, _ in search = "" }
        .frame(minWidth: 900, minHeight: 640)
        .task { store.rebuildScripts() }  // the first load at launch can miss slow iCloud reads
        .onReceive(store.$pendingSelection.compactMap { $0 }) { sel in
            selection = sel
            store.pendingSelection = nil
        }
    }
}

private struct MacUpdateSummary: View {
    @ObservedObject private var mac = MacApps.shared
    var body: some View {
        if mac.updates.isEmpty {
            Label("No app updates listed", systemImage: "checkmark.circle")
        } else {
            MacAppUpdateBar()
        }
    }
}

struct JobRow: View {
    let job: Job
    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            HealthDot(health: job.health)
            VStack(alignment: .leading, spacing: 2) {
                Text(job.displayName).lineLimit(1)
                Text(job.schedule).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                Text("\(job.statusLine) · \(relative(job.lastActivity))")
                    .font(.caption2).foregroundStyle(.tertiary).lineLimit(1)
            }
        }
        .padding(.vertical, 2)
    }
}

// MARK: - Overview

struct OverviewView: View {
    @EnvironmentObject var store: JobStore
    let select: (Selection) -> Void

    var body: some View {
        let mine = store.jobs.filter { !$0.isVendor }
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                Text("Home").font(.largeTitle.bold())
                if store.missingRequiredCount > 0 {
                    Button { select(.setup) } label: {
                        HStack {
                            Image(systemName: "checklist").foregroundStyle(.orange)
                            Text("\(store.missingRequiredCount) setup item\(store.missingRequiredCount == 1 ? "" : "s") missing on this Mac. Open New Mac setup.")
                            Spacer()
                            Image(systemName: "chevron.right").foregroundStyle(.secondary)
                        }
                        .padding(10)
                        .background(Color.orange.opacity(0.12), in: RoundedRectangle(cornerRadius: 8))
                    }.buttonStyle(.plain)
                }
                let problems = mine.filter { $0.health == .warning || $0.health == .broken }
                HStack(spacing: 12) {
                    Button { select(.scripts) } label: {
                        StatTile(title: "Scripts", symbol: "terminal", value: "\(store.trackedScripts.count)", color: .indigo)
                    }
                    Button { select(.jobs) } label: {
                        StatTile(title: "Background jobs", symbol: "waveform.path.ecg", value: "\(mine.count)", color: .teal)
                    }
                    Button { select(.recipes) } label: {
                        StatTile(title: "Recipes", symbol: "list.bullet.clipboard", value: "\(store.recipes.count)", color: .orange)
                    }
                }.buttonStyle(.plain)

                Text("Needs attention").font(.title2.weight(.semibold))
                if problems.isEmpty {
                    Label(store.scanning || store.lastScan == nil ? "Checking background jobs…" : "Your background jobs have no reported issues", systemImage: "heart.text.square")
                        .foregroundStyle(.secondary)
                }
                ForEach(problems.sorted { $0.health > $1.health }.prefix(4)) { job in
                    Button { select(.job(job.id)) } label: {
                        HStack(alignment: .top) {
                            HealthDot(health: job.health)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(job.displayName).font(.body.weight(.medium))
                                Text(job.issues.sorted { $0.severity > $1.severity }.first?.text
                                     ?? (store.description(for: job).isEmpty ? job.schedule : store.description(for: job)))
                                    .font(.callout).foregroundStyle(.secondary).lineLimit(2)
                            }
                            Spacer()
                            Text(relative(job.lastActivity)).font(.caption).foregroundStyle(.secondary)
                        }.contentShape(Rectangle())
                    }.buttonStyle(.plain)
                    Divider()
                }
                if problems.count > 4 {
                    Button("View all background jobs") { select(.jobs) }
                }
                let favorites = store.trackedScripts.filter { $0.entry?.favorite == true }
                if !favorites.isEmpty {
                    Text("Favorite scripts").font(.title2.weight(.semibold))
                    ForEach(favorites) { item in
                        Button { select(.script(item.path)) } label: { OverviewScriptRow(item: item) }.buttonStyle(.plain)
                        Divider()
                    }
                }
            }
            .padding(24)
        }
    }
}

struct StatTile: View {
    let title: String
    let symbol: String
    let value: String
    let color: Color
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Image(systemName: symbol).foregroundStyle(color)
                Spacer()
                Image(systemName: "arrow.up.right").font(.caption).foregroundStyle(.secondary)
            }
            VStack(alignment: .leading, spacing: 2) {
                Text(value).font(.system(size: 32, weight: .medium, design: .rounded)).monospacedDigit()
                Text(title).font(.headline)
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.background, in: RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(color.opacity(0.22)))
        .contentShape(Rectangle())
    }
}

func sectionBox<C: View>(_ title: String, @ViewBuilder _ content: () -> C) -> some View {
    VStack(alignment: .leading, spacing: 8) {
        Text(title).font(.headline)
        content()
    }
    .frame(maxWidth: .infinity, alignment: .leading)
}

struct DiscoverView: View {
    enum Sort: String, CaseIterable { case recent = "Recently changed", name = "Name", folder = "Folder" }

    @EnvironmentObject var store: JobStore
    @State private var filter = ""
    @State private var onlyUntracked = false
    @State private var kind: ScriptKind? = nil
    @State private var sort: Sort = .recent
    @State private var showRoots = true

    var shown: [ScriptItem] {
        let r = store.discovered.filter { r in
            (filter.isEmpty || r.path.localizedCaseInsensitiveContains(filter)
                || r.summary.localizedCaseInsensitiveContains(filter))
            && (!onlyUntracked || store.scriptEntries[r.path] == nil)
            && (kind == nil || r.kind == kind)
        }
        switch sort {
        case .recent: return r
        case .name: return r.sorted { $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending }
        case .folder: return r.sorted { $0.folder.localizedCaseInsensitiveCompare($1.folder) == .orderedAscending }
        }
    }

    var kinds: [ScriptKind] { Array(Set(store.discovered.map(\.kind))).sorted { $0.rawValue < $1.rawValue } }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .firstTextBaseline) {
                Text("Find scripts on this Mac").font(.title2.bold())
                Spacer()
                Button { store.discover() } label: {
                    Label(store.discovering ? "Scanning…" : (store.lastDiscovery == nil ? "Scan now" : "Rescan"),
                          systemImage: "magnifyingglass")
                }
                .buttonStyle(.borderedProminent).controlSize(.large)
                .disabled(store.discovering)
                .keyboardShortcut("r", modifiers: [.command, .shift])
            }
            Text("Looks for .sh, .command, .py, .js, .applescript, .swift and .rb files, plus executables with a #! line and scripts your background jobs run. Skips node_modules, .git and build folders.")
                .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)

            DisclosureGroup(isExpanded: $showRoots) {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(store.searchRoots, id: \.self) { root in
                        HStack {
                            let exists = FileManager.default.fileExists(atPath: root)
                            Image(systemName: exists ? "folder" : "folder.badge.questionmark")
                                .foregroundStyle(exists ? Color.secondary : Color.orange)
                            Text(root.replacingOccurrences(of: Scanner.home, with: "~")).font(.callout.monospaced())
                            if !exists { Text("not found").font(.caption).foregroundStyle(.orange) }
                            Spacer()
                            Button("Reveal") { store.reveal(root) }.controlSize(.small).disabled(!exists)
                            Button("Remove") { store.searchRoots.removeAll { $0 == root } }.controlSize(.small)
                        }
                    }
                    HStack {
                        Button("Add folder…") { addFolder() }
                        Button("Reset to defaults") { store.searchRoots = ScriptFinder.defaultRoots }
                    }.padding(.top, 4)
                }.padding(.top, 4)
            } label: {
                Text("Folders searched (\(store.searchRoots.count))").font(.headline)
            }

            if store.discovering {
                HStack { ProgressView().controlSize(.small); Text("Scanning \(store.searchRoots.count) folders…").foregroundStyle(.secondary) }
            }

            if store.lastDiscovery == nil && !store.discovering {
                ContentUnavailableView {
                    Label("No scan yet", systemImage: "magnifyingglass")
                } description: {
                    Text("Scan the folders above to find scripts you can add to Backstage.")
                } actions: {
                    Button("Scan now") { store.discover() }.buttonStyle(.borderedProminent)
                    Button("Add folder…") { addFolder() }
                }
                .frame(maxHeight: .infinity)
            } else if store.lastDiscovery != nil {
                HStack {
                    TextField("Filter results", text: $filter).textFieldStyle(.roundedBorder)
                    Picker("Type", selection: $kind) {
                        Text("All types").tag(ScriptKind?.none)
                        ForEach(kinds, id: \.self) { Text($0.label).tag(ScriptKind?.some($0)) }
                    }.frame(width: 130).labelsHidden()
                    Picker("Sort", selection: $sort) {
                        ForEach(Sort.allCases, id: \.self) { Text($0.rawValue).tag($0) }
                    }.frame(width: 160).labelsHidden()
                }
                HStack {
                    Toggle("Only ones I haven't added", isOn: $onlyUntracked)
                    Spacer()
                    let addable = shown.filter { store.scriptEntries[$0.path] == nil }
                    Button("Add all \(addable.count) shown") { store.trackAll(addable) }
                        .disabled(addable.isEmpty)
                }
                HStack {
                    Text(summaryLine).font(.caption).foregroundStyle(.secondary)
                    if let info = store.lastDiscoveryInfo, info.truncated {
                        Text("Stopped at the scan limit; remove a broad folder to see everything.")
                            .font(.caption).foregroundStyle(.orange)
                    }
                }
                if shown.isEmpty {
                    ContentUnavailableView("No matching scripts", systemImage: "doc.questionmark",
                                           description: Text("Try clearing the filter, or add another folder."))
                        .frame(maxHeight: .infinity)
                } else {
                    List { ForEach(shown) { s in row(s) } }
                }
            }
        }
        .padding(24)
        .onAppear { if store.lastDiscovery == nil { store.discover() } }
    }

    var summaryLine: String {
        var t = "\(shown.count) of \(store.discovered.count) scripts"
        if let d = store.lastDiscovery { t += " · scanned \(relative(d))" }
        if let m = store.lastDiscoveryInfo?.rootsMissing, !m.isEmpty { t += " · \(m.count) folder(s) not found" }
        return t
    }

    func row(_ s: ScriptItem) -> some View { DiscoverRow(s: s) }

    func addFolder() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = true
        if panel.runModal() == .OK {
            for url in panel.urls where !store.searchRoots.contains(url.path) { store.searchRoots.append(url.path) }
            store.discover()
        }
    }
}

struct DiscoverRow: View {
    @EnvironmentObject var store: JobStore
    let s: ScriptItem
    @State private var summary = ""

    var body: some View {
        HStack(alignment: .top) {
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 6) {
                    Text(s.name).font(.body.weight(.medium))
                    Text(s.kind.label).font(.caption2).padding(.horizontal, 5)
                        .background(.quaternary, in: Capsule())
                }
                Text(s.folder).font(.caption.monospaced()).foregroundStyle(.secondary)
                if !summary.isEmpty {
                    Text(summary).font(.caption).foregroundStyle(.secondary).lineLimit(2)
                }
            }
            Spacer()
            Text(relative(s.modified)).font(.caption).foregroundStyle(.tertiary)
            Button("Reveal") { store.reveal(s.path) }.controlSize(.small)
            if store.scriptEntries[s.path] != nil {
                Button("Open") { store.pendingSelection = .script(s.path) }.controlSize(.small)
                Text("added").font(.caption).foregroundStyle(.green)
            } else {
                Button("Add") { store.track(s) }.buttonStyle(.borderedProminent).controlSize(.small)
            }
        }
        .padding(.vertical, 2)
        // Read the file header only for rows actually on screen.
        .task(id: s.path) {
            let path = s.path
            summary = await Task.detached(priority: .utility) { ScriptFinder.summarize(path) }.value
        }
    }
}

// MARK: - Jobs

struct JobDetailView: View {
    @EnvironmentObject var store: JobStore
    let job: Job
    @State private var note = JobNote()
    @State private var logText: [String: String] = [:]
    @State private var confirmUnload = false
    @State private var repairs: [RepairAction] = []
    @State private var chosenCandidate: [UUID: String] = [:]

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                header
                actions
                if !store.lastActionOutput.isEmpty {
                    Text(store.lastActionOutput).font(.caption.monospaced())
                        .foregroundStyle(.secondary).textSelection(.enabled)
                }

                sectionBox("Diagnosis") {
                    if job.issues.isEmpty {
                        Label("No problems detected", systemImage: "checkmark.circle").foregroundStyle(.green)
                    }
                    ForEach(job.issues.sorted { $0.severity > $1.severity }) { issue in
                        HStack(alignment: .top) {
                            HealthDot(health: issue.severity)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(issue.text).textSelection(.enabled)
                                if let fix = issue.fix {
                                    Text(fix).font(.callout).foregroundStyle(.secondary).textSelection(.enabled)
                                }
                            }
                        }
                    }
                }

                if !repairs.isEmpty {
                    sectionBox("Repair") {
                        ForEach(repairs) { r in
                            VStack(alignment: .leading, spacing: 6) {
                                Text(r.title).font(.body.weight(.medium))
                                Text(r.detail).font(.callout).foregroundStyle(.secondary)
                                    .fixedSize(horizontal: false, vertical: true)
                                if !r.candidates.isEmpty {
                                    Picker("Found at", selection: Binding(
                                        get: { chosenCandidate[r.id] ?? r.candidates.first! },
                                        set: { chosenCandidate[r.id] = $0 })) {
                                        ForEach(r.candidates, id: \.self) { c in
                                            Text(c.replacingOccurrences(of: Scanner.home, with: "~")).tag(c)
                                        }
                                    }
                                    .labelsHidden()
                                    Button("Apply fix") {
                                        store.applyRepair(r, on: job, chosenCandidate: chosenCandidate[r.id] ?? r.candidates.first)
                                        reloadRepairs()
                                    }
                                } else if case .replacePath = r.kind {
                                    Text("Nothing to apply automatically.").font(.caption).foregroundStyle(.secondary)
                                } else {
                                    Button(r.title) {
                                        store.applyRepair(r, on: job, chosenCandidate: nil)
                                        reloadRepairs()
                                    }
                                }
                                Divider()
                            }
                        }
                    }
                }

                sectionBox("What it does") {
                    TextField("Describe what this job does (saved to job-notes.json)", text: $note.whatItDoes, axis: .vertical)
                        .lineLimit(2...5)
                    TextField("Notes: why it exists, how to fix it, who set it up", text: $note.notes, axis: .vertical)
                        .lineLimit(2...8)
                    HStack {
                        Button("Save notes") { store.saveNote(note, for: job.label) }
                        Text("job-notes.json in root/mac-scripts/backstage").font(.caption).foregroundStyle(.secondary)
                    }
                }

                sectionBox("Definition") { grid }

                sectionBox("Recent activity (log tails)") {
                    if job.logs.isEmpty { Text("No logs configured.").foregroundStyle(.secondary) }
                    ForEach(job.logs, id: \.path) { log in
                        VStack(alignment: .leading, spacing: 4) {
                            HStack {
                                Text("\(log.kind) · updated \(relative(Scanner.modDate(log.path)))").font(.caption.bold())
                                Spacer()
                                Button("Open") { store.openFile(log.path) }.controlSize(.small)
                                Button("Reveal") { store.reveal(log.path) }.controlSize(.small)
                            }
                            Text(log.path).font(.caption2.monospaced()).foregroundStyle(.secondary).textSelection(.enabled)
                            ScrollView {
                                Text(logText[log.path] ?? "Loading…").font(.caption.monospaced())
                                    .frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
                            }
                            .frame(height: 170)
                            .padding(6)
                            .background(.black.opacity(0.06), in: RoundedRectangle(cornerRadius: 6))
                        }
                    }
                }

                sectionBox("Raw definition") {
                    Text(job.rawPlist).font(.caption2.monospaced()).textSelection(.enabled)
                }
            }
            .padding(24)
        }
        .onAppear(perform: load)
    }

    func load() {
        note = store.notes[job.label] ?? JobNote(whatItDoes: job.summary)
        let logs = job.logs
        Task.detached {
            var result: [String: String] = [:]
            for l in logs { result[l.path] = Scanner.tail(l.path) }
            let final = result
            await MainActor.run { logText = final }
        }
        reloadRepairs()
    }

    func reloadRepairs() {
        let j = job
        Task.detached {
            let r = Repair.actions(for: j)
            await MainActor.run { repairs = r }
        }
    }

    var header: some View {
        HStack(alignment: .top) {
            HealthDot(health: job.health).font(.title)
            VStack(alignment: .leading, spacing: 4) {
                Text(job.displayName).font(.title2.bold()).textSelection(.enabled)
                Text("\(job.health.word) · \(job.statusLine) · last activity \(relative(job.lastActivity))")
                    .foregroundStyle(.secondary)
                let d = store.description(for: job)
                if !d.isEmpty { Text(d).padding(.top, 2) }
            }
        }
    }

    var actions: some View {
        HStack {
            if job.source == .userAgent {
                if job.loaded == true {
                    Button("Run now / Restart") { store.runNow(job) }
                    Button("Unload…") { confirmUnload = true }
                } else {
                    Button("Load") { store.load(job) }
                }
            }
            if let p = job.plistPath { Button("Reveal definition") { store.reveal(p) } }
            Button("Copy diagnosis for AI") { store.copy(store.diagnosisReport(job), what: "diagnosis") }
        }
        .confirmationDialog("Unload \(job.label)? It stops running until loaded again.",
                            isPresented: $confirmUnload) {
            Button("Unload", role: .destructive) { store.unload(job) }
        }
    }

    var grid: some View {
        Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 6) {
            row("Label", job.label)
            row("Source", job.source.rawValue)
            row("Schedule", job.schedule)
            row("Command", job.program.joined(separator: " "))
            if let p = job.plistPath { row("File", p) }
            if let r = job.runs { row("Runs since boot", "\(r)") }
            if let e = job.lastExit { row("Last exit", e) }
        }
    }

    func row(_ k: String, _ v: String) -> some View {
        GridRow {
            Text(k).foregroundStyle(.secondary)
            Text(v).font(.callout.monospaced()).textSelection(.enabled)
        }
    }
}

// MARK: - Menu bar

struct MenuBarView: View {
    @EnvironmentObject var store: JobStore
    @Environment(\.openWindow) private var openWindow

    func open(_ sel: Selection) {
        store.pendingSelection = sel
        openWindow(id: "dashboard")
        NSApp.activate(ignoringOtherApps: true)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                VStack(alignment: .leading, spacing: 0) {
                    Text("Backstage").font(.headline)
                    Text(AppStoreBrand.name).font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                if store.scanning { ProgressView().controlSize(.small) }
            }
            let favs = store.trackedScripts.filter { $0.entry?.favorite == true }
            let scripts = favs.isEmpty ? Array(store.trackedScripts.prefix(6)) : favs
            if !scripts.isEmpty {
                Text("Scripts").font(.caption).foregroundStyle(.secondary)
                ForEach(scripts) { s in
                    Button { open(.script(s.path)) } label: {
                        HStack {
                            Image(systemName: "terminal")
                            Text(s.displayName).lineLimit(1)
                            Spacer()
                            if let r = s.lastRun {
                                Text(r.ok ? relative(r.started) : "exit \(r.exitCode)")
                                    .font(.caption).foregroundStyle(r.ok ? Color.secondary : Color.red)
                            }
                        }.contentShape(Rectangle())
                    }.buttonStyle(.plain)
                }
                Divider()
            }
            Text("Background jobs").font(.caption).foregroundStyle(.secondary)
            ForEach(store.jobs.filter { !$0.isVendor }.sorted { $0.health > $1.health }) { job in
                Button { open(.job(job.id)) } label: {
                    HStack(alignment: .top, spacing: 6) {
                        HealthDot(health: job.health)
                        VStack(alignment: .leading, spacing: 1) {
                            Text(job.displayName).lineLimit(1)
                            Text("\(job.statusLine) · \(relative(job.lastActivity))")
                                .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                        }
                        Spacer()
                    }.contentShape(Rectangle())
                }.buttonStyle(.plain)
            }
            Divider()
            HStack {
                Button("App Store") { open(.store) }
                Button("Command center") { open(.overview) }
                Button(store.missingRequiredCount > 0 ? "Setup (\(store.missingRequiredCount))" : "Setup") { open(.setup) }
                Button("Refresh") { store.refresh() }
                Spacer()
                Button("Quit") { NSApp.terminate(nil) }
            }
        }
        .padding(12)
        .frame(width: 380)
    }
}


struct OverviewScriptRow: View {
    let item: ScriptItem
    var body: some View {
        HStack(alignment: .top) {
            Image(systemName: item.entry?.favorite == true ? "star.fill" : "terminal")
                .foregroundStyle(item.entry?.favorite == true ? Color.yellow : Color.secondary)
            VStack(alignment: .leading, spacing: 2) {
                Text(item.displayName).font(.body.weight(.medium))
                Text(item.summary.isEmpty ? item.path : item.summary)
                    .font(.callout).foregroundStyle(.secondary).lineLimit(2)
            }
            Spacer()
            if let r = item.lastRun {
                Text(r.ok ? "ok · " + relative(r.started) : "exit \(r.exitCode)")
                    .font(.caption).foregroundStyle(r.ok ? Color.secondary : Color.red)
            }
        }
        .contentShape(Rectangle())
    }
}


// MARK: - New Mac setup

struct SetupView: View {
    @EnvironmentObject var store: JobStore
    let select: (Selection) -> Void

    var groups: [String] {
        var seen: [String] = []
        for i in store.setupItems where !seen.contains(i.group) { seen.append(i.group) }
        return seen
    }

    var migratorPath: String { SetupChecker.resolve("mac-scripts/mac-migrator/mac_background_migrator.sh") }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                HStack {
                    Text("New Mac setup").font(.largeTitle.bold())
                    Spacer()
                    Button { store.loadSetup() } label: { Label("Check again", systemImage: "arrow.clockwise") }
                }
                Text("Backstage checks this Mac against setup.json (next to the app source, synced by iCloud). "
                     + "Press Fix on anything missing. Steps that need your password open in Terminal.")
                    .foregroundStyle(.secondary)

                GroupBox {
                    Toggle("Start Backstage automatically at login", isOn: Binding(
                        get: { store.startsAtLogin }, set: { store.setStartsAtLogin($0) }))
                        .padding(4)
                }

                ForEach(groups, id: \.self) { group in
                    Text(group).font(.headline).padding(.top, 4)
                    ForEach(store.setupItems.filter { $0.group == group }) { item in
                        SetupRow(item: item)
                        Divider()
                    }
                }

                Text("Move to another Mac").font(.headline).padding(.top, 8)
                GroupBox {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("Mac Migrator bundles this Mac's LaunchAgents, shell and git config, and Homebrew list into a folder you can carry over. "
                             + "Run it on the old Mac, copy the bundle to the new one, and run its installer/install.sh there. "
                             + "Your scripts, notes and this checklist already travel with iCloud.")
                            .font(.callout).foregroundStyle(.secondary)
                        HStack {
                            Button("Open Mac Migrator") { select(.script(migratorPath)) }
                                .disabled(!FileManager.default.fileExists(atPath: migratorPath))
                            Button("Show migration bundles") {
                                store.reveal(Scanner.home)
                            }
                            Button("Copy setup report for an AI") {
                                store.copy(setupReport(), what: "the setup report")
                            }
                        }
                    }.padding(4)
                }

                if !store.setupOutput.isEmpty {
                    Text("Output").font(.headline).padding(.top, 8)
                    ScrollView {
                        Text(store.setupOutput)
                            .font(.system(.caption, design: .monospaced))
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(8)
                    }
                    .frame(minHeight: 120, maxHeight: 260)
                    .background(Color.secondary.opacity(0.1), in: RoundedRectangle(cornerRadius: 6))
                }
            }
            .padding(24)
        }
        .onAppear {
            UserDefaults.standard.set(true, forKey: "setupSeen")
            store.checkSetup()
        }
    }

    func setupReport() -> String {
        var s = "# New Mac setup status\n"
        for i in store.setupItems {
            let st = store.status(of: i)
            s += "- [\(st == .ok ? "x" : " ")] \(i.name)\(i.isOptional ? " (optional)" : ""): \(i.why)\n"
        }
        s += "\nManifest: \(JobStore.setupPath)\nContext: see ~/Documents/root/AI-README.md\n"
        return s
    }
}

struct SetupRow: View {
    @EnvironmentObject var store: JobStore
    let item: SetupItem

    var body: some View {
        let st = store.status(of: item)
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: st == .ok ? "checkmark.circle.fill" : (st == .missing ? "circle.dashed" : "questionmark.circle"))
                .foregroundStyle(st == .ok ? Color.green : (item.isOptional ? Color.secondary : Color.orange))
            VStack(alignment: .leading, spacing: 2) {
                Text(item.name + (item.isOptional ? "  (optional)" : "")).font(.body.weight(.medium))
                Text(item.why).font(.callout).foregroundStyle(.secondary)
            }
            Spacer()
            if store.setupBusy == item.id {
                ProgressView().controlSize(.small)
            } else if st != .ok, item.fix != nil {
                Button("Fix") { store.fix(item) }.disabled(store.setupBusy != nil)
            }
        }
    }
}


// MARK: - Updates

struct UpdateBar: View {
    @EnvironmentObject var updater: Updater
    @EnvironmentObject var catalog: AppCatalog

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            if let u = updater.available {
                Label("Update available: \(u.description)", systemImage: "arrow.down.circle.fill")
                    .font(.caption.weight(.medium)).foregroundStyle(.blue)
                Button(updater.busy ? "Updating…" : "Update now") { updater.install(u) }
                    .buttonStyle(.borderedProminent).controlSize(.small).disabled(updater.busy)
            }
            if updater.failed, !updater.status.isEmpty {
                // A failed update used to read as a grey aside and went unnoticed; it gets the
                // same weight as the thing it stopped, and stays selectable so a fix can be copied.
                VStack(alignment: .leading, spacing: 2) {
                    Label("Update failed", systemImage: "exclamationmark.triangle.fill")
                        .font(.caption.weight(.semibold))
                    Text(updater.status).font(.caption).textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .foregroundStyle(.red)
                .padding(6)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Color.red.opacity(0.1), in: RoundedRectangle(cornerRadius: 6))
            } else if !updater.status.isEmpty {
                Text(updater.status).font(.caption2).foregroundStyle(.secondary).lineLimit(3)
            }
            HStack {
                Button("Check for updates") { updater.check(manual: true); catalog.load() }
                    .controlSize(.small).disabled(updater.busy)
                Toggle("Auto", isOn: $updater.autoCheck).toggleStyle(.checkbox).controlSize(.small)
                    .help("Check in the background every few hours")
            }
        }
    }
}
