#if TIMEBOX_DEV
import SwiftUI
import TimeboxCore

private extension SampleBlock.Lane {
    var accent: Color { self == .planned ? .planned : .actual }
    var tint: Color { self == .planned ? .planTint : .actualTint }
    var surface: Color { self == .planned ? .planSurface : .actualSurface }
    var border: Color { self == .planned ? .planBorder : .actualBorder }
}

struct DayTimeline: View {
    let blocks: [SampleBlock]
    let day: Date
    @Binding var scale: Double
    @Binding var topHour: CGFloat
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.accessibilityVoiceOverEnabled) private var voiceOver
    @ScaledMetric(relativeTo: .body) private var lineHeight: CGFloat = 15
    @State private var detail: SampleBlock?
    @State private var position = ScrollPosition(edge: .top)
    @State private var scrollY: CGFloat = 0
    @State private var pinch: (scale: Double, hour: CGFloat, viewportY: CGFloat)?
    private let axis = DayAxis(clock: SampleDay.clock)
    private let gutter: CGFloat = 44
    private let gap: CGFloat = 6
    private var hour: CGFloat { DayViewport.defaultHour * DayViewport.zoom(scale) }

    var body: some View {
        VStack(spacing: 0) {
            if typeSize.isAccessibilitySize || voiceOver {
                accessibleList
            } else {
                HStack(spacing: gap) {
                    Color.clear.frame(width: gutter, height: 1)
                    laneHeader(.planned)
                    laneHeader(.actual)
                }
                .padding(.horizontal, 12).frame(minHeight: 44)
                timeline
            }
        }
        .sheet(item: $detail) { block in
            let interval = DateInterval(start: axis.gridTime(block.start, on: day), end: axis.gridTime(block.end, on: day))
            NavigationStack {
                Form {
                    BlockTimeSummary(axis: axis, interval: interval, actual: block.lane == .actual)
                        .listRowBackground(block.lane.tint)
                    LabeledContent("Task Type", value: block.type)
                }
                .font(.timeboxBody(14))
                .scrollContentBackground(.hidden).background(Color.paper)
                .navigationTitle(block.name)
                .navigationBarTitleDisplayMode(.inline)
                .toolbar { Button("Done") { detail = nil } }
            }
            .presentationDetents(typeSize.isAccessibilitySize ? [.large] : [.medium, .large])
            .presentationDragIndicator(.visible)
        }
    }

    private func laneHeader(_ lane: SampleBlock.Lane) -> some View {
        let total = blocks.filter { $0.lane == lane }.reduce(0) { $0 + $1.duration }
        let length = SampleBlock.length(total)
        return Text("\(lane.rawValue) \(length)".uppercased())
            .font(.timeboxBody(10.5, weight: .medium)).tracking(0.94)
            .lineLimit(1).minimumScaleFactor(0.75)
            .frame(maxWidth: .infinity, alignment: .leading)
            .foregroundStyle(lane.accent)
            .accessibilityLabel("\(lane.rawValue), \(length)").accessibilityAddTraits(.isHeader)
    }

    private func background(_ lane: SampleBlock.Lane) -> some View {
        lane.surface
            .overlay(alignment: .leading) { lane.border.frame(width: 1) }
            .overlay(alignment: .trailing) { lane.border.frame(width: 1) }
    }

    private var timeline: some View {
        ScrollView {
            ZStack(alignment: .topLeading) {
                HStack(spacing: gap) {
                    Color.clear.frame(width: gutter)
                    background(.planned)
                    background(.actual)
                }
                grid
                HStack(alignment: .top, spacing: gap) {
                    Color.clear.frame(width: gutter)
                    lane(.planned)
                    lane(.actual)
                }
            }
            .overlay(alignment: .topLeading) { if day == axis.day(axis.clock.now) { nowLine } }
            .frame(height: 24 * hour)
            .simultaneousGesture(MagnifyGesture().onChanged { value in
                // Keep the time under the initial pinch in place when the grid changes height.
                let y = value.startLocation.y
                if pinch == nil { pinch = (scale, y / hour, y - scrollY) }
                guard let pinch else { return }
                scale = DayViewport.zoom(pinch.scale * value.magnification)
            }.onEnded { _ in pinch = nil })
            .padding(.horizontal, 12)
        }
        .scrollPosition($position)
        .scrollIndicators(.hidden)
        .onScrollGeometryChange(for: CGFloat.self) { $0.contentOffset.y } action: { _, y in
            scrollY = y
        }
        .onAppear { position.scrollTo(y: topHour * hour) }
        .onDisappear { topHour = max(0, scrollY / hour) }
        .onChange(of: scale) { oldScale, newScale in
            let y = pinch.map { $0.hour * hour - $0.viewportY } ?? scrollY * DayViewport.zoom(newScale) / DayViewport.zoom(oldScale)
            position.scrollTo(y: y)
        }
        .accessibilityIdentifier("day.timeline")
    }

    private var grid: some View {
        ZStack(alignment: .topLeading) {
            Color.hairline.frame(width: 0.5).offset(x: gutter - 0.5)
            ForEach(0..<24, id: \.self) { h in
                ZStack(alignment: .topLeading) {
                    Rectangle().fill(h == 0 ? Color.muted : Color.grid).frame(height: 1)
                    Rectangle().fill(Color.gridSoft).frame(height: 0.8).offset(y: hour / 2)
                    Group {
                        if h == 0 { Text(day, format: .dateTime.weekday(.abbreviated).day()) }
                        else { Text("\(h % 12 == 0 ? 12 : h % 12) \(h < 12 ? "AM" : "PM")") }
                    }
                    .font(.timeboxBody(10, weight: h == 0 ? .semibold : .regular))
                    .foregroundStyle(Color.timelineLabel).lineLimit(1).minimumScaleFactor(0.7)
                    .frame(width: gutter - 6, alignment: .trailing).padding(.top, 2)
                }
                .offset(y: CGFloat(h) * hour)
            }
        }
        .accessibilityHidden(true).allowsHitTesting(false)
    }

    private var nowLine: some View {
        Rectangle().fill(Color.nowLine).frame(height: 1)
            .overlay(alignment: .leading) { Circle().fill(Color.nowLine).frame(width: 7, height: 7).offset(x: -3.5) }
            .padding(.leading, gutter + gap)
            .offset(y: CGFloat(axis.minute(axis.clock.now)) * hour / 60)
            .accessibilityHidden(true).allowsHitTesting(false)
    }

    private func lane(_ lane: SampleBlock.Lane) -> some View {
        ZStack(alignment: .topLeading) {
            Color.clear.allowsHitTesting(false)
            ForEach(blocks.filter { $0.lane == lane }) { block in
                Button { detail = block } label: { card(block) }
                    .buttonStyle(.plain)
                    .accessibilityLabel("\(lane.rawValue), \(block.name), \(block.interval), \(block.type)")
                    .accessibilityIdentifier("block.\(block.id)")
                    .offset(y: CGFloat(block.start) * hour / 60)
            }
        }
    }

    @ViewBuilder private func card(_ block: SampleBlock) -> some View {
        // Sample cards open details but have no resize handles or editing gestures.
        let layout = DayCardLayout(height: hour * CGFloat(block.duration) / 60, editable: false)
        if layout.strip {
            Capsule().fill(block.lane.accent.opacity(0.85))
                .frame(height: max(1, layout.height - 1)).frame(height: layout.height)
                .padding(.horizontal, 3)
        } else {
            let available = (layout.height - layout.padding * 2) / lineHeight
            block.lane.tint.frame(height: layout.height)
                .overlay(alignment: .topLeading) {
                    VStack(alignment: .leading, spacing: 0) {
                        HStack(alignment: .firstTextBaseline, spacing: 4) {
                            Text(block.name).font(.timeboxBody(12.5, weight: .medium))
                                .lineLimit(1).frame(maxWidth: .infinity, alignment: .leading)
                            Text(SampleBlock.length(block.duration)).font(.timeboxBody(10.5))
                                .foregroundStyle(block.lane.accent).fixedSize()
                        }
                        if available >= 4 {
                            Spacer(minLength: 0)
                            Text(block.type).font(.timeboxBody(11)).lineLimit(1).foregroundStyle(Color.muted)
                        }
                    }
                    .padding(.leading, 9).padding(.trailing, 6).padding(.vertical, layout.padding)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: available < 1.5 ? .leading : .topLeading)
                }
                .overlay(alignment: .leading) { block.lane.accent.frame(width: 3) }
                .clipShape(RoundedRectangle(cornerRadius: 6, style: .circular))
                .padding(.horizontal, 3)
                .contentShape(Rectangle())
        }
    }

    private var accessibleList: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 6) {
                ForEach([SampleBlock.Lane.planned, .actual], id: \.self) { lane in
                    let items = blocks.filter { $0.lane == lane }
                    let total = SampleBlock.length(items.reduce(0) { $0 + $1.duration })
                    Text("\(lane.rawValue) · \(total)").font(.timeboxBody(17, weight: .semibold))
                        .foregroundStyle(lane.accent).padding(.top, 12)
                        .accessibilityAddTraits(.isHeader)
                    if items.isEmpty { Text("No blocks").foregroundStyle(Color.muted) }
                    ForEach(items) { block in
                        Button { detail = block } label: {
                            VStack(alignment: .leading, spacing: 4) {
                                Text(block.name).font(.timeboxBody(16, weight: .semibold))
                                Text("\(block.interval) · \(SampleBlock.length(block.duration))").font(.timeboxBody(14))
                                Text(block.type).font(.footnote).foregroundStyle(Color.muted)
                            }
                            .multilineTextAlignment(.leading)
                            .padding(12).frame(maxWidth: .infinity, alignment: .leading)
                            .background(lane.tint, in: RoundedRectangle(cornerRadius: 10))
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("block.\(block.id)")
                    }
                }
            }
            .padding(.horizontal, 14)
        }
        .accessibilityIdentifier("day.blockList")
    }
}
#endif
