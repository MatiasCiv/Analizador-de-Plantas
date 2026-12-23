# Contexto compartido: análisis multi-planta de flujo de paletas

Lee también `copilot-instructions.md` en la raíz: contiene el contexto
operativo, las reglas de análisis y los detalles históricos conocidos de
Fuenlabrada. Es una referencia histórica, no una prueba de que una regla se
aplique a otra planta ni a una nueva versión de su programa. Si falta algún
archivo necesario, solicita al usuario que lo facilite; no completes los
huecos con suposiciones.

## Estructura multi-planta del proyecto

Cada planta o línea reside en su propia carpeta aislada `plantas/<planta>/`
para evitar mezclar configuraciones, planos o bases de datos entre fábricas:

- `plantas/<planta>/<programa>.L5X`: exportación del proyecto Rockwell Logix.
- `plantas/<planta>/<plano_pfd>.xlsx`: plano PFD en Excel (fuente vectorial
  para el mapa de calor; no convertir a CSV para conservar dimensiones y
  celdas combinadas).
- `plantas/<planta>/plc_config.json` y `plc_test.json`: contrato de variables,
  rutas CIP y parámetros de sondeo específicos de esa planta.
- `plantas/<planta>/mapa.json` (opcional): lista de estaciones por capa y modo
  para el cálculo antiguo (`map_file`). Las plantas con reglas no lo necesitan.
- `plantas/<planta>/data/scada.db` y `scada_test.db`: históricos SQLite
  aislados de producción y pruebas para esa planta.
- `tmp_l5x/<planta>/`: carpeta temporal (excluida de Git) donde
  `herramientas/limpiar_l5x.py` extrae `aois.xml`, `tags.xml` y `programs.xml`
  sin hardware ni históricos para no saturar la ventana de contexto.
- `herramientas/`: `nueva_planta.py` (alta de carpeta), `limpiar_l5x.py`,
  `analizar_planta.py` (propuesta de reglas e informe) y
  `generar_simulador.py` (rutina de prueba desde las reglas de la planta).

Los agentes deben operar siempre sobre la carpeta `plantas/<planta>/`
indicada por el usuario sin alterar archivos ni bases de datos de otras
plantas.

## Flujo general de las plantas CHEP (descrito por el usuario)
Úsalo como guía y comprueba en cada programa los nombres y las señales:
- **Entradas de pilas** `SI_SC`: una carretilla deja pilas de unas 20
  paletas (son solo origen). `PS_S20` las desapila: tiene secuencia propia y
  sus atascos interesan.
- Las paletas buenas se apilan en `CL_S20`/`PL_S20` (en Fuenlabrada también
  `PL_ST1`, sin apiladores `CL`) en pilas de unas 20 y salen por `CL_SC` y
  `PL_SC` (pintura), donde las retira otra carretilla (son solo final).
- Las paletas a reparar van a bancos `RB` y vuelven a la línea; algunas
  plantas (Sevilla) hacen tracking línea → banco → línea.
- Otros flujos van a los robots `KL` y vuelven a la línea.
- El resto de estaciones reciben de una y entregan a otra: si una no tiene
  origen o destino identificado, es un hueco del análisis.
- El tamaño de pila no es fijo; no lo des por hecho.

## Flujo entre agentes

1. **Analista de flujo PLC** ejecuta `herramientas/analizar_planta.py` sobre la
   planta, revisa offline `aois.xml`, `tags.xml`, `programs.xml`, el
   estándar, el PFD `.xlsx` y la aplicación existente. Entrega un **Contrato
   de Transferencia** con propuesta de variables, mapeo JSON, reglas,
   almacenamiento y pruebas con evidencias y dudas.
2. El usuario revisa y aprueba expresamente el alcance. Una propuesta
   pendiente, un archivo generado o una simple selección de agente no
   constituyen aprobación.
3. **Desarrollador de aplicación** implementa únicamente lo aprobado sobre la
   configuración de la planta (`plantas/<planta>/plc_config.json`) y el código
   genérico de captura (`pycomm3`) / visualización (`PySide6`), verificando
   con pruebas offline.
4. **Simulador PLC de pruebas** genera por separado una rutina de prueba
   aislada (usando subrutinas estándar `SBR`/`RET` compatibles con Studio
   5000, evitando AOIs complejas salvo petición expresa) que cubra el contrato
   aprobado. Puede trabajar tras la aprobación en paralelo al desarrollo.
5. Se comparan las salidas esperadas del simulador con la aplicación y se
   informa de lo probado y lo que sigue pendiente. La validación en planta
   requiere una autorización independiente.

En un mismo chat, conserva la propuesta y su aprobación en el contexto. Si
se cambia de chat, el usuario debe proporcionar la propuesta aprobada y las
decisiones, o un archivo que las contenga. Si falta el contrato o su
aprobación, el agente receptor debe pedirlos antes de implementar.

## Contrato de transferencia

El análisis debe identificar la planta (`plantas/<planta>/`) y versión exacta
de las fuentes, y aportar:

- Flujo, bifurcaciones, equipos y zonas, con referencias concretas al L5X,
  estándar y PFD `.xlsx`; distingue flujo confirmado, hipótesis y puntos no
  resueltos.
- Para cada variable: ruta y ámbito exactos (`Controller` vs `Program:`),
  tipo y acceso (`ExternalAccess`), equipo y zona, significado demostrado,
  condiciones de validez y automático, frecuencia propuesta (`fast`/`slow`),
  calidad, procedencia, marca temporal y evidencia.
- Para cada métrica o capa del *heat map*: fórmula, unidad, numerador y
  denominador, condiciones de inclusión, tratamiento de datos ausentes y
  calidad; qué guardar en SQLite (`events` y `heatmap_buckets`), estimación
  de volumen y compatibilidad histórica.
- Incertidumbres, variables no validadas, límites de sondeo CIP y pruebas
  con entradas y resultados esperados, incluidos cambios de automático,
  pérdida de lecturas (`None`), huecos (`max_gap_ms`), reinicios y posibles
  eventos perdidos.
- Alcance propuesto, decisiones que debe confirmar el usuario y archivos
  afectados. Mantén fuera de implementación las reglas no aprobadas.

## Arquitectura técnica y métricas de referencia

- **Comunicación PLC (`pycomm3`):** Usar `LogixDriver` con `init_tags=True`
  (necesario para resolver miembros de UDT) e `init_program_tags=False`
  (salvo que la planta utilice ámbito de programa), leyendo en bloques CIP
  por grupo (`fast`/`slow`). Una lectura fallida o desconexión debe
  registrarse como `None` (`NULL`), nunca como `0`.
- **Visualización del *Heat Map* (`.xlsx` vectorial):** Renderizar el plano
  directamente desde `plantas/<planta>/<plano_pfd>.xlsx` mediante `openpyxl`
  en `QGraphicsScene`, vinculando cada estación por su nombre de celda sin
  coordenadas hardcodeadas.
- **Modos de análisis y escala de color (`Tiempo Base`):**
  - **Estado nominal por defecto:** Las estaciones con datos válidos y sin
    actividad, retención ni demoras se representan en **verde** (`#2ECC71`).
    Las estaciones sin datos se representan en **gris**.
  - **Modo Ocupación / Retención:** Evalúa el tiempo válido (con condiciones
    de zona activas) en que la estación está ocupada o no lista para cargar
    (`READY2LOAD == 0`, `STATE IN (1, 2, 3)`, fallo activo o etapa de
    retención), escalando de verde a amarillo (`50 %`) y rojo (`100 %`).
    `STATE` 1 y 3 se registran además como discrepancia foto-célula/datos.
  - **Modo Tiempo de Transferencia:** Mide la duración real de descarga/paso
    (desde inicio de descarga hasta confirmación de salida `UNLOADED` / paso
    completado) comparada contra un **Tiempo Base (`T_base`)** configurable en
    la UI: verde si `<= 1.0 * T_base`, amarillo en `1.0 * T_base` y rojo
    crítico si `>= 2.0 * T_base`.
  - **Modo Conjunto:** Toma la severidad máxima entre ocupación/retención y
    tiempo de transferencia.
  - **Modo Bloqueo (`block_rules`, principal):** paleta retenida con un
    destino vacío y listo, o atrapada en tránsito (`STATE` 3). Color por el
    porcentaje de tiempo en automático retenido más allá de `T_base`; rojo
    directo si hay atasco (`STATE` 3 durante `jam_s` o más).
  - **Desapiladoras (`destackers`):** tiempo con la salida de `PS_S20` vacía,
    repartido por causa, y atascos en la entrega.
  - **Bancos de reparación (`repair_banks`):** tabla con paletas extraídas
    (petición completada), devueltas (contador del PLC) y espera por banco.
  - **Estaciones con `transfer_rules` en `plc_config.json`** (Fuenlabrada:
    49 estaciones): el color usa la duración de la espera o de la
    transferencia; verde hasta `T_base` y rojo desde `red_factor` (`3.0`)
    veces `T_base`. Sin dato nunca se pinta verde. En una planta con reglas,
    las estaciones sin regla quedan sin color.
  - **Estaciones con `dwell_rules`** (sin regla de transferencia): permanencia
    de paleta con la zona en automático. Si la estación calcula `STATE`, con
    la fotocélula (`STATE` 1 o 2); si no, con `PalletPresent` o `DataPresent`.
  - **Estaciones fusionadas** (una celda del PFD con varios tags, p. ej.
    `CC` + `CT` elevador o noria + stop): un solo recuadro con el peor color
    de los tags que tengan regla, en este orden: severidad (rojo a amarillo),
    sin dato, fuera de automático, posterior no disponible y verde. El detalle
    lista todos los tags de la celda.

## Seguridad y límites

- Analiza los programas exportados sin conectar al PLC. No escribas en un
  PLC, cambies su programa o seguridad, ni lances descargas o importaciones.
  Una conexión futura requiere autorización específica del responsable,
  confirmación del destino y lectura exclusiva.
- El código de simulación puede asignar valores a tags ficticios **dentro de
  un PLC o emulador aislado**, nunca en producción ni junto a una rutina
  que escriba los mismos tags. Generar un archivo no autoriza importarlo,
  cargarlo ni ejecutarlo. No debe manejar E/S físicas.
- Diferencia mediciones y estimaciones; una etapa 700, ocupación o espera no
  demuestra por sí sola avería o bloqueo. El modo requerido depende de la
  lógica real de cada equipo: no equipares `AUTO_ON` y `AUTO_RUN`.
- No atribuyas paletas a bancos RB mediante una señal no validada. En
  Fuenlabrada se conocen solicitudes de extracción y alternativas de lógica
  LP, pero la extracción completada sigue pendiente de validación.
- `test3.L5X` y `SIM_HEATMAP_FULL.L5X` son rutinas de ejemplo/simulación, no
  programas completos ni prueba de funcionamiento en planta; `test2.L5X` es
  una referencia de formato de importación. Ninguno demuestra compatibilidad
  universal.

## Cómo utilizarlos

En VS Code, abre este proyecto y selecciona **Analista de flujo PLC** en el
selector de agentes. Indica la carpeta de la planta (`plantas/<planta>/`) y
facilita o identifica las versiones del `.L5X`, estándar y PFD `.xlsx`.
Revisa la propuesta y señala explícitamente qué apruebas. Después selecciona
**Desarrollador de aplicación** o **Simulador PLC de pruebas** en el mismo
chat, o proporciona el contrato aprobado en uno nuevo.

Los agentes pueden ofrecer una transferencia interactiva si el entorno la
admite y está activada; no es necesaria para usarlos. La transferencia no
sustituye la aprobación del contenido. Para Copilot en VS Code, la opción
experimental `chat.agentHost.handoffs.enabled` habilita esta funcionalidad;
inicia un chat nuevo tras activarla. Las instrucciones no constituyen un
control técnico de seguridad: revisa las herramientas y acciones propuestas.
