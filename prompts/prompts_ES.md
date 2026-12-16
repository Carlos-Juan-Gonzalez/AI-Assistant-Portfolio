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
