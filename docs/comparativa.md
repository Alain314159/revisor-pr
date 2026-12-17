# Comparativa honesta: revisor-pr vs revisores de pago

Precios leídos en diciembre de 2026 en fuentes fechadas (enlaces al
final); este mercado cambia de precio cada pocos meses, verifica
antes de pagar. Sin cifras de recall de nadie: ni las nuestras
(ver [benchmark.md](benchmark.md)) ni las de marketing ajenas son
comparables entre sí.

## La tabla corta

| | revisor-pr | CodeRabbit | Greptile | Qodo | Copilot code review | Cursor Bugbot |
|---|---|---|---|---|---|---|
| Precio | 0 (BYOK, cuota gratuita de tu proveedor) | desde 24 $/dev/mes (anual) | 1 $/crédito; revisión 1/3/10 créditos | packs desde 30 $/mes (~1,6 $/revisión) | dentro de Copilot: Pro 10 $, Business 19 $/asiento; ~1,50 $/revisión en créditos | ~1–1,50 $/revisión, sobre un plan Cursor |
| Ruta gratuita | Sí: tu clave gratuita, sin tarjeta | Resúmenes de PR; repos públicos con plan OSS | Starter: 1 dev, 50 créditos/mes | Prueba 14 días | No (planes de pago) | No |
| Dónde corre | Tu GitHub Actions, pre-PR o en PR | GitHub/GitLab/Bitbucket/Azure | GitHub/GitLab/Bitbucket | GitHub/GitLab/Bitbucket/Azure/Gerrit | GitHub | GitHub/GitLab/Bitbucket/Azure |
| Contexto | Diff + unidad envolvente + llamadores a 1 salto | Repo enlazado, linters/SAST | Índice de todo el repo | Multi-repo, reglas, tickets | Repo + instrucciones | Repo |
| Salida | JSON P1/P2/P3 + resumen del job; puerta `fail-on` | Comentarios inline, fixes 1-click, chat | Comentarios inline, aprendizaje | Comentarios inline, agentes | Comentarios en el PR | Comentarios inline, autofix |
| Modelo | El tuyo (21 proveedores BYOK, incl. local) | El suyo | El suyo | El suyo (BYOK solo Enterprise) | Lo elige GitHub, no lo dice | El suyo |
| Tu código va a | Solo al proveedor que configures | A CodeRabbit | A Greptile | A Qodo | A GitHub | A Cursor |
| Soporte/SLA | Ninguno: MIT, issues | Sí en planes de pago | Sí | Sí | Sí | Sí |

## Dónde ganan los de pago (y no es poco)

- **Comentarios inline en el PR**, con hilo, sugerencia aplicable y
  chat con el bot. revisor-pr entrega JSON y resumen del job: lo
  adjudicas tú, fuera del hilo del PR.
- **Contexto de todo el repo**: índices, grafos de llamadas reales,
  reglas aprendidas de tus PR anteriores, tickets enlazados. Nuestro
  paquete es determinista y de 1 salto; en repos grandes verán
  cosas que nosotros no.
- **Cero mantenimiento**: ni claves que rotar, ni cuotas gratuitas
  que se agotan un viernes, ni prompts que ajustar. Pagas y revisa.
- **Equipos y cumplimiento**: SSO, auditoría, SLA, self-hosted en
  tiers enterprise. Aquí no hay nada de eso.

Si tu equipo ya paga Copilot Business, su revisión viene dentro y
probablemente no necesitas esto. Si necesitas inline + aprendizaje
y el presupuesto existe, CodeRabbit/Greptile/Qodo son productos
maduros; elige por precio por revisión a tu volumen, no por seat.

## Dónde gana revisor-pr

- **Precio real cero para empezar**: una clave gratuita (Gemini,
  GLM, Groq…) y a revisar, sin tarjeta ni trial que caduca. Los
  planes gratuitos ajenos son resúmenes, 1 dev con 50 créditos o
  prueba de 14 días.
- **BYOK de verdad**: eliges modelo y proveedor, cambias cuando
  quieras, y puedes usar un modelo local (Ollama) para que el
  código no salga de tu runner. Ninguna clave vive en este repo.
- **Refutación cruzada entre dos familias de modelos**: cada
  hallazgo lo intenta tumbar el otro modelo antes de llegar a ti.
  Los de pago revisan con un solo sistema (aunque por dentro puedan
  usar varios agentes).
- **Puerta pre-PR en CI con JSON falsable**: severidad, escenario,
  evidencia y cómo comprobarlo, y el job falla según `fail-on`.
  Pensado para bloquear, no para conversar.
- **Auditable**: el núcleo son ~750 líneas de Python stdlib, prompt y checklist a
  la vista, benchmark reproducible con tus claves. Sabes
  exactamente qué se le pidió al modelo.

## Dónde pierde revisor-pr (sin maquillaje)

- Sin comentarios inline, sin chat, sin fixes aplicables, sin
  aprendizaje de tus PR, sin índice del repo, sin soporte.
- La calidad es la de los modelos gratuitos que conectes y su
  cuota: si la cuota se agota, no hay revisión. Un modelo gratuito
  flojo da hallazgos flojos; la refutación reduce ruido, no crea
  criterio.
- Solo GitHub Actions. Si estás en GitLab/Bitbucket, no es para ti.
- Proyecto joven (v0.1.0): sin resultados de benchmark publicados
  todavía, y la precisión/recall reales en tu repo solo los sabrás
  corriendo el [backtest](benchmark.md) y adjudicando hallazgos.

## Veredicto por perfil

- **Solo / open source / sin tarjeta**: revisor-pr, una clave
  gratuita, `fail-on` vacío la primera semana y adjudica a mano.
- **Equipo con Copilot ya pagado**: prueba primero su revisión.
- **Equipo que quiere inline, aprendizaje y soporte**: paga uno de
  la tabla; a volumen alto, el precio por revisión manda.
- **Código que no puede salir a un SaaS**: revisor-pr con Ollama
  local, o el tier enterprise self-hosted de un pago.

## Fuentes de precios (dic 2026)

- CodeRabbit Essentials 24 $/dev/mes anual (30 $ mensual), gratis
  solo resúmenes en privado y plan OSS para públicos:
  <https://www.thetoollib.com/reviews/coderabbit/pricing/>
- Greptile 1 $/crédito sin seat, revisión Base/Plus/Apex = 1/3/10
  créditos, Starter gratis 50 créditos/mes:
  <https://devshot.co/blog/greptile-pricing>
- Qodo packs 30/60/240 $/mes en créditos, ~1,6 $/revisión, prueba
  14 días sin tier gratuito permanente:
  <https://better-design.com/blog/qodo>
- Copilot Pro 10 $ / Business 19 $ por asiento, revisión ~1,50 $
  en AI credits (estimación GitHub, nivel Balanced) + minutos de
  Actions: <https://promptwises.com/guides/github-copilot-code-review-cost>
- Bugbot por uso, media 1–1,50 $/revisión según Cursor:
  <https://cursor.com/blog/may-2026-bugbot-changes>
