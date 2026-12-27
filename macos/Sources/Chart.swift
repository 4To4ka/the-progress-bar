import SwiftUI

extension Card {
    var tint: Color {
        switch accent {
        case "violet": .purple
        case "orange": .orange
        case "mint": .teal
        case "gray": .gray
        case "red": .red
        default: .blue
        }
    }

    var symbol: String {
        switch status {
        case .complete: return "checkmark"
        case .failed: return "exclamationmark.triangle"
        case .paused: return "pause.fill"
        case .waiting: return "hourglass"
        case .stale: return "clock.badge.exclamationmark"
        case .running: break
        }
        switch display.icon {
        case "download": return "arrow.down.to.line"
        case "train": return "cpu"
        case "agent": return "chevron.left.forwardslash.chevron.right"
        case "index": return "folder.badge.magnifyingglass"
        case "active": return "waveform.path.ecg"
        case "unit": return "testtube.2"
        case "camera": return "camera"
        case "clock": return "clock"
        case "list": return "list.bullet"
        case "check": return "checkmark"
        default: return "shippingbox"
        }
    }

    var summary: String {
        if offline { return "Нет связи" }
        if status != .running { return status.title }
        if overdue { return time }
        return display.percent.isEmpty ? primary : display.percent
    }
}

struct Gauge: View {
    let card: Card
    var size: CGFloat = 34

    var body: some View {
        ZStack {
            Circle().stroke(card.tint.opacity(0.22), lineWidth: 2.4)
            if let fraction = card.fraction {
                Circle().trim(from: 0, to: fraction)
                    .stroke(card.tint, style: StrokeStyle(lineWidth: 2.4, lineCap: .round))
                    .rotationEffect(.degrees(-90))
            }
            Image(systemName: card.symbol).font(.system(size: size * 0.44, weight: .medium))
                .foregroundStyle(card.tint)
        }
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }
}

private struct HistoryChart: View {
    let card: Card

    var body: some View {
        Canvas { context, size in
            let samples = card.display.series
            guard samples.count > 1, let low = samples.min(), let high = samples.max() else { return }
            let width = size.width * (card.fraction ?? 1)
            var grid = Path()
            for x in stride(from: 0.0, through: size.width, by: 6) {
                grid.move(to: CGPoint(x: x, y: 1))
                grid.addLine(to: CGPoint(x: x, y: size.height))
            }
            context.stroke(grid, with: .color(.primary.opacity(0.14)), style: StrokeStyle(lineWidth: 1, dash: [1, 5]))
            let bottom = CGPoint(x: width, y: size.height)
            var path = Path()
            var last = CGPoint.zero
            for (index, sample) in samples.enumerated() {
                let level = high == low ? 0.5 : (high - sample) / (high - low)
                let point = CGPoint(x: width * CGFloat(index) / CGFloat(samples.count - 1),
                                    y: 9 + level * (size.height - 17))
                if index == 0 { path.move(to: point) }
                else {
                    let mid = (point.x + last.x) / 2
                    path.addCurve(to: point, control1: CGPoint(x: mid, y: last.y),
                                  control2: CGPoint(x: mid, y: point.y))
                }
                last = point
            }
            var fill = path
            fill.addLine(to: bottom)
            fill.addLine(to: CGPoint(x: 0, y: size.height))
            fill.closeSubpath()
            context.fill(fill, with: .linearGradient(Gradient(colors: [card.tint.opacity(0.55), card.tint.opacity(0.03)]),
                         startPoint: .zero, endPoint: CGPoint(x: 0, y: size.height)))
            context.stroke(path, with: .color(card.tint), style: StrokeStyle(lineWidth: 2.4, lineCap: .round, lineJoin: .round))
            var cursor = Path()
            cursor.move(to: last)
            cursor.addLine(to: bottom)
            context.stroke(cursor, with: .color(card.tint.opacity(0.8)), lineWidth: 1.5)
            for radius: CGFloat in [9, 4.5] {
                let rect = CGRect(x: last.x - radius, y: last.y - radius, width: radius * 2, height: radius * 2)
                context.fill(Path(ellipseIn: rect), with: .color(card.tint.opacity(radius == 9 ? 0.24 : 1)))
            }
        }
        .accessibilityLabel("График \(card.display.visual), измерений \(card.display.series.count)")
    }
}

struct ProgressTrack: View {
    let card: Card
    var height: CGFloat = 7
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        GeometryReader { area in
            ZStack(alignment: .leading) {
                Capsule().fill(.primary.opacity(0.12))
                if let fraction = card.fraction {
                    Capsule().fill(card.tint.gradient).frame(width: area.size.width * fraction)
                } else if card.status == .running && !card.offline {
                    TimelineView(.animation(minimumInterval: 1 / 30, paused: reduceMotion)) { tick in
                        let progress = reduceMotion ? 0.5 : 0.5 + cos(tick.date.timeIntervalSince1970 * 2.5) * 0.5
                        Capsule().fill(card.tint.gradient).frame(width: area.size.width * 0.22)
                            .offset(x: area.size.width * 0.78 * progress)
                    }
                }
            }
        }
        .frame(height: height)
        .accessibilityLabel("Прогресс")
        .accessibilityValue(card.display.percent.isEmpty ? "Неизвестен" : card.display.percent)
    }
}

struct Chart: View {
    let card: Card

    var body: some View {
        VStack(spacing: 0) {
            if card.display.series.count > 1 {
                HistoryChart(card: card)
            } else if card.display.visual == "steps" && !card.display.steps.isEmpty {
                HStack(spacing: 3) {
                    ForEach(card.display.steps.indices, id: \.self) { i in
                        let completed = i + 1 < card.display.step || card.status == .complete
                        Capsule().fill(card.tint.opacity(completed ? 1 : i + 1 == card.display.step ? 0.55 : 0.14))
                            .frame(height: 10).help(card.display.steps[i])
                    }
                }
                .frame(maxHeight: .infinity)
                .accessibilityLabel("Этап \(card.display.step) из \(card.display.steps.count)")
            }
            ProgressTrack(card: card)
        }
    }
}
