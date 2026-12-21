import SwiftUI
import TimeboxCore

extension AssistantSession {
    func appendDictation(_ text: String) {
        draft += (draft.isEmpty || draft.last?.isWhitespace == true ? "" : " ") + text
    }
}

struct ConversationMic: View {
    let session: AssistantSession
    let voice: VoiceCapture
    var onDictated: () -> Void = {}

    var body: some View {
        VoiceButton(voice: voice, screen: session.context, draftOnly: true) { text in
            session.appendDictation(text)
            onDictated()
        }
        .frame(minWidth: 60, minHeight: 60).dockMaterial(in: Capsule())
        .disabled(session.working || session.sending || session.decisions.pending || session.decisions.busy)
    }
}

struct ConversationView: View {
    let session: AssistantSession
    let voice: VoiceCapture
    let keyboardVisible: Bool
    @State private var history = false
    @State private var replacing = false

    var body: some View {
        VStack(spacing: 0) {
            TimeboxTopBar("Conversation") {
                Button("Conversations", systemImage: "clock.arrow.circlepath") { history = true }
                    .frame(width: 44, height: 44)
                    .font(.system(size: 18, weight: .medium))
                if !session.exchanges.isEmpty || session.issue != nil {
                    Button("Reload", systemImage: "arrow.clockwise") { Task { await session.open(session.conversation) } }
                        .frame(width: 44, height: 44)
                }
                Button { replacing = true } label: {
                    Image(systemName: "plus")
                        .font(.system(size: 18, weight: .medium))
                        .frame(width: 40, height: 40)
                        .background(Color.card, in: Circle())
                        .overlay(Circle().strokeBorder(Color.hairline))
                        .frame(width: 44, height: 44).contentShape(Circle())
                }
                .accessibilityLabel("New conversation")
                .disabled(session.working || session.sending)
            }
            .labelStyle(.iconOnly).buttonStyle(.plain)
            if session.working { ProgressView().padding() }
            ScrollViewReader { reader in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 20) {
                        ForEach(session.exchanges) { exchange in
                            ExchangeView(session: session, exchange: exchange)
                        }
                        Color.clear.frame(height: 1).id("end")
                    }.padding()
                }
                .defaultScrollAnchor(.bottom, for: .initialOffset)
                .onChange(of: session.exchanges.last?.sequence) { reader.scrollTo("end") }
                .scrollDismissesKeyboard(.interactively)
                .refreshable { await session.open(session.conversation) }
            }
            AssistantComposer(session: session, voice: voice, conversation: true, showMic: keyboardVisible)
        }
        .background(Color.paper)
        .navigationTitle("Conversation").toolbar(.hidden, for: .navigationBar)
        .confirmationDialog("Start a new conversation?", isPresented: $replacing, titleVisibility: .visible) {
            Button("New conversation") { Task { await session.open(nil, new: true) } }
        }
        .task { await session.current() }
        .sheet(isPresented: $history) { ConversationHistory(session: session) }
    }
}

private struct ConversationHistory: View {
    let session: AssistantSession
    @State private var removing: String?
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        NavigationStack {
            List {
                if let error = session.issue { Text(error).foregroundStyle(Color.nowLine) }
                ForEach(session.history, id: \.conversationKey) { row in
                    Button {
                        Task {
                            await session.open(row.conversationKey, resume: true)
                            if session.conversation == row.conversationKey { dismiss() }
                        }
                    } label: {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(row["title"].string ?? "Conversation").font(.timeboxBody(16, weight: .semibold))
                            Text(row["preview"].string ?? "").lineLimit(2).foregroundStyle(.secondary)
                            if let date = TrackingTime.parse(row["updated_at"]) { Text(date, style: .relative).font(.caption) }
                        }
                    }
                    .swipeActions {
                        if row["closed_at"].isNull {
                            Button("Close") { removing = row.conversationKey }
                                .disabled(session.decisions.pending || session.decisions.busy)
                        }
                    }
                }
                if session.nextPage != nil { Button("Earlier conversations") { Task { await session.loadHistory(more: true) } } }
            }
            .disabled(session.working || session.sending)
            .navigationTitle("Conversations")
            .toolbar { Button("Done") { dismiss() } }
            .confirmationDialog("Close this conversation? You can resume it from history.", isPresented: Binding(get: { removing != nil },
                set: { if !$0 { removing = nil } }), titleVisibility: .visible, presenting: removing) { id in
                Button("Close conversation") { Task { await session.close(id) } }
            }
            .task { await session.loadHistory() }.refreshable { await session.loadHistory() }
        }
    }
}

private extension JSON {
    var conversationKey: String { self["conversation_id"].string ?? "" }
}

struct AmbientAssistant: View {
    let session: AssistantSession
    let voice: VoiceCapture
    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Label("Assistant", systemImage: "waveform").font(.timeboxBody(15, weight: .semibold))
                Spacer()
                Button("Conversation", systemImage: "arrow.up.left.and.arrow.down.right") {
                    session.expanded = false
                    session.navigate?("assistant", nil)
                }.disabled(session.sending)
                Button("Collapse", systemImage: "chevron.down") {
                    voice.recorder.cancel()
                    session.expanded = false
                }
            }
            .labelStyle(.iconOnly)
            .buttonStyle(.borderless)
            .padding(.horizontal, 18)
            .frame(height: 42)
            if session.ambient || session.inlineHandoff, let exchange = session.exchanges.last {
                ScrollView { ExchangeView(session: session, exchange: exchange, ambient: true).id(exchange.id).padding(.horizontal) }
                    .scrollBounceBehavior(.basedOnSize).frame(maxHeight: 245)
            }
            AssistantComposer(session: session, voice: voice)
        }
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 24))
        .overlay(RoundedRectangle(cornerRadius: 24).stroke(Color.grid.opacity(0.5)))
        .padding(.horizontal, 8)
    }
}

private struct AssistantComposer: View {
    @Bindable var session: AssistantSession
    let voice: VoiceCapture
    var conversation = false
    var showMic = true
    @FocusState private var typing: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if conversation && voice.recorder.usedFallback { VoiceFallback() }
            let issue = session.issue == session.exchanges.last?.problem ? nil : session.issue
            if let issue = issue ?? session.decisions.issue {
                HStack {
                    Text(issue).font(.footnote).foregroundStyle(Color.nowLine)
                    Spacer()
                    Button("Dismiss", systemImage: "xmark") { session.issue = nil; session.decisions.issue = nil }.labelStyle(.iconOnly)
                }
            }
            if session.decisions.pending {
                Text("Check the last submission before changing anything else.").font(.footnote)
                HStack {
                    Button("Check result") { Task { await session.decisions.recover() } }
                    Button("Repeat same submission") { Task { await session.decisions.repeatSubmission() } }
                }.font(.footnote).disabled(session.decisions.busy)
            }
            if session.historyRunning {
                Text("A response is still running.").font(.footnote)
                Button("Reload conversation") { Task { await session.open(session.conversation) } }
                    .disabled(session.working)
            } else if session.ended {
                Button("Start a new conversation") { Task { await session.open(nil, new: true) } }
            } else if session.sending {
                HStack { ProgressView(); Text("Working…"); Spacer(); Button("Stop", systemImage: "stop.fill") { session.stop() } }
            } else {
                let empty = session.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                HStack(alignment: .bottom, spacing: 4) {
                    TextField("What’s on your mind?", text: Binding(get: { session.draft }, set: {
                        voice.recorder.cancel()
                        session.draft = $0
                    }), prompt: Text("What’s on your mind?").foregroundStyle(Color.muted), axis: .vertical)
                        .focused($typing)
                        .onChange(of: voice.typingRequest) { typing = true }
                        .accessibilityIdentifier("assistant.message")
                        .font(.timeboxBody(14)).lineLimit(1...5)
                        .padding(.vertical, 8).frame(minHeight: 44)
                    if showMic {
                        VoiceButton(voice: voice, screen: session.context, draftOnly: conversation) { text in
                            if conversation { session.appendDictation(text) }
                            else { session.send(text, voice: true) }
                        }.tint(Color.muted)
                    }
                    Button {
                        voice.recorder.cancel()
                        session.send(session.draft)
                    } label: {
                        Image(systemName: "arrow.up").font(.system(size: 16, weight: .semibold))
                            .foregroundStyle(empty ? Color.disabledContent : Color.onAccent)
                            .frame(width: 36, height: 36)
                            .background(empty ? Color.disabledContainer : Color.planned, in: Circle())
                            .frame(width: 44, height: 44).contentShape(Circle())
                    }
                    .accessibilityLabel("Send").disabled(empty)
                }
                .padding(.leading, 16).padding(.trailing, 2).padding(.vertical, 7)
                .background(Color.field, in: RoundedRectangle(cornerRadius: 22))
                .overlay(RoundedRectangle(cornerRadius: 22).strokeBorder(Color.hairline))
                .disabled(session.working || session.decisions.pending || session.decisions.busy)
            }
        }.padding(10)
    }
}

private struct ExchangeView: View {
    let session: AssistantSession
    let exchange: AssistantExchange
    var ambient = false
    @ViewBuilder private var stepDisclosure: some View {
        if let summary = exchange.stepSummary(ambient: ambient) {
            DisclosureGroup(summary) { progressRows }
                .font(.footnote).foregroundStyle(.secondary).tint(Color.muted)
        }
    }

    private var progressRows: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(exchange.steps.indices, id: \.self) { index in
                let step = exchange.steps[index]
                let running = step["ok"].isNull && exchange.status == "running"
                HStack {
                    if running { ProgressView().controlSize(.small) }
                    else {
                        let done = step["ok"] == true
                        Image(systemName: done ? "checkmark.circle" : "exclamationmark.triangle")
                            .foregroundStyle(done ? Color.muted : Color.nowLine)
                            .accessibilityLabel(done ? "Completed" : "Not completed")
                    }
                    Text(exchange.stepExplanation ?? exchange.stepLabel(step))
                }.frame(maxWidth: .infinity, alignment: .leading)
            }
        }.font(.footnote)
    }

    private var latest: Bool { exchange.id == session.exchanges.last?.id }
    private var enabled: Bool {
        exchange.status == "completed" && !session.sending && !session.working && !session.ended && !session.historyRunning
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(exchange.question)
                .font(.timeboxBody()).padding(12).background(Color.planTint, in: RoundedRectangle(cornerRadius: 18))
                .frame(maxWidth: .infinity, alignment: .trailing)
            if exchange.status == "running" && !exchange.steps.isEmpty {
                progressRows.accessibilityAddTraits(.updatesFrequently)
            } else if exchange.status == "completed" { stepDisclosure }
            ForEach(exchange.cards.indices, id: \.self) { index in AssistantReadCard(card: exchange.cards[index], session: session) }
            if !exchange.answer.isEmpty {
                Text((try? AttributedString(markdown: exchange.answer,
                    options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace))) ?? AttributedString(exchange.answer))
                    .font(.timeboxBody()).textSelection(.enabled)
            }
            if let error = exchange.problem { Text(error).foregroundStyle(Color.nowLine) }
            if exchange.status != "completed" && (exchange.status != "running" || exchange.historical) {
                Text(exchange.status.capitalized).font(.caption).foregroundStyle(.secondary)
            }
            if exchange.status == "interrupted" { stepDisclosure }
            if let target = exchange.handoff {
                Button("Continue in Conversation", systemImage: "arrow.up.right") {
                    Task { await session.open(target, resume: true); session.navigate?("assistant", nil) }
                }.disabled(!enabled)
            }
            ForEach(exchange.reviews) { review in
                ProposalReviewView(decisions: session.decisions, review: review, historical: exchange.historical, enabled: enabled)
            }
            if !exchange.tracking.isNull && exchange.result.isNull {
                TrackingProposalView(planner: session.planner, tracking: session.tracking,
                    proposal: exchange.tracking, runID: exchange.id, enabled: enabled && exchange.trackingStatus == nil &&
                        !session.decisions.pending && !session.decisions.busy)
                if let status = exchange.trackingStatus { Text(status.replacingOccurrences(of: "_", with: " ").capitalized).font(.footnote) }
            }
            if latest && session.canRetry(exchange) {
                Button("Retry") { session.retry(exchange) }
                    .disabled(session.sending || session.working || session.decisions.busy || session.decisions.pending ||
                              !session.draft.isEmpty)
            } else if !exchange.result.isNull && !exchange.canRetryResponse {
                Text(exchange.result["message"].string ?? (exchange.result["status"].string ?? "").capitalized)
                if exchange.result["undo_available"] == true && session.day.runID != exchange.id {
                    Button("Undo") { Task { await session.undo(exchange.id) } }.disabled(!enabled)
                }
            } else if exchange.result.isNull && exchange.reviewLater && exchange.status != "running" && exchange.status != "completed" {
                Button("Check result") { Task { await session.checkResult(exchange.id) } }
                    .disabled(session.sending || session.working)
            }
            if latest && !exchange.ask.isNull && enabled {
                if exchange.ask["kind"] == "time_range" {
                    if session.day.range != nil { DayRangeControls(model: session.day) }
                } else {
                    AnswerControls(question: exchange.ask) { session.send($0) }.id(exchange.id)
                }
            }
        }.frame(maxWidth: .infinity, alignment: .leading)
    }
}

private struct AnswerControls: View {
    let question: JSON
    let reply: (String) -> Void
    @State private var selected = [String]()
    @State private var pickingTime = false
    @State private var choosingDate = false
    @State private var duration = 30
    @Environment(\.timeZone) private var zone

    private var kind: String { question["kind"].string ?? "" }
    /// The next five-minute mark, so a fresh answer is never in the past.
    private var nextFiveMinutes: Int {
        let calendar = ReportingClock(timeZone: zone).calendar
        let now = calendar.component(.hour, from: .now) * 60 + calendar.component(.minute, from: .now)
        return (now + (5 - now % 5) % 5) % 1440
    }
    private var options: [String] { question["options"].array.compactMap(\.string) }
    var body: some View {
        VStack(alignment: .leading) {
            let multi = kind == "multiple" || kind == "rank"
            ForEach(options, id: \.self) { option in
                Button {
                    if !multi { reply(option) }
                    else if let index = selected.firstIndex(of: option) { selected.remove(at: index) }
                    else { selected.append(option) }
                } label: {
                    HStack {
                        if let index = selected.firstIndex(of: option) { Text("\(index + 1).").bold() }
                        Text(option)
                        if question["recommended"].string == option { Text("Recommended").font(.caption) }
                    }
                }.buttonStyle(.bordered)
            }
            if multi {
                Button("Send choices") { reply(selected.joined(separator: kind == "rank" ? " > " : ", ")) }
                    .disabled(selected.isEmpty || (kind == "rank" && selected.count != options.count))
            }
            if kind == "date" {
                Button { choosingDate = true } label: { Label("Choose date", systemImage: "calendar") }
                    .accessibilityIdentifier("assistant.chooseDate")
                    .sheet(isPresented: $choosingDate) {
                        let clock = ReportingClock(timeZone: zone)
                        TimeboxDatePickerSheet(kicker: "Answer", initial: clock.now, clock: clock) { day in
                            reply(clock.dateKey(for: day.start(in: clock)))
                        }
                    }
            }
            if kind == "time" {
                Button { pickingTime = true } label: { Label("Choose time", systemImage: "clock") }
                .sheet(isPresented: $pickingTime) {
                    TimePickerDraft(nextFiveMinutes) { $timeMinute in
                        TimeboxTimePicker(kicker: "Assistant question", minute: $timeMinute, confirmVerb: "Send",
                                          onCancel: { pickingTime = false },
                                          onConfirm: { pickingTime = false; reply(TimePicking.label(timeMinute)) })
                    }
                }
            }
            if kind == "duration" {
                Stepper("\(duration) minutes", value: $duration, in: 1...1440, step: 5)
                Button("Send duration") { reply("\(duration) minutes") }
            }
            HStack {
                Button("Skip") { reply("Skip this question") }
                Spacer()
                Button("Cancel request") { reply("Cancel request") }
            }
        }
    }
}
