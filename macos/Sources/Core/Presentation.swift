import Foundation

private func number(_ value: Double?, precision: Int? = nil) -> String {
    guard let value else { return "—" }
    return value.formatted(.number.locale(Locale(identifier: "en_US"))
        .precision(.fractionLength((precision ?? 0)...(precision ?? 6))))
}

private func words(_ parts: String...) -> String {
    parts.filter { !$0.isEmpty }.joined(separator: " ")
}

private struct Metric {
    let value: String
    let caption: String
    let reading: String
    let points: [Double]

    init(_ raw: Any, key: String, preset: String) throws {
        let legacy = key == "value"
        let item = raw as? Fields ?? ["value": raw]
        if !legacy { try check(Set(item.keys).isSubset(of: ["label", "value", "unit", "precision", "history"])) }
        var history = try item.history(limit: legacy ? 256 : 90)
        if let n = try item.number("value", signed: true), history.last != n { history.append(n) }
        if preset == "speed" { try check(history.allSatisfy { $0 >= 0 }) }
        let defaultName = preset == "speed" ? "Speed" : preset == "loss" ? "Loss" : legacy ? "Value" : key
        let label = try item.text("label", 40, default: defaultName)
        let unit = try item.text(legacy ? "metricUnit" : "unit", 24, default: preset == "speed" ? "MB/s" : "")
        let precision = legacy ? nil : try item.integer("precision", in: 0...6)
        value = number(history.last, precision: precision)
        caption = words(label, unit)
        reading = words(preset == "speed" && item["label"] == nil ? "" : label, value, unit)
        points = history
    }
}

struct Presentation {
    let icon, accent, timeMode, visual: String
    let headline: String?
    let percent, caption, secondary, context, note: String
    let metrics, steps: [String]
    let step: Int
    let series: [Double]

    init(_ task: Fields, metricOrder: [String]?, fraction: Double?, done: Bool) throws {
        let current = try task.number("current")
        let total = try task.number("total")
        let unit = try task.text("unit", 24)
        let detail = try task.text("note", 200)
        let amount = current == nil ? "" : words(number(current), total == nil ? "" : "/ " + number(total), unit)
        let pct = fraction.map { $0 == 1 ? "100" : String(min(99, Int($0 * 100 + 1e-6))) }
        percent = pct.map { $0 + "%" } ?? ""

        guard let names = (task["steps"] ?? [String]()) as? [String], names.count <= 32 else { throw FeedError.invalid }
        try check(names.allSatisfy { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && $0.unicodeScalars.count <= 60 })
        let pos = try task.integer("step", in: 1...32) ?? 1
        if task["step"] != nil { try check(pos <= names.count) }
        step = names.isEmpty ? 0 : done ? names.count : pos
        steps = names
        let stage = step > 0 ? names[step - 1] : ""
        let ordinal = "Этап \(step) из \(names.count)"
        let view = try task.object("view")
        try check(Set(view.keys).isSubset(of: ["icon", "accent", "time", "main", "visual", "secondary", "context"]))
        timeMode = try view.text("time", 12, default: "auto")
        try check(["auto", "eta", "elapsed", "none"].contains(timeMode))
        try check(task["preset"] == nil || task["display"] == nil)
        let preset = try task.text("preset", 12)
        let explicit = !preset.isEmpty && preset != "auto"
        var mode = preset.isEmpty ? try task.text("display", 12, default: "auto") : preset
        let legacy = try task.number("value", signed: true) != nil || !task.history(limit: 256).isEmpty
        if mode == "auto" {
            if legacy {
                let speed = try task.text("metricUnit", 24).lowercased().contains(#//(s|sec|min|h)$/#)
                mode = try task.text("label", 40).lowercased() == "loss" ? "loss" : speed ? "speed" : "metric"
            } else {
                mode = !names.isEmpty ? "steps" : current != nil && total == nil ? "count" : "progress"
            }
        }
        let style: (String, String)
        switch mode {
        case "progress": style = ("build", "blue")
        case "count" where current != nil: style = ("index", "gray")
        case "steps" where !names.isEmpty: style = ("agent", "mint")
        case "speed": style = ("download", "blue")
        case "loss": style = ("train", "violet")
        case "metric": style = ("active", "orange")
        default: throw FeedError.invalid
        }
        icon = try view.text("icon", 16, default: style.0)
        accent = try view.text("accent", 16, default: style.1)
        try check(["blue", "violet", "mint", "orange", "gray"].contains(accent))
        try check(["download", "train", "build", "agent", "index", "active", "unit", "camera", "clock", "list", "check"].contains(icon))

        var values = [
            "title": try task.text("title", 120), "current": number(current), "total": number(total),
            "unit": unit, "note": detail, "percent": pct ?? "—", "value": "—",
            "step": step == 0 ? "—" : String(step), "steps": String(names.count), "stage": stage.isEmpty ? "—" : stage
        ]
        var raw = try task.object("metrics")
        var keys = metricOrder ?? Array(raw.keys)
        try check(Set(keys) == Set(raw.keys) && keys.count == raw.count)
        for key in keys {
            try check(key.wholeMatch(of: #/[a-zA-Z][a-zA-Z0-9_-]{0,39}/#) != nil &&
                      values[key] == nil && !["auto", "none", "constructor", "prototype"].contains(key))
        }
        if legacy { raw["value"] = task; keys.append("value") }
        var preferred: String?
        if ["speed", "metric", "loss"].contains(mode) {
            let key = mode == "metric" ? keys.first ?? "" : mode
            let chosen = explicit && raw[key] != nil ? key : "value"
            try check(raw[chosen] != nil)
            preferred = chosen
        }
        var readings = [String: Metric]()
        for key in keys {
            guard let item = raw[key] else { throw FeedError.invalid }
            let metric = try Metric(item, key: key, preset: key == preferred ? mode : "")
            readings[key] = metric
            values[key] = metric.value
        }
        metrics = keys.compactMap { readings[$0]?.reading }

        let defaults = explicit || (task["view"] == nil && task["metrics"] == nil)
        let staged = defaults && mode == "steps"
        var main = try view.text("main", 40)
        var chart = try view.text("visual", 40)
        try check(["", "auto", "percent", "current", "stage"].contains(main) || readings[main] != nil)
        try check(["", "auto", "steps", "none"].contains(chart) || readings[chart] != nil)
        if main.isEmpty && defaults {
            main = mode == "count" ? "current" : pct != nil ? "percent" : staged ? "step" : preferred ?? "$status"
        }
        if main.isEmpty || main == "auto" {
            main = pct != nil ? "percent" : keys.first ?? (current != nil ? "current" : !stage.isEmpty ? "stage" : "")
        }
        if chart.isEmpty && defaults { chart = preferred ?? (staged ? "steps" : "none") }
        if chart.isEmpty || chart == "auto" { chart = keys.first ?? (stage.isEmpty ? "none" : "steps") }
        visual = chart
        series = readings[chart]?.points ?? []
        headline = main == "percent" ? (percent.isEmpty ? "—" : percent) : main == "step" ? ordinal : values[main]
        caption = main == "current" ? unit : readings[main]?.caption ?? ""
        let other: String?
        if explicit, let preferred, preferred != main { other = preferred }
        else if main != chart && readings[chart] != nil { other = chart }
        else { other = keys.first { $0 != main } }
        var extra = readings[other ?? ""]?.reading ?? ""
        var info = main != "current" && !amount.isEmpty ? amount : main != "stage" && !stage.isEmpty ? stage : detail
        if staged {
            extra = main == "stage" ? "" : stage
            info = main == "step" ? (detail.isEmpty ? amount : detail) : ordinal
        } else if explicit && preferred == nil && readings[chart] == nil { extra = "" }

        // Only expand placeholders from the original template, never the substituted text.
        func render(_ key: String, fallback: String) throws -> String {
            guard view[key] != nil else { return fallback }
            let text = try view.text(key, 160)
            var remaining = text[...]
            var result = ""
            while let open = remaining.firstIndex(of: "{") {
                let prefix = remaining[..<open]
                let tail = remaining[remaining.index(after: open)...]
                guard !prefix.contains("}"), let end = tail.firstIndex(of: "}"),
                      let value = values[String(tail[..<end])] else { throw FeedError.invalid }
                result += prefix + value
                remaining = tail[tail.index(after: end)...]
            }
            try check(!remaining.contains("}"))
            return result + remaining
        }
        secondary = try render("secondary", fallback: extra)
        context = try render("context", fallback: info)
        note = detail == secondary || detail == context ? "" : detail
    }
}
