import SwiftUI

/// The sidebar's topics. A script's topic is, in order:
///  1. `topic` in scripts.json (Customize ▸ Topic),
///  2. the `section` its tool has in the App Store catalog (tool.json is the one source of truth),
///  3. "Other".
/// So a new tool lands in the right place by itself. Amol's rule: messages (backup) and campaigns
/// (outreach) never share a topic.
enum Topic {
    static let messages = "Messages"
    static let campaigns = "Outreach campaigns"
    static let contacts = "Contacts & data"
    static let media = "Photos, audio & video"
    static let storage = "Storage & cleanup"
    static let health = "Mac health"
    static let home = "Home & gadgets"
    static let experiments = "Experiments"
    static let publishing = "Code & publishing"
    static let other = "Other"

    /// Sidebar order. Topics not listed here come next, A to Z; "Other" is always last.
    static let order = [messages, campaigns, contacts, media, storage, health, home, experiments, publishing]

    /// Store section names are written for a web page; these are the short ones for a sidebar.
    private static let bySection = [
        "Messages: archive & backup": messages,
        "Messaging campaigns (outreach)": campaigns,
        "Keeping the machine healthy": health,
        "Creative experiments": experiments,
        "Web apps": experiments,
    ]

    static func symbol(_ topic: String) -> String {
        switch topic {
        case messages: return "message"
        case campaigns: return "megaphone"
        case contacts: return "person.crop.rectangle.stack"
        case media: return "photo.on.rectangle"
        case storage: return "externaldrive"
        case health: return "heart.text.square"
        case home: return "house"
        case experiments: return "sparkles"
        case publishing: return "shippingbox"
        default: return "folder"
        }
    }

    static func of(_ item: ScriptItem, sections: [String: String]) -> String {
        if let t = item.entry?.topic, !t.isEmpty { return t }
        guard let r = item.path.range(of: "/mac-scripts/") else { return other }
        let folder = String(item.path[r.upperBound...].prefix { $0 != "/" })
        guard let section = sections[folder] else { return other }
        return bySection[section] ?? section
    }

    /// Scripts grouped by topic. The incoming order (favorites first, then A to Z) is kept inside each group.
    static func groups(_ items: [ScriptItem], catalog: [StoreApp]) -> [TopicGroup] {
        var sections: [String: String] = [:]
        for a in catalog { if let f = a.folder, let s = a.section { sections[f] = s } }
        let byTopic = Dictionary(grouping: items) { of($0, sections: sections) }
        let extra = byTopic.keys.filter { !order.contains($0) && $0 != other }
            .sorted { $0.localizedCaseInsensitiveCompare($1) == .orderedAscending }
        return (order + extra + [other]).compactMap { name in
            byTopic[name].map { TopicGroup(name: name, items: $0) }
        }
    }
}

struct TopicGroup: Identifiable {
    let name: String
    let items: [ScriptItem]
    var id: String { name }
    var hasFavorite: Bool { items.contains { $0.entry?.favorite == true } }
    var failing: Int { items.filter { $0.lastRun.map { !$0.ok } ?? false }.count }
}

/// Clickable topic heading: icon, name, and how many tools are inside. When closed it still shows
/// a red mark if a tool inside failed its last run.
struct TopicHeader: View {
    let group: TopicGroup
    let open: Bool
    let toggle: () -> Void

    var body: some View {
        Button(action: toggle) {
            HStack(spacing: 6) {
                Image(systemName: "chevron.right")
                    .font(.system(size: 9, weight: .bold))
                    .rotationEffect(.degrees(open ? 90 : 0))
                    .frame(width: 10)
                Image(systemName: Topic.symbol(group.name)).frame(width: 18)
                Text(group.name).font(.subheadline.weight(.semibold)).lineLimit(1)
                Spacer(minLength: 4)
                if !open && group.failing > 0 {
                    Image(systemName: "exclamationmark.circle.fill").foregroundStyle(.red)
                        .help("\(group.failing) failed on the last run")
                }
                Text("\(group.items.count)").font(.caption).monospacedDigit()
            }
            .foregroundStyle(.secondary)
            .padding(.vertical, 3)
            .padding(.trailing, 10)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("\(group.name), \(group.items.count) scripts")
        .accessibilityHint(open ? "Close this topic" : "Open this topic")
    }
}
