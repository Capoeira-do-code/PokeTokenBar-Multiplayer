extension L {
    private func editionText(_ ko: String, _ en: String, _ ja: String, _ es: String) -> String {
        switch lang {
        case .ko: ko
        case .ja: ja
        case .es: es
        default: en
        }
    }

    var trade: String { editionText("교환", "Trade", "交換", "Intercambio") }
    var devices: String { t("기기 동기화", "Devices", "デバイス同期", "Dispositivos", "Appareils", "Aparelhos", "Geräte", "Устройства", "设备") }
    var backups: String { t("백업", "Saves", "セーブ", "Partidas", "Parties", "Partidas", "Spielstände", "Игры", "存档") }
    var cacheWrite: String { editionText("캐시 쓰기", "Cache write", "キャッシュ書込", "Caché escrita") }
    var cacheRead: String { editionText("캐시 읽기", "Cache read", "キャッシュ読込", "Caché leída") }
    var localActivityHint: String {
        editionText("Codex, Claude Code 등의 로컬 로그를 자동으로 읽습니다.",
          "Activity from local coding tools like Codex and Claude Code appears automatically.",
          "Codex や Claude Code などのローカル利用履歴を自動で読み込みます。",
          "Cuando uses Codex o Claude Code en este equipo, aquí verás el consumo.")
    }
    var tokensTodayEmpty: String {
        editionText("오늘 로컬에서 기록된 사용량이 없습니다.", "No local usage recorded today.",
          "今日のローカル利用記録はありません。", "Sin actividad hoy")
    }
    var searchDex: String { editionText("이름 또는 번호", "Name or number", "名前または番号", "Nombre o número") }
    var noResults: String { editionText("검색 결과 없음", "No matches", "該当なし", "Sin resultados") }
    var sessionBusy: String {
        editionText("진행 중인 교환 또는 동기화를 먼저 완료하세요.", "Finish the active trade or sync first.",
          "先に交換または同期を完了してください。", "Termina primero el intercambio o la sincronización en curso.")
    }
    var gameBalance: String { editionText("게임 토큰", "Game tokens", "ゲームトークン", "Fichas del juego") }
    var eggTitle: String { editionText("토큰 알", "Token Egg", "トークンタマゴ", "Huevo de tokens") }
    var trainerCard: String { editionText("트레이너 카드", "Trainer card", "トレーナーカード", "Ficha de entrenador") }
    var estimatedCost: String { editionText("예상 비용", "Estimated cost", "推定コスト", "Coste estimado") }
    var providerLabel: String { editionText("제공업체", "Provider", "プロバイダ", "Proveedor") }
    var copyCount: String { editionText("토큰 수 복사", "Copy token count", "トークン数をコピー", "Copiar número de tokens") }
    var apiEstimate: String { editionText("API 예상 비용", "Estimated API costs", "API の推定コスト", "Costes estimados de API") }
    func bagTotal(_ count: Int) -> String {
        editionText("도구 \(count)개", count == 1 ? "1 item" : "\(count) items",
          "どうぐ \(count)個", count == 1 ? "1 objeto" : "\(count) objetos")
    }
}

extension L {
    var creditsTitle: String {
        t("크레딧", "Credits", "クレジット", "Créditos", "Crédits", "Créditos", "Credits", "Авторы", "致谢")
    }
    var multiplayerAuthor: String {
        t("멀티플레이 버전 제작", "Multiplayer edition by", "マルチプレイ版の制作", "Edición Multiplayer hecha por",
          "Édition Multiplayer créée par", "Edição Multiplayer feita por", "Multiplayer-Edition von", "Автор версии Multiplayer", "多人版作者")
    }
    var windowsPort: String {
        t("Windows 버전", "Windows port", "Windows 版", "Adaptación para Windows", "Version Windows",
          "Versão para Windows", "Windows-Version", "Версия для Windows", "Windows 版本")
    }
    var originalProject: String {
        t("원작", "Original project", "オリジナル版", "Proyecto original", "Projet original", "Projeto original",
          "Originalprojekt", "Исходный проект", "原始项目")
    }
}

extension L {
    var downloadUpdate: String { editionText("다운로드", "Download", "ダウンロード", "Descargar") }
    var installRestart: String { editionText("설치 후 재시작", "Install & restart", "インストールして再起動", "Instalar y reiniciar") }
    var openRelease: String { editionText("GitHub에서 보기", "View on GitHub", "GitHub で開く", "Ver en GitHub") }
    var updateConnection: String { editionText("GitHub에서 확인할 수 없습니다.", "Couldn’t check GitHub for a verified release.", "GitHub で確認できませんでした。", "No se pudo comprobar la versión en GitHub.") }
    var updateDownloadFailure: String { editionText("다운로드를 확인할 수 없습니다.", "Download or verification failed. Try again.", "ダウンロードを確認できませんでした。", "Falló la descarga o su verificación. Vuelve a intentarlo.") }
    var updateInstallFailure: String { editionText("설치 실패. 쓰기 권한을 확인하세요.", "Couldn’t install. Check the app folder’s write permissions.", "インストールできません。書き込み権限を確認してください。", "No se pudo instalar. Comprueba los permisos de la carpeta de la app.") }
}

extension L {
    var costBreakdown: String { t("토큰 상세", "Token breakdown", "トークン内訳", "Desglose de tokens", "Détail des tokens", "Detalhes de tokens", "Token-Details", "Разбивка токенов", "令牌明细") }
    var estimatedTotal: String { t("예상 합계", "Estimated total", "推定合計", "Total estimado", "Total estimé", "Total estimado", "Geschätzte Summe", "Расчётная сумма", "预估总计") }
    var modelsUsed: String { t("사용 모델", "Models used", "使用モデル", "Modelos usados", "Modèles utilisés", "Modelos usados", "Modelle", "Модели", "已用模型") }
    var bundledPrices: String { t("기본 요금", "Built-in rates", "内蔵料金", "Tarifas incluidas", "Tarifs intégrés", "Tarifas incluídas", "Lokale Preise", "Базовые цены", "内置价格") }
    var offlinePrices: String { t("오프라인", "Offline", "オフライン", "Sin conexión", "Hors ligne", "Offline", "Offline", "Офлайн", "离线") }
    var partialTotal: String { t("부분 합계", "Partial total", "小計", "Total parcial", "Total partiel", "Total parcial", "Teilsumme", "Частичная сумма", "部分合计") }
    var unknownModel: String { t("모델 미상", "Unspecified model", "モデル不明", "Modelo sin identificar", "Modèle inconnu", "Modelo desconhecido", "Unbekanntes Modell", "Модель неизвестна", "未知模型") }
}
