import AppKit

@main
struct Icon {
    static func main() throws {
        let directory = URL(fileURLWithPath: CommandLine.arguments[1])
        for base in [16, 32, 128, 256, 512] {
            for scale in [1, 2] {
                let pixels = base * scale
                let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels,
                    bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                    colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
                NSGraphicsContext.saveGraphicsState()
                NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
                let size = CGFloat(pixels)
                let tile = NSRect(x: size * 0.1, y: size * 0.1, width: size * 0.8, height: size * 0.8)
                let path = NSBezierPath(roundedRect: tile, xRadius: size * 0.19, yRadius: size * 0.19)
                NSGradient(colors: [NSColor(srgbRed: 0.11, green: 0.27, blue: 0.87, alpha: 1),
                                    NSColor(srgbRed: 0.23, green: 0.74, blue: 1, alpha: 1)])!.draw(in: path, angle: 76)
                Brand.draw(in: tile.insetBy(dx: size * 0.096, dy: size * 0.096), color: .white)
                NSGraphicsContext.restoreGraphicsState()
                let suffix = scale == 1 ? "" : "@2x"
                let file = directory.appendingPathComponent("icon_\(base)x\(base)\(suffix).png")
                try bitmap.representation(using: .png, properties: [:])!.write(to: file)
            }
        }
    }
}
