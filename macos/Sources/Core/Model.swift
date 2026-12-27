import Foundation

struct Source: Identifiable, Codable, Equatable {
    enum Kind: String, Codable { case local, json, server }
    let id: String
    let name: String
    let kind: Kind
    let location: String
    var ownerID: String?
    var enabled = true
    var visible = true

    static let local = Source(id: "local", name: "Этот Mac", kind: .local,
        location: FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".the-progress-bar/progress.db").path)

    static func file(_ url: URL) -> Source {
        Source(id: UUID().uuidString, name: url.lastPathComponent, kind: .json, location: url.path)
    }
}

// File IDs are private to the file. Only a paired writer has a cross-source identity.
struct RunKey: Hashable {
    enum Scope: Hashable {
        case file(String)
        case local(source: String, device: String)
        case writer(server: String, owner: String, device: String)
    }
    let scope: Scope
    let run: String
}

enum Status: String {
    case running, waiting, paused, stale, failed, complete

    var finished: Bool { self == .failed || self == .complete }
    var title: String {
        switch self {
        case .running: "В работе"
        case .waiting: "Ожидание"
        case .paused: "Пауза"
        case .stale: "Нет обновлений"
        case .failed: "Ошибка"
        case .complete: "Завершено"
        }
    }
}

struct Card: Identifiable {
    let id: RunKey
    var parent: RunKey?
    let title: String
    let shortTitle: String
    let device: String
    let source: Source
    var sourceIDs: Set<String>
    let revision: Int64
    let focused: Bool
    let started: Double?
    let updated: Double?
    var status: Status
    let fraction: Double?
    let display: Presentation
    var offline = false
    var time = ""
    var overdue = false

    var primary: String { display.headline ?? status.title }
    var accent: String {
        switch status {
        case .complete: "mint"
        case .failed: "red"
        case .paused, .waiting: "orange"
        case .stale: "gray"
        case .running: overdue ? "orange" : display.accent
        }
    }
    var sortTime: Double { (status.finished ? updated ?? started : started) ?? 0 }
}

struct Reading {
    let card: Card
    let offset: Double
    let expiresAt: Double?
    let staleAt: Double?
    let elapsed: Double?
    let eta: Double?
    let etaSetAt: Double?

    func at(_ localTime: Double, offline: Bool) -> Card? {
        let now = localTime + offset
        if let expiresAt, now >= expiresAt { return nil }
        var result = card
        result.offline = offline
        if let staleAt, now >= staleAt { result.status = .stale }
        let mode = card.display.timeMode
        if mode == "none" { return result }
        if result.status == .running, mode != "elapsed", let eta {
            let left = etaSetAt.map { ceil($0 + eta - now) } ?? eta
            result.overdue = etaSetAt != nil && left <= 0
            result.time = result.overdue ? "Срок оценки истёк" : "≈ " + duration(left)
        } else if mode != "eta", result.status == .running || result.status == .complete {
            let done = result.status == .complete
            let seconds = elapsed ?? card.started.map { (done ? card.updated ?? $0 : now) - $0 }
            if let seconds { result.time = (done ? "За " : "Прошло ") + duration(seconds) }
        }
        return result
    }

    private func duration(_ seconds: Double) -> String {
        let s = Int(max(0, seconds).rounded())
        if s >= 3600 { return String(format: "%lld ч %02lld мин", s / 3600, s / 60 % 60) }
        if s >= 60 { return String(format: "%lld мин %02lld с", s / 60, s % 60) }
        return "\(s) с"
    }
}

struct Selection {
    var pinned: RunKey?
    private struct Result: Equatable {
        let status: Status
        let revision: Int64
        let timestamp: Double?
        init(_ card: Card) {
            status = card.status
            revision = card.revision
            timestamp = revision == 0 ? card.updated ?? card.started : nil
        }
    }
    private var hidden: [RunKey: Result] = [:]

    mutating func dismiss(_ card: Card) {
        guard card.status.finished else { return }
        if pinned == card.id { pinned = nil }
        if hidden.count >= 500, let oldest = hidden.keys.first { hidden[oldest] = nil }
        hidden[card.id] = Result(card)
    }

    func isVisible(_ card: Card) -> Bool { hidden[card.id] != Result(card) }
}

struct Board {
    let tasks: [Card]
    let featured: Card?

    init(copies: [Card] = [], selection: Selection = Selection()) {
        // Filter sources before merging. For equal revisions prefer the connected copy.
        var order = [RunKey]()
        var unique = [RunKey: Card]()
        for card in copies {
            guard let old = unique[card.id] else {
                order.append(card.id)
                unique[card.id] = card
                continue
            }
            var newest = card.revision > old.revision ||
                (card.revision == old.revision && old.offline && !card.offline) ? card : old
            newest.sourceIDs = old.sourceIDs.union(card.sourceIDs)
            unique[card.id] = newest
        }
        let visible = order.compactMap { unique[$0] }.filter(selection.isVisible).sorted {
            if $0.status.finished != $1.status.finished { return !$0.status.finished }
            return $0.sortTime > $1.sortTime
        }
        let ids = Set(visible.map(\.id))
        let groups = Dictionary(grouping: visible) { $0.parent.flatMap { ids.contains($0) ? $0 : nil } }
        tasks = (groups[nil] ?? []).flatMap { item -> [Card] in
            var root = item
            root.parent = nil
            return [root] + (groups[root.id] ?? [])
        }
        featured = tasks.first { $0.id == selection.pinned } ?? tasks.min {
            if $0.status.finished != $1.status.finished { return !$0.status.finished }
            if $0.offline != $1.offline { return !$0.offline }
            if $0.focused != $1.focused { return $0.focused }
            return $0.sortTime > $1.sortTime
        }
    }
}
