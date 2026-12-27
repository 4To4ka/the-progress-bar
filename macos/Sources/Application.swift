import SwiftUI

private final class WidgetPanel: NSPanel {
    override var canBecomeKey: Bool { true }
}

@main
@MainActor
final class Application: NSObject, NSApplicationDelegate {
    private let model = Monitor()
    private let popover = NSPopover()
    private var statusItem: NSStatusItem!
    private var desktop: NSWindow!
    private var widget: NSPanel!
    private var autoOpened = false
    private var hadActiveTasks = false
    private var pendingHide: Task<Void, Never>?
    private var lastFraction: Double?

    static func main() {
        let app = NSApplication.shared
        let delegate = Application()
        app.delegate = delegate
        app.setActivationPolicy(.accessory)
        withExtendedLifetime(delegate) { app.run() }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        setUpMenu()
        let controller = NSHostingController(rootView: Desktop(model: model))
        controller.sizingOptions = [.minSize]
        desktop = NSWindow(contentViewController: controller)
        desktop.title = "The Progress Bar"
        desktop.styleMask = [.titled, .closable, .miniaturizable, .resizable]
        desktop.isReleasedWhenClosed = false
        desktop.setContentSize(NSSize(width: 766, height: 508))
        desktop.center()
        desktop.setFrameAutosaveName("ProgressDesktop")

        let frame = NSRect(x: 0, y: 0, width: 374, height: 328)
        widget = WidgetPanel(contentRect: frame, styleMask: [.borderless, .nonactivatingPanel],
                             backing: .buffered, defer: false)
        widget.contentView = NSHostingView(rootView: FloatingWidget(model: model))
        widget.isOpaque = false
        widget.backgroundColor = .clear
        widget.hasShadow = true
        widget.hidesOnDeactivate = false
        widget.isMovableByWindowBackground = true
        widget.isReleasedWhenClosed = false
        widget.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        if let area = NSScreen.main?.visibleFrame {
            widget.setFrameTopLeftPoint(NSPoint(x: area.maxX - frame.width - 22, y: area.maxY - 22))
        }
        widget.setFrameAutosaveName("ProgressWidget")

        model.toggleWidget = { [weak self] in self?.toggleWidget() }
        model.openWindow = { [weak self] page in self?.open(page) }
        model.onRefresh = { [weak self] in self?.updateStatus() }
        model.start()
        let args = CommandLine.arguments
        if let index = args.firstIndex(of: "--file"), index + 1 < args.count {
            model.add(.file(URL(fileURLWithPath: args[index + 1]).standardizedFileURL))
        }
        if args.contains("--demo") { model.demo() }
        updateStatus()
        open(.tasks)
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        open(.tasks)
        return true
    }

    func applicationWillTerminate(_ notification: Notification) { model.stop() }

    private func setUpMenu() {
        let menu = NSMenu()
        let app = NSMenu()
        app.addItem(withTitle: "Выйти из The Progress Bar", action: #selector(NSApp.terminate(_:)), keyEquivalent: "q")
        menu.addItem(withTitle: "", action: nil, keyEquivalent: "").submenu = app
        let edit = NSMenu(title: "Правка")
        for (label, selector, shortcut) in [("Вырезать", "cut:", "x"), ("Скопировать", "copy:", "c"),
                                            ("Вставить", "paste:", "v"), ("Выбрать всё", "selectAll:", "a")] {
            edit.addItem(withTitle: label, action: NSSelectorFromString(selector), keyEquivalent: shortcut)
        }
        menu.addItem(withTitle: "", action: nil, keyEquivalent: "").submenu = edit
        let window = NSMenu(title: "Окно")
        window.addItem(withTitle: "Закрыть", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        menu.addItem(withTitle: "", action: nil, keyEquivalent: "").submenu = window
        NSApp.mainMenu = menu

        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let button = statusItem.button {
            button.image = Brand.statusIcon(fraction: nil)
            button.imagePosition = .imageLeading
            button.font = .monospacedDigitSystemFont(ofSize: 12, weight: .medium)
            button.target = self
            button.action = #selector(toggleMenu)
        }
        popover.behavior = .transient
        popover.contentViewController = NSHostingController(rootView: MenuPanel(model: model))
    }

    @objc private func toggleMenu() {
        if popover.isShown { popover.performClose(nil); return }
        // The button is shorter than its status window on displays with a camera housing.
        guard let anchor = statusItem.button?.window?.contentView,
              let content = popover.contentViewController?.view else { return }
        // Resolve SwiftUI's size before AppKit positions the arrow, including on first open.
        content.layoutSubtreeIfNeeded()
        let size = content.fittingSize
        content.setFrameSize(size)
        popover.contentSize = size
        popover.show(relativeTo: anchor.bounds, of: anchor, preferredEdge: anchor.isFlipped ? .maxY : .minY)
    }

    private func open(_ page: Monitor.Page) {
        popover.performClose(nil)
        model.page = page
        NSApp.activate(ignoringOtherApps: true)
        desktop.makeKeyAndOrderFront(nil)
    }

    private func toggleWidget() {
        popover.performClose(nil)
        autoOpened = false
        pendingHide?.cancel()
        if widget.isVisible { widget.orderOut(nil) } else { widget.orderFrontRegardless() }
        model.widgetVisible = widget.isVisible
    }

    private func updateStatus() {
        let selected = model.selected
        let pinned = selected?.id == model.pinned ? selected : nil
        let count = model.activeCount
        if let button = statusItem.button {
            let value = pinned.map { $0.offline ? "!" : $0.display.percent.isEmpty ? String($0.primary.prefix(8)) : $0.display.percent }
            button.title = " " + (value ?? String(count))
            button.toolTip = selected.map { "\($0.title) · \($0.summary)" } ?? "The Progress Bar"
            button.setAccessibilityLabel("The Progress Bar, активных задач \(count)")
            if lastFraction != pinned?.fraction {
                lastFraction = pinned?.fraction
                button.image = Brand.statusIcon(fraction: lastFraction)
            }
        }
        widget.level = model.topmost ? .floating : .normal
        let active = count > 0
        defer { hadActiveTasks = active }
        guard model.autoShow else { pendingHide?.cancel(); autoOpened = false; return }
        if active && !hadActiveTasks {
            pendingHide?.cancel()
            if !widget.isVisible {
                widget.orderFrontRegardless()
                model.widgetVisible = true
                autoOpened = true
            }
        } else if !active && hadActiveTasks && autoOpened {
            pendingHide = Task { [weak self] in
                try? await Task.sleep(for: .seconds(5))
                guard !Task.isCancelled, let self, autoOpened else { return }
                widget.orderOut(nil)
                model.widgetVisible = false
                autoOpened = false
            }
        }
    }
}
