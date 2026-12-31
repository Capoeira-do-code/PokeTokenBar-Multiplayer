import SwiftUI
import UniformTypeIdentifiers

struct SettingsView: View {
    @Environment(PopoverNavigation.self) private var navigation
    @Environment(MacTradeController.self) private var trade
    @Environment(MacSyncController.self) private var sync
    private var sessionBusy: Bool { trade.isActive || sync.isActive }
    @Environment(UsageStore.self) private var store
    @Environment(CompanionStore.self) private var companion
    @Environment(UpdateChecker.self) private var updater
    @Environment(MultiplayerStore.self) private var multiplayer
    /// 팝오버 내부 화면 전환 방식 — sheet/dismiss 를 쓰지 않는다 (PopoverView 의 NOTE 참조)
    var onClose: () -> Void
    /// 기존 컬렉션의 도감으로 돌아가 대표 포켓몬을 고르게 한다.
    var onChooseRepresentative: () -> Void
    @State private var launchAtLogin = LoginItem.isEnabled
    @State private var launchAtLoginError: String?
    @State private var reportError: String?
    @State private var advancedExpanded = false
    @State private var isCheckingUpdate = false
    @State private var didCheckUpdate = false
    private var l: L { companion.l }

    private var isBundledApp: Bool { AppEnv.isBundledApp }

    private var representativeSelectionText: String {
        guard let selected = companion.representativeSpeciesID,
              let species = companion.dexSpecies.first(where: { $0.id == selected }) else {
            return l.representativeFollowCurrent
        }
        return "#\(species.id) \(species.name)\(species.isShiny ? " ✨" : "")"
    }

    /// 세이브 봉투에 남길 출처 표기 — 어느 Mac에서 내보낸 파일인지 나중에 알아보기 위한 것.
    private static var deviceName: String {
        Host.current().localizedName ?? ProcessInfo.processInfo.hostName
    }

    /// 현재 앱 버전 — 업데이트 적용 여부 확인용으로 설정창 하단에 표기.
    private static var appVersion: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "—"
    }

    // MARK: 레이아웃 — 헤더 고정 / 본문 스크롤 / 푸터 고정

    var body: some View {
        @Bindable var navigation = navigation
        VStack(spacing: 0) {
            HStack {
                Button(action: onClose) {
                    Label(l.back, systemImage: "chevron.backward")
                }
                .buttonStyle(.borderless)
                .foregroundStyle(Color.accentColor)
                .keyboardShortcut(.cancelAction)
                Spacer()
            }
            .overlay { Text(l.settings).font(.headline).accessibilityAddTraits(.isHeader) }
            .padding(.horizontal, PopoverMetrics.padding)
            .padding(.top, PopoverMetrics.padding)
            .padding(.bottom, 10)
            Picker(l.settings, selection: $navigation.settingsPage) {
                Text(l.generalSectionTitle).tag(PopoverNavigation.SettingsPage.general)
                Text(l.devices).tag(PopoverNavigation.SettingsPage.devices)
                Text(l.backups).tag(PopoverNavigation.SettingsPage.saves)
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .frame(width: PopoverMetrics.contentWidth)
            .padding(.bottom, 2)
            if navigation.settingsPage == .saves {
                ViewThatFits(in: .vertical) {
                    settingsContent.fixedSize(horizontal: false, vertical: true)
                    ScrollView { settingsContent }
                }
                .frame(maxHeight: 484)
                .fixedSize(horizontal: false, vertical: true)
            } else {
                ScrollView { settingsContent }
                    .frame(height: 484)
                    .id(navigation.settingsPage)
            }
            Divider()
            footer
        }
    }

    private var settingsContent: some View {
        VStack(alignment: .leading, spacing: 16) {
            switch navigation.settingsPage {
            case .general:
                generalGroup(store)
                menuBarGroup(store)
                floatingPetGroup(store)
                notificationsGroup(store)
                updateGroup(store)
                advancedGroup(store)
                aboutSupportGroup
            case .devices:
                SyncSettingsView()
            case .saves:
                transferGroup(store)
                if sessionBusy {
                    Label(l.sessionBusy, systemImage: "lock.fill").font(.callout)
                }
            }
        }
        .padding(PopoverMetrics.padding)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var footer: some View {
        HStack(spacing: 12) {
            Text(isBundledApp ? "PokeTokenBar \(Self.appVersion)" : "PokeTokenBar")
                .foregroundStyle(.secondary)
            Spacer(minLength: 4)
            footerLink("GitHub", "https://github.com/Capoeira-do-code/PokeTokenBar-Multiplayer")
            footerLink(l.session("Issues", "Incidencias"), "https://github.com/Capoeira-do-code/PokeTokenBar-Multiplayer/issues")
        }
        .font(.caption)
        .padding(.horizontal, PopoverMetrics.padding)
        .padding(.vertical, 10)
    }

    // MARK: 그룹 섹션

    @ViewBuilder
    private func generalGroup(_ store: UsageStore) -> some View {
        @Bindable var store = store
        InsetSection(title: nil) {
            groupRow {
                Text(l.language)
                Spacer()
                Picker(l.language, selection: Binding(
                    get: { companion.language },
                    set: { companion.setLanguage($0); store.localizationLanguage = $0 })) {
                    ForEach(AppLanguage.allCases, id: \.self) { Text($0.label).tag($0) }
                }
                .labelsHidden().pickerStyle(.menu).fixedSize()
            }
            InsetDivider()
            groupRow {
                Text(l.representativePokemonLabel)
                    .lineLimit(1).minimumScaleFactor(0.75)
                    .frame(maxWidth: .infinity, alignment: .leading)
                Menu {
                    Button {
                        _ = companion.setRepresentativeSpeciesID(nil)
                    } label: {
                        if companion.representativeSpeciesID == nil {
                            Label(l.representativeFollowCurrent, systemImage: "checkmark")
                        } else {
                            Text(l.representativeFollowCurrent)
                        }
                    }
                    Button(l.representativeChooseFromDex, action: onChooseRepresentative)
                } label: {
                    Text(representativeSelectionText).lineLimit(1).truncationMode(.tail)
                }
                .controlSize(.small)
                .accessibilityLabel(l.representativePokemonLabel)
                .accessibilityValue(representativeSelectionText)
                .frame(width: 150, alignment: .trailing)
                .layoutPriority(1)
            }
            InsetDivider()
            groupRow {
                Text(l.refreshInterval)
                Spacer()
                Picker(l.refreshInterval, selection: $store.refreshInterval) {
                    ForEach(UsageStore.intervalPresets, id: \.value) { Text(l.intervalLabel($0.value)).tag($0.value) }
                }
                .labelsHidden().pickerStyle(.menu).fixedSize()
            }
            InsetDivider()
            groupRow {
                Text(l.limitDisplayModeLabel)
                Spacer()
                Picker(l.limitDisplayModeLabel, selection: $store.limitDisplayMode) {
                    Text(l.limitDisplayUsed).tag(UsageStore.LimitDisplayMode.used)
                    Text(l.limitDisplayRemaining).tag(UsageStore.LimitDisplayMode.remaining)
                }
                .labelsHidden().pickerStyle(.segmented).fixedSize()
            }
            InsetDivider()
            groupRow {
                VStack(alignment: .leading, spacing: 3) {
                    Text(l.launchAtLogin)
                    if !isBundledApp {
                        Text(l.bundledOnly).font(.caption).foregroundStyle(.secondary)
                    }
                    if let launchAtLoginError {
                        Text(launchAtLoginError).font(.caption).foregroundStyle(.red)
                    }
                }
                Spacer()
                Toggle(l.launchAtLogin, isOn: $launchAtLogin)
                    .labelsHidden().toggleStyle(.switch).controlSize(.small)
                    .disabled(!isBundledApp)
                    .onChange(of: launchAtLogin) { _, newValue in
                        do {
                            try LoginItem.setEnabled(newValue)   // KeepAlive 에이전트(로그인 실행+크래시 재실행)
                            launchAtLoginError = nil
                        } catch {
                            launchAtLoginError = "\(error.localizedDescription)"
                            launchAtLogin = LoginItem.isEnabled
                        }
                    }
            }
        }
    }

    @ViewBuilder
    private func menuBarGroup(_ store: UsageStore) -> some View {
        @Bindable var store = store
        VStack(alignment: .leading, spacing: 6) {
            InsetSection(title: l.menuBarSectionTitle, symbol: "menubar.rectangle") {
                SettingsToggle(title: l.todayTokensShort, isOn: $store.showTokensInMenu)
                InsetDivider()
                SettingsToggle(title: l.todayCost, hint: l.costEstimateNote, isOn: $store.showCostInMenu)
                InsetDivider()
                SettingsToggle(title: l.limitPercent, isOn: $store.showLimitInMenu)
            }
            Text(l.allOffHint).font(.caption).foregroundStyle(.secondary).padding(.horizontal, 4)
        }
    }

    @ViewBuilder
    private func floatingPetGroup(_ store: UsageStore) -> some View {
        @Bindable var store = store
        InsetSection(title: l.floatingPetSectionTitle, symbol: "pawprint.fill") {
            SettingsToggle(title: l.floatingPetEnableLabel, hint: l.floatingPetHint,
                           isOn: $store.floatingPetEnabled)
            if store.floatingPetEnabled {
                InsetDivider()
                groupRow {
                    Text(l.floatingPetSizeLabel).font(.callout)
                    Slider(value: $store.floatingPetSize, in: 48...192, step: 8)
                        .accessibilityLabel(l.floatingPetSizeLabel)
                    Text("\(Int(store.floatingPetSize))px")
                        .font(.caption).monospacedDigit().frame(width: 44, alignment: .trailing)
                }
                InsetDivider()
                SettingsToggle(title: l.floatingPetBubbleAlertsLabel, isOn: $store.floatingPetBubbleAlerts)
            }
        }
    }

    @ViewBuilder
    private func notificationsGroup(_ store: UsageStore) -> some View {
        @Bindable var store = store
        InsetSection(title: l.notificationsSection, symbol: "bell.fill") {
            SettingsToggle(title: l.limitNotificationsLabel, isOn: $store.limitNotifications)
            if store.limitNotifications {
                InsetDivider()
                groupRow {
                    Text(l.warning).font(.callout)
                    Slider(value: $store.warnThreshold, in: 50...95, step: 5)
                        .accessibilityLabel(l.warning)
                    Text(TokenFormatter.percent(store.warnThreshold))
                        .font(.caption).monospacedDigit().frame(width: 38, alignment: .trailing)
                }
                InsetDivider()
                groupRow {
                    Text(l.critical).font(.callout)
                    Slider(value: $store.critThreshold, in: 80...100, step: 5)
                        .accessibilityLabel(l.critical)
                    Text(TokenFormatter.percent(store.critThreshold))
                        .font(.caption).monospacedDigit().frame(width: 38, alignment: .trailing)
                }
            }
            InsetDivider()
            SettingsToggle(title: l.companionNotificationsLabel, isOn: $store.companionNotifications)
            InsetDivider()
            SettingsToggle(title: l.statusChecksLabel, hint: l.statusChecksHint,
                           isOn: $store.statusChecksEnabled)
        }
    }

    @ViewBuilder
    private func updateGroup(_ store: UsageStore) -> some View {
        @Bindable var store = store
        InsetSection(title: l.updateSectionTitle, symbol: "arrow.triangle.2.circlepath") {
            SettingsToggle(title: l.updateNotificationsLabel, isOn: $store.updateNotificationsEnabled)
            InsetDivider()
            groupRow {
                Text(l.checkForUpdatesLabel)
                Spacer()
                Button {
                    isCheckingUpdate = true
                    Task {
                        await updater.check(minInterval: 0)   // 수동 확인 — 레이트리밋 우회(강제 조회)
                        isCheckingUpdate = false
                        didCheckUpdate = true
                    }
                } label: {
                    if isCheckingUpdate {
                        ProgressView().controlSize(.small)
                    } else {
                        Text(l.checkNowButton)
                    }
                }
                .disabled(isCheckingUpdate)
            }
            // 확인 결과 — 알림을 꺼둔 사용자도 여기서 새 버전을 알고 바로 적용할 수 있게 업데이트 버튼을 함께 노출.
            if didCheckUpdate, !isCheckingUpdate {
                InsetDivider()
                groupRow {
                    if let version = updater.available?.version {
                        Text(l.updateFound(version)).font(.caption).foregroundStyle(.orange)
                        Spacer()
                        Button(l.updateButton) { updater.applyUpdate() }.controlSize(.small)
                    } else {
                        Text(l.upToDate(Self.appVersion)).font(.caption).foregroundStyle(.secondary)
                        Spacer()
                    }
                }
            }
        }
    }

    /// 백업 & 이전 — 새 Mac으로 옮길 때 쓰는 세이브 파일 내보내기/불러오기.
    /// 사용자가 상태 파일 경로를 직접 찾아다니지 않도록, 저장 위치와 불러올 파일 모두 표준
    /// 파일 선택창으로 고르게 한다.
    @ViewBuilder
    private func transferGroup(_ store: UsageStore) -> some View {
        InsetSection(title: l.trainerCard, symbol: "person.crop.circle") {
            groupRow {
                Image(systemName: "person.crop.circle")
                    .font(.title).foregroundStyle(.secondary)
                VStack(alignment: .leading, spacing: 3) {
                    Text(multiplayer.displayName).font(.headline).lineLimit(1)
                    Text("ID " + multiplayer.identity.profileID.uuidString.prefix(8))
                        .font(.caption.monospaced()).foregroundStyle(.secondary)
                        .textSelection(.enabled)
                }
                Spacer(minLength: 0)
                VStack(alignment: .trailing, spacing: 3) {
                    Text(l.dexSpeciesTotal(companion.dexSpecies.count))
                    Label(TokenFormatter.compact(companion.availableTokens), systemImage: "bag")
                        .monospacedDigit()
                        .accessibilityLabel(l.gameBalance)
                        .accessibilityValue(TokenFormatter.grouped(companion.availableTokens))
                        .help(l.gameBalance)
                }
                .font(.caption).foregroundStyle(.secondary)
            }
        }
        InsetSection(title: l.transferSectionTitle, symbol: "externaldrive.fill") {
            groupRow {
                VStack(alignment: .leading, spacing: 3) {
                    Text(l.exportSaveLabel)
                    Text(l.exportSaveHint).font(.caption).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer()
                Button(l.exportSaveButton) { exportSave() }.controlSize(.small)
            }
            InsetDivider()
            groupRow {
                VStack(alignment: .leading, spacing: 3) {
                    Text(l.importSaveLabel)
                    Text(l.importSaveHint).font(.caption).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer()
                Button(l.importSaveButton) { importSave(store) }
                    .controlSize(.small).disabled(sessionBusy)
            }
        }
    }

    @ViewBuilder
    private func advancedGroup(_ store: UsageStore) -> some View {
        @Bindable var store = store
        InsetSection(title: nil) {
            Button {
                withAnimation(.easeInOut(duration: 0.15)) { advancedExpanded.toggle() }
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: "chevron.forward")
                        .font(.caption).foregroundStyle(.secondary)
                        .rotationEffect(.degrees(advancedExpanded ? 90 : 0))
                    Text(l.advancedDisclosureLabel)
                    Spacer()
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .padding(.horizontal, 12).padding(.vertical, 9)

            if advancedExpanded {
                InsetDivider()
                SettingsToggle(title: l.disableKeychain, hint: l.disableKeychainHint,
                               isOn: $store.disableKeychainAccess)
                InsetDivider()
                groupRow {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(l.refreshLimitToken)
                        Text(l.onlyOnPress).font(.caption).foregroundStyle(.secondary)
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
                    .accessibilityLabel(l.refreshLimitToken)
                    .disabled(store.disableKeychainAccess || store.isRefreshingLimitToken)
                }
                if let limitTokenRefreshError = store.limitTokenRefreshError {
                    Text(limitTokenRefreshError)
                        .font(.caption).foregroundStyle(.orange).lineLimit(2)
                        .padding(.horizontal, 12).padding(.bottom, 6)
                }
                InsetDivider()
                Text(l.aggregationNote)
                    .font(.caption).foregroundStyle(.secondary)
                    .padding(.horizontal, 12).padding(.vertical, 8)
            }
        }
    }

    private var aboutSupportGroup: some View {
        InsetSection(title: l.aboutSupportSectionTitle, symbol: "info.circle") {
            groupRow {
                VStack(alignment: .leading, spacing: 3) {
                    Text(l.reportProblem)
                    Text(l.reportAttachHint).font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Button {
                    reportProblem()
                } label: {
                    Label(l.reportProblem, systemImage: "envelope").labelStyle(.iconOnly)
                }
                .help(l.reportProblem)
            }
            InsetDivider()
            // 로그 파일 보기 — 문제 제보 시 바로 첨부할 수 있게 같은 그룹에 둔다(고급 접기 밖).
            groupRow {
                Text(l.showLogFile)
                Spacer()
                Button("Finder") {
                    NSWorkspace.shared.activateFileViewerSelecting([AppLog.logFileURL])
                }
            }
            if let reportError {
                Text(reportError)
                    .font(.caption).foregroundStyle(.orange).textSelection(.enabled)
                    .padding(.horizontal, 12).padding(.bottom, 6)
            }
        }
    }

    // MARK: 공용 빌더

    private func groupRow<Content: View>(@ViewBuilder _ content: () -> Content) -> some View {
        HStack(spacing: 8) { content() }
            .padding(.horizontal, 12).padding(.vertical, 8)
            .frame(minHeight: 36)
    }

    @ViewBuilder
    private func footerLink(_ title: String, _ urlString: String) -> some View {
        if let url = URL(string: urlString) {
            Link(title, destination: url)
                .foregroundStyle(.secondary)
                .help(urlString)
        }
    }

    // MARK: 동작

    /// 문제점 알리기 — 진단 정보(버전·macOS)가 채워진 리포트 메일을 기본 메일 앱으로 연다.
    /// 메일 앱이 없거나 열기에 실패하면 수신 주소를 안내(복사 가능)한다.
    private func reportProblem() {
        let subject = l.reportMailSubject(Self.appVersion)
        let body = l.reportMailBody(
            version: Self.appVersion,
            os: ProcessInfo.processInfo.operatingSystemVersionString)
        guard let url = SupportMail.mailtoURL(subject: subject, body: body),
              NSWorkspace.shared.open(url) else {
            reportError = l.reportMailFallback(SupportMail.address)
            return
        }
        reportError = nil
    }

    // MARK: 세이브 이전
    //
    // 결과를 인라인 텍스트로 못 보여주는 이유: 팝오버가 `.transient` 라 파일 선택창이 키 윈도우가 되는
    // 순간 닫히고, popoverDidClose 가 호스팅 컨트롤러를 해제해 이 뷰(@State 포함)가 사라진다.
    // → 성공은 Finder 노출(로그 파일 보기와 같은 방식), 그 외는 알림창으로 알린다.
    //
    // 활성화는 `activate(ignoringOtherApps: true)` 여야 한다 — 이 앱은 LSUIElement 라 백그라운드에서
    // `NSApp.activate()`(협조적 활성화)가 무시된다. 실측: activate() 는 isActive=false 로 최전면이 안 바뀌고
    // (패널이 다른 창 뒤에 떠 사용자가 못 찾는다), ignoringOtherApps 만 전면화된다.
    // `NSRunningApplication.current.activate(.activateAllWindows)` 도 같은 이유로 실패한다.
    // 레포의 다른 활성화 지점(PokeTokenBarApp·FloatingPetPanel)도 같은 형태다 — 통일해서 유지할 것.

    private func exportSave() {
        let panel = NSSavePanel()
        panel.title = l.exportSaveLabel
        panel.nameFieldStringValue = companion.suggestedExportFileName
            .replacingOccurrences(of: ".json", with: ".ptbsave")
        panel.allowedContentTypes = [UTType(filenameExtension: "ptbsave") ?? .json, .json]
        panel.canCreateDirectories = true
        NSApp.activate(ignoringOtherApps: true)
        guard panel.runModal() == .OK, let url = panel.url else { return }
        do {
            let data = try multiplayer.currentPortableSave().encoded()
            try data.write(to: url, options: .atomic)
            NSWorkspace.shared.activateFileViewerSelecting([url])
        } catch {
            presentAlert(title: l.exportSaveLabel, message: error.localizedDescription, style: .warning)
        }
    }

    /// Cap the read itself, including when a file grows after the panel opens.
    static func readSave(at url: URL) throws -> Data {
        let handle = try FileHandle(forReadingFrom: url)
        defer { try? handle.close() }
        let limit = SaveTransfer.maxFileBytes
        let data = try handle.read(upToCount: limit + 1) ?? Data()
        guard data.count <= limit else {
            throw SaveTransferError.fileTooLarge(bytes: data.count, limit: limit)
        }
        return data
    }

    private func importSave(_ store: UsageStore) {
        let panel = NSOpenPanel()
        panel.title = l.importSaveLabel
        panel.allowedContentTypes = [UTType(filenameExtension: "ptbsave") ?? .json, .json]
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        NSApp.activate(ignoringOtherApps: true)
        guard panel.runModal() == .OK, let url = panel.url else { return }

        let decoded: PortableTransfer.Decoded
        do {
            decoded = try companion.decodedTransfer(
                try Self.readSave(at: url), appVersion: Self.appVersion,
                deviceName: Self.deviceName)
        } catch {
            presentAlert(title: l.importSaveLabel, message: l.importErrorMessage(error), style: .warning)
            return
        }
        let envelope = decoded.envelope
        let incoming = SaveSummary(state: envelope.state)

        // 고른 즉시 덮어쓰지 않는다 — 무엇이 대체되는지 수치로 보여주고 한 번 더 확인받는다.
        let current = companion.transferSummary
        let confirm = NSAlert()
        confirm.alertStyle = .warning
        confirm.messageText = l.importConfirmTitle
        confirm.informativeText = l.importConfirmBody(
            incomingDex: incoming.dexCount,
            incomingTokens: TokenFormatter.compact(incoming.lifetimeTokens),
            exportedAt: Self.exportedAtText(envelope.exportedAt),
            sourceDevice: envelope.sourceDevice,
            currentDex: current.dexCount,
            currentTokens: TokenFormatter.compact(current.lifetimeTokens))
            + (decoded.notes.isEmpty ? "" : "\n\n" + decoded.notes.map { "• \($0)" }.joined(separator: "\n"))
        confirm.addButton(withTitle: l.importConfirmReplace)
        confirm.addButton(withTitle: l.cancel)
        // 파괴적 동작을 기본 버튼으로 두지 않는다(Return 한 번에 진행이 대체되지 않게).
        // 규칙 자체는 ImportConfirmPolicy 에 있고 여기선 적용만 한다 — NSAlert 구성은 테스트 불가라
        // 순서가 뒤바뀌어도 잡을 자동 경로가 없기 때문이다.
        for (index, button) in confirm.buttons.enumerated() {
            button.keyEquivalent = ImportConfirmPolicy.keyEquivalent(forButtonAt: index)
        }
        guard confirm.runModal() == .alertFirstButtonReturn else { return }

        // The modal panels run nested event loops. A trusted device may have
        // connected since the button was clicked.
        guard !sessionBusy else {
            presentAlert(title: l.importSaveLabel, message: l.sessionBusy, style: .warning)
            return
        }
        sync.shutdown()
        defer { sync.startLocalService() }
        do {
            try companion.applySave(envelope,
                                    todayTokensByProvider: store.todayTokensByProvider,
                                    todayDate: LocalUsageReader.todayKey(),
                                    hasUsageData: store.hasUsageData)
            try PortableTransfer.commitMetadata(decoded.portable)
            try multiplayer.reloadAfterImport()
        } catch {
            presentAlert(title: l.importSaveLabel, message: l.importErrorMessage(error), style: .warning)
            return
        }
        presentAlert(title: l.importSaveLabel,
                     message: l.importSaveDone(dex: incoming.dexCount,
                                               tokens: TokenFormatter.compact(incoming.lifetimeTokens)),
                     style: .informational)
    }

    /// 확인창에 보일 내보낸 시각 — 사용자 로케일 기준 짧은 표기.
    private static func exportedAtText(_ date: Date) -> String {
        let f = DateFormatter()
        f.dateStyle = .medium
        f.timeStyle = .short
        return f.string(from: date)
    }

    private func presentAlert(title: String, message: String, style: NSAlert.Style) {
        let alert = NSAlert()
        alert.alertStyle = style
        alert.messageText = title
        alert.informativeText = message
        alert.addButton(withTitle: l.close)
        NSApp.activate(ignoringOtherApps: true)
        alert.runModal()
    }
}
