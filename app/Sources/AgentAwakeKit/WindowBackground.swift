import SwiftUI

/// The background, corners and border of the setup window, which has none itself.
public struct WindowBackground: ViewModifier {
    public init() {}

    struct Fill: View {
        @Environment(\.colorScheme) private var scheme
        var body: some View { Palette(scheme).window }
    }

    @Environment(\.colorScheme) private var scheme

    public func body(content: Content) -> some View {
        let dark = scheme == .dark
        let shape = RoundedRectangle(cornerRadius: 14, style: .continuous)
        content
            .background(Fill())
            .clipShape(shape)
            .overlay(shape.strokeBorder((dark ? Color.white : .black).opacity(dark ? 0.2 : 0.18), lineWidth: 0.5))
    }
}
