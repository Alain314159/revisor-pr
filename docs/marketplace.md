# Publicar en GitHub Marketplace (v1)

Requisitos de GitHub y estado de este repo. Fuente:
<https://docs.github.com/en/actions/how-tos/create-and-publish-actions/publish-in-github-marketplace>
Las acciones se publican al instante, sin revisión de GitHub, si
cumplen lo siguiente.

## Requisitos y estado

| Requisito | Estado |
|---|---|
| Repo público | Sí |
| Un solo `action.yml` en la raíz | Sí |
| `name` único en Marketplace; no puede coincidir con otra acción, una categoría, un usuario/org ajeno ni una feature de GitHub | ⚠️ Comprobar `revisor-pr` al publicar; si choca, renombrar en `action.yml` (el repo puede quedarse) |
| `description` corta (la tarjeta de Marketplace; ≤125 caracteres) | Sí: 117 |
| `branding.icon` de Feather + `branding.color` de la paleta (white/yellow/blue/green/orange/red/purple/gray-dark) | Sí: `eye` / `purple` |
| README en la raíz (es la página del listing) | Sí |
| LICENSE | Sí: MIT |
| Aceptar el GitHub Marketplace Developer Agreement | ⏳ Lo acepta el dueño del repo al crear la release |
| 2FA activado en la cuenta que publica | ⏳ Comprobar antes |
| Categoría primaria (+ secundaria opcional) | Propuesta: **Code quality** primaria, **Continuous integration** secundaria |
| Release con tag de versión | ⏳ Publicar `v1.0.0` y tag flotante `v1` |

## Antes de publicar v1 (puertas propias)

- [ ] CI en verde en `main` (tests + la Action cargando).
- [ ] Demo corrida de verdad: workflow `demo` con una clave real
      en secrets de este repo, resumen visible en el job.
- [ ] Backtest corrido con claves reales y tabla publicada en
      `docs/benchmark.md` (o seguir diciendo que no hay cifras).
- [ ] Ejemplo de 3 líneas del README probado en un repo limpio
      copiando y pegando, sin tocar nada más que el secret.
- [ ] Nombre `revisor-pr` libre en Marketplace.

## Publicar

1. Merge a `main`, CI verde.
2. **Releases → Draft a new release**. Arriba aparecerá la opción
   de publicar en Marketplace (aceptar antes el Developer
   Agreement si lo pide; ojo: al aceptarlo puede limpiar el tag
   elegido, vuelve a seleccionarlo).
3. Tag `v1.0.0`, título `v1.0.0`, notas de release honestas
   (qué hace, qué no: sin inline, sin soporte).
4. Marca **Publish this release to the GitHub Marketplace**,
   categoría primaria Code quality, secundaria Continuous
   integration.
5. Publish release (pide 2FA).
6. Crea/mueve el tag flotante `v1` al mismo commit:
   `git tag -f v1 && git push -f origin v1`. En cada release
   posterior hay que moverlo a mano o quien use `@v1` se queda
   congelado en la primera versión.
7. Actualiza el ejemplo del README de `@v0.1.0` a `@v1` solo
   cuando el tag exista; antes, el ejemplo rompería al copiarlo.

## Versionado

SemVer en releases (`v1.0.0`, `v1.1.0`…) + tag flotante mayor
(`v1`) para quien quiera actualizaciones compatibles. Cambios que
rompan entradas/salidas de la Action = mayor nueva (`v2`), nunca
mover `v1` a algo incompatible.
