import SwiftUI

enum CostWindow: CaseIterable { case today, week, month }

struct CostReport {
    struct Line: Identifiable {
        let provider: String
        let name: String
        let tokens: Int
        let amount: UsageCost
        let breakdown: LocalUsageReader.Bucket?
        var id: [String] { [provider, name] }
    }

    var total = UsageCost()
    var tokens = 0
    var lines: [Line] = []

    init(snapshots: [ProviderSnapshot], window: CostWindow, today: String = LocalUsageReader.todayKey()) {
        for snapshot in snapshots where snapshot.reportsCost {
            let count: Int
            let amount: UsageCost
            let detail: [String: LocalUsageReader.Bucket]
            switch window {
            case .today:
                guard let day = snapshot.today, day.date == today else { continue }
                (count, amount, detail) = (day.totalTokens, day.usageCost, day.modelCosts)
            case .week, .month:
                guard let period = window == .week ? snapshot.weekTotal : snapshot.monthTotal else { continue }
                (count, amount, detail) = (period.totalTokens, period.usageCost, period.modelCosts)
            }
            total.add(amount)
            tokens += count
            guard count > 0 else { continue }
            if detail.isEmpty || detail.values.reduce(0, { $0 + $1.total }) != count {
                lines.append(Line(provider: snapshot.displayName, name: "", tokens: count,
                                  amount: amount, breakdown: nil))
            } else {
                for (name, b) in detail {
                    lines.append(Line(provider: snapshot.displayName, name: name, tokens: b.total,
                                      amount: UsageCost(amount: b.cost, coverage: b.costCoverage), breakdown: b))
                }
            }
        }
        lines.sort {
            if $0.amount.amount != $1.amount.amount { return $0.amount.amount > $1.amount.amount }
            if $0.tokens != $1.tokens { return $0.tokens > $1.tokens }
            return $0.id.lexicographicallyPrecedes($1.id)
        }
    }
}

@MainActor
struct CostDetails: View {
    let store: UsageStore
    let l: L
    let onBack: () -> Void
    @State private var window: CostWindow = .today
    private let feed = PriceRefresh.shared

    var body: some View {
        let report = CostReport(snapshots: store.costingSnapshots, window: window)
        VStack(spacing: 12) {
            HStack {
                Button(action: onBack) { Label(l.back, systemImage: "chevron.left") }
                    .buttonStyle(.borderless).keyboardShortcut(.cancelAction)
                Spacer()
                Text(l.estimatedCost).font(.headline)
                Spacer()
                Button {
                    Task { await feed.refresh(force: true) { await store.refresh() } }
                } label: {
                    if feed.fetching { ProgressView().controlSize(.small) }
                    else { Image(systemName: "arrow.clockwise") }
                }
                .buttonStyle(.borderless).disabled(feed.fetching)
                .accessibilityLabel(l.refreshNow).help(l.refreshNow)
            }
            Picker(l.estimatedCost, selection: $window) {
                Text(l.today).tag(CostWindow.today)
                Text(l.thisWeek).tag(CostWindow.week)
                Text(l.thisMonth).tag(CostWindow.month)
            }.labelsHidden().pickerStyle(.segmented).fitsPopoverColumn()
            ScrollView {
                VStack(alignment: .leading, spacing: 13) {
                    InsetSection(title: nil) {
                        VStack(alignment: .leading, spacing: 5) {
                            Text(report.total.coverage.unknown && report.total.coverage.hasKnown ? l.partialTotal : l.estimatedTotal)
                                .font(.callout).foregroundStyle(.secondary)
                            Text(money(report.total)).font(.system(size: 28, weight: .semibold, design: .rounded))
                                .monospacedDigit().lineLimit(1).minimumScaleFactor(0.55)
                            Text("\(TokenFormatter.grouped(report.tokens)) tokens · USD")
                                .font(.callout).foregroundStyle(.secondary)
                        }.frame(maxWidth: .infinity, alignment: .leading).padding(12)
                    }
                    if !report.lines.isEmpty {
                        InsetSection(title: l.modelsUsed, symbol: "chart.bar.fill") {
                            ForEach(report.lines) { line in
                                if line.id != report.lines.first?.id { InsetDivider() }
                                row(line, total: report.total.amount)
                            }
                        }
                    }
                    VStack(alignment: .leading, spacing: 5) {
                        Text(report.total.explanation(l)).fixedSize(horizontal: false, vertical: true)
                        HStack(spacing: 5) {
                            if feed.offline { Text(l.offlinePrices) }
                            if let date = feed.date {
                                Link("Models.dev", destination: PriceFeed.source)
                                Text(date, format: .dateTime.day().month().hour().minute())
                            } else { Text(l.bundledPrices) }
                        }
                    }.font(.caption).foregroundStyle(.secondary).padding(.horizontal, 4)
                }
                .frame(width: PopoverMetrics.scrollContentWidth)
                .reservesScrollerLane()
            }
            .frame(height: 455)
        }.padding(PopoverMetrics.padding)
    }

    private func money(_ cost: UsageCost) -> String {
        if cost.amount > 0 && cost.amount < 0.01 { return "< $0.01" }
        return cost.text(l)
    }

    private func row(_ line: CostReport.Line, total: Double) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack {
                Text(line.name.isEmpty ? l.unknownModel : line.name).fontWeight(.medium)
                    .lineLimit(2).textSelection(.enabled)
                Spacer(minLength: 3)
                Text(money(line.amount)).monospacedDigit().fixedSize()
            }
            if total > 0 && line.amount.coverage.hasKnown {
                ProgressView(value: min(line.amount.amount / total, 1)).controlSize(.small)
            }
            Text("\(line.provider) · \(TokenFormatter.grouped(line.tokens)) tokens")
                .font(.caption).foregroundStyle(.secondary)
            if let b = line.breakdown {
                DisclosureGroup(l.costBreakdown) {
                    VStack(alignment: .leading, spacing: 3) {
                        bucket(l.tokenInput, b.input)
                        bucket(l.tokenOutput, b.output)
                        bucket(l.tokenCacheRead, b.cacheRead)
                        bucket(l.tokenCacheWrite, b.cacheWrite)
                        Text(line.amount.explanation(l)).fixedSize(horizontal: false, vertical: true)
                    }.padding(.top, 4)
                }.font(.caption).foregroundStyle(.secondary)
            }
        }.padding(11)
    }

    private func bucket(_ label: String, _ amount: Int) -> some View {
        HStack { Text(label); Spacer(); Text(TokenFormatter.grouped(amount)).monospacedDigit() }
    }
}
