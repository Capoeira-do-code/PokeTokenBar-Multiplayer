# Primeros pasos

PokeTokenBar muestra el consumo de tus herramientas de programación y lo convierte en progreso local. La instalación nueva usa el idioma del sistema si está disponible. Puedes elegir **Español** en **Ajustes**.

## Un vistazo a la interfaz

| Plataforma | Capturas con datos de ejemplo |
|---|---|
| macOS | [Modo oscuro](screenshots/macos.png) · [Modo claro](screenshots/day.png) · [Tienda](screenshots/shop.png) · [Bolsa](screenshots/bag.png) · [Colección](screenshots/collection.png) · [Intercambio](screenshots/trade.png) |
| Windows y Linux | [Inicio](screenshots/desktop.png) · [Intercambio](screenshots/desktop-trade.png) |

Las capturas del cliente de Windows y Linux se hicieron con Tk en un Mac. Los tipos de letra y los controles de la ventana pueden cambiar en tu equipo.

## Abrir la aplicación

- **Mac** · Abre `mac/build/PokeTokenBar.app` y pulsa el icono junto al reloj. Para iniciar la app automáticamente al entrar en macOS, usa la instalación en Aplicaciones que se describe en el [README](../README.md#macos).
- **Windows** · Abre `PokeTokenBar.exe`. Cerrar la ventana la deja en la bandeja del sistema cuando el icono está disponible. El menú del icono permite volver a abrirla o salir.
- **Linux** · Extrae el archivo de Linux y ejecuta `./PokeTokenBar` en un escritorio X11 o XWayland. Cerrar la ventana termina la aplicación. Minimízala para mantenerla activa.

Si tienes **PokeTokenBar-Windows-Linux.zip**, extrae la carpeta completa. Este paquete usa Python 3.11 o posterior con Tcl/Tk. Abre `Iniciar.cmd` en Windows o ejecuta `python3 start.py` desde la carpeta en Linux. En Debian o Ubuntu necesitarás `python3-tk` y `python3-venv`. El primer inicio descarga las dependencias en la carpeta local `.venv`.

En **Inicio** encontrarás el progreso del huevo o del compañero, el consumo y los límites. Si acabas de empezar, usa Codex o Claude Code en ese equipo y pulsa **Actualizar**. La aplicación lee registros locales de estas herramientas. Las conversaciones de la web de ChatGPT no se importan automáticamente.

En Mac, pulsa el huevo o el compañero para abrir tu **ficha de entrenador**. Verás el progreso exacto, tu saldo de fichas y los accesos a la colección, la tienda y los intercambios. Puedes cambiar el nombre con el lápiz. La interfaz sigue el modo claro u oscuro de macOS. El botón de información junto al coste explica cómo se calcula.

En Windows y Linux, usa los filtros junto a **Tokens de hoy** para ver la actividad de cada herramienta. Pasa el puntero por las barras de los últimos siete días para consultar las cifras exactas.

El coste es una estimación con tarifas de API. Las fichas de la tienda y los intercambios forman parte de la partida. Gastarlas no modifica tu cuenta ni tu factura.

## Usar la misma partida en dos equipos

1. En el equipo que tiene la partida que quieres conservar, abre **Ajustes → Partidas** en Mac o **Partidas** en Windows y Linux. Exporta el archivo `.ptbsave`.
2. Guarda también una copia de la partida del equipo de destino si quieres conservarla. Importa allí el primer archivo y revisa el resumen antes de confirmar el reemplazo.
3. En los dos equipos abre **Dispositivos** en Mac o la sección de sincronización de **Ajustes** en Windows y Linux.
4. Si comparten red, crea una sesión **LAN** en uno. Pega el código `PTBSYNC1` en el otro. Si el sistema pregunta, permite la conexión en tu red local.
5. Comprueba los cambios y aprueba en los dos equipos. La primera sincronización por LAN los vincula. En las siguientes podrás elegir el dispositivo disponible. La sincronización automática local es opcional.

La sincronización v1 conserva el progreso local de incubación si ambos equipos tienen un huevo. Para trasladar su progreso exacto entre equipos, exporta e importa la partida. Las escalas de crecimiento de cada cliente son distintas.

## Intercambiar con otro entrenador

En **Intercambio**, un entrenador crea una sesión LAN o por Internet y comparte en privado el código `PTB1`. El otro lo pega y se conecta. Los códigos duran diez minutos y sirven una sola vez. Ambos veréis las colecciones disponibles, los objetos y los saldos del juego.

Seleccionad lo que queráis ofrecer. Cada cambio desbloquea las dos ofertas. Cuando ambas estén bloqueadas, revisad lo que entregáis y recibís antes de confirmar. El historial aparece en la pantalla de intercambio.

## Si no se conecta

- Comprueba que has usado el tipo de código correcto y que sigue vigente. Si se ha interrumpido la conexión, crea una sesión nueva.
- Para sincronizar, ambos dispositivos deben tener la misma partida. Para un intercambio, usa dos entrenadores distintos.
- En una red de invitados, dos equipos pueden tener acceso a Internet sin poder conectarse entre ellos. Usa otra red de confianza o crea una sesión por Internet.
- Para alojar una sesión por Internet en Linux, instala `cloudflared` en el PATH. En Mac y Windows la aplicación puede descargar una versión verificada. Unirse a una sesión o usar LAN funciona sin esa descarga.

Las [instrucciones de compilación](../README.md#run-from-source) explican cómo generar cada aplicación a partir del código fuente.
