"""UI strings in Korean, English and Spanish.

Save files always store the English keys for rarity and nature — only the
display is translated, so switching languages never rewrites or invalidates a
save.
"""

from __future__ import annotations

import locale


def default_language() -> str:
    """Use the desktop locale only when creating a new configuration."""
    try:
        language = (locale.getlocale()[0] or "").split("_", 1)[0].lower()
    except ValueError:
        return "en"
    return {"spanish": "es", "korean": "ko", "es": "es", "ko": "ko"}.get(language, "en")


_LANG = default_language()


def set_lang(lang: str) -> None:
    global _LANG
    _LANG = lang if lang in ("ko", "en", "es") else "en"


def lang() -> str:
    return _LANG


def t(key: str, **kw) -> str:
    entry = STRINGS.get(key)
    if entry is None:
        return key
    text = entry.get(_LANG) or entry.get("en") or key
    return text.format(**kw) if kw else text


def rarity(name: str) -> str:
    return RARITY.get(name, {}).get(_LANG, name)


def nature(name: str) -> str:
    return NATURE.get(name, {}).get(_LANG, name)


RARITY = {
    "Common":    {"ko": "흔함",      "en": "Common", "es": "Común"},
    "Uncommon":  {"ko": "조금 귀함",  "en": "Uncommon", "es": "Poco común"},
    "Rare":      {"ko": "귀함",      "en": "Rare", "es": "Raro"},
    "Very Rare": {"ko": "매우 귀함",  "en": "Very Rare", "es": "Muy raro"},
    "Legendary": {"ko": "전설",      "en": "Legendary", "es": "Legendario"},
}

# Official Korean nature names.
_NATURE_KO = {
    "Hardy": "노력", "Lonely": "외로움", "Brave": "용감", "Adamant": "고집",
    "Naughty": "개구쟁이", "Bold": "대담", "Docile": "온순", "Relaxed": "무사태평",
    "Impish": "장난꾸러기", "Lax": "촐랑", "Timid": "겁쟁이", "Hasty": "성급",
    "Serious": "성실", "Jolly": "명랑", "Naive": "천진난만", "Modest": "조심",
    "Mild": "의젓", "Quiet": "냉정", "Bashful": "수줍음", "Rash": "덜렁",
    "Calm": "차분", "Gentle": "얌전", "Sassy": "건방", "Careful": "신중",
    "Quirky": "변덕",
}
_NATURE_ES = {
    "Hardy": "Fuerte", "Lonely": "Huraña", "Brave": "Audaz", "Adamant": "Firme",
    "Naughty": "Pícara", "Bold": "Osada", "Docile": "Dócil", "Relaxed": "Plácida",
    "Impish": "Agitada", "Lax": "Floja", "Timid": "Miedosa", "Hasty": "Activa",
    "Serious": "Seria", "Jolly": "Alegre", "Naive": "Ingenua", "Modest": "Modesta",
    "Mild": "Afable", "Quiet": "Mansa", "Bashful": "Tímida", "Rash": "Alocada",
    "Calm": "Serena", "Gentle": "Amable", "Sassy": "Grosera", "Careful": "Cauta",
    "Quirky": "Rara",
}
NATURE = {k: {"ko": v, "en": k, "es": _NATURE_ES[k]} for k, v in _NATURE_KO.items()}


STRINGS: dict[str, dict[str, str]] = {
    "Starting LAN service": {"en": "Starting LAN service", "es": "Iniciando la red local…"},
    "Starting cloudflared Quick Tunnel": {"en": "Starting cloudflared Quick Tunnel", "es": "Abriendo un túnel de Cloudflare…"},
    "Waiting through encrypted Quick Tunnel": {"en": "Waiting through encrypted Quick Tunnel", "es": "Túnel listo. Comparte el código en privado."},
    "Waiting for the other trainer": {"en": "Waiting for the other trainer", "es": "Esperando al otro entrenador…"},
    "Waiting for paired profile": {"en": "Waiting for paired profile", "es": "Esperando al otro dispositivo…"},
    "Connecting": {"en": "Connecting", "es": "Conectando…"},
    "Connected": {"en": "Connected", "es": "Conectado"},
    "Authenticating": {"en": "Authenticating", "es": "Verificando identidad…"},
    "Authenticating one-use code": {"en": "Authenticating one-use code", "es": "Verificando código…"},
    "Cancelled": {"en": "Cancelled", "es": "Sesión cancelada"},
    "Cancelled by the other trainer": {"en": "Cancelled by the other trainer", "es": "El otro entrenador ha cancelado la sesión."},
    "Connected; reconciling": {"en": "Preparing preview", "es": "Preparando vista previa…"},
    "Review and approve the sync preview": {"en": "Review and approve the sync preview", "es": "Revisa los cambios antes de aprobar."},
    "Waiting for the other device to approve": {"en": "Waiting for the other device to approve", "es": "Falta la aprobación del otro dispositivo."},
    "shop.hint": {"en": "Use the game tokens you earn while coding.", "es": "Compra con las fichas que ganas al programar.", "ko": "코딩으로 얻은 게임 토큰으로 구매하세요."},
    "bag.hatch": {"en": "You can use candies and mints once your egg hatches.", "es": "Podrás usar caramelos y mentas cuando eclosione el huevo.", "ko": "알이 부화하면 사탕과 민트를 사용할 수 있어요."},
    "bag.count": {"en": "Items  ·  {n}", "es": "Objetos  ·  {n}", "ko": "도구  ·  {n}"},
    "dex.first": {"en": "Your first companion", "es": "Tu primer compañero", "ko": "첫 파트너"},
    "dex.grow": {"en": "View progress", "es": "Ver progreso", "ko": "진행 상황 보기"},
    "home.updated": {"en": "Last update  {time}", "es": "Última lectura  {time}", "ko": "최근 확인  {time}"},
    "home.companion": {"en": "Companion", "es": "Mi compañero", "ko": "내 파트너"},
    "home.wallet": {"en": "Game tokens", "es": "Fichas del juego", "ko": "게임 토큰"},
    "home.usage": {"en": "Token usage", "es": "Uso de tokens", "ko": "토큰 사용량"},
    "home.today_tokens": {"en": "Today’s tokens", "es": "Tokens de hoy", "ko": "오늘 사용한 토큰"},
    "home.today_label": {"en": "Today", "es": "Hoy", "ko": "오늘"},
    "home.month": {"en": "30 days", "es": "30 días", "ko": "30일"},
    "home.lifetime": {"en": "All time", "es": "Total", "ko": "전체"},
    "home.activity": {"en": "Daily activity", "es": "Actividad diaria", "ko": "일간 활동"},
    "home.day_detail": {"en": "{day}   ·   {amount} tokens", "es": "{day}   ·   {amount} tokens", "ko": "{day}   ·   {amount} 토큰"},
    "home.limits": {"en": "Usage limits", "es": "Límites de uso", "ko": "사용 한도"},
    "home.weekdays": {"en": "Mon Tue Wed Thu Fri Sat Sun", "es": "Lun Mar Mié Jue Vie Sáb Dom", "ko": "월 화 수 목 금 토 일"},
    "home.no_estimate": {"en": "Not priced", "es": "Sin estimación", "ko": "비용 미산정"},
    "home.retry": {"en": "Retry", "es": "Reintentar", "ko": "다시 시도"},
    "set.appearance": {"en": "Desktop and appearance", "es": "Escritorio y aspecto", "ko": "화면 설정"},
    "set.animate": {"en": "Animate tray icon", "es": "Animar icono de la bandeja", "ko": "트레이 아이콘 애니메이션"},
    "trade.selected_live": {"en": "✓ SELECTED LIVE", "es": "✓ EN OFERTA", "ko": "✓ 선택됨"},
    "trade.no_items": {"en": "None", "es": "Ninguno", "ko": "없음"},
    "trade.invalid_amount": {"en": "Enter whole, non-negative amounts within your balance.", "es": "Introduce cantidades enteras positivas o cero, sin superar tu saldo.", "ko": "잔액 범위 내에서 0 이상의 정수를 입력하세요."},
    "trade.invalid_selection": {"en": "Your selection changed. Review your offer again.", "es": "Tu selección ha cambiado. Revisa la oferta.", "ko": "선택이 변경되었습니다. 제안을 다시 확인하세요."},
    "trade.invite": {"en": "Paste a PTB1 code", "es": "Pega un código PTB1", "ko": "PTB1 코드 붙여넣기"},
    "trade.empty": {"en": "Your tradeable Pokémon will appear here.", "es": "Aquí aparecerán tus Pokémon disponibles.", "ko": "교환할 수 있는 포켓몬이 여기에 표시됩니다."},
    "trade.peer_empty": {"en": "No Pokémon available.", "es": "No hay Pokémon disponibles.", "ko": "포켓몬이 없습니다."},
    "trade.copied": {"en": "Copied", "es": "Copiado", "ko": "복사됨"},
    "transfer.busy": {"en": "Finish the trade or device sync before importing.", "es": "Termina el intercambio o la sincronización antes de importar.", "ko": "교환이나 동기화를 마친 후 가져오세요."},
    "shop.confirm_egg": {"en": "This will send off your current companion and start a new egg. Continue?", "es": "Tu compañero actual se irá y empezarás con un huevo nuevo. ¿Continuar?", "ko": "지금 파트너를 보내고 새 알로 시작할까요?"},
    "shop.owned": {"en": "Owned  ×{n}", "es": "En la bolsa  ×{n}", "ko": "보유  ×{n}"},
    # --- device synchronization ---
    "tab.sync":         {"ko": "Devices & Sync", "en": "Devices & Sync", "es": "Dispositivos y sincronización"},
    "sync.title":       {"ko": "Devices & confirmed sync", "en": "Devices & confirmed sync", "es": "Sincronizar dispositivos"},
    "sync.help":        {"ko": "Sync merges immutable game events between two devices on the same profile. Use LAN directly, or a fresh PTBSYNC1 Quick Tunnel code over the Internet. Both devices must review and approve before either save changes.",
                         "en": "Sync merges immutable game events between two devices on the same profile. Use LAN directly, or a fresh PTBSYNC1 Quick Tunnel code over the Internet. Both devices must review and approve before either save changes.", "es": "Usa el mismo perfil en ambos dispositivos. Conéctalos por red local o comparte un código PTBSYNC1 de un solo uso por Internet. Revisa y aprueba los cambios en los dos antes de guardarlos."},
    "sync.host":        {"ko": "Host LAN", "en": "Host LAN", "es": "Crear en LAN"},
    "sync.host_remote": {"ko": "Host Internet", "en": "Host Internet", "es": "Crear en Internet"},
    "sync.join":        {"ko": "Connect", "en": "Connect", "es": "Conectar"},
    "sync.copy":        {"ko": "Copy code", "en": "Copy code", "es": "Copiar código"},
    "sync.cancel":      {"ko": "Cancel", "en": "Cancel", "es": "Cancelar"},
    "sync.approve":     {"ko": "Approve combined save", "en": "Approve combined save", "es": "Aprobar partida combinada"},
    "sync.steps":       {"ko": "1  Connect both devices   →   2  Review changes   →   3  Approve on BOTH devices", "en": "1  Connect both devices   →   2  Review changes   →   3  Approve on BOTH devices", "es": "1  Conectar   →   2  Revisar cambios   →   3  Aprobar en ambos"},
    "sync.approve_hint": {"ko": "The button unlocks after the preview is ready.", "en": "The button unlocks after the preview is ready.", "es": "Podrás aprobar cuando aparezca la vista previa."},
    "sync.wait_peer":   {"ko": "This device approved · now approve on {name}.", "en": "This device approved · now approve on {name}.", "es": "Ya has aprobado. Falta confirmar en {name}."},
    "sync.peer_ready":  {"ko": "{name} approved · review and approve this device.", "en": "{name} approved · review and approve this device.", "es": "{name} ha aprobado. Revisa y aprueba aquí."},
    "sync.done":        {"ko": "✓ Both devices saved the same combined state.", "en": "✓ Both devices saved the same combined state.", "es": "✓ Ambos dispositivos guardaron la partida combinada."},
    "sync.conflict_title": {"ko": "Choose which save to keep", "en": "Choose which save to keep", "es": "Elige la partida que quieres conservar"},
    "sync.conflict_choice": {"ko": "Both devices changed this game.\n\nYes — keep the combined save with valid progress from both devices.\nNo — keep the local save unchanged and cancel sync.\nCancel — return to the preview.\n\nTo keep only the other device's save, cancel and import its backup from Transfer.", "en": "Both devices changed this game.\n\nYes — keep the combined save with valid progress from both devices.\nNo — keep the local save unchanged and cancel sync.\nCancel — return to the preview.\n\nTo keep only the other device's save, cancel and import its backup from Transfer.", "es": "Ambos dispositivos tienen cambios.\n\nSí — combinar el progreso válido de ambos.\nNo — conservar esta partida y cancelar la sincronización.\nCancelar — volver a la vista previa.\n\nPara conservar solo la otra partida, cancela e importa su copia."},
    "sync.waiting":     {"ko": "Connect another device to preview the changes here.", "en": "Connect another device to preview the changes here.", "es": "Conecta otro dispositivo para ver aquí los cambios."},
    "sync.preview":     {"ko": "Incoming events: {incoming}\nOutgoing events: {outgoing}\nProgression delta: {progress}\nPokemon gained / removed: {gained} / {removed}\nTrades gained: {trades}\nGame-token delta: {currency}\nRecovery XP: {recovery}\n\nReconciliation notes:\n{notes}",
                         "en": "Incoming events: {incoming}\nOutgoing events: {outgoing}\nProgression delta: {progress}\nPokemon gained / removed: {gained} / {removed}\nTrades gained: {trades}\nGame-token delta: {currency}\nRecovery XP: {recovery}\n\nReconciliation notes:\n{notes}", "es": "Eventos entrantes: {incoming}\nEventos salientes: {outgoing}\nProgreso: {progress}\nPokémon ganados / retirados: {gained} / {removed}\nIntercambios: {trades}\nCambio de saldo: {currency}\nExperiencia recuperada: {recovery}\n\nNotas de la combinación\n{notes}"},
    "sync.profile":     {"ko": "PTB Profile {profile} · This device: {device}", "en": "PTB Profile {profile} · This device: {device}", "es": "Perfil {profile}  ·  Este dispositivo: {device}"},
    "sync.device":      {"ko": "Device", "en": "Device", "es": "Dispositivo"},
    "sync.platform":    {"ko": "Platform", "en": "Platform", "es": "Sistema"},
    "sync.trust":       {"ko": "Trust", "en": "Trust", "es": "Estado"},
    "sync.trusted":     {"ko": "Trusted locally", "en": "Trusted locally", "es": "De confianza"},
    "sync.known":       {"ko": "Known", "en": "Known", "es": "Conocido"},
    "sync.revoked":     {"ko": "Revoked", "en": "Revoked", "es": "Revocado"},
    "sync.revoke":      {"ko": "Revoke", "en": "Revoke", "es": "Revocar"},
    "sync.revoke_confirm": {"ko": "Revoke this device? A new pairing code will be required.", "en": "Revoke this device? A new pairing code will be required.", "es": "¿Revocar este dispositivo? Para volver a enlazarlo necesitarás otro código."},
    "sync.rename":      {"ko": "Rename", "en": "Rename", "es": "Renombrar"},
    "sync.rename_prompt": {"ko": "Local nickname for this device:", "en": "Local nickname for this device:", "es": "Nombre local del dispositivo"},
    "sync.auto": {"ko": "Automatically sync with trusted local devices", "en": "Automatically sync with trusted local devices", "es": "Sincronizar automáticamente con dispositivos locales de confianza"},
    "sync.sync_selected": {"ko": "Sync now", "en": "Sync now", "es": "Sincronizar"},
    "sync.reachable": {"ko": "Trusted · reachable", "en": "Trusted · reachable", "es": "Disponible"},
    # --- cross-platform save and trading ---
    "tab.transfer":     {"ko": "Save Transfer", "en": "Save transfer", "es": "Partidas"},
    "tab.trade":        {"ko": "Trade", "en": "Trade", "es": "Intercambio"},
    "transfer.title":   {"ko": "Cross-platform save", "en": "Cross-platform save", "es": "Partida portátil"},
    "transfer.help":    {"ko": "Back up or move game progress between macOS, Windows and Linux. Imports are previewed and backed up before the active save is replaced.",
                         "en": "Back up or move game progress between macOS, Windows and Linux. Imports are previewed and backed up before the active save is replaced.", "es": "Guarda una copia o mueve tu partida entre macOS, Windows y Linux. Antes de importar verás un resumen y se creará una copia de la partida actual."},
    "transfer.export":  {"ko": "Export portable save", "en": "Export portable save", "es": "Exportar partida"},
    "transfer.import":  {"ko": "Import save", "en": "Import save", "es": "Importar partida"},
    "transfer.exported": {"ko": "Portable save written to {path}", "en": "Portable save written to {path}", "es": "Partida guardada en {path}"},
    "transfer.imported": {"ko": "Save imported safely. A pre-import backup was created.", "en": "Save imported safely. A pre-import backup was created.", "es": "Partida importada. Se creó una copia de la partida anterior."},
    "transfer.confirm": {"ko": "Replace game progress?", "en": "Replace game progress?", "es": "¿Reemplazar tu partida?"},
    "transfer.failed":  {"ko": "Save transfer failed", "en": "Save transfer failed", "es": "No se pudo transferir la partida"},
    "transfer.preview": {"ko": "Source: {platform} — {device}\nOwned Pokemon: {pokemon} ({shiny} shiny)\nCurrent: {current}\nSpendable game tokens: {tokens}\nTrades: {trades}\n\nThis replaces shared game progress, but keeps this device's UI settings and private identity key.",
                         "en": "Source: {platform} — {device}\nOwned Pokemon: {pokemon} ({shiny} shiny)\nCurrent: {current}\nSpendable game tokens: {tokens}\nTrades: {trades}\n\nThis replaces shared game progress, but keeps this device's UI settings and private identity key.", "es": "Origen: {platform} — {device}\nPokémon en propiedad: {pokemon} ({shiny} variocolor)\nActual: {current}\nFichas del juego: {tokens}\nIntercambios: {trades}\n\nSe reemplazará tu progreso compartido. Este dispositivo conservará sus ajustes y su clave privada."},
    "transfer.privacy": {"ko": "Portable saves contain game state, anonymous usage contribution IDs and token counts. They never contain API keys, prompts, responses, project paths, raw coding logs or account credits.",
                         "en": "Portable saves contain game state, anonymous usage contribution IDs and token counts. They never contain API keys, prompts, responses, project paths, raw coding logs or account credits.", "es": "La copia lleva el progreso, identificadores anónimos de uso y recuentos de tokens. No incluye claves de API, mensajes, respuestas, rutas, registros originales ni créditos de la cuenta."},
    "trade.title": {"en": "Trade by code", "es": "Intercambio por código", "ko": "코드로 교환"},
    "trade.help": {"en": "You only need one code. One person creates it and the other pastes it.", "es": "Solo necesitáis un código. Uno lo crea y el otro lo pega.", "ko": "한 명이 코드를 만들고 다른 한 명이 붙여넣으면 됩니다."},
    "trade.have": {"en": "I have a code", "es": "Tengo un código", "ko": "코드가 있어요"},
    "trade.paste_hint": {"en": "Paste the full PTB1-… code.", "es": "Pega aquí el código completo PTB1-…", "ko": "PTB1-로 시작하는 코드 전체를 붙여넣으세요."},
    "trade.paste": {"en": "Paste", "es": "Pegar", "ko": "붙여넣기"},
    "trade.join": {"en": "Join", "es": "Unirme", "ko": "참여"},
    "trade.need": {"en": "No code yet?", "es": "¿No tienes código?", "ko": "코드가 없나요?"},
    "trade.lan": {"en": "Local only", "es": "Solo red local", "ko": "로컬 전용"},
    "trade.lan_hint": {"en": "Only works on the same local network. Send the code privately.", "es": "Solo funciona si compartís red wifi o router. Envía el código en privado.", "ko": "같은 네트워크에서만 연결됩니다. 코드를 비공개로 보내세요."},
    "trade.remote": {"en": "Internet", "es": "Internet", "ko": "인터넷"},
    "trade.remote_hint": {"en": "Works across networks. The app installs cloudflared if needed.", "es": "Funciona entre redes distintas. La app instala cloudflared si hace falta.", "ko": "다른 네트워크에서도 연결됩니다. 코드를 비공개로 보내세요. 필요한 경우 cloudflared를 설치합니다."},
    "trade.preparing": {"en": "Generating code…", "es": "Generando código…", "ko": "코드 생성 중…"},
    "trade.preparing_hint": {"en": "We’re checking the connection before you share it. The first time may take a little longer.", "es": "Estamos comprobando la conexión antes de que compartas el código. La primera vez puede tardar un poco más.", "ko": "공유 전에 연결을 확인하고 있습니다. 처음에는 조금 더 걸릴 수 있습니다."},
    "Checking public connection…": {"en": "Checking Internet connection…", "es": "Comprobando la conexión por Internet…", "ko": "인터넷 연결 확인 중…"},
    "trade.rate_limited": {"en": "Cloudflare has temporarily limited new connections. Try again later or use Local only on the same Wi-Fi.", "es": "Cloudflare ha limitado temporalmente las conexiones nuevas. Inténtalo más tarde o usa «Solo red local» si compartís wifi.", "ko": "Cloudflare가 새 연결을 일시적으로 제한했습니다. 나중에 다시 시도하거나 같은 Wi-Fi에서 로컬 전용을 선택하세요."},
    "trade.unreachable": {"en": "Couldn’t create a code. Check your Internet connection and try again in a few minutes.", "es": "No se pudo crear el código. Comprueba tu conexión a Internet y vuelve a intentarlo en unos minutos.", "ko": "인터넷에 연결할 수 없습니다. 연결을 확인하고 새 코드를 만드세요."},
    "trade.generate": {"en": "Generate code", "es": "Generar código", "ko": "코드 생성"},
    "trade.share": {"en": "Share your code", "es": "Comparte tu código", "ko": "코드 공유"},
    "trade.share_help": {"en": "Copy the code and send it privately to the other person.", "es": "Copia el código y envíaselo en privado a la otra persona.", "ko": "코드를 복사해 상대방에게 비공개로 보내세요."},
    "trade.copy": {"en": "Copy code", "es": "Copiar código", "ko": "코드 복사"},
    "trade.expires": {"en": "One use · Expires in {remaining}", "es": "Un solo uso · Caduca en {remaining}", "ko": "일회용 · 남은 시간 {remaining}"},
    "trade.instructions": {"en": "Ask them to open Trade, paste the code under “I have a code” and click Join.", "es": "La otra persona debe abrir Intercambio, pegar el código en «Tengo un código» y pulsar «Unirme».", "ko": "상대방은 교환에서 “코드가 있어요”에 코드를 붙여넣고 참여를 누르면 됩니다."},
    "trade.wait": {"en": "Waiting for them to join. Keep this window open.", "es": "Esperando a que se una. Mantén esta ventana abierta.", "ko": "상대방이 참여할 때까지 창을 열어 두세요."},
    "trade.visibility": {"en": "You’ll both see each other’s collections, items and balances. Nothing changes until you both confirm.", "es": "Ambos veréis las colecciones, los objetos y los saldos. El intercambio solo se realiza si los dos confirmáis.", "ko": "서로의 도감, 도구, 잔액이 표시됩니다. 양쪽 모두 확인해야 교환이 이루어집니다."},
    "trade.sync_busy": {"en": "Finish or cancel device sync before trading.", "es": "Termina o cancela la sincronización antes de intercambiar.", "ko": "교환하려면 기기 동기화를 완료하거나 취소하세요."},
    "trade.expired": {"en": "Code expired. Ask for a new one.", "es": "El código ha caducado. Pide uno nuevo.", "ko": "코드가 만료되었습니다. 새 코드를 요청하세요."},
    "trade.regenerate": {"en": "Your code expired. Generate a new one.", "es": "Tu código ha caducado. Genera uno nuevo.", "ko": "코드가 만료되었습니다. 새 코드를 생성하세요."},
    "trade.invalid_code": {"en": "Check that you pasted the full PTB1 code.", "es": "Comprueba que has pegado el código PTB1 completo.", "ko": "PTB1 코드 전체를 붙여넣었는지 확인하세요."},
    "trade.sync_code": {"en": "That code is for device sync. Ask for a PTB1 trade code.", "es": "Ese código es de sincronización. Pide un código de intercambio PTB1.", "ko": "기기 동기화 코드입니다. PTB1 교환 코드를 요청하세요."},
    "trade.clipboard_empty": {"en": "No code on the clipboard.", "es": "No hay ningún código en el portapapeles.", "ko": "클립보드에 코드가 없습니다."},
    "trade.ready_wait": {"en": "Waiting for the other person to be ready…", "es": "Esperando a que la otra persona esté lista…", "ko": "상대방이 준비되기를 기다리는 중…"},
    "trade.confirm_wait": {"en": "Waiting for their confirmation…", "es": "Esperando la otra confirmación…", "ko": "상대방의 확인을 기다리는 중…"},
    "trade.review": {"en": "Review what you give and receive before confirming.", "es": "Revisa lo que entregas y lo que recibes antes de confirmar.", "ko": "확인하기 전에 주고받을 내용을 검토하세요."},
    "trade.empty_offer": {"en": "Choose Pokémon, items or tokens to offer.", "es": "Elige Pokémon, objetos o fichas para ofrecer.", "ko": "교환할 포켓몬, 도구 또는 토큰을 선택하세요."},
    "trade.ready": {"en": "I’m ready", "es": "Estoy listo", "ko": "준비 완료"},
    "trade.edit": {"en": "Edit offer", "es": "Cambiar oferta", "ko": "제안 변경"},
    "trade.confirm": {"en": "Confirm trade", "es": "Confirmar intercambio", "ko": "교환 확인"},
    "trade.final_waiting": {"en": "Once you’re both ready, review and confirm.", "es": "Cuando estéis listos, podréis revisar y confirmar.", "ko": "두 사람 모두 준비되면 검토하고 확인하세요."},
    "trade.live_change": {"en": "After a change, both players must be ready again.", "es": "Si algo cambia, ambos debéis volver a marcar «Estoy listo».", "ko": "제안이 바뀌면 둘 다 다시 준비 완료를 눌러야 합니다."},
    "trade.cancel":     {"ko": "Cancel", "en": "Cancel", "es": "Cancelar"},
    "trade.new":        {"ko": "New trade", "en": "New trade", "es": "Nuevo intercambio"},
    "trade.yours":      {"ko": "Your Pokémon", "en": "Your Pokémon", "es": "Tus Pokémon"},
    "trade.select_hint": {"ko": "Search by name, ID or nature", "en": "Search by name, ID or nature", "es": "Buscar por nombre, ID o naturaleza"},
    "trade.live_hint": {"ko": "Their selection appears in green.", "en": "Their selection appears in green.", "es": "Su selección aparece en verde."},
    "trade.live": {"ko": "● Updates live", "en": "● Updates live", "es": "● En directo"},
    "trade.selected":   {"ko": "{count} Pokemon selected", "en": "{count} Pokemon selected", "es": "{count} seleccionados"},
    "trade.none":       {"ko": "No owned Pokemon match this search.", "en": "No owned Pokemon match this search.", "es": "No se encontraron Pokémon."},
    "trade.theirs":     {"ko": "Other trainer", "en": "Other trainer", "es": "Otro entrenador"},
    "trade.peer_waiting": {"ko": "Connect to see the other trainer's Pokemon previews.", "en": "Connect to see the other trainer's Pokemon previews.", "es": "Conéctate para ver los Pokémon del otro entrenador."},
    "trade.tokens":     {"ko": "Game tokens", "en": "Game tokens", "es": "Fichas del juego"},
    "trade.items":      {"ko": "Your items", "en": "Your items", "es": "Tus objetos"},
    "trade.peer_items": {"ko": "Peer available items: {items}", "en": "Peer available items: {items}", "es": "Objetos disponibles del otro entrenador: {items}"},
    "trade.items_unsupported": {"ko": "The peer needs a newer build before items can be offered.", "en": "The peer needs a newer build before items can be offered.", "es": "El otro entrenador necesita una versión más reciente para intercambiar objetos."},
    "trade.wallet":     {"ko": "Spendable wallet: {balance} game tokens · current offer net: {net}", "en": "Spendable wallet: {balance} game tokens · current offer net: {net}", "es": "Saldo: {balance} fichas del juego   ·   Cambio previsto: {net}"},
    "trade.cancel_title": {"ko": "Cancel trade?", "en": "Cancel trade?", "es": "¿Cancelar el intercambio?"},
    "trade.cancel_confirm": {"ko": "Closing now cancels the trade for both trainers. Nothing will be exchanged. Cancel the trade and close?", "en": "Closing now cancels the trade for both trainers. Nothing will be exchanged. Cancel the trade and close?", "es": "Se cancelará la sesión de ambos entrenadores sin intercambiar nada. ¿Continuar?"},
    "trade.committed":  {"ko": "Trade committed. Wallet, inventory and collection were saved. Choose New trade to trade again.", "en": "Trade committed. Wallet, inventory and collection were saved. Choose New trade to trade again.", "es": "Intercambio completado. Se han guardado tu saldo, tus objetos y tu colección."},
    "trade.you_give":   {"ko": "You give", "en": "You give", "es": "Entregas"},
    "trade.you_receive": {"ko": "You receive", "en": "You receive", "es": "Recibes"},
    "trade.offer_card": {"es": "Fichas del juego · {tokens}\nPokémon · {pokemon}\nObjetos · {items}",
                         "en": "Game tokens · {tokens}\nPokémon · {pokemon}\nItems · {items}",
                         "ko": "게임 토큰 · {tokens}\n포켓몬 · {pokemon}\n도구 · {items}"},
    "trade.offer_editing": {"es": "Preparando oferta", "en": "Preparing offer", "ko": "제안 준비 중"},
    "trade.offer_locked": {"es": "✓ Oferta lista", "en": "✓ Offer ready", "ko": "✓ 제안 준비 완료"},
    "trade.offer_confirmed": {"es": "✓ Intercambio confirmado", "en": "✓ Trade confirmed", "ko": "✓ 교환 확인 완료"},
    "trade.history":    {"ko": "Trade History", "en": "Trade History", "es": "Últimos intercambios"},
    "trade.history_row":{"ko": "{name}: sent {sent} Pokemon + {items_sent} + {tokens_sent}; received {received} + {items_received} + {tokens_received}", "en": "{name}: sent {sent} Pokemon + {items_sent} + {tokens_sent}; received {received} + {items_received} + {tokens_received}", "es": "{name} · Entregaste {sent} Pokémon + {items_sent} + {tokens_sent} fichas. Recibiste {received} Pokémon + {items_received} + {tokens_received} fichas."},
    "mp.unavailable":   {"ko": "Multiplayer state is unavailable.", "en": "Multiplayer state is unavailable.", "es": "Multijugador no disponible."},
    "set.credits": {"en": "Credits", "es": "Créditos", "ko": "크레딧"},
    "set.edition": {"en": "Multiplayer edition by", "es": "Edición Multiplayer hecha por", "ko": "멀티플레이 버전 제작"},
    "set.original": {"en": "Original project", "es": "Proyecto original", "ko": "원작"},
    "set.windows_port": {"en": "Windows port", "es": "Adaptación para Windows", "ko": "Windows 버전"},
    "set.trainer":      {"ko": "Trainer name", "en": "Trainer name", "es": "Nombre de entrenador"},
    "set.copy_id": {"en": "Copy ID", "es": "Copiar ID", "ko": "ID 복사"},
    "set.trainer_id":   {"ko": "Unique trainer ID", "en": "Unique trainer ID", "es": "ID de entrenador"},
    "set.trainer_id_hint": {"ko": "This ID remains stable. The same trainers can trade again with a fresh one-time session code.", "en": "This ID remains stable. The same trainers can trade again with a fresh one-time session code.", "es": "Tu ID es permanente. Para intercambiar de nuevo necesitarás un código de sesión nuevo."},
    # --- shell ---
    "app.title":        {"ko": "포켓토큰바",   "en": "PokeTokenBar", "es": "PokeTokenBar"},
    "tab.home":         {"ko": "홈",          "en": "Home", "es": "Inicio"},
    "tab.pokedex":      {"ko": "도감",        "en": "Collection", "es": "Colección"},
    "tab.bag":          {"ko": "가방",        "en": "Bag", "es": "Bolsa"},
    "tab.shop":         {"ko": "상점",        "en": "Shop", "es": "Tienda"},
    "tab.settings":     {"ko": "설정",        "en": "Settings", "es": "Ajustes"},
    "common.loading":   {"ko": "불러오는 중…", "en": "Loading…", "es": "Cargando…"},
    "common.problem":   {"ko": "문제 발생",    "en": "Problem", "es": "Algo ha fallado"},

    # --- companion ---
    "egg.name":         {"ko": "알",          "en": "Egg", "es": "Huevo de tokens"},
    "egg.hint":         {"ko": "부화 중", "en": "Incubating", "es": "Incubando"},
    "home.line":        {"ko": "진화 라인:  {names}", "en": "Line:  {names}", "es": "Evolución:  {names}"},
    "home.subtitle":    {"ko": "{rarity} · {nature} 성격",
                         "en": "{rarity} · {nature} nature", "es": "{rarity} · Naturaleza {nature}"},
    "home.progress":    {"ko": "{done} / {goal} 토큰 — {step}",
                         "en": "{done} / {goal} tokens {step}", "es": "{done} / {goal} tokens {step}"},
    "step.hatch":       {"ko": "부화까지",     "en": "until hatch", "es": "para eclosionar"},
    "step.evolve":      {"ko": "진화까지",     "en": "until evolution", "es": "para evolucionar"},
    "step.graduate":    {"ko": "졸업까지",     "en": "until graduation", "es": "para graduarse"},

    # --- usage ---
    "home.today":       {"ko": "오늘 사용한 토큰 · ${cost}",
                         "en": "tokens today · ${cost}", "es": "tokens hoy · $ {cost}"},
    "meter.block":      {"ko": "5시간 구간",   "en": "5-hour window", "es": "Ventana de 5 horas"},
    "meter.week":       {"ko": "최근 7일",     "en": "Last 7 days", "es": "Últimos 7 días"},
    "meter.block.val":  {"ko": "{pct}%  ({tokens}, {ends} 초기화)",
                         "en": "{pct}%  ({tokens}, resets {ends})", "es": "{pct}%  ({tokens}, reinicio {ends})"},
    "meter.week.anchored": {"ko": "이번 주", "en": "This week", "es": "Esta semana"},
    "meter.block.val2": {"ko": "{pct}%  ({tokens} · {left} 남음)",
                         "en": "{pct}%  ({tokens} · {left} left)", "es": "{pct}%   ·   {tokens}   ·   {left} restantes"},
    "left.hm":          {"ko": "{h}시간 {m}분",  "en": "{h}h {m}m", "es": "{h} h {m} min"},
    "left.m":           {"ko": "{m}분",         "en": "{m}m", "es": "{m} min"},
    "left.d":           {"ko": "{d}일 {h}시간",  "en": "{d}d {h}h", "es": "{d} d {h} h"},
    "left.now":         {"ko": "곧 초기화",      "en": "resetting", "es": "reiniciando"},
    "meter.week.val":   {"ko": "{pct}%  ({tokens})", "en": "{pct}%  ({tokens})", "es": "{pct}%   ·   {tokens}"},
    "home.burn":        {"ko": "소모 속도 {rate}/시간 · {eta}",
                         "en": "Burn rate {rate}/h · {eta}", "es": "Ritmo: {rate}/h  ·  {eta}"},
    "home.totals":      {"ko": "7일     {w:>8}   ${wc}\n30일    {m:>8}   ${mc}\n전체    {a:>8}   ${ac}",
                         "en": "7 days   {w:>8}   ${wc}\n30 days  {m:>8}   ${mc}\nAll time {a:>8}   ${ac}", "es": "7 días   {w:>8}   ${wc}\n30 días  {m:>8}   ${mc}\nTotal {a:>8}   ${ac}"},
    "scope.all":        {"ko": "전체",        "en": "All", "es": "Todos"},
    "home.today.nocost":{"ko": "오늘 사용한 토큰 · 비용 미산정",
                         "en": "tokens today · cost not estimated", "es": "tokens hoy · sin estimación de coste"},
    "home.cost_note": {"ko": "API 요금 기준 추정치로, 실제 구독 요금과 다를 수 있어요.",
                       "en": "Estimates use API prices. Your subscription may cost a different amount.", "es": "Costes estimados con tarifas de API. El precio de tu suscripción puede variar."},
    "meter.official":   {"ko": "공식 사용 한도", "en": "Provider limits", "es": "Límites oficiales"},
    "meter.budget":     {"ko": "개인 예산", "en": "Personal budget", "es": "Presupuesto personal"},
    "eta.official":     {"ko": "에이전트 보고 기준",  "en": "as reported by the agent", "es": "según el proveedor"},
    "eta.none":         {"ko": "아직 사용 기록 없음",     "en": "no activity yet", "es": "aún sin actividad"},
    "eta.reached":      {"ko": "예산 이미 도달",         "en": "budget already reached", "es": "presupuesto agotado"},
    "eta.at":           {"ko": "{time}에 예산 도달 예상", "en": "fills at {time}", "es": "se agotará a las {time}"},
    "eta.never":        {"ko": "이번 구간 안에는 도달 안 함",
                         "en": "won't fill before this window resets", "es": "dentro del presupuesto previsto"},

    # --- pokedex ---
    "dex.title":        {"ko": "도감 — {n}종 확인", "en": "Pokedex — {n} species seen", "es": "Pokédex · {n} especies vistas"},
    "dex.empty":        {"ko": "아직 없습니다. 첫 알이 아직 따뜻해지는 중입니다.",
                         "en": "Nothing yet. Your first egg is still warming up.", "es": "Tu primer huevo está creciendo. Las especies que descubras aparecerán aquí."},
    "dex.log.title":    {"ko": "포획 기록 — {n}마리 키움", "en": "Catch log — {n} raised", "es": "Historial · {n} criados"},
    "dex.log.empty":    {"ko": "아직 졸업한 포켓몬이 없습니다.", "en": "No graduates yet.", "es": "Aquí verás a tus compañeros a medida que crezcan."},
    "dex.pin.hint":     {"ko": "칸을 누르면 트레이 아이콘과 데스크톱 펫에 고정됩니다.",
                         "en": "Click a cell to pin it to the tray icon and desktop pet.", "es": "Selecciona una especie para fijarla en la bandeja y en el escritorio."},
    "dex.pin.current":  {"ko": "고정: {name}",   "en": "Pinned: {name}", "es": "Fijado: {name}"},
    "dex.pin.clear":    {"ko": "고정 해제",       "en": "Unpin", "es": "Desfijar"},
    "dex.tab.dex":      {"ko": "도감",        "en": "Pokédex", "es": "Pokédex"},
    "dex.tab.log":      {"ko": "포획 기록",   "en": "Catch log", "es": "Historial"},
    "dex.raising":      {"ko": "키우는 중",   "en": "RAISING", "es": "EN CRIANZA"},

    # --- bag ---
    "bag.title":        {"ko": "가방",        "en": "Bag", "es": "Bolsa"},
    "bag.use":          {"ko": "사용",        "en": "Use", "es": "Usar"},
    "bag.none":         {"ko": "가진 게 없습니다.", "en": "You have none of those.", "es": "No te queda ninguno."},
    "bag.charms":       {"ko": "이로치 부적: {n}개  (확률 약 1/{odds})",
                         "en": "Shiny Charms: {n}  (odds ~1 in {odds})", "es": "Amuletos iris: {n}  ·  Probabilidad de variocolor ≈ 1 de {odds}"},

    # --- shop ---
    "shop.title":       {"ko": "상점 — 사용 가능 {balance} 토큰",
                         "en": "Shop — {balance} tokens to spend", "es": "Saldo disponible · {balance} fichas"},
    "shop.buy":         {"ko": "구매",        "en": "Buy", "es": "Comprar"},
    "shop.price":       {"ko": "{desc}   ·   {price} 토큰",
                         "en": "{desc}   ·   {price} tokens", "es": "{desc}   ·   {price} fichas"},
    "item.rare_candy":       {"ko": "이상한 사탕", "en": "Rare Candy", "es": "Caramelo raro"},
    "item.rare_candy.desc":  {"ko": "포켓몬을 조금 성장시킵니다.",
                              "en": "Grow your Pokemon a little.", "es": "Ayuda a crecer a tu compañero."},
    "item.mint":             {"ko": "민트",       "en": "Mint", "es": "Menta"},
    "item.mint.desc":        {"ko": "포켓몬의 성격을 다시 굴립니다.",
                              "en": "Re-roll your Pokemon's nature.", "es": "Cambia la naturaleza de tu compañero."},
    "item.shiny_charm":      {"ko": "이로치 부적", "en": "Shiny Charm", "es": "Amuleto iris"},
    "item.shiny_charm.desc": {"ko": "이로치 확률이 영구히 올라갑니다.",
                              "en": "Permanently better shiny odds.", "es": "Mejora la probabilidad de encontrar variocolores."},
    "item.egg_plain":        {"ko": "포켓몬 알",   "en": "Pokemon Egg", "es": "Huevo"},
    "item.egg_plain.desc":   {"ko": "지금 파트너를 떠나보내고 새로 시작합니다.",
                              "en": "Send off your companion, start again.", "es": "Despídete de tu compañero actual y empieza de nuevo."},
    "item.egg_uncommon":     {"ko": "고급 알",     "en": "Uncommon Egg", "es": "Huevo poco común"},
    "item.egg_uncommon.desc":{"ko": "'조금 귀함' 이상 확정.",
                              "en": "Guaranteed Uncommon or better.", "es": "De rareza poco común o superior."},
    "item.egg_rare":         {"ko": "희귀한 알",   "en": "Rare Egg", "es": "Huevo raro"},
    "item.egg_rare.desc":    {"ko": "'귀함' 이상 확정.",
                              "en": "Guaranteed Rare or better.", "es": "De rareza rara o superior."},

    # --- events ---
    "ev.candy_earned":  {"ko": "5시간 예산을 채웠습니다 — 이상한 사탕 획득!",
                         "en": "Filled a 5-hour window - Rare Candy earned!", "es": "¡Has completado una ventana de 5 horas y ganado un caramelo raro!"},
    "ev.hatched":       {"ko": "알에서 {name}이(가) 태어났습니다! ({rarity}, {nature}){shiny}",
                         "en": "The egg hatched into {name} ({rarity}, {nature}){shiny}", "es": "¡Ha nacido {name}! ({rarity}, {nature}){shiny}"},
    "ev.shiny_suffix":  {"ko": "  ✨이로치!",  "en": " SHINY!", "es": " ¡Variocolor!"},
    "ev.evolved":       {"ko": "{before}이(가) {after}(으)로 진화했습니다!",
                         "en": "{before} evolved into {after}!", "es": "¡{before} ha evolucionado a {after}!"},
    "ev.graduated":     {"ko": "{name}이(가) 도감에 등록되었습니다! 새 알이 도착했습니다.",
                         "en": "{name} graduated to the Pokedex! A new egg arrived.", "es": "¡{name} se ha registrado en tu Pokédex! Tienes un huevo nuevo."},
    "ev.candy_need":    {"ko": "이상한 사탕은 부화한 포켓몬에게만 쓸 수 있습니다.",
                         "en": "Rare Candy needs a hatched Pokemon.", "es": "El caramelo raro solo sirve tras la eclosión."},
    "ev.candy_used":    {"ko": "이상한 사탕 사용 — 포켓몬이 성장했습니다!",
                         "en": "Rare Candy used - your Pokemon grew!", "es": "¡Tu compañero ha crecido!"},
    "ev.mint_need":     {"ko": "민트는 부화한 포켓몬에게만 쓸 수 있습니다.",
                         "en": "A Mint needs a hatched Pokemon.", "es": "La menta solo sirve tras la eclosión."},
    "ev.mint_used":     {"ko": "성격 변경: {old} → {new}",
                         "en": "Nature changed: {old} -> {new}", "es": "Naturaleza: {old} → {new}"},
    "ev.unknown_item":  {"ko": "알 수 없는 아이템입니다.", "en": "Unknown item.", "es": "Objeto desconocido."},
    "ev.too_poor":      {"ko": "토큰이 아직 부족합니다.",   "en": "Not enough tokens yet.", "es": "Aún no tienes suficientes fichas."},
    "ev.bought":        {"ko": "{item}을(를) 구매했습니다.", "en": "Bought a {item}.", "es": "Has comprado {item}."},
    "ev.charm_bought":  {"ko": "이로치 부적 획득 — 확률이 약 1/{odds}이 되었습니다.",
                         "en": "Shiny Charm acquired - odds now ~1 in {odds}.", "es": "Amuleto iris adquirido. Probabilidad aproximada de 1 entre {odds}."},
    "ev.egg_bought":    {"ko": "{item} 획득. 파트너를 떠나보냈습니다.",
                         "en": "{item} received. Your companion was sent off.", "es": "Has recibido {item} y despedido a tu compañero."},

    # --- settings ---
    "set.refresh":      {"ko": "새로고침 간격 (분)", "en": "Refresh interval (minutes)", "es": "Intervalo de actualización (minutos)"},
    "set.block":        {"ko": "5시간 구간 예산 (토큰)", "en": "5-hour window budget (tokens)", "es": "Presupuesto de 5 horas (tokens)"},
    "set.block.hint":   {"ko": "Anthropic이 실제 5시간 한도를 조회할 공식 API를 제공하지 않아, "
                               "직접 정하는 예산입니다. 채우면 이상한 사탕을 받습니다.",
                         "en": "Anthropic publishes no API for the real 5-hour cap, so this is "
                               "your own budget. Filling it earns a Rare Candy.", "es": "Elige tu presupuesto. Al completarlo ganarás un caramelo raro."},
    "set.anchor":       {"ko": "5시간 구간 초기화 시각 (HH:MM)",
                         "en": "5-hour window reset time (HH:MM)", "es": "Hora de reinicio de la ventana (HH:MM)"},
    "set.anchor.hint":  {"ko": "Claude Code에서 /usage 로 확인한 초기화 시각을 넣으면 "
                               "구간이 그 시각에 맞춰집니다. 비워 두면 사용 기록에서 "
                               "자동으로 잡습니다.",
                         "en": "Enter the reset time you see in Claude Code's /usage and "
                               "the windows line up with it. Leave empty to derive them "
                               "from your activity instead.", "es": "Usa la hora que muestra /usage en Claude Code o deja el campo vacío para calcularla a partir de tu actividad."},
    "set.anchor.bad":   {"ko": "시각 형식이 올바르지 않습니다 (예: 20:00).",
                         "en": "That is not a valid time (e.g. 20:00).", "es": "Hora no válida. Prueba con 20:00."},
    "set.weekreset":    {"ko": "주간 초기화 요일·시각",
                         "en": "Weekly reset day and time", "es": "Día y hora del reinicio semanal"},
    "set.weekreset.hint": {"ko": "예: 목 04:00 — 주간 한도가 초기화되는 요일과 시각입니다. "
                                 "비우면 '최근 7일' 롤링 집계라 초기화가 없습니다.",
                           "en": "e.g. Thu 04:00 — when your weekly limit resets. "
                                 "Leave empty for a rolling 7-day total, which never resets.", "es": "Por ejemplo, jue 04:00. Deja el campo vacío para contar los últimos 7 días."},
    "set.weekreset.bad": {"ko": "요일과 시각 형식이 올바르지 않습니다 (예: 목 04:00).",
                          "en": "That is not a valid day and time (e.g. Thu 04:00).", "es": "Día u hora no válidos. Prueba con jue 04:00."},
    "set.week":         {"ko": "주간 예산 (토큰)",  "en": "Weekly budget (tokens)", "es": "Presupuesto semanal (tokens)"},
    "set.petsize":      {"ko": "데스크톱 펫 크기 (48–192 px)",
                         "en": "Floating pet size (48-192 px)", "es": "Tamaño del compañero (48–192 px)"},
    "set.show_cost":    {"ko": "트레이 툴팁에 비용 표시",
                         "en": "Show cost in the tray tooltip", "es": "Mostrar el coste en la bandeja"},
    "set.show_percent": {"ko": "트레이 툴팁에 구간 % 표시",
                         "en": "Show window % in the tray tooltip", "es": "Mostrar el porcentaje en la bandeja"},
    "set.pet":          {"ko": "데스크톱 펫 띄우기", "en": "Show floating desktop pet", "es": "Mostrar el compañero flotante"},
    "set.language":     {"ko": "언어",          "en": "Language", "es": "Idioma"},
    "set.datadir":      {"ko": "데이터 폴더 (세이브·설정·캐시)",
                         "en": "Data folder (save, settings, cache)", "es": "Carpeta de datos, ajustes y copias"},
    "set.save":         {"ko": "저장",          "en": "Save", "es": "Guardar"},
    "set.saved":        {"ko": "저장했습니다.",  "en": "Saved.", "es": "Cambios guardados."},
    "set.numbers":      {"ko": "숫자만 입력해 주세요.", "en": "Numbers only, please.", "es": "Usa solo números."},
    # A failed write must never be reported as a save. The message carries the
    # underlying reason because "could not save" alone leaves nothing to act on.
    "set.writefail":    {"ko": "설정을 저장하지 못했습니다: {err}",
                         "en": "Settings could not be saved: {err}", "es": "No se pudieron guardar los ajustes: {err}"},
    # Partial success: the valid fields were saved, and the offending ones are
    # named rather than silently discarding the rest of the form.
    "set.partial":      {"ko": "일부 항목을 저장하지 못했습니다: {fields}",
                         "en": "Saved, except these fields: {fields}", "es": "Cambios guardados excepto estos campos: {fields}"},
    "config.warning.title": {"ko": "설정 복구 필요", "en": "Settings recovery needed", "es": "Recuperar ajustes"},
    "config.warning":   {"ko": "설정 파일에 문제가 발견되었습니다.\n\n{detail}",
                         "en": "A problem was found in the settings file.\n\n{detail}", "es": "Se detectó un problema con los ajustes.\n\n{detail}"},

    # --- tray ---
    "pet.today":        {"ko": "오늘  {tokens}  ·  ${cost}",
                         "en": "Today  {tokens}  ·  ${cost}", "es": "Hoy  {tokens}  ·  ${cost}"},
    "pet.block":        {"ko": "5시간 구간  {pct}%  ·  {left} 남음",
                         "en": "5-hour window  {pct}%  ·  {left} left", "es": "5 horas  {pct}%  ·  {left} restantes"},
    "pet.week":         {"ko": "최근 7일  {pct}%",  "en": "Last 7 days  {pct}%", "es": "7 días  {pct}%"},
    "pet.companion":    {"ko": "{who}  —  {done} / {goal}",
                         "en": "{who}  —  {done} / {goal}", "es": "{who}  —  {done} / {goal}"},
    "pet.pinned":       {"ko": "  (고정됨)",  "en": "  (pinned)", "es": "  (fijado)"},
    "pet.unpin":        {"ko": "고정 해제",   "en": "Unpin", "es": "Desfijar"},
    "pet.hide":         {"ko": "펫 숨기기",   "en": "Hide pet", "es": "Ocultar compañero"},
    "alert.block_full": {"ko": "5시간 예산을 다 썼어요!",
                         "en": "The 5-hour window is full!", "es": "Has completado la ventana de 5 horas."},
    "tray.open":        {"ko": "포켓토큰바 열기", "en": "Open PokeTokenBar", "es": "Abrir PokeTokenBar"},
    "tray.refresh":     {"ko": "지금 새로고침",   "en": "Refresh now", "es": "Actualizar"},
    "tray.pet":         {"ko": "데스크톱 펫",     "en": "Floating pet", "es": "Compañero flotante"},
    "tray.quit":        {"ko": "종료",           "en": "Quit", "es": "Salir"},
    "hint.nologs":      {"ko": "사용 기록을 찾지 못했습니다.\n"
                               "Claude Code나 Codex를 사용한 후 새로고침하세요.",
                         "en": "No usage logs found yet.\n"
                               "Use Claude Code or Codex on this device, then refresh.", "es": "Todavía no hay actividad. Usa Claude Code o Codex en este dispositivo y pulsa Actualizar."},
    "err.dexload":      {"ko": "포켓몬 데이터를 불러오지 못했습니다: {err}",
                         "en": "Could not load Pokemon data: {err}", "es": "No se pudieron cargar las especies. Comprueba tu conexión y pulsa Actualizar. {err}"},
    "err.save":         {"ko": "세이브 파일을 읽을 수 없습니다. 진행 상황을 덮어쓰지 않기 위해 "
                               "중단했습니다. save.json을 확인하세요: {err}",
                         "en": "Could not read the save file. Stopped rather than "
                               "overwrite your progress. Check save.json: {err}", "es": "No se pudo leer la partida. Se ha detenido la actualización para proteger tu progreso. Revisa save.json. {err}"},
    "err.refresh":      {"ko": "새로고침 실패: {err}", "en": "Refresh failed: {err}", "es": "Error al actualizar: {err}"},
    "tray.error":       {"ko": "포켓토큰바 — {err}", "en": "PokeTokenBar — {err}", "es": "PokeTokenBar — {err}"},
}

STRINGS.update({
    "cost.title": {"en": "Estimated cost", "es": "Coste estimado", "ko": "예상 비용"},
    "cost.models": {"en": "Models used", "es": "Modelos usados", "ko": "사용 모델"},
    "cost.total": {"en": "Total in USD", "es": "Total en USD", "ko": "총액 (USD)"},
    "cost.partial": {"en": "Partial total", "es": "Total parcial", "ko": "부분 합계"},
    "cost.missing": {"en": "* Usage without a known rate is excluded.", "es": "* Se excluye el uso sin tarifa conocida.", "ko": "* 단가를 모르는 사용량은 제외됩니다."},
    "cost.refresh": {"en": "Refresh prices", "es": "Actualizar tarifas", "ko": "요금 새로고침"},
    "cost.offline": {"en": "Offline", "es": "Sin conexión", "ko": "오프라인"},
    "cost.local": {"en": "Built-in rates", "es": "Tarifas incluidas", "ko": "기본 요금"},
    "cost.unknown": {"en": "Unspecified model", "es": "Modelo sin identificar", "ko": "모델 미상"},
    "cost.buckets": {"en": "Input {inp}  ·  Output {out}  ·  Cache read {read}  ·  Cache write {write}",
                     "es": "Entrada {inp}  ·  Salida {out}  ·  Caché leída {read}  ·  Escrita {write}",
                     "ko": "입력 {inp}  ·  출력 {out}  ·  캐시 읽기 {read}  ·  쓰기 {write}"},
})

STRINGS.update({
    "update.title": {"en": "Software update", "es": "Actualizaciones", "ko": "소프트웨어 업데이트"},
    "update.auto": {"en": "Check GitHub automatically", "es": "Buscar novedades en GitHub automáticamente", "ko": "GitHub 자동 확인"},
    "update.idle": {"en": "GitHub Releases", "es": "GitHub Releases", "ko": "GitHub Releases"},
    "update.check": {"en": "Check now", "es": "Buscar ahora", "ko": "지금 확인"},
    "update.checking": {"en": "Checking GitHub…", "es": "Consultando GitHub…", "ko": "확인 중…"},
    "update.current": {"en": "You have the latest version.", "es": "Tienes la última versión.", "ko": "최신 버전입니다."},
    "update.error": {"en": "Couldn’t check GitHub for a verified release.", "es": "No se pudo comprobar la versión en GitHub.", "ko": "GitHub에서 확인할 수 없습니다."},
    "update.available": {"en": "Version {version} available", "es": "Versión {version} disponible", "ko": "버전 {version} 사용 가능"},
    "update.download": {"en": "Download", "es": "Descargar", "ko": "다운로드"},
    "update.downloading": {"en": "Downloading and verifying…", "es": "Descargando y verificando…", "ko": "다운로드 및 확인 중…"},
    "update.preparing": {"en": "Testing the app with a temporary save…", "es": "Probando la app con una partida temporal…", "ko": "임시 저장으로 테스트 중…"},
    "update.ready": {"en": "Version {version} verified and ready.", "es": "Versión {version} verificada y lista.", "ko": "버전 {version} 준비 완료."},
    "update.install": {"en": "Install and restart", "es": "Instalar y reiniciar", "ko": "설치 후 재시작"},
    "update.failed": {"en": "Update failed. Check your connection and app folder permissions.", "es": "Falló la actualización. Comprueba la conexión y los permisos de la carpeta de la app.", "ko": "연결 및 폴더 권한을 확인하세요."},
    "update.busy": {"en": "Finish the active trade or sync first.", "es": "Termina primero el intercambio o la sincronización.", "ko": "교환 또는 동기화를 먼저 완료하세요."},
    "update.restarting": {"en": "Restarting…", "es": "Reiniciando…", "ko": "재시작 중…"},
    "update.source": {"en": "Use a packaged app for in-app installation.", "es": "La instalación automática requiere la app empaquetada.", "ko": "패키지 앱에서 업데이트할 수 있습니다."},
    "update.open": {"en": "GitHub Releases", "es": "Ver en GitHub", "ko": "GitHub에서 보기"},
})
