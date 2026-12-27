import SwiftUI

@main
@MainActor
struct Render {
    // Export only image data and standard colour information. AppKit can otherwise
    // include an EXIF block and the machine's display profile in a PNG.
    static func previewPNG(_ bitmap: NSBitmapImageRep) -> Data {
        let rgb = bitmap.converting(to: .sRGB, renderingIntent: .default)!
        let png = rgb.representation(using: .png, properties: [:])!
        var result = Data(png.prefix(8))
        var offset = 8
        while offset < png.count {
            let size = png[offset..<(offset + 4)].reduce(0) { ($0 << 8) | Int($1) }
            let type = String(decoding: png[(offset + 4)..<(offset + 8)], as: UTF8.self)
            let end = offset + size + 12
            if ["IHDR", "PLTE", "sRGB", "gAMA", "cHRM", "tRNS", "IDAT", "IEND"].contains(type) {
                result.append(png[offset..<end])
            }
            offset = end
        }
        return result
    }

    static func main() throws {
        _ = NSApplication.shared
        let suite = "TheProgressBar.preview.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let model = Monitor(defaults: defaults)
        let url = URL(fileURLWithPath: "windows/tests/desktop.json")
        // Never start the live monitor or pass a local path to the rendered views.
        let source = Source(id: "demo", name: "Демо", kind: .json, location: "demo.json")
        let demo = try Snapshot.parse(Data(contentsOf: url), source: source, now: Date().timeIntervalSince1970)
        let feed = Feed(snapshot: demo, state: .live)
        for theme in ["light", "dark"] {
            let appearance = NSAppearance(named: theme == "dark" ? .darkAqua : .aqua)
            NSApp.appearance = appearance
            func capture(_ name: String, _ view: some View, width: CGFloat, height: CGFloat) throws {
                let frame = CGRect(x: 0, y: 0, width: width, height: height)
                let window = NSWindow(contentRect: frame, styleMask: .borderless, backing: .buffered, defer: false)
                window.appearance = appearance
                window.isReleasedWhenClosed = false
                let content = view.frame(width: width, height: height).background(Color(nsColor: .windowBackgroundColor))
                let host = NSHostingView(rootView: content)
                host.frame = frame
                window.contentView = host
                host.layoutSubtreeIfNeeded()
                window.displayIfNeeded()
                let rep = host.bitmapImageRepForCachingDisplay(in: frame)!
                host.cacheDisplay(in: frame, to: rep)
                let png = previewPNG(rep)
                precondition(png.count > 4000, "Empty \(name) render")
                try png.write(to: URL(fileURLWithPath: ".build/mac-preview/\(name)-\(theme).png"))
                window.close()
            }
            model.page = .tasks
            model.select(nil)
            model.preview(Feed(state: .waiting), source: source)
            try capture("empty", Desktop(model: model), width: 766, height: 508)
            model.preview(feed, source: source)
            try capture("widget", FloatingWidget(model: model), width: 374, height: 328)
            try capture("menu", MenuPanel(model: model), width: 350, height: 342)
            model.move(1)
            precondition(model.selected?.display.percent == "45%")
            try capture("menu-pinned", MenuPanel(model: model), width: 350, height: 342)
            model.move(1)
            precondition(model.selected?.display.percent == "56%")
            try capture("tasks", Desktop(model: model), width: 766, height: 528)
            try capture("steps", FloatingWidget(model: model), width: 374, height: 328)
            model.page = .sources
            try capture("sources", Desktop(model: model), width: 695, height: 448)
            model.page = .settings
            try capture("settings", Desktop(model: model), width: 695, height: 448)
        }
        print("Rendered both appearances in .build/mac-preview/")
    }
}
