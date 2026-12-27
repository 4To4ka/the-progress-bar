import AppKit
import SwiftUI

@MainActor
final class Monitor: ObservableObject {
    enum Page: String, CaseIterable {
        case tasks = "Задачи", sources = "Источники", settings = "Настройки"
        var symbol: String {
            switch self {
            case .tasks: "list.bullet"
            case .sources: "externaldrive.connected.to.line.below"
            case .settings: "gearshape"
            }
        }
    }

    @Published private(set) var sources: [Source]
    @Published private(set) var board = Board()
    @Published var page: Page = .tasks
    @Published var notice: String?
    @Published var topmost: Bool {
        didSet { defaults.set(topmost, forKey: "topmost"); onRefresh() }
    }
    @Published var autoShow: Bool {
        didSet { defaults.set(autoShow, forKey: "autoShow"); onRefresh() }
    }
    private let defaults: UserDefaults
    private var feeds = [String: Feed]()
    private var workers = [String: Task<Void, Never>]()
    private var timer: Task<Void, Never>?
    private var selection = Selection()
    var onRefresh: () -> Void = {}
    var openWindow: (Page) -> Void = { _ in }
    var toggleWidget: () -> Void = {}
    @Published var widgetVisible = false

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        topmost = defaults.object(forKey: "topmost") as? Bool ?? true
        autoShow = defaults.bool(forKey: "autoShow")
        let saved = defaults.data(forKey: "sources").flatMap { try? JSONDecoder().decode([Source].self, from: $0) }
        sources = saved ?? [.local]
    }

    var tasks: [Card] { board.tasks }
    var selected: Card? { board.featured }
    var activeCount: Int { tasks.filter { !$0.status.finished }.count }
    var pinned: RunKey? { selection.pinned }
    var failedCount: Int { sources.filter { state($0).failed }.count }

    func state(_ source: Source) -> Feed.State {
        source.enabled ? feeds[source.id]?.state ?? .connecting : .paused
    }

    func count(_ source: Source) -> Int {
        feeds[source.id]?.cards(now: Date().timeIntervalSince1970).count ?? 0
    }

    func start() {
        for source in sources where source.enabled { poll(source) }
        timer = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(1))
                self?.refresh()
            }
        }
    }

    func stop() {
        timer?.cancel()
        for worker in workers.values { worker.cancel() }
        workers.removeAll()
    }

    private func poll(_ source: Source) {
        workers[source.id]?.cancel()
        workers[source.id] = Task { [weak self] in
            let token = source.kind == .server ? await Task.detached { Keychain.load(source) }.value : nil
            var feed = Feed()
            while !Task.isCancelled {
                feed = await feed.refreshed(source, token: token)
                guard !Task.isCancelled, self != nil else { return }
                self?.feeds[source.id] = feed
                self?.refresh()
                if feed.state == .denied || feed.state == .locked { return }
                try? await Task.sleep(for: .seconds(source.kind == .server ? 3 : 1))
            }
        }
    }

    private func refresh() {
        let now = Date().timeIntervalSince1970
        let copies = sources.filter { $0.visible && $0.enabled }.flatMap { feeds[$0.id]?.cards(now: now) ?? [] }
        board = Board(copies: copies, selection: selection)
        onRefresh()
    }

    func select(_ id: RunKey?) {
        selection.pinned = id
        refresh()
    }

    func move(_ step: Int) {
        guard let index = tasks.firstIndex(where: { $0.id == selected?.id }) else { return }
        select(tasks[(index + step + tasks.count) % tasks.count].id)
    }

    func dismiss(_ card: Card) {
        selection.dismiss(card)
        refresh()
    }

    private func save() {
        defaults.set(try? JSONEncoder().encode(sources.filter { $0.id != "demo" }), forKey: "sources")
        refresh()
    }

    func toggle(_ source: Source, _ key: WritableKeyPath<Source, Bool>) {
        guard let index = sources.firstIndex(where: { $0.id == source.id }) else { return }
        sources[index][keyPath: key].toggle()
        if key == \.enabled {
            workers.removeValue(forKey: source.id)?.cancel()
            feeds[source.id] = nil
            if sources[index].enabled { poll(sources[index]) }
        }
        save()
    }

    func add(_ source: Source) {
        if let match = sources.first(where: { $0.kind == source.kind && $0.location == source.location && source.kind != .server }) {
            if !match.visible { toggle(match, \.visible) }
            if !match.enabled { toggle(match, \.enabled) }
        } else {
            sources.append(source)
            poll(source)
            save()
        }
    }

    func demo() {
        guard let url = Bundle.main.url(forResource: "demo", withExtension: "json") else {
            notice = "Пример доступен в собранном приложении."
            return
        }
        add(Source(id: "demo", name: "Демо", kind: .json, location: url.path))
        page = .tasks
    }

    func chooseFile() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.json]
        panel.showsHiddenFiles = true
        panel.allowsMultipleSelection = true
        panel.prompt = "Подключить"
        if panel.runModal() == .OK {
            for url in panel.urls { add(.file(url)) }
        }
    }

    func connect(name: String, service: Service, grant: Service.Grant) async throws {
        let source = Source(id: UUID().uuidString, name: name, kind: .server,
                            location: service.url.absoluteString, ownerID: grant.ownerId)
        do {
            try await Task.detached { try Keychain.save(grant.token, for: source) }.value
        } catch {
            _ = await service.revoke(grant.token)
            throw error
        }
        add(source)
    }

    func remove(_ source: Source) {
        guard source.kind != .local else { return }
        workers.removeValue(forKey: source.id)?.cancel()
        feeds[source.id] = nil
        sources.removeAll { $0.id == source.id }
        save()
        guard source.kind == .server else { return }
        Task {
            let removed = await Task.detached {
                let key = Keychain.load(source)
                let deleted = Keychain.delete(source)
                guard let key, let service = try? Service(source.location) else { return false }
                let revoked = await service.revoke(key)
                return deleted && revoked
            }.value
            if !removed {
                notice = "Проверьте отзыв ключа «\(source.name)» на странице /devices сервера и его удаление в Связке ключей."
            }
        }
    }

    #if DEBUG
    func preview(_ feed: Feed, source: Source) {
        sources = [source]
        feeds = [source.id: feed]
        refresh()
    }
    #endif
}
