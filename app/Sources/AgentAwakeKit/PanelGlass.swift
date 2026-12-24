import AppKit
import SwiftUI

/// The look of the panel: the system's own glass from macOS 26 on, and the blur of its menus before that.
public struct PanelGlass: ViewModifier {
    public enum Kind: Sendable { case best, blur, plain }  // plain: for pictures, which cannot hold what is behind

    /// Room around the panel for its shadow. Above there is only as much as up to the menu bar.
    public static let margins = EdgeInsets(top: 5, leading: 28, bottom: 40, trailing: 28)
    static let corner: CGFloat = 28

    private let kind: Kind
    @Environment(\.colorScheme) private var scheme

    public init(_ kind: Kind = .best) { self.kind = kind }

    private var shape: RoundedRectangle { RoundedRectangle(cornerRadius: Self.corner, style: .continuous) }

    public func body(content: Content) -> some View {
        #if compiler(>=6.2)  // the first one that knows glass
            if #available(macOS 26, *), kind == .best {
                content.clipShape(shape).glassEffect(.regular, in: shape).background(shadow)
            } else {
                blurred(content)
            }
        #else
            blurred(content)
        #endif
    }

    private func blurred(_ content: Content) -> some View {
        let dark = scheme == .dark
        return content.clipShape(shape)
            .background {
                if kind == .plain { shape.fill(Color(hex: dark ? 0x30323C : 0xE6E9F0)) } else { Blur() }
            }
            .overlay(shape.strokeBorder(.white.opacity(dark ? 0.16 : 0.7), lineWidth: 1).allowsHitTesting(false))
            .background { if kind != .plain { shadow } }
    }

    /// Only around the panel: under the glass it would show through.
    private var shadow: some View {
        shape.fill(.black.opacity(0.3)).blur(radius: 14).offset(y: 8)
            .mask {
                Rectangle().padding(-40).overlay(shape.blendMode(.destinationOut)).compositingGroup()
            }
            .allowsHitTesting(false)
    }

    private struct Blur: NSViewRepresentable {
        func makeNSView(context: Context) -> NSVisualEffectView {
            let view = NSVisualEffectView()
            (view.material, view.blendingMode, view.state) = (.popover, .behindWindow, .active)
            let corner = PanelGlass.corner
            let side = 2 * corner + 1
            let mask = NSImage(size: NSSize(width: side, height: side), flipped: false) {
                NSBezierPath(roundedRect: $0, xRadius: corner, yRadius: corner).fill()
                return true
            }
            mask.capInsets = NSEdgeInsets(top: corner, left: corner, bottom: corner, right: corner)
            mask.resizingMode = .stretch
            view.maskImage = mask  // the blur ignores the shape of the view it is in
            return view
        }

        func updateNSView(_ view: NSVisualEffectView, context: Context) {}
    }
}
