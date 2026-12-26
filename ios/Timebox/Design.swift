import SwiftUI

extension Font {
    static func timeboxBody(_ size: CGFloat = 16, weight: Weight = .regular) -> Font {
        .custom("Inter-Regular", size: size, relativeTo: .body).weight(weight)
    }

    static func heading(_ size: CGFloat = 28, weight: Weight = .light) -> Font {
        .custom("Manrope-ExtraLight", size: size, relativeTo: .title).weight(weight)
    }
}

extension Color {
    private static func adaptive(_ light: UInt32, _ dark: UInt32, alpha: CGFloat = 1, darkAlpha: CGFloat = 1) -> Color {
        Color(uiColor: UIColor { traits in
            let value = traits.userInterfaceStyle == .dark ? dark : light
            return UIColor(red: CGFloat(value >> 16) / 255,
                           green: CGFloat(value >> 8 & 255) / 255,
                           blue: CGFloat(value & 255) / 255, alpha: traits.userInterfaceStyle == .dark ? darkAlpha : alpha)
        })
    }

    static let paper = adaptive(0xf9f9f9, 0x0c0a09)
    static let ink = adaptive(0x2d3435, 0xf5f5f4)
    static let muted = adaptive(0x5a6061, 0xa8a29e)
    static let field = adaptive(0xffffff, 0x1c1917)
    static let raised = adaptive(0xffffff, 0x292524)
    static let card = adaptive(0xf2f4f4, 0x1c1917)
    static let highest = adaptive(0xdde4e5, 0x57534e)
    static let goalProgress = adaptive(0x0d6b63, 0x369e91)
    static let goalTrack = adaptive(0xdde4e5, 0x35312e)
    static let highSurface = adaptive(0xe4e9ea, 0x44403c)
    static let outline = adaptive(0x757c7d, 0x78716c)
    static let outlineVariant = adaptive(0xadb3b4, 0x44403c)
    static let hairline = adaptive(0xadb3b4, 0x44403c, alpha: 0.35, darkAlpha: 0.9)
    static let selected = adaptive(0xe2e2e5, 0x454649)
    static let onSelected = adaptive(0x454749, 0xe2e2e5)
    static let disabledContainer = adaptive(0xe1e4e5, 0x34302e)
    static let disabledContent = adaptive(0x5a6061, 0xa8a29e)
    static let warningInk = adaptive(0x8a5300, 0xf0b86b)
    static let warningSurface = adaptive(0xfbefd9, 0x33240f)
    static let planned = adaptive(0x1967d2, 0x8ab4f8)
    static let projectInk = planned
    static let actual = adaptive(0x0d6b63, 0x7dd3c8)
    static let onAccent = adaptive(0xf7f7fa, 0x0a1f3d)
    static let onActual = adaptive(0xf7f7fa, 0x00201d)
    static let planBorder = adaptive(0xc5d9f7, 0x2a3f55)
    static let actualBorder = adaptive(0xb5ded6, 0x1e3d38)
    static let planTint = adaptive(0xe9f1fd, 0x14213a)
    static let actualTint = adaptive(0xdef1ee, 0x0f2724)
    static let planRaised = adaptive(0xe2edfc, 0x1b2c4b)
    static let actualRaised = adaptive(0xcbe8e3, 0x143430)
    static let planSurface = adaptive(0xf5f9ff, 0x0f141c)
    static let actualSurface = adaptive(0xf2faf9, 0x0c1211)
    static let grid = adaptive(0xdadce0, 0x44403c)
    static let gridSoft = adaptive(0xe8eaed, 0x292524)
    static let timelineLabel = adaptive(0x5f6368, 0xa8a29e)
    static let nowLine = adaptive(0x9f403d, 0xf2a09a)
    static let error = adaptive(0x9f403d, 0xf2a09a)
    static let groove = adaptive(0x322814, 0x000000, alpha: 0.06, darkAlpha: 0.3)
    static let grooveRule = adaptive(0x322814, 0xfffaf0, alpha: 0.45, darkAlpha: 0.3)
}

struct TimeboxPrimaryButton: ButtonStyle {
    var height: CGFloat = 48
    var fullWidth = false
    var accent: Color = .planned
    var onAccent: Color = .onAccent
    @Environment(\.isEnabled) private var enabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.timeboxBody(14, weight: .medium))
            .foregroundStyle(enabled ? onAccent : .disabledContent)
            .padding(.horizontal, 24).padding(.vertical, 8)
            .frame(maxWidth: fullWidth ? .infinity : nil, minHeight: height)
            .background(enabled ? accent : .disabledContainer, in: Capsule())
            .opacity(configuration.isPressed ? 0.75 : 1)
            .contentShape(Capsule())
    }
}

struct TimeboxTopBar<Actions: View>: View {
    let title: String
    let actions: Actions

    init(_ title: String, @ViewBuilder actions: () -> Actions) {
        self.title = title
        self.actions = actions()
    }

    var body: some View {
        HStack(spacing: 12) {
            Text(title).font(.heading(27, weight: .ultraLight)).tracking(-1.2)
                .foregroundStyle(Color.ink).minimumScaleFactor(0.75)
                .accessibilityAddTraits(.isHeader).accessibilityIdentifier("timebox.title")
            Spacer(minLength: 0)
            HStack(spacing: 4) { NotificationBell(); actions }
                .font(.timeboxBody(13.5, weight: .medium)).tint(.planned)
        }
        .padding(.horizontal, 16).padding(.top, 14).padding(.bottom, 10)
        .background(Color.paper)
    }
}

/// Use the same silhouettes for shortcuts and their matching directory rows.
struct TimeboxIcon: View {
    let destination: Destination
    let size: CGFloat

    init(_ destination: Destination, size: CGFloat = 24) {
        self.destination = destination
        self.size = size
    }

    var body: some View {
        Group {
            switch destination {
            case .day, .calendar, .habits, .battlePlan, .trends, .appActivity, .types, .history, .conversation, .goals, .recurring:
                marks.stroke(style: StrokeStyle(lineWidth: 2, lineJoin: .miter))
                    .frame(width: 24, height: 24).scaleEffect(size / 24)
            default:
                Image(systemName: destination.icon)
                    .font(.system(size: size * 0.84, weight: .medium))
            }
        }
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }

    private var marks: Path {
        Path { path in
            func line(_ points: (CGFloat, CGFloat)...) {
                path.addLines(points.map { CGPoint(x: $0.0, y: $0.1) })
            }
            switch destination {
            case .day, .calendar:
                path.addRoundedRect(in: CGRect(x: 3, y: 4, width: 18, height: 18), cornerSize: CGSize(width: 1, height: 1))
                line((7, 1), (7, 4))
                line((17, 1), (17, 4))
                line((3, 9), (21, 9))
                if destination == .calendar {
                    for y: CGFloat in [13, 17] {
                        for x: CGFloat in [7, 11, 15] { line((x, y), (x+2, y)) }
                    }
                }
            case .battlePlan:
                for y: CGFloat in [8, 16] {
                    line((2, y-1), (4.4, y+1.4), (9, y-3.2))
                    line((12, y), (22, y))
                }
            case .habits:
                line((1, 13), (6.5, 18.5))
                line((6.5, 13), (12, 18.5), (23, 7.5))
                line((10.5, 12.5), (17.5, 5.5))
            case .trends:
                line((2, 18), (9, 11), (13, 15), (22, 5))
            case .appActivity:
                path.addRoundedRect(in: CGRect(x: 5, y: 2, width: 14, height: 20), cornerSize: CGSize(width: 3, height: 3))
                line((9, 13), (9, 10))
                line((12, 13), (12, 6))
                line((15, 13), (15, 8))
                line((10, 18), (14, 18))
            case .conversation:
                line((3, 21), (3, 4), (21, 4), (21, 17), (7, 17), (3, 21))
            case .recurring:
                line((5, 11), (5, 6), (19, 6))
                line((15, 2), (19, 6), (15, 10))
                line((19, 13), (19, 18), (5, 18))
                line((9, 14), (5, 18), (9, 22))
            case .goals:
                line((5, 21), (5, 4), (12, 4), (13, 6), (19, 6), (19, 15), (12, 15), (11, 13), (5, 13))
            case .types:
                line((7.5, 10), (12, 2.5), (16.5, 10), (7.5, 10))
                path.addRect(CGRect(x: 3, y: 14, width: 7, height: 7))
                path.addEllipse(in: CGRect(x: 14, y: 14, width: 7, height: 7))
            case .history:
                path.addRect(CGRect(x: 2, y: 4, width: 20, height: 16))
                for y: CGFloat in [8, 12, 16] { line((5, y), (10, y)) }
                line((12, 12), (15, 15), (20, 10))
            default: break
            }
        }
    }
}

enum Appearance: String, CaseIterable {
    case system = "System", light = "Light", dark = "Dark"

    var scheme: ColorScheme? {
        switch self {
        case .system: nil
        case .light: .light
        case .dark: .dark
        }
    }
}
