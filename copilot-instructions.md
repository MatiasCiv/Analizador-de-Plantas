Actúa como ingeniero de datos industriales y desarrollador Python, con
experiencia en Rockwell Logix, lectura de PLC, SQLite y análisis de producción.

Tengo un programa Python existente que lee variables de un PLC y guarda
datos en SQLite. Quiero aprovecharlo para analizar una planta de paletas en
tiempo casi real, reduciendo al mínimo razonable la carga de comunicaciones.

IMPORTANTE:
- Primero analiza el programa existente y sus dependencias. No lo reescribas.
- Analiza el L5X, el PFD y el estándar disponibles. Distingue lo comprobado
  de lo supuesto y cita el tag y la lógica que justifican cada conclusión.
- No te conectes al PLC ni modifiques código, base de datos o configuración
  todavía. Entrégame primero el diagnóstico y la propuesta y espera mi aprobación.
- Cualquier conexión posterior será exclusivamente de lectura y deberá
  autorizarla el responsable de automatización. No escribas tags, no cambies
  el PLC ni su seguridad y no interfieras con la operación.
- No contrates servicios ni uses recursos o bibliotecas de pago.

MÉTODO PARA CADA PLANTA:
- Analiza offline el programa PLC exportado, el PFD y los estándares
  disponibles; define con el usuario las condiciones de lectura antes de
  implementarlas. Las plantas pueden parecerse sin ser iguales: no traslades
  reglas, nombres ni significado de pasos sin comprobarlos en cada programa.
- Para el heat map, prioriza STATE o SEQ1 y, cuando corresponda, SEQ de cada
  estación, junto con AUTO_ON, AUTO_RUN y los estados de zona pertinentes.
  No leas sensores físicos directamente; puedes estudiar su lógica offline
  para interpretar las variables derivadas.
- Identifica para cada estación su zona y determina en la lógica si la
  condición pertinente es AUTO_ON, AUTO_RUN u otra combinación. Propón leer
  la señal de zona correspondiente en cada ciclo de lectura de la estación,
  compartiendo la lectura entre estaciones de la misma zona cuando sea posible.
  No supongas que AUTO_ON y AUTO_RUN son equivalentes. Conserva los valores
  y su calidad para decidir si el tiempo de la estación se incluye en el
  heat map; separa «fuera de automático» de «sin dato» y define el denominador.
  Lecturas del mismo ciclo no son necesariamente simultáneas: evalúa su
  desfase y no atribuyas como cierto un estado de zona fallido o desactualizado.
- Para bancos y estaciones LP, incorpora el contexto operativo del usuario:
  una extracción de paleta hacia el banco puede reflejarse en la estación LP
  y su secuencia. En cada planta identifica la relación banco-LP y comprueba
  qué transición y condiciones distinguen una extracción de un movimiento
  normal, arranque, reset o intervención manual. No cuentes cada muestra
  en una etapa como una paleta ni supongas que toda entrada en esa etapa
  representa una extracción. Contrasta el conteo con contadores retenidos,
  HMI y observaciones; señala eventos perdidos por el sondeo, resets y
  duplicados. Si no se distingue de forma fiable, declara el conteo pendiente
  de validación y no lo presentes como producción medida.
- Relaciona los pasos de secuencia con carga, equipo cargado y descarga según
  la lógica específica de cada estación. Identifica condiciones adicionales,
  solapamientos y estados de tracking distintos de los pasos de secuencia.
  Si el paso por sí solo no permite determinar el estado, indícalo como
  desconocido o pendiente de validación; no inventes una regla.
- Distingue las esperas normales del proceso de un bloqueo o una avería.
  Contrasta la interpretación con el contexto operativo aportado por el
  usuario y afina las reglas conjuntamente para cada planta.
- En todas las plantas, las entradas SI reciben pilas y trabajan más despacio;
  S20 las desapila para que las paletas circulen individualmente. Trata la
  acumulación y la espera en SI según ese proceso, no como tráfico unitario
  ni como una avería o bloqueo por defecto. Verifica los nombres y el flujo
  en cada planta.
- Las pilas pueden contener aproximadamente 20 paletas, pero no supongas
  que esa cantidad es fija ni la uses para calcular producción sin validarla.

CONFIGURACIÓN ACTUAL DE FUENLABRADA:
- El piloto habilita 34 secuencias: entradas L1/L2 SI, L1/L2 PS_S20,
  tres norias, transportadores KL2 y apiladores PL2, PL3 y PL4. También
  habilita AUTO_ON, AUTO_RUN, MANUAL_ON, ZONE_OK y FLT.Fault_Active de
  sus 11 zonas. Las demás estaciones se conservan deshabilitadas en la
  configuración. Son valores brutos, no una clasificación validada.
- El sondeo rápido de SEQ1 está configurado inicialmente a 300 ms y se
  ajusta con el slider. AUTO_ON y AUTO_RUN de las zonas asociadas se leen
  una vez por zona en el mismo ciclo rápido y se incorporan a cada evento
  de secuencia. ZONE_OK también se lee en el ciclo rápido para las zonas
  KL2 y PL4, donde es necesario para los equipos del mapa; el resto de
  ZONE_OK, MANUAL_ON y FaultActive siguen a 3000 ms. Se usa
  una sola conexión, sin peticiones solapadas, y cada intervalo se cuenta
  desde que termina la lectura anterior del grupo. La latencia puede alargarlo.
  Los tags de un mismo ciclo no son necesariamente simultáneos. Una lectura
  fallida se registra como sin dato, sin reutilizar el automático anterior.
- Un sondeo de 300 ms puede generar más peticiones y tráfico que el anterior
  de 2 s, aunque se lean menos tags. Mide los intervalos reales, errores y
  efecto en el PLC y la VPN antes de utilizarlo en producción. Los cambios
  entre muestras pueden perderse y no deben considerarse observados.
- El botón «Mapa de calor» muestra dos capas separadas: espera de salida y
  acumulación SI. Cubre las 30 estaciones cuya etapa 700 se ha contrastado
  con el programa y sus instrucciones STOP_SEQ/STOP_METRIC_SEQ. Las norias,
  CC1 y los bancos RB permanecen sin clasificar. El porcentaje es tiempo
  muestreado en SEQ1=700 dividido entre tiempo muestreado válido en el modo
  exigido por ese equipo. No identifica la causa ni demuestra avería o
  bloqueo; SI representa acumulación de pilas. Ya no se resta una referencia
  de carga/descarga: el estándar no justifica esa comparación. Los colores
  verde <5 %, amarillo 5-15 %, naranja 15-30 % y rojo ≥30 % son provisionales
  y necesitan validación por tipo de equipo. El selector de estación muestra
  el tiempo válido frente al periodo completo para evitar confundir baja
  cobertura con ausencia de espera. El botón «Ahora» actualiza el final del
  periodo antes de calcular.
- El modo requerido por equipo del cálculo antiguo está en el `mapa.json` de
  la planta (`required`): AUTO_RUN para los equipos cuyo paso 700 lo exige,
  AUTO_ON para los que lo usan y AUTO_ON más ZONE_OK para STOP_SEQ y PL4_S20.
  Una transición de modo,
  lectura fallida o separación excesiva excluye el intervalo; las duraciones
  entre muestras son estimaciones, no observación continua. Los tags de un
  mismo ciclo no son necesariamente simultáneos.
- `heatmap_buckets` resume el tiempo válido y la espera en bloques de 10 s
  por estación y sesión de captura. El mapa incluye solo bloques completos
  dentro del periodo seleccionado, sin extrapolar sus bordes. Si coinciden
  sesiones para un mismo bloque, se usa solo la más reciente. La tabla
  anterior `heatmap_samples` se conserva sin alterar, pero ya no se usa:
  no identifica la sesión y podría mezclar capturas simultáneas. A 300 ms,
  30 estaciones producen como máximo unas 259.200 filas de resumen al día,
  además de eventos; sigue siendo necesario medir tamaño, escrituras,
  latencia y retención antes de producción. El plano se dibuja desde el PFD
  `.xlsx` indicado en `pfd_xlsx`.
- Los seis bancos RB se muestran como sin dato, sin leer un estado no
  validado. No se leen sensores físicos. La asociación de zonas y las rutas
  deben contrastarse antes de usar el sistema con el PLC real.
- Como referencia offline, el usuario identifica la etapa 700 del LP como
  descarga hacia el banco e indica que la paleta se detiene hasta retirarla.
  En la lógica de tracking de Fuenlabrada, L1_RL0_CC2LP2.BITS[0].0 refleja
  la solicitud de extracción del RB1. Esa solicitud puede llevar SEQ1 a 700
  y, mientras esté activa, impide el paso normal de 700 a 800. En automático,
  700 activa la subida del plato. El PLC libera la solicitud y devuelve SEQ1
  a 200 cuando el plato está arriba y el sensor permanece libre tres segundos.
  Pero 700 también puede alcanzarse por espera del siguiente LP o por DEBRIS.
  Propón estudiar 700 junto con la solicitud para identificar la espera de
  extracción; ninguna muestra aislada confirma por sí sola una extracción
  completada. Contrasta transiciones y señales con HMI y automatización antes
  de contar paletas; contempla eventos perdidos y no cuentes muestras repetidas.
- En Fuenlabrada TRACKING_REPAIR_OFF selecciona una lógica alternativa
  LP_SEQ_DEV para LP2; LP4, LP6, LP7, LP8 y LP9 usan esa instrucción y sus
  SEQ1 se asignan a 0 o 201 según el sensor en sus rutinas. Verifica la
  lógica activa, señales derivadas y posible contador de cada banco sin
  suponer que LP2 o el paso 700 se aplican a todos. Los CycleCounter de
  LP_SEQ_DEV cuentan flancos de subida y bajada del plato, no necesariamente
  paletas. No generalices relaciones ni significados a otras plantas.
- En las norias revisadas, PALLET_DATA[0].State recibe una copia de SEQ1;
  no se añade como lectura independiente. En otras plantas pueden existir
  miembros de UDT dentro de arrays: valida su índice y tipo en cada L5X.
- La tabla histórica conserva las columnas anteriores y añade las señales
  de zona. Las lecturas fallidas se muestran y guardan como sin dato.
- Para pruebas, ejecuta `python UI.py --test`: utiliza la IP definida en
  `config/plc_test.json` y `data/scada_test.db`, sin alterar la IP ni la
  base de datos de producción. La conexión sigue siendo manual y de solo
  lectura; confirma el destino antes de conectar.
- El entorno local `.venv` usa las dependencias de `requirements.txt`.
  La configuración de VS Code «SCADA - PLC de pruebas» inicia `UI.py`
  con `--test` y el intérprete de ese entorno. Ejecutar `UI.py` sin
  `--test` utiliza la configuración y la base de producción.

REFERENCIA PARA FUTURAS RUTINAS ROCKWELL DE PRUEBA:
- Antes de generar otro L5X, consulta `test2.L5X`: el usuario corrigió ese
  archivo y confirmó que se puede importar en Studio 5000. Su importación
  no demuestra por sí sola el funcionamiento en ejecución.
- Es una exportación de rutina RLL (`TargetType="Routine"`,
  `TargetSubType="RLL"`): la rutina tiene `Use="Target"` y el programa
  contenedor `MainProgram`, `Use="Context"`. Los UDT, tags de controlador
  y tags locales requeridos están incluidos como contexto. No incluye una
  tarea; debe asignarse a un programa y tarea del proyecto de pruebas.
- En el temporizador de este ejemplo, usa
  `XIO(Sim_Timer.DN)TON(Sim_Timer,5000,0);` en vez de escribir el preset
  en un rung separado y dejar `?` como operandos de TON. Los textos de los
  rungs se incluyen en CDATA.
- El archivo corregido conserva los UDT y los nombres de las 218 rutas de
  lectura; sus 150 tags de controlador tienen `ExternalAccess="Read/Write"`
  y ni esos tags ni los siete locales contienen elementos `Data` iniciales.
  Son características observadas del ejemplo importable, no prueba de que
  sean requisitos universales ni de que el acceso externo deba ser de
  escritura en otras plantas.
- La lógica de simulación puede modificar internamente valores ficticios en
  un PLC de pruebas aislado. Python debe permanecer exclusivamente de
  lectura, independientemente de los permisos de los tags. Nunca importar
  ni ejecutar el simulador en producción. Verifica tipos, rutas, alcance,
  compatibilidad y ausencia de E/S físicas; valida la importación y la
  ejecución en Studio 5000 antes de dar el archivo por probado.

CONFIGURACIÓN POR PLANTA Y PILOTO DE REGLAS (FUENLABRADA):
- `python UI.py --planta fuenlabrada` (añade `--test` para el PLC de pruebas)
  usa `plantas/fuenlabrada/plc_config.json`, `plc_test.json`, el PFD de esa
  carpeta y `plantas/fuenlabrada/data/`. Sin `--planta` se sigue usando
  `config/` y `data/`, sin reglas de transferencia.
- El motor no contiene nombres de PLC, estaciones ni planos. Una planta nueva
  se crea con `python herramientas/nueva_planta.py <planta>` y sus reglas se
  proponen con `python herramientas/analizar_planta.py <planta>` (ver
  `--comparar` para revisar cambios de versión del programa). La simulación de
  pruebas se genera con `python herramientas/generar_simulador.py <planta>`
  (solo para un PLC aislado). Las estaciones
  del cálculo antiguo están en `mapa.json`, enlazado con `map_file`.
- `transfer_rules` define en el JSON 49 reglas anterior → estación →
  posterior (el piloto CC4S1 → CC4S2 → CC4S3 y las demás estaciones STOP con
  el mismo enclavamiento). El código no contiene esos tags. Sus señales se
  leen en el ciclo rápido.
- Las estaciones de `rule_only_stations` no tienen captura completa: se leen
  solo los campos que piden las reglas, según `field_templates`.
- Criterio para añadir una regla (comprobado en el L5X exportado): la estación
  usa `STOP_SEQ`/`STOP_METRIC_SEQ`; `LOADING` es solo `anterior.UNLOADING` y
  `UNLOADED` solo `posterior.LOADED`; `TIM[1].PRE=9999`; ningún rung saca
  `SEQ1` de 800/801 en automático; y los vecinos calculan `STATE` igual que el
  AOI. Quedan fuera 35 estaciones STOP (entradas o salidas múltiples,
  escrituras de `SEQ1` o vecinos sin `STATE`), además de equipos que no son
  STOP. Las reglas nuevas no se han validado en planta.
- En una planta con reglas, el mapa no colorea las estaciones sin regla.
- En el histórico, una estación con regla solo sale verde si en el periodo se
  leyeron todas las señales de su regla en automático (episodios `cobertura`).
  Si alguna falla, sale gris; los datos capturados antes de este cambio no
  tienen `cobertura` y sus estaciones sin episodios medibles salen grises.
- **Estaciones fusionadas** (celda del PFD con varios tags, p. ej. cinta +
  `CT` elevador): un solo rectángulo con el peor color de las que tengan
  regla: rojo/amarillo por severidad, después sin dato, fuera de automático,
  azul y verde. El detalle lista todas.
- **Bloqueo** (`block_rules`, 101 estaciones; modo principal del mapa,
  aprobado por el usuario): retenida si tiene paleta (`STATE` 1/2/3) y un
  destino está vacío y con `READY2LOAD`, o vacío con la paleta en tránsito
  (`STATE` 3). Destinos sin `STATE` (norias, etc., `without_state`) cuentan
  libres por `READY2LOAD` o si la paleta está en tránsito. Las 3 sin destino
  identificado solo cuentan el tránsito.  - `bloqueo % = Σ max(0, retención - T_base) / tiempo válido en automático`.
    Se guardan las retenciones completas: `T_base` (admite 0) y el porcentaje
    que se pinta en rojo (15 %) se cambian después de capturar.
  - **Atasco:** `STATE` 3 durante `jam_s` (10 s) o más pinta rojo.
  - Si falta cualquier señal de la regla no hay cobertura (gris), aunque el
    atasco se sigue detectando. Las estaciones sin regla se ven en gris claro.
  - El detalle da ocupación, paletas y segundos por paleta. Los demás modos
    se conservan.
  - Incluye retenciones intencionadas por software (dosificación, espera de
    clasificación): no implican avería. Con dos destinos basta uno libre.
  - `L1_RL0_CC3` (versión 2) solo cuenta la fotocélula (`STATE` 1/2) con
    destino `L1_RL0_CT2`, sin tránsito ni atasco: recibe el dato cuando la
    paleta sale de la estación anterior y `STATE` 3 duraba unos 20 s en mediana,
    lo que generaba atascos falsos. Pendiente de confirmar en la línea; no
    detectará una paleta perdida en ese trayecto.
  - El histórico solo pinta retenciones de la versión vigente de cada regla.
- **Bancos de reparación** (`repair_banks`, RB1-RB6 con su LP 2, 4, 6-9):
  - **Extraídas de la línea:** `RBn.BITS.0` (petición con `PB01`) pasa de 1 a
    0. Solo se libera con el plato del LP arriba y el sensor libre 3 s. No hay
    contador en el PLC: sin conexión se pierden (un 1 → 0 a través de un hueco
    cuenta una). La espera se mide si se ve empezar la petición.
  - **Devueltas a la línea** (por los RC, incluidas las traídas de fuera):
    incrementos de `RBn_CLASS.palletcounters[0].ACC`. El cambio de turno lo
    pone a cero y pasa el total a `plccountprevious`; dos reinicios sin
    conexión no se recuperan.
  - Devueltas menos extraídas no equivale a paletas externas. Se guarda en la
    tabla `bank_events`. El simulador no cubre estas señales. Sin validar en
    planta.
  - En el mapa, la tabla de bancos está oculta hasta pulsar «Bancos de
    reparación».
- **Desapiladoras** (`destackers`, `L1/L2_PS_S20` en ambas plantas; botón
  «Desapiladoras» del mapa):
  - **Sin paleta:** la primera estación tras el desapilador está vacía
    (`STATE` 0) más de `gap_s` (10 s; lo normal son 3-4 s), con los modos de
    las dos zonas. El tiempo se reparte según el paso del desapilador: 200
    sin pila (no llega de `SI`), 300-500 cargando, 600-630/800 desapilando,
    640/700/810 entregando.
  - **Atasco:** un mismo paso de trabajo dura `jam_s` (15 s) o más con la
    siguiente vacía. Con la siguiente ocupada es cola, no atasco.
  - El modo del desapilador depende de su lógica: `AUTO_RUN`, salvo
    `L2_PS_S20` de Fuenlabrada (`AUTO_ON`). Mide si alimenta su salida; que la
    línea llegue a parar depende de la cola de delante. No cuenta paletas por
    pila. Sin validar en planta.
- **Permanencia** (`dwell_rules`, 74 estaciones sin regla de transferencia):
  tiempo que hay paleta, solo con el modo de zona que gobierna su secuencia
  (`AUTO_ON` y `ZONE_OK`, `AUTO_ON` o `AUTO_RUN`).
  - En las 52 que calculan `STATE` con una fotocélula escrita se usa `STATE` 1
    o 2 (`presence_values`, regla `version` 2). `PalletPresent` indica que hay
    datos, que pueden llegar antes que la paleta: con flujo continuo unía
    muchas paletas en una sola estancia (`L1_AI0_CT1`, `L1_RL0_CC3`).
  - Las otras 22 siguen con `PalletPresent`/`Data_Present`: las SI (su
    `PalletPresent` ya es la fotocélula), norias y `PL4_S20` (solo entrada,
    `PALLET_DATA[0]`), `PL2_ST1`, `PL3_ST1`, `CL1_CT1` y `L2_CD_RC1` (su
    `STATE` 1/2 exige una `PE02` que ninguna lógica visible escribe).
  - El histórico solo promedia episodios de la versión vigente de cada regla;
    los anteriores se conservan en la base y no se pintan.
  - Verde hasta `T_base`, rojo desde `3 × T_base`; en modo «transferencia» no
    se colorean. No distingue espera de transporte. Con un ciclo real de
    aproximadamente 1 s, un paso de fotocélula más corto puede perderse, y las
    SI, al acumular pilas, tenderán al rojo con un tiempo base común. Sin
    validar en planta.
- Espera (ejemplo CC4S2): CC4S1 y CC4S2 con `STATE` 1/2/3, CC4S3 con `STATE=0`
  y `READY2LOAD=1`, en `AUTO_ON` y `ZONE_OK`. También se guardan la ocupación
  y los periodos en `STATE` 1/3.
- Transferencia: desde `CC4S2.SEQ1=800` (801 no la reinicia). Se completa al
  observar un nuevo `CC4S3.LOADED` o, con `complete_on_exit`, al salir
  `CC4S2.SEQ1` de 800/801 en `AUTO_ON` y `ZONE_OK` sin huecos ni lecturas
  nulas. `LOADED` solo dura unos scans, así que lo habitual es lo segundo.
  `close_reason` guarda la procedencia: vacío (`LOADED` observado),
  `por_secuencia` (CC4S3 ocupada en esa muestra) o
  `por_secuencia_sin_apoyo`. Salir a `SEQ1` 0 o 100 (`reset_sequences`) la
  deja incompleta.
- **Límites de la inferencia:** no detecta escrituras externas de `SEQ1` ni
  cambios de modo ocurridos entre dos lecturas. Antes de activarla en otro
  tramo, comprobar el criterio anterior. Con sondeos largos puede no verse la
  salida y unirse dos transferencias; usar 500 ms o menos.
- Los episodios se guardan en la tabla nueva `heatmap_episodes` (se crea solo
  con reglas). Las duraciones son de sondeo, sin extrapolar: un hueco, lectura
  fallida o salida de automático cierra el episodio. «En vivo» caduca a gris si
  no llegan lecturas.

CONFIGURACIÓN DE SEVILLA (generada offline, sin validar en planta):
- `python UI.py --planta sevilla`; la creó `analizar_planta.py sevilla
  --aplicar`: 56 reglas de transferencia, 83 de permanencia, 120 de bloqueo y
  6 bancos (`L1_RL2_RB1-6`), 431 tags comprobados contra el L5X.
- Sus bancos cuentan las devueltas con `RBn_CLASS.plccountcurrent` (suma de dos
  contadores que solo suben al salir una paleta del banco), no con
  `palletcounters`. La petición se libera sin el retardo que sí tiene
  Fuenlabrada: el `TON` no condiciona el `OTU`.
- Pendiente: confirmar la IP (10.24.146.53), las estaciones de `L1_CD1` y
  `L2_CD1` que exigen `AUTO_ON`, `AUTO_RUN` y `ZONE_OK`, y los nombres del
  plano sin tag (`*_CC1_LP1`, `L1_RL2_RC1S5`).

CONTEXTO DE LA PLANTA:
- Las pilas entran por SI; PS_S20 desapila paletas individuales.
- ADI inspecciona y clasifica las paletas.
- Las OK van a los apiladores PL según su calidad.
- Las KO van a bancos RL_RB; una parte pasa antes por el robot KL.
- Las paletas reparadas salen como REPAIRED hacia los apiladores.
- En Torino hay siete bancos RB, cinco apiladores PL2–PL6 y un ADI
  con BC1 y BC2. QC no forma parte del flujo conectado que estudiamos.
- Las carretillas manejan lotes de tres pilas de la misma calidad.
  PL2 tiene salida independiente y PL3–PL6 comparten la salida PL6.
- No des por reales los tiempos ni porcentajes del simulador: son hipótesis.

OBJETIVO:
Proponer qué leer y cómo almacenarlo para calcular los KPI y un mapa de calor
útil, con una carga de comunicaciones medida y controlada.

1. INVENTARIO Y SELECCIÓN DE VARIABLES
- Identifica los tags candidatos para producción, clasificación, estados,
  ocupación, bloqueos, averías, bancos, robot y pilas.
- Para cada tag indica: nombre exacto, tipo, equipo, significado demostrado
  por el PLC, unidad, si puede reiniciarse, disponibilidad de lectura y KPI
  que permite obtener. Marca cualquier interpretación pendiente de validar.
- Prioriza contadores de producción acumulados fiables frente al conteo de
  pulsos cortos desde Python. No supongas que CycleCounter cuenta paletas.
- Comprueba si hay identificadores estables y clasificación válida en los
  puntos necesarios. No leas estructuras completas si no hace falta.
- Clasifica cada variable como imprescindible, recomendable u opcional.
  Propón primero un piloto en zonas críticas y después una ampliación por
  estación si necesitamos un heat map detallado.

2. KPI Y LIMITACIONES
Para cada KPI indica fórmula, unidad, periodo, numerador y denominador,
variables necesarias y calidad del resultado: medido, estimado o no disponible.
Incluye como mínimo:
- Paletas/hora, producción por calidad, OK/KO y reparadas.
- Disponibilidad, fallos, ocupación, bloqueo y falta de alimentación.
- Tiempo por banco y por ciclo del robot, si existen señales adecuadas.
- WIP, lead time y espera de pilas cuando los datos permitan calcularlos.
- Utilización de carretillas solo si existe una fuente fiable de sus tareas;
  no deducirla únicamente de las salidas de pilas.
- Diferencia ocupación de utilización productiva y bloqueo de fallo.
- Define claramente los límites de entrada y salida del sistema, los turnos,
  las paradas planificadas y cómo se tratan los descartes y retrabajos.
- Si no hay datos suficientes, muestra el KPI como no disponible; no inventes
  valores ni sustituyas automáticamente datos reales por los del simulador.

3. MAPA DE CALOR
- Propón capas separadas para ocupación, bloqueo y avería por equipo o zona.
- Define para cada capa sus estados, prioridad, unidad, periodo y denominador.
- Distingue explícitamente «sin datos» de «sin bloqueo» y muestra la cobertura
  temporal. No interpolar ni representar como medido lo que no se observa.
- Explica qué señales faltan para localizar un cuello de botella con confianza.

4. COMUNICACIÓN Y CALIDAD DE DATOS
- Revisa qué permite realmente la biblioteca y PLC existentes: agrupación de
  lecturas, límites de tamaño y manejo de errores. Mide bytes, solicitudes,
  latencia, tasa de errores y efecto en el PLC; no prometas una carga concreta.
- Propón intervalos configurables para contadores y estados, justificándolos
  con los tiempos reales. Aclara que un sondeo puede perder pulsos y cambios
  rápidos. Prefiere contadores/eventos retenidos si están disponibles.
- Considera lecturas no simultáneas, datos incoherentes, desconexiones, reinicios,
  desbordamientos/reset de contadores, duplicados y reloj del PLC/PC.
- Conserva calidad, origen y marcas temporales; los huecos no se rellenan como
  cero. No calcules un WIP fiable sin inventario inicial y ajustes conocidos.
- Si faltan contadores o eventos, describe una posible mejora del PLC, pero no
  la implementes ni la des por disponible; requiere aprobación independiente.

5. SQLITE Y VALIDACIÓN
- Propón cambios mínimos y compatibles con la base existente: muestras o
  cambios de estado, contadores, eventos, calidad de lectura y agregados.
- Incluye índices, escritura por lotes, retención y consultas sin bloquear
  innecesariamente la captura. No almacenes datos personales innecesarios.
- Propón pruebas offline con PLC simulado: pérdida de comunicación, pulsos
  perdidos, reinicios, contadores reiniciados, eventos duplicados, cambios de
  turno y cálculo de cada KPI y del heat map.
- Define un piloto en planta de solo lectura y un plan de comparación con HMI,
  contadores contrastados y observaciones reales.

ENTREGABLE INICIAL:
A. Diagnóstico del programa y arquitectura actual.
B. Tabla de tags candidatos con evidencias y dudas.
C. Matriz KPI → variables → fórmula → calidad → limitaciones.
D. Plan de lectura gradual, presupuesto a medir y pruebas.
E. Cambios propuestos por fases, sin implementarlos aún.
F. Preguntas imprescindibles para validar con automatización y producción.