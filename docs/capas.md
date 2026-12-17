# Capas de contexto

La capa siempre activa es determinista y no necesita instalar nada:
diff + unidad envolvente de cada hunk + llamadores a 1 salto
(`git grep` de símbolos tocados) + checklist de bordes.

Capas opcionales, detectadas en el runner. Si faltan, se anota en el
resumen y la revisión sigue; ninguna bloquea.

## ast-grep

Referencias estructurales de los símbolos tocados. Instálalo en tu
workflow antes de la Action:

```yaml
- run: npm i -g @ast-grep/cli
```

## scip-typescript

Referencias exactas con precisión de compilador para `.ts`. Genera
`index.scip` en tu workflow y déjalo en la raíz del repo:

```yaml
- run: npx @sourcegraph/scip-typescript index
```

No lee `.vue`; para Vue, Volar.

## Volar (Vue) y Kotlin LSP

Detección presente; el call hierarchy completo por LSP headless es
capa experimental en la hoja de ruta. En runners públicos de GitHub
(4 vCPU, 16 GB) el LSP oficial de Kotlin cabe sin problema; en
privados, vigila los minutos. SCIP para Kotlin/Android hoy está
bloqueado por versión de Kotlin y AGP en proyectos recientes.

## Hoja de ruta

- Cliente LSP headless (Volar v2 y Kotlin) para llamadores exactos.
- Comentarios inline en el PR (hoy: JSON + resumen del job).
- Backtest público de precisión/recall por proveedor: hecho, ver [benchmark.md](benchmark.md).
