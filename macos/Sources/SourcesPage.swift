import SwiftUI

struct SourcesPage: View {
    @ObservedObject var model: Monitor
    @State private var pairing = false
    @State private var removal: Source?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Button { model.chooseFile() } label: { Label("Файл JSON…", systemImage: "doc.badge.plus") }
                Button { pairing = true } label: { Label("Подключить сервер…", systemImage: "network") }
                Spacer()
                Button("Открыть демо") { model.demo() }
            }
            ScrollView {
                VStack(spacing: 0) {
                    ForEach(model.sources) { source in
                        HStack(spacing: 12) {
                            Toggle("Показывать задачи", isOn: Binding(get: { source.visible }, set: { _ in
                                model.toggle(source, \.visible)
                            })).toggleStyle(.checkbox).labelsHidden().help("Показывать задачи в списке")
                            Image(systemName: source.kind == .server ? "network" : source.kind == .json ? "doc.text" : "laptopcomputer")
                                .font(.title2).foregroundStyle(.secondary).frame(width: 26)
                            VStack(alignment: .leading, spacing: 5) {
                                Text(source.name).fontWeight(.semibold)
                                Text(source.id == "demo" ? "Встроенный пример" : source.location)
                                    .lineLimit(1).truncationMode(.middle).textSelection(.enabled).font(.caption)
                                    .foregroundStyle(.secondary).help(source.location)
                            }
                            Spacer(minLength: 4)
                            let state = model.state(source)
                            HStack(spacing: 5) {
                                Circle().fill(state == .live ? .green : state.failed ? .orange : .gray).frame(width: 7, height: 7)
                                Text(state.message)
                                if state == .live { Text("· \(model.count(source))") }
                            }.fixedSize().font(.callout).foregroundStyle(.secondary)
                            SymbolButton(source.enabled ? "Приостановить опрос" : "Возобновить опрос",
                                         source.enabled ? "pause" : "play.fill") {
                                model.toggle(source, \.enabled)
                            }
                            if source.kind != .local {
                                SymbolButton("Удалить подключение", "trash") {
                                    if source.kind == .server { removal = source }
                                    else { model.remove(source) }
                                }
                            } else { Color.clear.frame(width: 29, height: 29) }
                        }.padding(.horizontal, 12).padding(.vertical, 15)
                        if source.id != model.sources.last?.id { Divider() }
                    }
                }
                .background(Color(nsColor: .textBackgroundColor), in: RoundedRectangle(cornerRadius: 12))
            }
            Text("Галочка управляет видимостью задач. Пауза останавливает опрос источника. Подключение сервера даёт доступ только для чтения.")
                .fixedSize(horizontal: false, vertical: true).foregroundStyle(.secondary)
        }.padding(20)
        .sheet(isPresented: $pairing) { ServerSheet(model: model) }
        .alert("Отключить сервер?", isPresented: Binding(get: { removal != nil }, set: { if !$0 { removal = nil } }),
               presenting: removal) { source in
            Button("Отключить", role: .destructive) { model.remove(source) }
            Button("Отмена", role: .cancel) {}
        } message: { source in
            Text("Приложение запросит отзыв ключа чтения «\(source.name)». Задачи на сервере сохранятся.")
        }
    }
}

private struct ServerSheet: View {
    @ObservedObject var model: Monitor
    @Environment(\.dismiss) private var dismiss
    @State private var name = ""
    @State private var address = ""
    @State private var pairing: Task<Void, Never>?
    @State private var code: Service.Code?
    @State private var message = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Подключить сервер").font(.title2.bold())
            if let code {
                Text("Введите этот код в браузере и подтвердите право чтения.")
                Text(code.userCode).textSelection(.enabled).font(.system(size: 24, weight: .semibold, design: .monospaced))
                if let url = URL(string: code.verificationUri) {
                    Link(code.verificationUri, destination: url)
                }
                HStack { ProgressView().controlSize(.small); Text("Ожидание подтверждения…") }
            } else {
                TextField("Название подключения", text: $name)
                TextField("https://progress.example.org", text: $address)
                Text("Для удалённого сервера нужен HTTPS. На этом Mac можно использовать http://127.0.0.1:8000.")
                    .foregroundStyle(.secondary).font(.callout)
            }
            if !message.isEmpty { Text(message).foregroundStyle(.red) }
            HStack {
                Spacer()
                Button("Отмена") { pairing?.cancel(); dismiss() }.keyboardShortcut(.cancelAction)
                if code == nil {
                    Button("Получить код") { start() }.keyboardShortcut(.defaultAction)
                        .disabled(pairing != nil || address.isEmpty)
                }
            }
        }
        .textFieldStyle(.roundedBorder)
        .frame(width: 390).padding(24)
        .onDisappear { pairing?.cancel() }
    }

    private func start() {
        message = ""
        pairing = Task {
            defer { pairing = nil }
            do {
                let service = try Service(address.trimmingCharacters(in: .whitespacesAndNewlines))
                let result = try await service.begin()
                try Task.checkCancellation()
                code = result
                let grant = try await service.wait(result)
                try Task.checkCancellation()
                let label = name.trimmingCharacters(in: .whitespacesAndNewlines)
                try await model.connect(name: label.isEmpty ? service.url.host ?? address : String(label.prefix(64)),
                                        service: service, grant: grant)
                dismiss()
            } catch {
                code = nil
                switch error {
                case FeedError.address: message = "Проверьте адрес сервера."
                case FeedError.expired: message = "Срок действия кода истёк. Запросите новый код."
                case FeedError.credentials: message = "Не удалось записать ключ в Связку ключей."
                default: message = "Не удалось подключиться. Проверьте адрес и доступность сервера."
                }
            }
        }
    }
}

struct SettingsPage: View {
    @ObservedObject var model: Monitor
    var body: some View {
        Form {
            Section("Плавающий виджет") {
                Toggle("Поверх других окон", isOn: $model.topmost)
                Toggle("Показывать при появлении активных задач", isOn: $model.autoShow)
                Text("Через 5 секунд после завершения последней задачи автоматически открытый виджет скроется.")
                    .font(.callout).foregroundStyle(.secondary)
            }
            Section("Приложение") {
                Text("При закрытии окна The Progress Bar остаётся в строке меню. Выход из приложения не останавливает задачи.")
                Button("Выйти из приложения") { NSApp.terminate(nil) }.keyboardShortcut("q")
            }
        }.formStyle(.grouped)
    }
}
