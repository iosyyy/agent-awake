import AppKit
import SwiftUI

/// The laptop with a face: eyes open while the Mac is kept awake, with a dot when an agent waits for the user, closed while it may sleep, "!" when
/// something is wrong, and struck out while agent-awake is turned off.
public enum Icon {
    public enum Look: CaseIterable, Sendable { case awake, waiting, sleep, warning, off }

    /// Drawn on a grid of 18 points.
    public static func image(_ look: Look, size: CGFloat = 18) -> NSImage {
        let image = NSImage(size: NSSize(width: size, height: size), flipped: true) { _ in
            guard let context = NSGraphicsContext.current?.cgContext else { return false }
            context.scaleBy(x: size / 18, y: size / 18)
            context.setLineCap(.round)
            context.setLineJoin(.round)
            context.beginTransparencyLayer(auxiliaryInfo: nil)  // so that .clear only cuts into the icon
            draw(look, context)
            context.endTransparencyLayer()
            return true
        }
        image.isTemplate = true  // macOS colours it for light, dark and tinted menu bars
        return image
    }

    private static func draw(_ look: Look, _ context: CGContext) {
        func box(_ x: CGFloat, _ y: CGFloat, _ width: CGFloat, _ height: CGFloat, _ radius: CGFloat) -> CGPath {
            CGPath(
                roundedRect: CGRect(x: x, y: y, width: width, height: height), cornerWidth: radius,
                cornerHeight: radius, transform: nil)
        }
        func line(_ width: CGFloat, _ path: (CGContext) -> Void) {
            context.setLineWidth(width)
            path(context)
            context.strokePath()
        }
        func slash(_ width: CGFloat) {
            line(width) {
                $0.move(to: CGPoint(x: 2.6, y: 2.2))
                $0.addLine(to: CGPoint(x: 15.4, y: 16.2))
            }
        }
        context.addPath(box(0, 13, 18, 2, 1))
        switch look {
        case .awake, .waiting, .warning:
            context.addPath(box(2, 2, 14, 10, 2.6))
            context.fillPath()
            context.setBlendMode(.clear)
            if look != .warning {
                context.addPath(box(5.25, 5, 2, 4, 1))
                context.addPath(box(10.75, 5, 2, 4, 1))
            } else {
                context.addPath(box(8.1, 4, 1.8, 3.8, 0.9))
                context.addEllipse(in: CGRect(x: 7.95, y: 8.65, width: 2.1, height: 2.1))
            }
            context.fillPath()
            if look == .waiting {
                context.addEllipse(in: CGRect(x: 12.4, y: -1, width: 6.6, height: 6.6))
                context.fillPath()
                context.setBlendMode(.normal)
                context.addEllipse(in: CGRect(x: 13.6, y: 0.1, width: 4.4, height: 4.4))
                context.fillPath()
            }
        case .sleep, .off:
            context.fillPath()
            line(1.5) { $0.addPath(box(2.75, 2.75, 12.5, 8.5, 1.9)) }
            if look == .sleep {
                line(1.3) {
                    for x in [4.9, 10.4] {
                        $0.move(to: CGPoint(x: x, y: 6.7))
                        $0.addQuadCurve(to: CGPoint(x: x + 2.7, y: 6.7), control: CGPoint(x: x + 1.35, y: 8.2))
                    }
                }
            } else {
                context.setBlendMode(.clear)
                slash(4.2)
                context.setBlendMode(.normal)
                slash(1.5)
            }
        }
    }

    /// The app's own icon: the laptop on a coloured tile.
    public static func tile(_ look: Look, size: CGFloat) -> NSImage {
        let colors: [Look: (UInt32, UInt32)] = [
            .awake: (0x3B9BFF, 0x0062D6), .waiting: (0x3B9BFF, 0x0062D6), .sleep: (0x7D88A3, 0x4D566E), .warning: (0xFF9D3D, 0xD96A00),
            .off: (0xA5A8B0, 0x74777F),
        ]
        let (top, bottom) = colors[look]!
        return NSImage(size: NSSize(width: size, height: size), flipped: false) { frame in
            let shape = NSBezierPath(roundedRect: frame, xRadius: size * 0.23, yRadius: size * 0.23)
            NSGradient(starting: NSColor(hex: top), ending: NSColor(hex: bottom))?.draw(in: shape, angle: -90)
            let inner = size * 0.62
            let icon = image(look, size: inner)
            let white = NSImage(size: icon.size, flipped: false) { frame in
                icon.draw(in: frame)
                NSColor.white.set()
                frame.fill(using: .sourceAtop)
                return true
            }
            white.draw(in: NSRect(x: (size - inner) / 2, y: (size - inner) / 2, width: inner, height: inner))
            return true
        }
    }
}

extension NSColor {
    convenience init(hex: UInt32, alpha: CGFloat = 1) {
        self.init(
            srgbRed: CGFloat(hex >> 16 & 0xFF) / 255, green: CGFloat(hex >> 8 & 0xFF) / 255,
            blue: CGFloat(hex & 0xFF) / 255, alpha: alpha)
    }
}
