<p align="center">
  <img src="../mac/assets/icon.png" width="88" alt="">
</p>
<h1 align="center">PokeTokenBar Multiplayer</h1>
<p align="center">
  <strong>Mientras programas, tu Pokémon crece.</strong><br>
  Consulta el consumo de tus herramientas de IA, completa la Pokédex e intercambia con amigos desde Mac, Windows o Linux.
</p>
<p align="center">
  <a href="#instalación"><strong>Instalar</strong></a> ·
  <a href="#intercambio">Intercambiar</a> ·
  <a href="#tu-partida-en-otro-equipo">Llevarme mi partida</a> ·
  <a href="inicio.md">Guía de inicio</a> ·
  <a href="../README.md">English</a>
</p>

<p align="center">
  Edición Multiplayer hecha por <a href="https://github.com/Capoeira-do-code"><strong>Capoeira do code</strong></a><br>
  Basada en el proyecto original <a href="https://github.com/chattymin/PokeTokenBar">PokeTokenBar de chattymin</a>
</p>

<table>
  <tr>
    <td width="33%" align="center"><img src="screenshots/macos.png" alt="Panel de macOS con el progreso del huevo, la actividad y los límites"></td>
    <td width="67%" align="center"><img src="screenshots/desktop.png" alt="Panel de Windows y Linux con el consumo de los últimos siete días y el saldo de la partida"></td>
  </tr>
  <tr>
    <td align="center"><strong>macOS</strong><br>Barra de menús</td>
    <td align="center"><strong>Windows y Linux</strong><br>Aplicación de escritorio</td>
  </tr>
</table>

## De tu primera sesión a tu primera captura

Empiezas con un huevo. Abre Codex o Claude Code en tu ordenador, trabaja como siempre y pulsa **Actualizar** en PokeTokenBar. La app lee los registros locales y convierte la actividad nueva en progreso. Cuando el huevo eclosiona, puedes seguir la evolución de tu compañero y descubrir qué especie te tocará después.

| En la app | Qué puedes hacer |
| --- | --- |
| **Inicio** | Consulta los tokens de hoy, la semana y el mes. Filtra por herramienta y revisa el coste estimado y los límites disponibles. |
| **Colección** | Explora tu Pokédex, consulta el historial de capturas y descubre las variantes que has conseguido. |
| **Tienda y Bolsa** | Gasta fichas en huevos y objetos. Usa Caramelos Raros para acelerar el crecimiento y mentas para cambiar la naturaleza. |
| **Intercambio** | Ofrece Pokémon, objetos o fichas a otro entrenador. Los dos revisáis el resultado antes de confirmarlo. |
| **Partidas y Dispositivos** | Guarda una copia, cambia de plataforma o sincroniza tu progreso entre tus propios equipos. |

Las fichas pertenecen a la partida. Gastarlas o regalarlas deja intactos tu saldo de API, tu suscripción y tus límites de uso. Los costes que ves en el panel son orientativos.

<details>
<summary><strong>Ver la colección, la tienda y la bolsa en macOS</strong></summary>

| Pokédex | Tienda | Bolsa |
| :---: | :---: | :---: |
| ![Cuadrícula de la Pokédex](screenshots/grid.png) | ![Objetos y precios en la tienda](screenshots/shop.png) | ![Inventario de la bolsa](screenshots/bag.png) |

[Ver el modo claro](screenshots/day.png) · [Ver la colección](screenshots/collection.png) · [Ver los créditos](screenshots/credits.png)

</details>

## Coste estimado

Pulsa la **ⓘ** junto a **Coste estimado** en Inicio. Selecciona un periodo y consulta la suma en dólares, los modelos utilizados y la parte que representa cada uno. En Mac, despliega **Desglose de tokens** para ver la entrada, la salida y la caché. En Windows y Linux puedes elegir también **Total** para consultar todo el historial local de la herramienta seleccionada.

La app descarga el [catálogo de Models.dev](https://models.dev/) una vez al día y permite actualizarlo manualmente. El cálculo se realiza en tu equipo. Sin conexión se conservan las últimas tarifas válidas o las incluidas en la app. El Mac da prioridad al coste registrado por la herramienta cuando existe. Cuando falta un precio o el registro está incompleto, el total puede ser parcial.

El uso de Codex se valora a precios equivalentes de API. La app no importa el historial web de ChatGPT ni la factura de tu suscripción.

## Intercambio

**Un solo código para los dos.** Abrid **Intercambio** en ambos equipos. Podéis usar plataformas diferentes.

| Si creas la sesión | Si recibes el código |
| --- | --- |
| Deja **Internet** seleccionado y pulsa **Generar código**. Cuando esté listo, pulsa **Copiar código**, envíalo por privado y deja la ventana abierta. | Copia el código completo, incluido `PTB1-`. En **Tengo un código**, pulsa **Pegar** y después **Unirme**. |

<p align="center">
  <img src="screenshots/trade.png" width="620" alt="Intercambio en macOS con las opciones de pegar un código recibido o generar uno nuevo">
</p>

1. Elegid qué queréis entregar. Los dos podéis ver los cambios en directo.
2. Pulsad **Estoy listo** y revisad **Entregas** y **Recibes**. Si alguien modifica la oferta, ambos tendréis que volver a marcaros como listos.
3. Pulsad **Confirmar intercambio** en los dos equipos. La operación queda guardada en el historial.

El código es de un solo uso y caduca a los diez minutos. La sesión por Internet usa un túnel temporal de Cloudflare. No hace falta crear una cuenta ni abrir puertos. Si compartís red, podéis elegir **Solo red local** antes de generar el código.

**[Ver el intercambio completo de Alex y Mira en 11 capturas](trading.md)** · En esta demostración por Internet, Alex entrega a Pikachu, un Caramelo Raro y 250 fichas a cambio de Eevee y una menta. La guía está en inglés.

<p align="center">
  <img src="screenshots/trade-demo/05-offer.png" width="650" alt="Vista de Alex con Pikachu seleccionado, la oferta de Eevee de Mira y el resumen de lo que recibe cada uno">
</p>

[Crear el código](screenshots/trade-create.png) · [Compartirlo](screenshots/trade-share.png) · [Ver Windows y Linux](screenshots/desktop-trade.png) · [Resolver problemas de conexión](inicio.md#si-no-se-conecta)

## Tu partida en otro equipo

| Quieres… | Usa… | Cómo funciona |
| --- | --- | --- |
| Cambiar de ordenador | **Partidas** · `.ptbsave` | Exporta en el equipo de origen e importa en el otro. Revisa la vista previa y guarda una copia antes de reemplazar la partida de destino. |
| Jugar con el mismo perfil en dos equipos | **Dispositivos** · `PTBSYNC1` | Empieza con la misma partida en ambos. Vincúlalos con el código de sincronización, revisa los cambios y aprueba en los dos. |
| Dar algo a otra persona | **Intercambio** · `PTB1` | Cada persona conserva su propia partida. Compartid únicamente el código de intercambio. |

Tras la primera vinculación por red local puedes sincronizar equipos de confianza sin volver a pegar el código. La sincronización automática local es opcional. Por Internet siempre se genera un código nuevo.

Las escalas de crecimiento varían según el cliente. Si ambos equipos tienen un huevo, la sincronización conserva la incubación local. Para trasladar el progreso del huevo usa el archivo de partida. Guarda una copia nativa de Mac para conservar detalles exclusivos como las formas, los perfiles de combate y las plegarias.

## Instalación

Descarga la [última versión estable](https://github.com/Capoeira-do-code/PokeTokenBar-Multiplayer/releases/latest) para tu equipo. En Mac, descomprime el ZIP y copia la app a Aplicaciones. En Windows x64, guarda el ejecutable en una carpeta con permisos de escritura. En Linux x86_64, extrae el archivo antes de abrirlo.

### Actualizaciones desde la app

A partir de la **v2.6.0**, las aplicaciones empaquetadas buscan versiones estables en GitHub. Desde **Ajustes** puedes desactivar la búsqueda automática o comprobar si hay novedades. Pulsa **Descargar** y espera a que se verifique el archivo. Termina los intercambios o sincronizaciones activos y elige **Instalar y reiniciar**. La partida se guarda por separado.

Si usas una versión anterior, instala primero el paquete nuevo. Al ejecutar desde el código fuente, la app enlaza con la descarga y conserva tus cambios. Para compilarla, [descarga el código fuente](https://github.com/Capoeira-do-code/PokeTokenBar-Multiplayer/archive/refs/heads/main.zip) y sigue estos pasos.

### macOS

En macOS 14 o posterior, con Xcode y Swift 6, abre una terminal en la carpeta del proyecto y ejecuta lo siguiente.

```sh
cd mac
./scripts/build-app.sh --no-install
open build/PokeTokenBar.app
```

Busca el icono junto al reloj. La app es universal para Apple silicon e Intel. Para abrirla al iniciar sesión, copia `PokeTokenBar.app` a **Aplicaciones** y activa la opción en **Ajustes**.

### Windows

Abre `PokeTokenBar.exe` si ya tienes el ejecutable. Desde el código fuente, instala Python 3.11 o posterior con Tcl/Tk y haz doble clic en [`win/Iniciar.cmd`](../win/Iniciar.cmd). El primer inicio instala las dependencias en la carpeta de la aplicación.

### Linux

Usa un escritorio X11 o XWayland y Python 3.11 o posterior. En Debian o Ubuntu puedes preparar e iniciar el cliente desde la carpeta del proyecto con estos comandos.

```sh
sudo apt install python3-tk python3-venv
cd win
python3 start.py
```

Si has descargado el paquete de Linux x86_64, extráelo y ejecuta `./PokeTokenBar`.

## Herramientas compatibles

- **Los tres sistemas** leen sesiones locales de Claude Code y Codex. Las conversaciones de la web de ChatGPT no se importan automáticamente.
- **macOS** también admite Gemini, Antigravity, OpenCode, Hermes Agent, Cursor, Grok, Copilot, Kiro, Pi, omp, omo, Aside, Kimi Code y Devin. La base [v2.5.8](https://github.com/chattymin/PokeTokenBar/releases/tag/v2.5.8) incluye historial de actividad, filtros de proveedores y dificultad ajustable.

Las métricas disponibles dependen del proveedor y del tipo de sesión. En Mac, haz clic derecho en un total para copiar la cifra exacta. En Windows y Linux, pasa el puntero por las barras del gráfico para consultar cada día.

## Privacidad y conexión

La actividad se lee en tu equipo. El archivo portátil incluye identificadores, nombres de entrenador y dispositivo, historial y datos de la partida. No incluye tus conversaciones, credenciales ni archivos de código. Durante un intercambio, la otra persona puede ver tu nombre de entrenador, colección, objetos y saldo del juego.

La app puede conectarse a PokéAPI para cargar datos e imágenes, a GitHub para consultar actualizaciones y a los proveedores según las opciones activadas. Para alojar una sesión por Internet, en equipos compatibles descarga y verifica `cloudflared` si hace falta. Unirse a una sesión o jugar por red local funciona sin esa descarga. [Compatibilidad y límites de conexión](inicio.md#si-no-se-conecta).

## Créditos

**Edición Multiplayer hecha por [Capoeira do code](https://github.com/Capoeira-do-code).** Encontrarás estos enlaces en **Ajustes → Créditos** tanto en [Mac](screenshots/credits.png) como en [Windows y Linux](screenshots/desktop-credits.png).

| Proyecto | Autoría | Base de esta edición |
| --- | --- | --- |
| [PokeTokenBar · proyecto original](https://github.com/chattymin/PokeTokenBar) | chattymin y colaboradores | [v2.5.8 · `b64f3ed`](https://github.com/chattymin/PokeTokenBar/commit/b64f3ed49cf6ca857b029699c906d96fdaaf7c89) |
| [PokeTokenBar for Windows](https://github.com/NMHK-134711/PokeTokenBar-for-Windows) | NMHK-134711 | [v0.2.0 · `3b528af`](https://github.com/NMHK-134711/PokeTokenBar-for-Windows/commit/3b528af474e2fc0984ca7222fc5c834e6917e155) |

[Datos e imágenes de PokéAPI](https://pokeapi.co/) · [Licencia de Multiplayer](../LICENSE) · [Licencia de macOS](../mac/LICENSE) · [Licencia de Windows](../win/LICENSE)

Proyecto de fans independiente, sin afiliación con Nintendo, Game Freak, Creatures ni The Pokémon Company. Las marcas e imágenes de Pokémon pertenecen a sus titulares. Las capturas usan partidas de ejemplo. El cliente de Windows y Linux se capturó en un Mac con Tk.

---

[Compilación y pruebas](README.en.md#verify-the-clients) · [Formato de partida](portable-save.md) · [Protocolo de intercambio](trade-protocol-v1.md) · [Sincronización](sync-protocol-v1.md)
