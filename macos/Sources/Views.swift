import SwiftUI

struct SymbolButton: View {
    let title: String
    let icon: String
    let action: () -> Void
    @State private var hovered = false

    init(_ title: String, _ symbol: String, action: @escaping () -> Void) {
        self.title = title
        self.icon = symbol
        self.action = action
    }

    var body: some View {
        Button(action: action) {
            Image(systemName: icon).font(.system(size: 14, weight: .medium))
                .frame(width: 29, height: 29)
                .background(.primary.opacity(hovered ? 0.14 : 0.055), in: Circle())
                .contentShape(Circle())
        }
        .buttonStyle(.plain)
        .onHover { hovered = $0 }
        .accessibilityLabel(title).help(title)
    }
}

struct Readout: View {
    @ObservedObject var model: Monitor
    let card: Card
    var compact = false

    var body: some View {
        let d = card.display
        let pinned = model.pinned == card.id
        VStack(alignment: .leading, spacing: compact ? 12 : 17) {
            HStack(spacing: 10) {
                Image(systemName: card.symbol)
                    .font(.system(size: 18, weight: .medium)).foregroundStyle(.white)
                    .frame(width: 38, height: 38)
                    .background(card.tint.gradient, in: RoundedRectangle(cornerRadius: 12))
                    .shadow(color: card.tint.opacity(0.25), radius: 5, y: 3)
                Text(card.title).font(.system(size: compact ? 16 : 18, weight: .semibold))
                    .lineLimit(compact ? 1 : 2).help(card.title)
                Spacer(minLength: 0)
                SymbolButton(pinned ? "Снять закрепление" : "Закрепить задачу", pinned ? "pin.fill" : "pin") {
                    model.select(pinned ? nil : card.id)
                }.foregroundStyle(pinned ? card.tint : .secondary)
                if card.status.finished {
                    SymbolButton("Скрыть результат", "xmark") { model.dismiss(card) }
                }
            }

            HStack(alignment: .lastTextBaseline, spacing: 10) {
                VStack(alignment: .leading, spacing: 1) {
                    if !d.caption.isEmpty {
                        Text(d.caption).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                    }
                    Group {
                        if card.primary.hasSuffix("%") {
                            let symbol = Text("%").font(.system(size: compact ? 30 : 35))
                            Text("\(String(card.primary.dropLast()))\(symbol)")
                        } else {
                            Text(card.primary)
                        }
                    }
                    .font(.system(size: compact ? 53 : 61, weight: .semibold, design: .rounded))
                    .monospacedDigit().lineLimit(1).minimumScaleFactor(0.36)
                    .help(card.primary)
                }
                Spacer(minLength: 0)
                if !d.secondary.isEmpty {
                    HStack(spacing: 5) {
                        if !d.series.isEmpty { Image(systemName: card.symbol) }
                        Text(d.secondary).lineLimit(1).minimumScaleFactor(0.75)
                    }
                    .font(.system(size: compact ? 15 : 17, weight: .semibold))
                    .foregroundStyle(card.tint).layoutPriority(1).help(d.secondary)
                    .frame(maxWidth: compact ? 145 : 190, alignment: .trailing)
                }
            }
            .frame(height: compact ? 63 : 76, alignment: .bottom)
            let hasVisual = d.series.count > 1 || (d.visual == "steps" && !d.steps.isEmpty)
            Chart(card: card)
                .frame(height: hasVisual ? (compact ? 65 : 94) : 7)
            HStack {
                let info = [card.primary != d.percent ? d.percent : "", d.context].filter { !$0.isEmpty }.joined(separator: " · ")
                Text(info).lineLimit(1).help(info)
                Spacer(minLength: 4)
                if card.offline {
                    Label("Нет связи", systemImage: "wifi.slash").foregroundStyle(.orange).fixedSize()
                } else if card.status != .running && card.status != .complete {
                    Text(card.status.title).foregroundStyle(card.tint).fixedSize()
                } else if !card.time.isEmpty {
                    Label(card.time, systemImage: "clock")
                        .foregroundStyle(card.overdue ? Color.orange : Color.secondary).fixedSize()
                } else if card.status == .complete { Text(card.status.title).fixedSize() }
            }
            .monospacedDigit().foregroundStyle(.secondary).font(.system(size: 13, weight: .medium))
            if !d.note.isEmpty && !compact {
                Text(d.note).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
        }
    }
}

private struct TaskRow: View {
    @ObservedObject var model: Monitor
    var card: Card
    @State private var hovering = false

    var body: some View {
        HStack(spacing: 8) {
            Button {
                model.select(card.id)
            } label: {
                HStack(spacing: 10) {
                    if card.parent != nil {
                        Image(systemName: "arrow.turn.down.right").font(.caption).foregroundStyle(.secondary)
                    }
                    Gauge(card: card, size: 31)
                    VStack(alignment: .leading, spacing: 5) {
                        HStack(spacing: 3) {
                            Text(card.title).fontWeight(.medium).lineLimit(1)
                            if model.pinned == card.id {
                                Image(systemName: "pin.fill").font(.caption2).foregroundStyle(.secondary)
                            }
                        }
                        HStack(spacing: 4) {
                            Text(card.source.kind == .local ? card.source.name : card.device)
                                .lineLimit(1).foregroundStyle(.secondary)
                            Spacer(minLength: 2)
                            Text(card.summary).lineLimit(1).foregroundStyle(card.offline ? .orange : card.tint)
                                .monospacedDigit().layoutPriority(1)
                        }.font(.caption)
                    }
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain).help("Закрепить «\(card.title)»")
            if card.status.finished {
                Button { model.dismiss(card) } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary) }
                    .buttonStyle(.plain).help("Скрыть результат").accessibilityLabel("Скрыть результат")
            }
        }
        .padding(.horizontal, 10).padding(.vertical, 9)
        .background(model.selected?.id == card.id ? card.tint.opacity(0.13) : Color.primary.opacity(hovering ? 0.06 : 0),
                    in: RoundedRectangle(cornerRadius: 11))
        .onHover { hovering = $0 }
    }
}

private struct TaskList: View {
    @ObservedObject var model: Monitor
    var body: some View {
        ScrollViewReader { reader in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 3) {
                    ForEach(model.tasks) { item in
                        TaskRow(model: model, card: item).id(item.id)
                    }
                }.padding(9)
            }
            .onChange(of: model.pinned) { _, id in if let id { reader.scrollTo(id) } }
        }
    }
}

private struct DragHandle: NSViewRepresentable {
    final class Handle: NSView {
        override func mouseDown(with event: NSEvent) { window?.performDrag(with: event) }
        override func resetCursorRects() { addCursorRect(bounds, cursor: .openHand) }
    }
    func makeNSView(context: Context) -> NSView { Handle() }
    func updateNSView(_ nsView: NSView, context: Context) {}
}

struct FloatingWidget: View {
    @ObservedObject var model: Monitor
    @State private var hovered = false

    var body: some View {
        VStack(spacing: 0) {
            ZStack {
                Capsule().fill(.secondary.opacity(0.4)).frame(width: 35, height: 4)
                HStack {
                    Button { model.toggleWidget() } label: { Image(systemName: "xmark.circle.fill") }
                        .help("Скрыть виджет").accessibilityLabel("Скрыть виджет")
                    Spacer()
                    Button { model.openWindow(.tasks) } label: { Image(systemName: "arrow.up.right.square") }
                        .help("Открыть приложение").accessibilityLabel("Открыть приложение")
                }
                .buttonStyle(.plain).foregroundStyle(.secondary).opacity(hovered ? 1 : 0)
                DragHandle().padding(.horizontal, 35).help("Перетащите виджет")
            }.frame(height: 27)
            if let card = model.selected {
                Readout(model: model, card: card, compact: true)
                Spacer(minLength: 8)
                if model.tasks.count > 1 {
                    HStack(spacing: 9) {
                        SymbolButton("Предыдущая задача", "chevron.left") { model.move(-1) }
                            .keyboardShortcut(.leftArrow, modifiers: [])
                        HStack(spacing: 7) {
                            let index = model.tasks.firstIndex { $0.id == card.id } ?? 0
                            let start = max(0, min(index - 2, model.tasks.count - 5))
                            ForEach(model.tasks.dropFirst(start).prefix(5)) { task in
                                Button { model.select(task.id) } label: {
                                    Gauge(card: task, size: 28).padding(6)
                                        .background(task.id == card.id ? task.tint.opacity(0.2) : .clear, in: Circle())
                                }
                                .buttonStyle(.plain).help(task.title).accessibilityLabel(task.title)
                            }
                        }
                        .padding(4).frame(maxWidth: .infinity)
                        .background(.primary.opacity(0.05), in: Capsule())
                        .overlay(Capsule().strokeBorder(.primary.opacity(0.1)))
                        SymbolButton("Следующая задача", "chevron.right") { model.move(1) }
                            .keyboardShortcut(.rightArrow, modifiers: [])
                    }
                } else {
                    Button { model.openWindow(.tasks) } label: {
                        Label(card.device, systemImage: "desktopcomputer").lineLimit(1)
                    }.buttonStyle(.plain).foregroundStyle(.secondary)
                }
            } else {
                Spacer()
                EmptyViewContent(model: model)
                Spacer()
            }
        }
        .padding(.horizontal, 20).padding(.bottom, 15)
        .frame(width: 374, height: 328)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 26))
        .overlay(RoundedRectangle(cornerRadius: 26).strokeBorder(.primary.opacity(0.13)))
        .onHover { hovered = $0 }
    }
}

private struct EmptyViewContent: View {
    @ObservedObject var model: Monitor
    var body: some View {
        VStack(spacing: 13) {
            Image(systemName: "chart.xyaxis.line").font(.system(size: 37, weight: .medium))
                .foregroundStyle(.blue.gradient)
            Text(model.failedCount > 0 ? "Проверьте источники" : "Ожидание задач")
                .font(.title2.weight(.semibold))
            Text("Задачи с этого Mac появятся здесь автоматически. Можно подключить файл или сервер.")
                .multilineTextAlignment(.center).foregroundStyle(.secondary)
                .frame(maxWidth: 295).fixedSize(horizontal: false, vertical: true)
            HStack {
                Button("Источники") { model.openWindow(.sources) }
                Button("Открыть демо") { model.demo() }.buttonStyle(.borderedProminent)
            }
        }.padding(12)
    }
}

struct MenuPanel: View {
    @ObservedObject var model: Monitor
    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Text("The Progress Bar").font(.headline)
                Spacer()
                if model.failedCount > 0 {
                    SymbolButton("Проблемы подключения", "exclamationmark.triangle") { model.openWindow(.sources) }
                        .foregroundStyle(.orange)
                }
                SymbolButton(model.widgetVisible ? "Скрыть виджет" : "Показать виджет", "pip") { model.toggleWidget() }
                SymbolButton("Источники", "externaldrive") { model.openWindow(.sources) }
            }.padding(.horizontal, 14).padding(.vertical, 10)
            Divider()
            if model.tasks.isEmpty { EmptyViewContent(model: model).padding(.vertical, 14) }
            else {
                TaskList(model: model).frame(height: min(358, CGFloat(model.tasks.count) * 55 + 24))
            }
            Divider()
            HStack(spacing: 10) {
                Button("Открыть приложение") { model.openWindow(.tasks) }.buttonStyle(.plain)
                Spacer()
                if model.pinned != nil {
                    Button("Открепить") { model.select(nil) }.buttonStyle(.plain)
                }
                SymbolButton("Выйти", "power") { NSApp.terminate(nil) }.keyboardShortcut("q")
            }.padding(.horizontal, 14).padding(.vertical, 9)
        }
        .frame(width: 350)
    }
}

private struct TaskDetails: View {
    @ObservedObject var model: Monitor
    var card: Card
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                Readout(model: model, card: card)
                Divider()
                HStack {
                    Label(card.source.name, systemImage: card.source.kind == .server ? "network" : "externaldrive")
                    if card.source.kind == .server { Text("·  " + card.device) }
                    Spacer()
                    if !card.offline && card.primary != card.status.title {
                        Text(card.status.title).foregroundStyle(card.tint)
                    }
                }.font(.callout).foregroundStyle(.secondary)
                let additional = card.display.metrics.filter { $0 != card.display.secondary }
                if !additional.isEmpty {
                    VStack(alignment: .leading, spacing: 7) {
                        ForEach(additional.indices, id: \.self) { i in
                            Text(additional[i]).monospacedDigit()
                        }
                    }
                }
                ForEach(card.display.steps.indices, id: \.self) { i in
                    let past = i + 1 < card.display.step || card.status == .complete
                    Label(card.display.steps[i], systemImage: past ? "checkmark.circle.fill" :
                          i + 1 == card.display.step ? "circle.inset.filled" : "circle")
                        .foregroundStyle(i + 1 <= card.display.step ? card.tint : .secondary)
                }
            }
            .textSelection(.enabled).padding(24)
        }
    }
}

struct Desktop: View {
    @ObservedObject var model: Monitor

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 14) {
                Picker("Раздел", selection: $model.page) {
                    ForEach(Monitor.Page.allCases, id: \.self) { page in
                        Label(page.rawValue, systemImage: page.symbol).tag(page)
                    }
                }.labelsHidden().pickerStyle(.segmented).fixedSize()
                Spacer()
                if model.failedCount > 0 && model.page != .sources {
                    Button { model.page = .sources } label: {
                        Label("\(model.failedCount)", systemImage: "exclamationmark.triangle.fill")
                            .foregroundStyle(.orange)
                    }.buttonStyle(.plain).help("Проверить источники")
                }
                Button { model.toggleWidget() } label: {
                    Label(model.widgetVisible ? "Скрыть виджет" : "Показать виджет", systemImage: "pip")
                }
            }.padding(.horizontal, 18).padding(.vertical, 12)
            Divider()
            switch model.page {
            case .tasks:
                if let card = model.selected {
                    HStack(spacing: 0) {
                        VStack(spacing: 0) {
                            HStack {
                                Text("Все задачи").fontWeight(.semibold)
                                Text("\(model.tasks.count)").foregroundStyle(.secondary)
                                Spacer()
                                if model.pinned != nil {
                                    Button("Автовыбор") { model.select(nil) }.buttonStyle(.link)
                                }
                            }.padding(.horizontal, 16).padding(.top, 14)
                            TaskList(model: model)
                        }.frame(width: 267).background(.thinMaterial)
                        Divider()
                        TaskDetails(model: model, card: card).background(Color(nsColor: .textBackgroundColor))
                    }
                } else { EmptyViewContent(model: model).frame(maxWidth: .infinity, maxHeight: .infinity) }
            case .sources: SourcesPage(model: model)
            case .settings: SettingsPage(model: model)
            }
        }
        .frame(minWidth: 695, minHeight: 448)
        .alert("The Progress Bar", isPresented: Binding(get: { model.notice != nil }, set: { if !$0 { model.notice = nil } })) {
            Button("Закрыть") { model.notice = nil }
        } message: { Text(model.notice ?? "") }
    }
}
