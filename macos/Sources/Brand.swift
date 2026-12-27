import AppKit

enum Brand {
    static func draw(in rect: NSRect, color: NSColor) {
        let path = NSBezierPath()
        path.lineWidth = rect.width * 0.125
        path.lineCapStyle = .round
        for index in 0..<4 {
            let x = rect.midX + (CGFloat(index) - 1.5) * 0.21875 * rect.width
            path.move(to: NSPoint(x: x - 0.09 * rect.width, y: rect.midY - 0.23 * rect.height))
            path.line(to: NSPoint(x: x + 0.09 * rect.width, y: rect.midY + 0.23 * rect.height))
        }
        color.setStroke()
        path.stroke()
    }

    static func statusIcon(fraction: Double?) -> NSImage {
        let image = NSImage(size: NSSize(width: 19, height: 19), flipped: false) { rect in
            if let fraction {
                let ring = NSBezierPath(ovalIn: rect.insetBy(dx: 2, dy: 2))
                ring.lineWidth = 2
                NSColor.black.withAlphaComponent(0.25).setStroke()
                ring.stroke()
                let fill = NSBezierPath()
                fill.lineCapStyle = .round
                fill.lineWidth = 2
                fill.appendArc(withCenter: CGPoint(x: rect.midX, y: rect.midY), radius: 7.5,
                               startAngle: 90, endAngle: 90 - 360 * fraction, clockwise: true)
                NSColor.black.setStroke()
                fill.stroke()
            } else {
                draw(in: rect, color: .black)
            }
            return true
        }
        image.isTemplate = true
        return image
    }
}
