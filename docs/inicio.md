# Primeros pasos

PokeTokenBar muestra el consumo de tus herramientas de programación y lo convierte en progreso local. La instalación nueva usa el idioma del sistema si está disponible. Puedes elegir **Español** en **Ajustes**.

## Un vistazo a la interfaz

| Plataforma | Capturas con datos de ejemplo |
|---|---|
| macOS | [Modo oscuro](screenshots/macos.png) · [Modo claro](screenshots/day.png) · [Tienda](screenshots/shop.png) · [Bolsa](screenshots/bag.png) · [Colección](screenshots/collection.png) · [Intercambio](screenshots/trade.png) · [Créditos](screenshots/credits.png) |
| Windows y Linux | [Inicio](screenshots/desktop.png) · [Intercambio](screenshots/desktop-trade.png) · [Créditos](screenshots/desktop-credits.png) |

Las capturas del cliente de Windows y Linux se hicieron con Tk en un Mac. Los tipos de letra y los controles de la ventana pueden cambiar en tu equipo.

## Abrir la aplicación

- **Mac** · Abre `mac/build/PokeTokenBar.app` y pulsa el icono junto al reloj. Para iniciar la app automáticamente al entrar en macOS, usa la instalación en Aplicaciones que se describe en el [README](README.es.md#macos).
- **Windows** · Abre `PokeTokenBar.exe`. Cerrar la ventana la deja en la bandeja del sistema cuando el icono está disponible. El menú del icono permite volver a abrirla o salir.
- **Linux** · Extrae el archivo de Linux y ejecuta `./PokeTokenBar` en un escritorio X11 o XWayland. Cerrar la ventana termina la aplicación. Minimízala para mantenerla activa.

Si tienes **PokeTokenBar-Windows-Linux.zip**, extrae la carpeta completa. Este paquete usa Python 3.11 o posterior con Tcl/Tk. Abre `Iniciar.cmd` en Windows o ejecuta `python3 start.py` desde la carpeta en Linux. En Debian o Ubuntu necesitarás `python3-tk` y `python3-venv`. El primer inicio descarga las dependencias en la carpeta local `.venv`.

En **Ajustes → Créditos** verás los enlaces de [esta edición](https://github.com/Capoeira-do-code/PokeTokenBar-Multiplayer), del [proyecto original de chattymin](https://github.com/chattymin/PokeTokenBar) y de la [adaptación de Windows](https://github.com/NMHK-134711/PokeTokenBar-for-Windows).

En **Inicio** encontrarás el progreso del huevo o del compañero, el consumo y los límites. Si acabas de empezar, usa Codex o Claude Code en ese equipo y pulsa **Actualizar**. La aplicación lee registros locales de estas herramientas. Las conversaciones de la web de ChatGPT no se importan automáticamente.

En Mac, el anillo alrededor del compañero muestra su progreso. Pulsa el icono de persona junto al compañero para ver tu **ficha de entrenador**, el progreso exacto, tu saldo de fichas y los accesos a la colección, la tienda y los intercambios. Puedes cambiar el nombre con el lápiz.

- Haz clic derecho en el total de hoy, de la semana o del mes para copiar el número exacto de tokens.
- Elige un proveedor para consultar su desglose y sus límites. Los totales superiores incluyen todos los proveedores. El botón de información junto al coste explica cómo se calcula.
- Usa **⌘R** en Inicio para actualizar. Desde las pestañas principales, **⌘,** abre Ajustes y **⌘T** abre Intercambio.

En Windows y Linux, usa los filtros junto a **Tokens de hoy** para ver la actividad de cada herramienta. Con el foco en una pestaña o un filtro, usa las flechas para cambiar de opción. Pasa el puntero por las barras de los últimos siete días para consultar las cifras exactas.

Pulsa la **ⓘ** junto a **Coste estimado** para ver los [totales por modelo](README.es.md#coste-estimado) o actualizar las tarifas de API. Las fichas de la tienda y los intercambios forman parte de la partida. Gastarlas no modifica tu cuenta ni tu factura.

## Usar la misma partida en dos equipos

1. En el equipo que tiene la partida que quieres conservar, abre **Ajustes → Partidas** en Mac o **Partidas** en Windows y Linux. Exporta el archivo `.ptbsave`.
2. Guarda también una copia de la partida del equipo de destino si quieres conservarla. Importa allí el primer archivo y revisa el resumen antes de confirmar el reemplazo.
3. En los dos equipos abre **Dispositivos** en Mac o la sección de sincronización de **Ajustes** en Windows y Linux.
4. Si comparten red, crea una sesión **LAN** en uno. Pega el código `PTBSYNC1` en el otro. Si el sistema pregunta, permite la conexión en tu red local.
5. Comprueba los cambios y aprueba en los dos equipos. La primera sincronización por LAN los vincula. En las siguientes podrás elegir el dispositivo disponible. La sincronización automática local es opcional.

La sincronización v1 conserva el progreso local de incubación si ambos equipos tienen un huevo. Para llevarte el progreso del huevo a otro equipo, exporta e importa la partida. El formato compartido no incluye detalles de Mac como las formas, los perfiles de combate o las plegarias. Conserva una copia nativa antes de cambiar de equipo. Las escalas de crecimiento de cada cliente son distintas.

[Cómo actualizar la aplicación desde Ajustes](README.es.md#actualizaciones-desde-la-app)

## Intercambiar con otro entrenador

Abrid **Intercambio** en los dos equipos. Solo necesitáis **un código para los dos**.

- **Si te han enviado un código**, cópialo entero, incluido el prefijo `PTB1-`. En **Tengo un código**, pulsa **Pegar** y después **Unirme**.
- **Si no tenéis código**, pulsa **Generar código**. La opción **Internet** ya está seleccionada. Cuando termine la comprobación de la conexión, pulsa **Copiar código**, envíaselo en privado a la otra persona y deja la ventana abierta mientras se une.

No hace falta abrir puertos ni crear una cuenta. La primera conexión puede tardar un poco más. Si preferís quedaros dentro de la misma red wifi o del mismo router, elige **Solo red local** antes de generar el código.

El botón copia el código completo aunque solo veas una parte en pantalla. El código dura diez minutos y sirve una sola vez. Si caduca, genera otro. Los códigos de sincronización `PTBSYNC1` solo sirven para vincular dispositivos.

[Ver cómo crear el código](screenshots/trade-create.png) · [Ver cómo compartirlo](screenshots/trade-share.png) · [Seguir el intercambio de Alex y Mira en 11 capturas](trading.md)

Una vez conectados, ambos veréis las colecciones, los objetos y los saldos del juego.

1. Elige los Pokémon, objetos o fichas que quieras entregar. Los cambios se ven en directo.
2. Pulsa **Estoy listo**. Cuando los dos estéis listos, revisa **Entregas** y **Recibes**. Si quieres modificar algo, pulsa **Cambiar oferta**. Cada cambio requiere que volváis a marcar **Estoy listo**.
3. Pulsa **Confirmar intercambio** si estás de acuerdo. Solo se guarda cuando ambos confirmáis. Podrás consultarlo en el historial de **Intercambio**.

## Si no se conecta

- Comprueba que has usado el tipo de código correcto y que sigue vigente. Si se ha interrumpido la conexión, crea una sesión nueva.
- Para sincronizar, ambos dispositivos deben tener la misma partida. Para un intercambio, usa dos entrenadores distintos.
- En una red de invitados, dos equipos pueden tener acceso a Internet sin poder conectarse entre ellos. Usa otra red de confianza o crea una sesión por Internet.
- Si Cloudflare limita temporalmente las conexiones nuevas, espera antes de generar otro código. Si los dos estáis en la misma red, puedes elegir **Solo red local**.
- Al generar un código por Internet se abre una conexión temporal a través de Cloudflare. Si la red la bloquea, prueba otra conexión. En Mac, Windows x64 y Linux x64 o ARM64, la app descarga y verifica `cloudflared` si hace falta. En otras arquitecturas puede ser necesario instalarlo en el PATH para crear el código. Para unirte o usar la red local no necesitas esa descarga.

Las [instrucciones de compilación](README.es.md#instalación) explican cómo generar cada aplicación a partir del código fuente.
