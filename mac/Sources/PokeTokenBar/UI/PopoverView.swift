import AppKit
import SwiftUI

enum PopoverTab { case home, shop, bag, collection }

/// 팝오버 치수의 단일 소스. 자식이 쓸 수 있는 폭을 알아야 할 때 이 값을 쓴다 — 넘치는 자식이
/// 부모 폭을 부풀리므로 GeometryReader 로 재면 순환한다.
enum PopoverMetrics {
    static let width: CGFloat = 360
    static let padding: CGFloat = 14
    /// 이 폭을 넘는 자식은 팝오버 창에 좌우로 잘린다.
    static let contentWidth: CGFloat = width - padding * 2
}

/// 팝오버 내부 내비게이션 상태(현재 탭 / 컬렉션 세그먼트 / 설정 표시 여부).
/// NSHostingController 는 팝오버를 닫아도 재사용되어 @State 가 유지되므로, 화면 상태를 이
/// Observable 로 분리해 AppDelegate 가 팝오버를 열 때마다 reset() 한다 — 닫혔다 열리면 항상 Home.
@MainActor
@Observable
final class PopoverNavigation {
    enum SettingsPage { case general, devices, saves }
    var settingsPage = SettingsPage.general
    var showSettings = false
    var showsTrainerCard = false
    func openSettings(_ page: SettingsPage = .general) {
        settingsPage = page
        showSettings = true
    }
    var tab: PopoverTab = .home
    /// 일반적인 컬렉션 재진입에는 마지막 세그먼트를 유지하되, 대표 포켓몬 선택 진입점은 도감으로 강제한다.
    var showingCollectionLog = false
    /// 프로바이더 탭 선택 — reset() 대상이 아님(팝오버를 다시 열어도 보던 서비스 유지).
    var providerID: String?

    func reset() {
        showsTrainerCard = false
        showSettings = false
        tab = .home
    }

    /// 설정의 대표 포켓몬 행에서 기존 도감으로 이동한다. 별도 선택 화면을 만들지 않고
    /// 컬렉션 세그먼트를 도감으로 명시해, 직전에 포획 로그를 봤어도 선택 액션이 있는 화면을 연다.
    func openRepresentativeDex() {
        showSettings = false
        showingCollectionLog = false
        tab = .collection
    }
}

struct PopoverView: View {
    @Environment(\.colorScheme) private var scheme
    @Environment(MacSyncController.self) private var sync
    @Environment(MacTradeController.self) private var trade
    @Environment(MultiplayerStore.self) private var multiplayer
    @Environment(UsageStore.self) private var store
    @Environment(CompanionStore.self) private var companion
    @Environment(UpdateChecker.self) private var updater
    @Environment(TradeWindowRouter.self) private var tradeWindow
    @Environment(PopoverNavigation.self) private var nav
    @State private var showsPricing = false

    private var l: L { companion.l }

    var body: some View {
        // NOTE: 설정을 .sheet 로 띄우면 transient 팝오버가 닫힐 때 시트가 고아로 남아
        // 이후 팝오버의 모든 버튼 클릭을 차단할 수 있음 — 팝오버 내부 화면 전환으로 처리
        Group {
            if nav.showSettings {
                SettingsView(
                    onClose: { nav.showSettings = false },
                    onChooseRepresentative: { nav.openRepresentativeDex() }
                )
                    .environment(store)
                    .environment(companion)
                    .environment(updater)
            } else {
                mainContent
            }
        }
        .frame(width: PopoverMetrics.width)
        .environment(\.locale, companion.language.displayLocale)
    }

    @ViewBuilder
    private var updateBanner: some View {
        if let update = updater.available, store.updateNotificationsEnabled {
            HStack(spacing: 8) {
                Text(l.updateAvailable(update.version, current: updater.currentRevisionLabel))
                    .font(.caption)
                Spacer()
                if updater.isUpdating {
                    Text(l.updating).font(.caption2).foregroundStyle(.secondary)
                    ProgressView().controlSize(.small)
                } else {
                    Button(l.updateButton) { updater.applyUpdate() }
                        .buttonStyle(.borderedProminent).controlSize(.small)
                    Button(l.updateLater) { updater.skipCurrent() }
                        .buttonStyle(.borderless).controlSize(.small).foregroundStyle(.secondary)
                }
            }
            .padding(8)
            .background(Color.accentColor.opacity(0.12))
            .clipShape(RoundedRectangle(cornerRadius: 8))
        }
    }

    private var mainContent: some View {
        @Bindable var nav = nav
        return VStack(spacing: 10) {
            Picker("", selection: $nav.tab) {
                Text(l.home).tag(PopoverTab.home)
                Text(l.shop).tag(PopoverTab.shop)
                Text(l.bag).tag(PopoverTab.bag)
                Text(l.collection).tag(PopoverTab.collection)
            }
            .pickerStyle(.segmented)
            .labelsHidden()

            if (trade.isActive || sync.isActive) && (nav.tab == .shop || nav.tab == .bag) {
                Label(l.sessionBusy, systemImage: "lock.fill").font(.callout)
            }
            switch nav.tab {
            case .collection: CollectionView(store: companion, navigation: nav)
            case .bag: BagView(store: companion, nav: nav)
            case .shop: ShopView(store: companion, nav: nav)
            case .home:
                ViewThatFits(in: .vertical) {
                    dashboard.fixedSize(horizontal: false, vertical: true)
                    ScrollView { dashboard }
                }.frame(maxHeight: 506).fixedSize(horizontal: false, vertical: true)
            }
            Divider()
            footer
        }
        .padding(PopoverMetrics.padding)
    }

    private var dashboard: some View {
        VStack(alignment: .leading, spacing: 10) {
            updateBanner
            CompanionHeader(store: companion)
            if nav.showsTrainerCard { trainerCard }
            if let error = multiplayer.errorMessage {
                Label(error, systemImage: "exclamationmark.triangle.fill")
                    .font(.caption).foregroundStyle(.orange).textSelection(.enabled)
            }
            InsetSection(title: nil) {
                header.padding(.horizontal, 12).padding(.vertical, 11)
            }
            if let snap = selectedSnapshot {
                VStack(alignment: .leading, spacing: 10) {
                    let today = snap.today.flatMap { $0.date == LocalUsageReader.todayKey() ? $0 : nil }
                    HStack(alignment: .center, spacing: 8) {
                        if store.snapshots.count > 1 {
                            providerTabBar
                            Spacer(minLength: 0)
                            if let today {
                                Text(TokenFormatter.compact(today.totalTokens))
                                    .font(.callout.weight(.medium)).monospacedDigit()
                                    .help(TokenFormatter.grouped(today.totalTokens))
                                if snap.reportsCost {
                                    Text(TokenFormatter.cost(today.totalCost))
                                        .font(.callout.monospacedDigit()).foregroundStyle(.secondary)
                                }
                            }
                        } else {
                            Text(snap.displayName).font(.headline)
                        }
                    }
                    .lineLimit(1)
                    if let today {
                        TokenMix(daily: today, l: l)
                    } else {
                        Text(l.tokensTodayEmpty).font(.callout).foregroundStyle(.secondary)
                    }
                    providerStatusBanner
                    if selectedProviderHasLimits {
                        Divider()
                        limitsSection
                    }
                }
            } else if !store.isRefreshing {
                HStack(spacing: 10) {
                    Image(systemName: "chart.bar.xaxis").font(.title2).foregroundStyle(.secondary)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(l.tokensTodayEmpty).font(.callout.weight(.medium))
                        Text(store.lastErrorDescription ?? l.localActivityHint)
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var trainerCard: some View {
        let earned = companion.state.active?.usedAtStage ?? companion.state.eggUsage
        let goal = companion.isEgg ? PokemonBalance.eggHatchThreshold : companion.threshold
        return VStack(spacing: 8) {
            HStack {
                Button { nav.openSettings(.devices) } label: {
                    HStack(spacing: 5) {
                        Label(multiplayer.displayName, systemImage: "person.crop.circle")
                            .font(.headline).lineLimit(1)
                        Image(systemName: "pencil").foregroundStyle(Color.accentColor)
                    }.contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .help(l.devices).accessibilityHint(l.devices)
                Spacer(minLength: 4)
                Text(TokenFormatter.grouped(earned) + " / " + TokenFormatter.grouped(goal))
                    .monospacedDigit().foregroundStyle(.secondary)
                    .lineLimit(1).minimumScaleFactor(0.75)
            }
            HStack {
                Button { nav.tab = .collection } label: {
                    Label(l.dexSpeciesTotal(companion.dexSpecies.count), systemImage: "square.grid.2x2")
                }
                Spacer()
                Button { nav.tab = .shop } label: {
                    Label(TokenFormatter.compact(companion.availableTokens), systemImage: "bag")
                }.help(l.gameBalance).accessibilityLabel(l.gameBalance + " " + TokenFormatter.grouped(companion.availableTokens))
                Spacer()
                Button { tradeWindow.openTrade() } label: {
                    Label(String(multiplayer.tradeHistory.count), systemImage: "arrow.left.arrow.right")
                }.help(l.trade).accessibilityLabel(l.trade + " " + String(multiplayer.tradeHistory.count))
            }
            .foregroundStyle(Color.accentColor)
            .buttonStyle(.borderless)
        }
        .font(.callout)
        .padding(10)
        .background(.quaternary.opacity(0.45), in: RoundedRectangle(cornerRadius: 10, style: .continuous))
    }

    private var header: some View {
        let total = store.todayTotalTokens
        return VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .top, spacing: 6) {
                VStack(alignment: .leading, spacing: 2) {
                    Label(l.todayTokens, systemImage: "chart.bar.fill")
                        .labelStyle(.titleAndIcon).font(.callout.weight(.medium))
                        .foregroundStyle(.secondary, Color.accentColor)
                    Text(TokenFormatter.grouped(total))
                        .font(.system(size: 26, weight: .semibold, design: .rounded))
                        .monospacedDigit().contentTransition(.numericText())
                        .lineLimit(1).minimumScaleFactor(0.65)
                        .help(TokenFormatter.compact(total))
                }
                .contentShape(Rectangle())
                .contextMenu { copyCount(total) }
                Spacer(minLength: 0)
                if store.showsPeriodCost {
                    VStack(alignment: .trailing, spacing: 5) {
                        Button { showsPricing.toggle() } label: {
                            HStack(spacing: 4) {
                                Text(l.estimatedCost).foregroundStyle(.secondary)
                                Image(systemName: showsPricing ? "info.circle.fill" : "info.circle")
                                    .foregroundStyle(Color.accentColor)
                            }.font(.callout)
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel(l.apiEstimate)
                        .accessibilityValue(showsPricing ? l.costEstimateNote : "")
                        .help(l.costEstimateNote)
                        Text(store.showsCost ? TokenFormatter.cost(store.todayCostTotal) : "—")
                            .font(.system(size: 22, weight: .medium, design: .rounded)).monospacedDigit()
                            .help(l.costEstimateNote)
                    }
                }
            }
            .lineLimit(1).minimumScaleFactor(0.75)
            if showsPricing && store.showsPeriodCost {
                Text(l.costEstimateNote).font(.callout).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if total > 0 || store.weekTotalTokens > 0 || store.monthTotalTokens > 0 {
                Divider()
                HStack(spacing: 12) {
                    periodLabel(l.thisWeek, tokens: store.weekTotalTokens, cost: store.weekCostTotal)
                    Divider().frame(height: 27)
                    periodLabel(l.thisMonth, tokens: store.monthTotalTokens, cost: store.monthCostTotal)
                }
            }
        }
    }

    private func copyCount(_ tokens: Int) -> some View {
        Button {
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(String(tokens), forType: .string)
        } label: {
            Label(l.copyCount, systemImage: "doc.on.doc")
        }
    }

    private var selectedSnapshot: ProviderSnapshot? {
        store.snapshot(preferring: nav.providerID)
    }

    private var providerTabBar: some View {
        ProviderTabBar(
            snapshots: store.snapshots, selectedID: selectedSnapshot?.providerID,
            label: l.providerLabel, onSelect: { nav.providerID = $0 })
    }

    private func periodLabel(_ name: String, tokens: Int, cost: Double) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(name).font(.caption).foregroundStyle(.secondary)
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text(TokenFormatter.compact(tokens)).font(.body.weight(.medium))
                if store.showsPeriodCost {
                    Text(TokenFormatter.cost(cost)).font(.callout).foregroundStyle(.secondary)
                }
            }
            .monospacedDigit()
        }
        .lineLimit(1).minimumScaleFactor(0.8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
        .help(TokenFormatter.grouped(tokens))
        .contextMenu { copyCount(tokens) }
    }

    // MARK: 한도 섹션 — 공식 5h/주간 % + 리셋 카운트다운

    /// 선택된 프로바이더에 표시할 공식 한도가 있는가 (Gemini 는 공식 한도 API 없음 → 섹션 생략).
    private var selectedProviderHasLimits: Bool {
        switch selectedSnapshot?.providerID {
        // Keychain 이 꺼져있지 않으면 한도가 아직 없어도 섹션을 노출한다 — 그래야 최초 실행에
        // claudeLimitsRefreshRow("탭해서 로드")가 보여, 설정까지 안 들어가도 원탭으로 켤 수 있다.
        // (자동 Keychain 읽기는 팝업 방지로 여전히 안 함 — 발견성만 살린다.)
        case "claude_code": return !store.disableKeychainAccess || store.limits != nil || store.limitsAuthExpired
        case "codex": return store.codexLimits?.hasVisibleLimit == true
        default: return false
        }
    }

    /// 선택 프로바이더의 상태 페이지 인시던트(있을 때만) — Claude/OpenAI API 장애를 앱 고장으로
    /// 오인하지 않게. 표시 전용(알림 아님). 인시던트 없거나 상태조회 꺼짐이면 아무것도 안 그림.
    /// 범위(v1): 선택된 provider 탭 한정. 오늘 안 쓴 provider 는 탭/스냅샷이 없어 배너도 안 뜬다 —
    /// 오인이 실제로 생기는 케이스(오늘 써서 이상 수치를 보는데 한도는 nil)는 로컬 사용 스냅샷이 있어
    /// 탭이 존재하므로 커버된다. 전 provider 전역 인시던트 행은 추후.
    @ViewBuilder
    private var providerStatusBanner: some View {
        if let id = selectedSnapshot?.providerID,
           let status = store.providerStatus(for: id), status.indicator.hasIssue {
            HStack(spacing: 6) {
                Circle().fill(statusColor(status.indicator)).frame(width: 7, height: 7)
                Text(l.providerStatusLabel(status.indicator))
                    .font(.caption).fontWeight(.medium)
                if !status.description.isEmpty {
                    Text(status.description)
                        .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
                Spacer()
            }
        }
    }

    private func statusColor(_ indicator: ProviderStatusIndicator) -> Color {
        switch indicator {
        case .operational:         return .green
        case .minor, .maintenance: return .yellow
        case .major:               return .orange
        case .critical:            return .red
        case .unknown:             return .gray
        }
    }

    @ViewBuilder
    private var limitsSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                Text(l.limitsOfficial).font(.callout).foregroundStyle(.secondary)
                Spacer(minLength: 0)
                if selectedSnapshot?.providerID == "codex", let status = store.codexLimits {
                    codexMetaRow(status)
                } else if selectedSnapshot?.providerID == "claude_code", let plan = store.limits?.planDisplay {
                    Text(l.plan(plan)).font(.caption).foregroundStyle(.secondary)
                }
            }
            if selectedSnapshot?.providerID == "claude_code", store.limitsAuthExpired {
                claudeAuthExpiredNotice
            } else if selectedSnapshot?.providerID == "claude_code",
                      !store.disableKeychainAccess,
                      store.limits == nil || store.claudeLimitsStale {
                // 자동 폴링은 Keychain 을 안 읽으므로(팝업 방지), 최초/만료 후 공식 한도는 이 원탭으로
                // 사용자가 직접 갱신한다. 프롬프트가 뜨더라도 사용자 행동에 의한 것이라 예상 가능하다.
                claudeLimitsRefreshRow
            }
            if selectedSnapshot?.providerID == "claude_code", let limits = store.limits {
                // 세션 만료 시 표시값은 만료 전 기준 → 흐리게 처리해 "현재 값 아님"을 시각적으로 전달
                VStack(alignment: .leading, spacing: 8) {
                    limitRow(name: l.fiveHourSession, window: limits.fiveHour)
                    forecastRow
                    limitRow(name: l.weekly, window: limits.sevenDay)
                    limitRow(name: l.weeklyOpus, window: limits.sevenDayOpus)
                    limitRow(name: l.weeklySonnet, window: limits.sevenDaySonnet)
                    // 신형 limits[] — 모델별 주간(weekly_scoped) 등 레거시 필드 밖 윈도우
                    ForEach(Array(limits.scopedLimitEntries.enumerated()), id: \.offset) { _, entry in
                        limitRow(
                            name: l.claudeLimitEntry(kind: entry.kind, model: entry.scope?.model?.displayName),
                            window: LimitWindow(utilization: entry.percent, resetsAt: entry.resetsAt))
                    }
                    // 전 프로바이더가 블록을 갖게 됨 — "Claude 현재 5h 블록" 행은 명시 조회
                    if let block = store.snapshots.first(where: { $0.providerID == "claude_code" })?.activeBlock,
                       let end = block.endDate {
                        HStack {
                            Text(l.claudeCurrentBlock)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            Text(TokenFormatter.compact(block.totalTokens))
                                .font(.caption)
                                .monospacedDigit()
                            Spacer()
                            (Text("\(l.reset) ") + Text(end, style: .relative))
                                .font(.caption)
                                .foregroundStyle(.tertiary)
                        }
                    }
                }
                .opacity(store.limitsAuthExpired ? 0.5 : 1)
            }
            if selectedSnapshot?.providerID == "codex",
               let codexStatus = store.codexLimits, codexStatus.hasVisibleLimit {
                let buckets = codexStatus.visibleSnapshots
                // id 는 offset — limitId 가 nil 인 bucket 이 2개 이상이면 \.limitId 는 충돌(행 누락)한다.
                // snapshots 순서는 결정적(sorted)이라 offset 안정. (scopedLimitEntries 와 동일 방식)
                ForEach(Array(buckets.enumerated()), id: \.offset) { _, bucket in
                    // bucket 이 여럿일 때만 구분 라벨 (단일 bucket 사용자는 기존 UI 그대로)
                    if buckets.count > 1 {
                        Text(bucket.bucketDisplayName)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .padding(.top, 2)
                    }
                    codexLimitRow(name: l.codexWindow(bucket.primary?.windowDurationMins), window: bucket.primary)
                    codexLimitRow(name: l.codexWindow(bucket.secondary?.windowDurationMins), window: bucket.secondary)
                    codexSpendLimitRow(bucket.individualLimit)
                }
            }
        }
    }


    /// 한도 % 표시 문자열 — remaining 모드면 남은 %에 자기설명 접미사("남음/left/残り").
    /// 게이지 채움·경고색은 사용률 원값 기준 유지 — 숫자 텍스트만 모드를 따른다.
    private func limitPercentText(_ utilization: Double) -> String {
        let text = TokenFormatter.percent(store.limitDisplayPercent(utilization))
        return store.limitDisplayMode == .remaining ? l.percentRemaining(text) : text
    }

    @ViewBuilder
    private func limitRow(name: String, window: LimitWindow?) -> some View {
        if let window, let utilization = window.utilization {
            usageMeter(name, utilization: utilization, reset: window.resetDate)
        }
    }

    private func usageMeter(_ name: String, utilization: Double, reset: Date?,
                            amount: String? = nil) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text(name).font(.callout)
                if let amount {
                    Text(amount).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                }
                Spacer(minLength: 0)
                if let reset {
                    Label {
                        Text(reset, style: .relative)
                    } icon: {
                        Image(systemName: "clock.arrow.circlepath")
                    }
                    .font(.caption).foregroundStyle(.secondary)
                    .help(l.reset + " · " + reset.formatted(date: .abbreviated, time: .shortened))
                    .accessibilityLabel(Text(l.reset) + Text(" ") + Text(reset, style: .relative))
                }
                Text(limitPercentText(utilization))
                    .font(.callout.monospacedDigit().weight(.medium))
                    .foregroundStyle(limitColor(utilization))
                    .fixedSize()
            }
            limitBar(utilization)
        }
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder
    private func codexMetaRow(_ status: CodexRateLimitStatus) -> some View {
        // plan 은 계정 속성 — bucket 필터와 무관하게 top-level 에서 읽는다 (로그와 동일 소스)
        let planType = status.rateLimits.planType ?? status.visibleSnapshots.first?.planType
        let reached = status.visibleSnapshots.contains { $0.rateLimitReachedType != nil }
        if planType != nil || reached || store.codexLimitsStale {
            HStack(spacing: 8) {
                if let plan = planType {
                    Text(l.plan(plan.prefix(1).uppercased() + String(plan.dropFirst())))
                        .font(.caption.weight(.medium))
                        .foregroundStyle(.secondary)
                }
                if reached {
                    Text(l.limitReached)
                        .font(.caption)
                        .foregroundStyle(.red)
                }
                // 갱신 실패가 15분+ 이어지면 이전 스냅샷임을 노출 (codex TUI stale 임계와 동일)
                if store.codexLimitsStale {
                    staleBadge(updatedAt: store.codexLimitsUpdatedAt)
                }
            }
        }
    }

    /// Claude 세션 만료(401) 안내 — 자동 폴링은 만료 토큰을 스스로 못 고치므로,
    /// "왜 어제 값에 멈췄는지 + 원탭 재시도 + Claude Code 실행 시 자동 갱신" 을 눈에 띄게 노출.
    @ViewBuilder
    private var claudeAuthExpiredNotice: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 6) {
                Image(systemName: "exclamationmark.triangle.fill")
                    .foregroundStyle(.orange)
                Text(l.claudeAuthExpiredTitle)
                    .font(.caption).fontWeight(.semibold)
                Spacer()
                Button {
                    Task { await store.refreshLimitTokenFromKeychain() }
                } label: {
                    if store.isRefreshingLimitToken {
                        ProgressView().controlSize(.small)
                    } else {
                        Text(l.retry)
                    }
                }
                .controlSize(.small)
                .disabled(store.isRefreshingLimitToken)
            }
            Text(l.claudeAuthExpiredHint)
                .font(.caption2).foregroundStyle(.secondary)
        }
        .padding(8)
        .background(Color.orange.opacity(0.12), in: RoundedRectangle(cornerRadius: 8))
    }

    /// Claude 공식 한도 — 최초 로드/만료(stale) 시 사용자가 원탭으로 Keychain 을 읽어 갱신.
    /// 자동 폴링이 Keychain 을 안 읽는 대신 여기서 명시적 사용자 동작으로만 재취득한다.
    @ViewBuilder
    private var claudeLimitsRefreshRow: some View {
        HStack(spacing: 6) {
            if store.limits == nil {
                Text(l.limitsTapToLoad)
                    .font(.caption).foregroundStyle(.secondary)
            } else {
                (Text(l.staleLimits) + Text(" · ") + Text(store.limitsUpdatedAt ?? Date(), style: .relative))
                    .font(.caption).foregroundStyle(.orange)
            }
            Spacer()
            Button {
                Task { await store.refreshLimitTokenFromKeychain() }
            } label: {
                if store.isRefreshingLimitToken {
                    ProgressView().controlSize(.small)
                } else {
                    Text(l.refresh)
                }
            }
            .controlSize(.small)
            .disabled(store.isRefreshingLimitToken)
        }
    }

    /// 한도 스냅샷 갱신 지연 배지 — Claude/Codex 공용 (마지막 성공 시각 상대 표시).
    @ViewBuilder
    private func staleBadge(updatedAt: Date?) -> some View {
        if let updatedAt {
            (Text(l.staleLimits) + Text(" · ") + Text(updatedAt, style: .relative))
                .font(.caption)
                .foregroundStyle(.orange)
        }
    }

    @ViewBuilder
    private func codexLimitRow(name: String, window: CodexRateLimitWindow?) -> some View {
        if let window {
            usageMeter(name, utilization: Double(window.usedPercent), reset: window.resetDate)
        }
    }

    @ViewBuilder
    private func codexSpendLimitRow(_ limit: CodexSpendControlLimit?) -> some View {
        if let limit {
            usageMeter(l.personalSpendLimit, utilization: Double(limit.usedPercent),
                       reset: limit.resetDate, amount: "\(limit.used) / \(limit.limit)")
        }
    }

    /// 한도 소진 예측 — 현재 burn rate 로 5h 한도 100% 도달 시각 외삽
    @ViewBuilder
    private var forecastRow: some View {
        if let forecast = store.fiveHourForecast {
            HStack(spacing: 4) {
                Image(systemName: forecast.beforeReset
                    ? "exclamationmark.triangle.fill" : "checkmark.circle")
                    .font(.caption2)
                Text(forecast.beforeReset
                    ? l.forecastReach(Self.timeFormatter.string(from: forecast.depletionDate))
                    : l.forecastNoReach)
                    .font(.caption)
            }
            .foregroundStyle(forecast.beforeReset ? AnyShapeStyle(.orange) : AnyShapeStyle(.tertiary))
            .padding(.leading, 2)
        }
    }

    private static let timeFormatter: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "HH:mm"
        return f
    }()

    private func limitBar(_ utilization: Double) -> some View {
        let fraction = min(1, max(0, utilization / 100))
        let color = utilization >= store.warnThreshold ? limitColor(utilization) : Color.accentColor
        return GeometryReader { frame in
            Capsule().fill(.quaternary)
                .overlay(alignment: .leading) {
                    Capsule().fill(color).frame(width: frame.size.width * fraction)
                }
        }
        .frame(height: 5)
        .accessibilityHidden(true)
    }

    private func limitColor(_ utilization: Double) -> Color {
        // The small figures need more contrast on light popover material.
        if utilization >= store.critThreshold {
            return scheme == .dark ? .red : Color(red: 0.79, green: 0.12, blue: 0.10)
        }
        if utilization >= store.warnThreshold {
            return scheme == .dark ? .orange : Color(red: 0.64, green: 0.32, blue: 0.01)
        }
        return .primary
    }

    // MARK: 푸터

    private var footer: some View {
        HStack(spacing: 8) {
            if nav.tab == .home {
                Button { Task { await store.refresh() } } label: {
                    HStack(spacing: 5) {
                        if store.isRefreshing {
                            ProgressView().controlSize(.mini).frame(width: 18, height: 22)
                        } else {
                            Image(systemName: "arrow.clockwise").frame(width: 18, height: 22)
                        }
                        if let updated = store.lastUpdated {
                            (Text("\(l.updated) ") + Text(updated, style: .time))
                                .font(.caption).lineLimit(1).minimumScaleFactor(0.85)
                        } else {
                            Text(l.refresh).font(.caption)
                        }
                    }
                    .contentShape(Rectangle())
                }
                .keyboardShortcut("r", modifiers: .command)
                .help(l.refreshNow)
                .accessibilityHint(l.refreshNow)
                .disabled(store.isRefreshing)
                if let error = store.lastErrorDescription {
                    Image(systemName: "exclamationmark.triangle.fill")
                        .foregroundStyle(.orange).help(error).accessibilityLabel(error)
                }
                Spacer(minLength: 0)
            }
            Button { tradeWindow.openTrade() } label: {
                Label(l.trade, systemImage: trade.isActive ? "dot.radiowaves.left.and.right" : "arrow.left.arrow.right")
                    .font(.callout.weight(.medium))
                    .foregroundStyle(Color.accentColor)
                    .padding(.horizontal, 9).frame(height: 25)
                    .background(Color.accentColor.opacity(trade.isActive ? 0.21 : 0.11), in: Capsule())
                    .fixedSize()
            }
            .help(l.trade)
            .keyboardShortcut("t", modifiers: .command)
            if nav.tab != .home { Spacer() }
            Button { nav.openSettings(.devices) } label: {
                Image(systemName: sync.isActive ? "arrow.triangle.2.circlepath" : "laptopcomputer.and.iphone")
                    .foregroundStyle(sync.isActive ? Color.accentColor : Color.secondary)
                    .frame(width: 22, height: 20)
            }.help(l.devices).accessibilityLabel(l.devices)
            Button { nav.openSettings() } label: {
                Image(systemName: "gearshape").frame(width: 22, height: 20)
            }
            .help(l.settings).accessibilityLabel(l.settings)
            .keyboardShortcut(",", modifiers: .command)
            Divider().frame(height: 14)
            Button { NSApplication.shared.terminate(nil) } label: {
                Image(systemName: "power").frame(width: 22, height: 20)
            }.help(l.quit).accessibilityLabel(l.quit)
        }.buttonStyle(.borderless).foregroundStyle(.secondary)
    }
}

/// The bar compares this provider's four token categories only. Some providers
/// also report unclassified usage, so keep the supplied daily total independent.
struct TokenMix: View {
    let daily: DailyUsage
    let l: L

    struct Part {
        let label: String
        let tokens: Int
        let color: Color
    }

    var parts: [Part] {
        [Part(label: l.tokenInput, tokens: daily.inputTokens, color: .blue),
         Part(label: l.tokenOutput, tokens: daily.outputTokens, color: .indigo),
         Part(label: l.cacheWrite, tokens: daily.cacheCreationTokens, color: .orange),
         Part(label: l.cacheRead, tokens: daily.cacheReadTokens, color: .teal)]
    }

    var body: some View {
        let values = parts
        let total = values.reduce(0.0) { $0 + Double(max(0, $1.tokens)) }
        VStack(spacing: 7) {
            if total > 0 {
                GeometryReader { geo in
                    HStack(spacing: 0) {
                        ForEach(values.indices, id: \.self) { i in
                            let part = values[i]
                            part.color.frame(width: geo.size.width * Double(max(0, part.tokens)) / total)
                        }
                    }
                }
                .frame(height: 6)
                .clipShape(Capsule())
                .accessibilityHidden(true)
            }
            HStack(spacing: 6) {
                ForEach(values.indices, id: \.self) { i in
                    let part = values[i]
                    VStack(alignment: .leading, spacing: 3) {
                        HStack(spacing: 4) {
                            Circle().fill(part.color).frame(width: 6, height: 6)
                            Text(part.label).font(.caption).foregroundStyle(.secondary)
                        }
                        Text(TokenFormatter.compact(part.tokens))
                            .font(.callout.monospacedDigit().weight(.medium))
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .lineLimit(1).minimumScaleFactor(0.8)
                    .accessibilityElement(children: .combine)
                    .help(TokenFormatter.grouped(part.tokens))
                }
            }
        }
    }
}

/// Keep direct selection for small sets. A native popup exposes all providers
/// when their names would otherwise need horizontal scrolling.
struct ProviderTabBar: View {
    let snapshots: [ProviderSnapshot]
    let selectedID: String?
    var label = L(.systemDefault).providerLabel
    let onSelect: (String) -> Void

    private var picker: some View {
        Picker(label, selection: Binding(get: { selectedID ?? snapshots.first?.providerID ?? "" },
                                        set: { onSelect($0) })) {
            ForEach(snapshots) { snap in
                Text(snap.displayName).tag(snap.providerID)
            }
        }
        .labelsHidden()
        .controlSize(.small)
    }

    var body: some View {
        ViewThatFits(in: .horizontal) {
            picker.pickerStyle(.segmented).fixedSize()
            picker.pickerStyle(.menu).frame(maxWidth: 154, alignment: .leading)
        }
        .frame(height: 22)
    }
}
