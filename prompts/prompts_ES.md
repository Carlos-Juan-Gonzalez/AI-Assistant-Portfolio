# Prompts (ES)

Prompts usados para construir el proyecto, del más antiguo al más reciente. Cada entrada empieza con su fecha y hora de creación (`YYYY-MM-DD_HH-mm-ss`). La versión en inglés está en `prompts_EN.md` y debe mantenerse sincronizada.

## 2026-12-16_10-41-00 — Agente de clasificación de emails

Vamos a crear un agente encargado de clasificar los mensajes que no hayamos podido clasificar mediante las reglas programáticas de keywords.

El propio agente no realizará la clasificación inicial. Esta se llevará a cabo previamente, y únicamente se le pasarán aquellos mensajes que no hayan podido clasificarse mediante el sistema programático.

### Herramientas del agente (Tools)

El agente tendrá las siguientes herramientas:

- `classify_by_keywords`: Ejecuta las reglas de clasificación programática.
- `get_email_details`: Obtiene el contenido completo del correo.
- `list_available_labels`: Consulta las etiquetas disponibles en Gmail.
- `apply_label`: Aplica una etiqueta de Gmail.
- `mark_as_read`: Marca un mensaje como leído.
- `move_to_spam`: Envía un mensaje a spam.
- `move_to_trash`: Envía un mensaje a la papelera. Esta acción requiere autorización del usuario, por lo que no se llamará directamente a la API de Gmail. En su lugar, se le aplicará la etiqueta `Trash`, permitiendo recuperarlo posteriormente desde el frontend y decidir qué hacer con él.

### Flujo de trabajo (Workflow)

La estructura será la siguiente:

1. **Entrada de emails:** Los correos electrónicos serán obtenidos mediante el worker.
2. **Clasificación programática:** Se aplicarán las reglas de keywords para intentar clasificar los mensajes.
3. **Procesamiento automático:** Los mensajes que hayan podido clasificarse mediante el sistema programático serán procesados automáticamente.
4. **Clasificación mediante LLM:** Los mensajes que no hayan podido clasificarse se pasarán a un LLM. El agente analizará su contenido, contexto e intención.
5. **Resultado estructurado:** El agente devolverá un resultado estructurado que contendrá:
   - La categoría correspondiente.
   - La acción que debe realizarse.
   - Un nivel de confianza que indique la fiabilidad de la clasificación.
   - Una breve justificación de la decisión, que se registrará en los logs.
6. **Ejecución de acciones:** Finalmente, se ejecutarán las acciones correspondientes mediante la API de Gmail.

Estas acciones incluirán aplicar etiquetas, marcar mensajes como leídos, archivar aquellos que corresponda, enviar a spam los mensajes identificados como tal y aplicar la etiqueta `Trash` a los mensajes que deban eliminarse.

---

## 2026-12-16_11-01-53 — Documentación del proyecto (CLAUDE.md) y sistema de logging estructurado

Quiero que analices el proyecto existente y prepares un archivo `CLAUDE.md` junto con un sistema de logging estructurado, centrado especialmente en el seguimiento de la actividad de los agentes de IA.

No empieces a implementar nada hasta haber inspeccionado el repositorio e identificado su arquitectura actual.

### 1. CLAUDE.md

Crea un archivo `CLAUDE.md` con la información esencial y las directrices de desarrollo de este proyecto.

Debe incluir:

- **Visión general del proyecto:** Una breve descripción de la aplicación, su propósito y su funcionalidad principal.
- **Comandos de inicialización:** Los comandos básicos necesarios para inicializar, ejecutar y trabajar con el proyecto.
- **Estructura del proyecto:** Una descripción de la estructura actual de directorios y módulos.
- **Arquitectura:** Decisiones arquitectónicas importantes, convenciones y dependencias entre componentes.
- **Directrices de desarrollo:** Estándares de código, requisitos de tipado, gestión de errores y convenciones de inyección de dependencias.
- **Recursos protegidos:** Archivos y configuraciones que no deben modificarse sin autorización.
- **Gestión de dependencias:** Reglas sobre la incorporación o modificación de dependencias.

#### Mantenimiento de la estructura del proyecto

La estructura del proyecto documentada en `CLAUDE.md` debe reflejar siempre el repositorio real.

Cada vez que se introduzcan nuevos componentes, módulos o archivos, revisa la estructura existente y actualiza la documentación si es necesario.

No documentes componentes hipotéticos como si ya existieran.

### 2. Arquitectura y convenciones técnicas

Documenta y preserva los siguientes requisitos arquitectónicos:

#### Python y tipado

- Usa type hints en todo el código.
- Prioriza interfaces fuertemente tipadas y modelos de datos estructurados.
- Evita el uso innecesario de `Any`.
- Usa de forma coherente las convenciones de tipado existentes.

#### Inyección de dependencias y sesiones de base de datos

- Usa inyección de dependencias para el acceso a la base de datos.
- Sigue la arquitectura existente de session factory.
- Inyecta las sesiones de base de datos en repositorios y servicios cuando corresponda.
- Evita crear sesiones de base de datos de forma arbitraria dentro de la lógica de negocio.
- Mantén un ciclo de vida de sesión y una gestión de transacciones adecuados.

#### Gestión de errores y reintentos

- Usa `tenacity` para las operaciones de APIs externas que se puedan reintentar.
- Implementa políticas de reintento adecuadas para fallos transitorios de las APIs.
- Usa backoff exponencial cuando corresponda.
- Evita reintentar errores no recuperables u operaciones no idempotentes sin salvaguardas.
- Gestiona las excepciones de forma explícita y coherente.

#### Módulos específicos del proyecto

Presta especial atención a la arquitectura existente y a las responsabilidades de:

- La integración con Gmail.
- Los agentes de Gmail.
- El procesamiento de emails.
- Las excepciones relacionadas con emails.
- Las reglas de keywords y la clasificación programática.
- Los repositorios, servicios y tools de emails.

Inspecciona la implementación real de estos componentes antes de documentar sus responsabilidades o relaciones.

### 3. Sistema de logging estructurado

Diseña e implementa un sistema de logging estructurado usando **structlog**.

El sistema de logging debe cubrir toda la aplicación, con especial atención a los agentes de IA.

#### Requisitos generales de logging

- Usa `structlog` como librería estándar de logging.
- No uses nunca `print()` para depuración ni para el logging de la aplicación.
- Usa logs estructurados de tipo clave-valor.
- Incluye marcas de tiempo, niveles de severidad e información de contexto relevante.
- Registra las excepciones con su traceback.
- Evita logs duplicados o innecesarios.
- No expongas nunca credenciales, API keys, tokens OAuth ni otra información sensible.

#### Logging de agentes

Toda operación realizada por un agente debe ser trazable.

El sistema de logging debe registrar, siempre que aplique:

- La inicialización y ejecución del agente.
- El identificador del agente.
- El ID de ejecución o de correlación.
- Los identificadores de los emails de entrada.
- Las tools invocadas.
- Los argumentos de ejecución de las tools, excluyendo información sensible.
- Los resultados de ejecución de las tools.
- Las decisiones de clasificación.
- La categoría y la acción seleccionadas.
- Los niveles de confianza.
- El razonamiento de la clasificación o un resumen de la decisión.
- Los errores y excepciones.
- La duración de la ejecución.
- El estado final de la ejecución.

Debe ser posible reconstruir la secuencia de operaciones realizadas durante la ejecución de un agente.

#### Organización de los logs

Organiza los logs de forma lógica para que la actividad de los agentes se pueda distinguir de la actividad general de la aplicación y del worker.

Evalúa la configuración actual de Docker y de la aplicación antes de decidir cómo se almacenan y exponen los logs.

Asegúrate de que los logs sigan siendo accesibles durante el desarrollo y no introduzcas infraestructura ni dependencias innecesarias.

### 4. Seguridad y archivos protegidos

Los siguientes recursos están estrictamente protegidos:

- `credentials.json`.
- Credenciales OAuth y archivos de token.
- API keys.
- Archivos `.env`.
- Cualquier otro archivo que contenga información de autenticación o secretos.

**No modifiques, sobrescribas, borres, regeneres ni expongas estos recursos sin autorización explícita del usuario.**

Esta restricción también se aplica a la modificación de los scopes de autenticación o de la configuración OAuth.

### 5. Gestión de dependencias

No instales, elimines, actualices ni bajes de versión dependencias sin avisarme y obtener mi aprobación explícita.

Antes de proponer una nueva dependencia:

1. Explica por qué es necesaria.
2. Comprueba si las dependencias existentes pueden ofrecer la funcionalidad requerida.
3. Explica su impacto en la arquitectura.
4. Espera mi aprobación antes de hacer cambios.

### 6. Flujo de implementación

Sigue este proceso:

1. Inspecciona la estructura completa del proyecto.
2. Identifica la arquitectura actual y los módulos relevantes.
3. Revisa las implementaciones y convenciones de logging existentes.
4. Identifica la información que falte para documentar el proyecto con precisión.
5. Hazme preguntas si hay decisiones arquitectónicas o detalles del proyecto importantes que no estén claros.
6. Propón la arquitectura de logging antes de implementarla si hay decisiones relevantes que tomar.
7. Crea o actualiza `CLAUDE.md` basándote en el repositorio real.
8. Implementa el sistema de logging estructurado con `structlog`.
9. Integra el logging en los componentes relevantes de la aplicación, en especial agentes, tools y workers.
10. Añade o actualiza tests cuando corresponda.
11. Revisa la estructura del proyecto y actualiza `CLAUDE.md` para que refleje la implementación final.

### 7. Restricciones generales

- No hagas suposiciones sobre arquitectura no documentada.
- No reestructures módulos existentes sin necesidad.
- No dupliques funcionalidad existente.
- No introduzcas dependencias sin aprobación.
- No modifiques archivos de configuración protegidos ni de credenciales.
- No uses `print()` bajo ninguna circunstancia para el logging de la aplicación.
- No hagas cambios fuera del alcance de esta tarea sin consultarlo antes.

Antes de terminar, entrega un resumen de los cambios, la arquitectura de logging implementada, los archivos modificados y las decisiones pendientes.

### 8. Guardar los prompts

Todos los prompts usados para crear el proyecto (como este) deben guardarse en el directorio `prompts/` existente en la raíz del proyecto.

- Guarda la versión en español en `prompts/prompts_ES`.
- Guarda la versión en inglés en `prompts/prompts_EN`.
- Cada prompt debe incluir su fecha y hora de creación.
- Conserva los prompts anteriores en lugar de sobrescribirlos (y cambia el formato de los existentes).
- Mantén ambas versiones sincronizadas, de modo que representen las mismas instrucciones y la misma tarea.
- Usa un formato de fecha y hora coherente: `YYYY-MM-DD_HH-mm-ss`.

---

## 2026-12-16_11-20-30 — Estructura del README y regla de documentación

Vamos a dejar por ahora el refresh token de OAuth.

Estructura el README y añade en CLAUDE.md que se debe actualizar la estructura del proyecto en el README siempre que esta cambie.

## 2026-12-18_11-31-18 — Estructura del frontend web (monorepo), CORS y Docker

Vamos a empezar el frontend del proyecto. La aplicación será a la vez mi portfolio y mi asistente personal, y en el futuro tendrá tres clientes conectados al mismo backend: **web**, **escritorio** (Tauri, que envolverá la build web) y **móvil** (React Native con Expo).

El objetivo de esta tarea es dejar montada la **estructura** del frontend web, preparada para todo lo que se construirá después, sin contenido ni funcionalidades de negocio:

- **Sí se hace:** monorepo, configuración compartida, layout (contenedor central y barra lateral), tema claro/oscuro, i18n, rutas accesibles desde el navegador con preparación para roles, tipos y puntos de extensión para el chat, icono SVG de la mascota, CORS en el backend y cambios de Docker.
- **No se hace:** contenido de ejemplo del portfolio, funcionalidad del chat (ni simulada), vistas de emails, auth, Tauri ni Expo.

No empieces a implementar nada hasta haber inspeccionado el repositorio (en especial `CLAUDE.md`, `README.md`, `frontend/README.md`, `backend/app/api/main.py`, `backend/app/core/config.py` y la configuración de Docker) y haberme propuesto el plan y las dependencias.

### 1. Roles de usuario (preparación)

La web tendrá tres niveles de acceso. **La autenticación todavía no existe** y no se implementa en esta tarea, pero la estructura debe estar preparada para ella:

- **Visitante (sin auth):** verá la landing del portfolio.
- **Invitado (`guest`, con auth, p. ej. reclutadores):** verá la landing y, en el futuro, un chatbot limitado.
- **Propietario (`owner`, yo):** accederá al asistente completo (chat, emails, triage...).

Requisitos:

- Define el tipo de rol (`visitor | guest | owner`) y un proveedor/hook de sesión mínimo que por defecto devuelva `visitor` y permita cambiar de rol en desarrollo.
- Prepara un guard de rutas por rol mínimo y que la navegación se filtre según el rol. El frontend solo oculta o muestra: la seguridad real será responsabilidad del backend cuando exista la auth.
- No implementes login, tokens, cookies ni sesiones reales.

### 2. Estructura del monorepo

Crea el monorepo dentro de `frontend/` con **pnpm workspaces** y **Turborepo**:

- `apps/web`: aplicación web con **Vite + React + TypeScript**.
- `packages/core`: lógica compartida y **sin interfaz** (tipos, estado, hooks, registro de secciones, i18n, contratos del chat). No debe importar nada del DOM ni de librerías web de UI, porque lo reutilizará React Native.
- `packages/api-client`: tipos y cliente de la API generados a partir del OpenAPI de FastAPI (`/openapi.json`), con un script para regenerarlos. Solo se genera y se deja listo para usar; no se construyen vistas que lo consuman.
- Configuración compartida de TypeScript (modo `strict`), ESLint y Prettier.

No crees todavía `apps/desktop` ni `apps/mobile`; solo asegúrate de que la estructura permita añadirlos (Tauri reutilizará `apps/web`; Expo tendrá su propia UI sobre `packages/core`).

### 3. Tecnologías

- **Estilos:** Tailwind CSS + shadcn/ui en web. En móvil se usará NativeWind + React Native Reusables, así que los **design tokens** (colores, espaciados, radios, tipografía) deben definirse en un único sitio compartible y consumirse desde la configuración de Tailwind.
- **Datos del servidor:** TanStack Query (solo el proveedor configurado).
- **Estado de cliente:** Zustand (en `packages/core`).
- **Rutas:** React Router.
- **i18n:** i18next + react-i18next (compatible con React Native). Español e inglés desde el inicio, textos en archivos por idioma, detección del idioma del navegador y selector manual. Ningún texto visible escrito directamente en los componentes.
- **Tests:** Vitest + Testing Library.

### 4. Interfaz (layout)

La interfaz debe ser **lo más simple posible**:

- **Contenedor central** donde se renderiza la ruta actual. Las páginas quedan vacías (solo su estructura y el título traducido), sin contenido de ejemplo.
- **Barra lateral desplegable** (estilo claude.ai) con la navegación entre secciones, generada a partir del registro de secciones y filtrada por rol. En la parte inferior, la configuración de la página. Debe poder plegarse.
- **Configuración:** por ahora solo tema (claro / oscuro / sistema) e idioma.
- **Tema:** variables CSS. Por defecto se respeta `prefers-color-scheme` del navegador; la elección del usuario se guarda en `localStorage` (no se necesitan cookies mientras no haya renderizado en servidor). Sin parpadeo del tema al cargar.
- El layout se compone de **huecos configurables** (barra lateral, contenido, chat), de modo que cambiar la barra lateral a la derecha y el chat a la izquierda sea una preferencia, no otro layout. Prepara esa preferencia aunque por ahora solo se use la disposición por defecto (barra lateral a la izquierda).
- El **hueco del chat** existe en el layout pero queda vacío.
- Diseño responsive: en pantallas pequeñas la barra lateral pasa a ser un menú superpuesto.

### 5. Rutas

- Todas las secciones deben ser **accesibles directamente desde el navegador** por URL (enlaces profundos, recarga de página y botones atrás/adelante funcionando).
- Rutas iniciales, sin contenido: secciones del portfolio (`/`, `/projects`, `/projects/:id`, `/experience`, `/contact`) y secciones del asistente para `owner` (`/assistant`, `/emails`).
- Página 404 y página o redirección para acceso no autorizado según el rol.
- Las rutas se definen a partir del **registro de secciones** (punto 6), no duplicadas a mano.
- El servidor de desarrollo y cualquier servidor de producción que se configure en Docker deben devolver `index.html` para las rutas del SPA.

### 6. Registro de secciones y contratos del chat (solo preparación)

En el futuro el chat podrá guiar al usuario por la web: ofrecer llevarle a una sección, hacer scroll, resaltar elementos y explicarlos con un bocadillo de diálogo junto a la mascota flotante, que podrá moverse y acoplarse a izquierda o derecha. **Nada de esto se implementa ahora**; solo se dejan los contratos para no tener que rehacer la estructura:

- **Registro de secciones** en `packages/core`: lista cerrada de destinos navegables con su ruta, clave de traducción, icono y rol mínimo requerido. Es la única fuente para las rutas, la barra lateral y, en el futuro, los destinos permitidos del chat.
- **Tipos del chat** en `packages/core`, sin implementación:
  - Interfaz de transporte (`ChatTransport`) para eventos en streaming: fragmentos de texto, fin de mensaje, error y acción. Sin implementación real ni simulada. Debe ser independiente del proveedor de LLM.
  - Tipos de acción: `navigate` (destino del registro) y `point_at` (id de un elemento y texto).
  - Modos de presentación: `centered`, `docked-left`, `docked-right`, `floating`, `guide`.
- **Anclas de guía:** convención documentada de marcar los elementos señalables con `data-guide="<id>"`. No hace falta implementar el registro ni el posicionamiento.

### 7. Mascota del chat (SVG)

- Crea un componente de icono SVG sencillo: un personaje mínimo (un círculo con ojos y sonrisa), con `viewBox` cuadrado, escalable y usando `currentColor` / variables del tema para funcionar en modo claro y oscuro.
- Debe estar en un único componente o archivo fuente para poder sustituirlo fácilmente por otro SVG en el futuro y añadir estados más adelante (p. ej. pensando, hablando).
- Úsalo solo como icono (p. ej. en la barra lateral o el favicon), sin lógica de chat.

### 8. Backend: CORS

- Añade `CORSMiddleware` en `backend/app/api/main.py` con orígenes configurables desde `Settings` (`backend/app/core/config.py`), p. ej. `CORS_ORIGINS` como lista.
- Por defecto, solo los orígenes del servidor de desarrollo de Vite en local. Nada de `*`.
- Añade la variable a `backend/.env.example` con valores de ejemplo.
- Añade un test que compruebe que un origen permitido recibe las cabeceras CORS y uno no permitido no.
- La URL base de la API en el frontend se configura con una variable de entorno (`VITE_API_URL`).

### 9. Docker

- Revisa `backend/Dockerfile` y `backend/docker-compose.yml` y aplica los cambios necesarios para el frontend: por ejemplo, un `Dockerfile` en `frontend/` y un servicio para el servidor de desarrollo de Vite en Compose, con el código montado como volumen y `VITE_API_URL` apuntando a la API.
- Pasa `CORS_ORIGINS` al servicio de la API.
- Evalúa la configuración actual antes de decidir; si hay varias opciones razonables (servicio en Compose frente a ejecutar el frontend en el host, ubicación del `docker-compose.yml`), explícamelas y pregúntame.
- Añade un `.dockerignore` para el frontend (`node_modules`, builds, etc.).

### 10. Dependencias

Aplica las reglas de gestión de dependencias de `CLAUDE.md` también al frontend. Además:

- Presenta la lista completa de dependencias del frontend (runtime y desarrollo) agrupada por paquete del monorepo, indicando su impacto en lo que se compartirá con React Native, y espera mi aprobación.
- No añadas dependencias que solo se necesitarán en el futuro (p. ej. Framer Motion, Floating UI).
- En el backend no hace falta ninguna dependencia nueva para CORS (FastAPI ya incluye `CORSMiddleware`).

Ningún secreto en el frontend ni en variables `VITE_*` (son públicas en la build).

### 11. Actualización de CLAUDE.md

Además de mantener la estructura del proyecto al día como ya exige `CLAUDE.md`, añade al documento lo que esta tarea introduce y todavía no recoge:

- **Visión general y estado:** el frontend deja de ser un placeholder; describe qué existe (estructura web) y qué no (chat, auth, Tauri, Expo).
- **Comandos del frontend:** instalar, desarrollo, build, lint, type check, tests y regenerar el cliente de la API; y cómo levantar el frontend con Docker.
- **Arquitectura del frontend:**
  - Monorepo (`apps/*`, `packages/*`) y qué va en cada paquete.
  - `packages/core` sin DOM ni librerías web de UI, para reutilizarlo en React Native; la UI vive en cada app.
  - `packages/api-client` generado desde el OpenAPI del backend: no se edita a mano y se regenera cuando cambia la API.
  - Registro de secciones como única fuente de rutas, navegación y destinos del chat.
  - Roles (`visitor | guest | owner`): el frontend solo oculta o muestra; la autorización real será del backend.
  - Layout por huecos configurables (barra lateral, contenido, chat) y preferencia de disposición.
  - Contratos del chat (transporte, acciones `navigate`/`point_at`, modos de presentación), independientes del proveedor de LLM, y la convención `data-guide`.
  - Design tokens en un único sitio, compartibles con NativeWind en móvil.
  - Tema (variables CSS, `prefers-color-scheme`, `localStorage`).
- **Directrices del frontend:** TypeScript `strict`, ningún texto visible fuera de los archivos de i18n (ES y EN siempre sincronizados), ningún secreto en `VITE_*`, convenciones de tests con Vitest.
- **Arquitectura del backend:** CORS configurado con `CORS_ORIGINS` desde `Settings`, sin `*`.
- **Gestión de dependencias:** extiende la sección existente al frontend (instalar con pnpm en el paquete que corresponda, commitear `pnpm-lock.yaml`) y añade la lista de dependencias actuales del frontend junto a las del backend.

Sustituye también `frontend/README.md` por la documentación real del frontend y documenta `CORS_ORIGINS` y `VITE_API_URL` en el `README.md`. Los contratos preparados se documentan como contratos, no como funcionalidades.

### 12. Flujo de implementación

Sigue este proceso:

1. Inspecciona la estructura completa del proyecto y la documentación existente.
2. Revisa la configuración de la API (`main.py`, `config.py`) y Docker.
3. Hazme preguntas si hay decisiones arquitectónicas importantes que no estén claras.
4. Propón el plan, la estructura del monorepo y la lista de dependencias, y espera mi aprobación.
5. Crea el monorepo y la configuración compartida.
6. Implementa `packages/core` (roles y sesión mínima, registro de secciones, contratos del chat, i18n) y `packages/api-client`.
7. Implementa `apps/web`: layout, barra lateral, tema, idioma, rutas, guard por rol, páginas vacías, 404 y mascota SVG.
8. Implementa el CORS en el backend con su test.
9. Aplica los cambios de Docker.
10. Añade tests del frontend para la lógica de `core` (registro de secciones, filtrado por rol, tema) y el layout/rutas.
11. Ejecuta lint, type check y tests del frontend, y los del backend con los comandos de `CLAUDE.md`.
12. Actualiza `CLAUDE.md` y los README para que reflejen la implementación final.

### 13. Alcance

- No reestructures módulos existentes del backend sin necesidad.
- No crees contenido de ejemplo del portfolio ni textos de relleno más allá de los títulos de navegación.
- No implementes funcionalidad del chat (ni transporte simulado), vistas de emails, auth, Tauri ni Expo.
- No hagas cambios fuera del alcance de esta tarea sin consultarlo antes.

Antes de terminar, entrega un resumen de los cambios, la estructura del frontend implementada, los archivos modificados, los comandos para ejecutarlo y las decisiones pendientes.

## 2026-12-18_11-45-25 — Respuestas al plan del frontend web

Respuestas a la propuesta de plan y dependencias de la entrada anterior:

Actualiza todas las dependencias (usa las versiones más recientes de la lista propuesta).

1. Ubicación de Compose: A (un `docker-compose.yml` en la raíz que incluye `backend/docker-compose.yml` y `frontend/docker-compose.yml`). Por ahora Windows no ha dado fallos de rendimiento y es mejor a largo plazo.
2. Servidor de producción en Docker: solo desarrollo.
3. Versión de Node en el host: actualiza Node; el que está instalado es para pruebas que hice, no pensando en este proyecto.

## 2026-12-18_12-17-43 — Design tokens en un paquete propio y commit

Le he estado echando un vistazo a lo que estabas haciendo mientras lo hacías y todo bien. Me gustaría que los design tokens, al ser consumidos tanto por móvil como por web, no estén dentro de `packages/core` y los separes en su propio paquete, porque no quiero que al consumir los tokens de diseño se arrastren dependencias innecesarias. Sepáralos y haz el commit; yo haré el pull request.
