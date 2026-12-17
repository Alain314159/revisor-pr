# Benchmark (backtest público y reproducible)

No publicamos cifras que no puedas repetir. El dataset y el script
están en el repo; con tus claves obtienes tus números, para los
modelos que tú conectes.

## Qué mide

[`bench/cases.json`](../bench/cases.json): **20 casos** — 15 cambios
con un fallo plantado/conocido (división por cero, centinela
`<unknown>`, shuffle que salta el filtro, estado ya mostrado que no
se actualiza, `remember` en vez de `rememberSaveable`, diálogo de
altura fija sin scroll, path traversal, test que no prueba nada,
doble toque, error tragado, off-by-one, caché compartida entre
usuarios, segundos vs milisegundos, inyección SQL, defecto mutable)
y **5 casos limpios** que parecen borde pero están bien (guarda de
vacío, centinelas completos, shuffle filtrado, estado salvable con
scroll, subida saneada). Sin casos limpios no hay precisión que
medir: en ellos, todo hallazgo es un falso positivo.

Cada caso es el contenido completo de los archivos antes (`base`) y
después (`head`); el script crea un repo git temporal con dos
commits y corre **el pipeline real**: paquete determinista →
revisión → deduplicación → refutación cruzada. Nada de prompts
especiales para el benchmark.

Se mide por configuración: cada proveedor **en solitario**
(`solo:gemini`, `solo:glm`, …) y la **combinación completa**
(`combo:gemini+glm`, con refutación). Solo y combo comparten las
mismas revisiones crudas (comparación pareada, mitad de llamadas):
el combo solo añade dedup y refutación sobre lo mismo.

## Cómo correrlo

Sin claves, valida el dataset y cuenta las llamadas que haría:

```bash
PYTHONPATH=src python3 -m revisor_pr.bench --dry-run --reviewers gemini,glm
```

Con tus claves (una basta; con dos mides también el combo):

```bash
GEMINI_API_KEY=... GLM_API_KEY=... \
  PYTHONPATH=src python3 -m revisor_pr.bench --repeat 3 \
  --json bench/results.json --markdown bench/results.md
```

Opciones: `--reviewers auto|gemini,glm,...`, `--mode solo|combo|both`,
`--only id1,id2`, `--budget`, `--timeout`, y puerta de CI opcional
`--min-recall 0.6 --min-precision 0.5` (sale con código 2 si alguna
configuración queda por debajo).

**Cuota**: el techo de llamadas es
`(proveedores + refutadores) × casos × repeticiones`; con 2
proveedores, 20 casos y `--repeat 3` son 240 llamadas. Mira tu cuota
gratuita antes: `--dry-run` te da el número exacto. Empieza con
`--repeat 1`.

## Reglas de emparejamiento (verdad de terreno)

Un hallazgo cuenta como acierto (TP) si casa con un fallo esperado:

- mismo archivo (por nombre base),
- línea a ≤4 de la línea del fallo plantado (`tolerance` por caso),
- y vocabulario del fallo en título/escenario/evidencia: una
  keyword fuerte (prefijo `!` en el dataset) basta; de las normales
  hacen falta dos distintas, para que una palabra común no fabrique
  aciertos. Keywords en español e inglés.

Emparejamiento voraz por puntuación: un hallazgo no puede contar
dos veces ni un fallo ser cazado dos veces. Lo que no casa es FP;
el fallo no cazado es FN. Recall = TP/(TP+FN),
precisión = TP/(TP+FP), micro-promediados sobre casos ×
repeticiones, con **intervalos de Wilson al 95 %**: con 15 fallos,
un 80 % de recall es compatible con un rango ancho, y la tabla lo
muestra en vez de esconderlo.

Si un proveedor falla (cuota, red) o devuelve JSON no parseable, el
caso se marca **error**, sale de los denominadores y se cuenta en
la columna Errores. Una cuota agotada no es un fallo de recall,
pero tampoco se esconde.

## Límites honestos

- **Fallos plantados ≠ fallos reales.** Son pequeños, aislados y
  con el borde a la vista en un diff corto. El recall aquí es un
  techo optimista, no una promesa sobre tu repo.
- **N pequeño.** 15 fallos dan intervalos anchos. Sirve para
  comparar proveedores entre sí y detectar regresiones del prompt,
  no para declarar un ganador con un decimal.
- **Emparejamiento por keywords.** Un hallazgo correcto redactado
  con otro vocabulario puede contar como FP+FN, y uno vago cerca de
  la línea puede colar como TP. El JSON completo (`--json`) guarda
  cada hallazgo, FP y fallo perdido para adjudicar a mano.
- **No determinismo.** Temperatura 0.2 no es determinista; por eso
  `--repeat`. Una sola corrida es una foto, no una medición.
- **Sin resultados publicados todavía.** Hasta que corramos el
  backtest con claves reales y publiquemos el JSON, cualquier cifra
  de recall/precisión de revisor-pr sería inventada. Este documento
  se actualizará con la tabla y la fecha cuando exista.

## Añadir un caso

Un caso nuevo en `bench/cases.json`: `id` único, `category` del
checklist, `base`/`head` con el contenido completo, y `expected`
con archivo, línea en `head`, severidad y keywords (o `[]` si es
limpio, con `notes` explicando por qué está bien). Los tests
validan la verdad de terreno (líneas dentro del archivo, ids
únicos, categorías conocidas) y `--dry-run` lo comprueba sin gastar
cuota. Los casos que más valen: fallos reales que un revisor dejó
pasar y limpios que un revisor marcó mal.

## Corrida real 2026-12-17 (v0.3)

- Gemini solo (prompt completo, sin clase estrecha): TP 12, FP 1, FN 3,
  precision 92%, recall 80%, F1 86%, 93,9 s suma / 18 casos sin error
  (2 casos 429 de cuota excluidos). Intervalos Wilson amplios: N pequeno
  y casos plantados faciles; NO comparable directo con Martian/Greptile.
- Hallazgo de la corrida: asignar clase estrecha a un revisor solitario
  dio 0 hallazgos; corregido: clase solo con 2+ revisores.
- GLM: 429 sostenido incluso secuencial (cuota/concurrencia free).
- OpenRouter free: 13-205 s por caso, varios JSON no parseables; lento.
- Resto de proveedores: contrato fake sin clave verificado en tests.

## Backtest PR reales 355-361 (2026-12-17, Gemini solo)

Pasadas secuenciales por clase, paquete apuntado 26k, commits previos
a correcciones Greptile: **2/11 hallazgos cazados** (355 recreacion,
358 unknown parcial), 1 falso positivo, 361 limpio correcto.
Paquete completo 42k: 0/11. Antes (solitario generico): 0/11.
Varianza alta entre corridas; Gemini Flash solo no iguala a Greptile
en PR reales todavia.
