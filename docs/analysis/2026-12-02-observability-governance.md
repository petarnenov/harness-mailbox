# Наблюдаемост и управление — анализ, доказателства и план (2026-12-02)

Обхват: `harness-mailbox` (дашборд + workspace оркестратор). Фокус: **Claude Code първо**; Codex/Copilot — след това.
Всяко твърдение има `file:line` или команда с резултат. Проверено ръчно в главната сесия: всички редове, отбелязани с ✅.

## 1. Изходна база (тестове)

| Пакет | Команда | Резултат |
|---|---|---|
| Frontend JS | `node --test tests/js/*.test.mjs` | 246/246 pass |
| da.loop + da.sync hooks | `node --test .claude/skills/da.loop/scripts/*.test.mjs .claude/skills/da.sync/scripts/*.test.mjs` | 94/94 pass |
| Python `tests/` (macOS хост) | `python3 -m unittest discover -s tests` | 977 теста, 7 failures + 7 errors — основно macOS спрямо Linux (`/private/var`, `/proc`, `pidfd`) |
| Workspace скриптове (macOS хост) | `python3 -m unittest discover -s workspace/.../scripts -p "test_*.py"` | 708 теста, 6 failures — всички в `test_status_round.ShallowLayoutTest` (дълбочина на tmp пътя на macOS) |
| preflight | `da-node.sh preflight.mjs --module all --host claude` | `PREFLIGHT=OK` |
| Официален `make test` (Linux контейнери) | `make test` | ✅ exit 0 — 977 + 708 + 246 теста, всички OK (раздел 10) |

## 2. Наблюдаемост — находки

| # | Находка | Доказателство |
|---|---|---|
| O1 | Няма `logging` модул в нито един production Python файл | ✅ `rg -n "import logging" -g '*.py' --hidden -g '!tests/**' -g '!**/test_*.py' . \| wc -l` → `0` |
| O2 | Сървърът ползва стандартния access log на `BaseHTTPRequestHandler`: plain text, без нива, без request id | ✅ `server.py:807,831,841,853` (`log_error`); липсва `def log_message` |
| O3 | Отговорите 500 логват само `%r` на изключението, без traceback | ✅ `server.py:831` |
| O4 | `/healthz` връща константно `ok` и не проверява дали `MAILBOX_ROOT` е четим | ✅ `server.py:859-860` |
| O5 | Healthcheck има само в образа; в compose няма `healthcheck:`, а `restart: unless-stopped` не реагира на unhealthy | ✅ `Dockerfile:8`, `compose.yaml:16` |
| O6 | Няма `/metrics`, брояч на грешки или латентност | ✅ маршрутите са `server.py:857-871`, мутациите → 405 на `:873-875` |
| O7 | Безопасните откази са невидими. Ако dispatch gate не се зареди, `gate_api` връща `None` и всеки receipt става `{}`. Това е безопасно (fail-closed), но не оставя никаква следа. *(Ревизирано след ревю: първоначално беше описано като „тихо поглъщане“.)* | ✅ `pending_wake_work.py:168-169,290-291,307-308`. `reconcile_sessions.py:386` е само почистване преди `raise` на `:388`; `status_round_runner.py:95` е документиран случай с пълен pipe |
| O8 | **Сляпа зона:** ако status-round runner-ът спре, дашбордът спира да отбелязва `owner_unresponsive` и нищо не алармира. Реалният прозорец е `floor_to_slot(now) − 30 мин`, т.е. 30–45 мин | ✅ `server.py:298,302,310,404-406`, `tests/test_server.py:1387` |
| O9 | Няма корелация от край до край (task → dispatch → wake → report → evidence); връзката е само чрез UUID-и | `status_round.py:128`, `dispatch_gate.py:485-490` |
| O10 | Няма активни известия; сигналите (orphan, unresponsive) се виждат само ако човек отвори дашборда | ✅ `server.py:355-375` (само проекция) |
| O11 | Няма OpenTelemetry никъде в кода | ✅ grep за `otel\|opentelemetry\|telemetry` → само тестов fixture `learn.test.mjs:273` |
| + | Силни страни: предупрежденията се събират и се показват (`server.py:719`, `app.js:581`); dispatch receipts са immutable и с отпечатък (`dispatch_gate.py:471-492`); orphan записите носят `previous_owner` и `orphaned_at` (✅ `reconcile_sessions.py:236-249`); прагове: `SLOT_MINUTES=15`, `UNRESPONSIVE_THRESHOLD=4` (✅ `status_round.py:43-45`) | |

## 3. Управление — находки

| # | Находка | Доказателство |
|---|---|---|
| G1 | CI пуска 4 от 30 тестови файла; не пуска lint, coverage, node тестовете на hooks, workspace тестовете и `render-agents --check` | ✅ `.github/workflows/team-setup.yml:17-29`; `ls tests/test_*.py \| wc -l` → 30 |
| G2 | Няма CODEOWNERS и няма класическа защита на `main`. Ruleset „Owner-only main“ има само правила `creation`/`update`/`deletion` и `bypass_mode: always` за собственика; не изисква PR или status checks | ✅ `gh api .../branches/main/protection` → 404; ✅ `gh api .../rulesets/27935209` → `rules: [creation, update, deletion]` |
| G3 | Гейтът G2 се налага само от документацията | ✅ `grep -rn G2 .claude/skills/da.loop/scripts/ \| wc -l` → 0; описан е в `SKILL.md:433-448` |
| G4 | *(Ревизирано след ревю.)* В **mailbox процеса** G1/G2 решенията **се записват** immutable в `decisions/<task-id>/<UUID>.json` с verdict `accepted\|changes_requested\|blocked` и идентичност на оркестратора. Пропускът важи само за **da.loop run-овете в това репо**: там одобренията са в git-ignored, неподписани `.claude/goal-runs/` | ✅ `delivery-protocol.md:33,37,39`; `SKILL.md:121-125`; `.gitignore:59` |
| G5 | Dispatch receipts не носят човешко одобрение; гейтът е доброволен протокол | ✅ `dispatch_gate.py:3`; `grep approv dispatch_gate.py` → 0 |
| G6 | ADR гейтът е мъртъв: `adr-gate-hook.mjs:5` очаква Stop hook `writer-done` в `da-python-writer.md`, но там има само PreToolUse path-guard | ✅ `.claude/agents/da-python-writer.md:9-14` |
| G7 | Няма проектен `.claude/settings.json`; hooks в Claude действат само докато skill-ът или агентът е зареден | ✅ `ls .claude/settings.json` → No such file |
| G8 | Хостовете са покрити неравномерно: Codex има само G1 + run-close; Copilot има само G1 preToolUse; path-guard и ADR има само в Claude | ✅ `.codex/hooks.json`, `.github/hooks/da-loop.json` |
| G9 | Hooks се изключват тихо, ако няма `node` | ✅ `... \|\| ! command -v node \|\| node` в двата JSON; `SKILL.md:89-90` |
| G10 | path-guard разпознава записите с regex; позволените test runner-и могат да изпълнят произволен код | ✅ `.claude/hooks/path-guard.py:21-31` |
| G11 | Липсва тест за `g1-spec-review-hook.mjs` | няма `g1-spec-review-hook.test.mjs` (`git ls-files`) |
| + | Силни страни: сървърът е строго read-only (✅ `server.py:875-877`, `test_server.py:596`); контейнерът е hardened (✅ `compose.yaml:4,8,13,19`, `Dockerfile:6`); адаптерите се генерират и проверяват за разминаване (`render-agents.mjs --check` → `RENDER=OK`) | |

## 4. Критични ревюта на плана (v1 → v2 → v3)

Ревюто е направено от независим `da-python-reviewer` (mode: spec) и с ръчна проверка в главната сесия. Резултатът е **BLOCK** за v1: 6 блокиращи (P1), 6 за поправка (P2) и 2 предложения (P3). Всяка находка по-долу е проверена; „✅“ означава, че редът е отворен лично.

| # | Сев. | Находка | Проверка | Решение във v2 |
|---|---|---|---|---|
| R1 | P1 | Watcher-ът е описан като „само чете“, но пише `incidents/` с `open → resolved`, т.е. презаписва. Mailbox записите се публикуват веднъж, без презапис | ✅ `dispatch_gate.py:471-482` (`os.link`) | Регистърът става **append-only**: `opened.json` и `resolved.json` са два отделни immutable записа, с един writer под lock; HIGH (§6.2) |
| R2 | P1 | Единствена точка на отказ: ако Claude Code сесията падне, наблюдението спира | логически | **Слой 0** е проекция в дашборда, който е винаги включен (`restart: unless-stopped`); детекторът е детерминистичен CLI без LLM, а агентът само обяснява; dead-man's switch за самия watcher (§6.1) |
| R3 | P1 | Етап 3 на OTel (JSONL от всички скриптове) нарушава атомичното публикуване; промяна в много компоненти | логически, §K2.3 | **Етап 3 отпада** от този план (§9) |
| R4 | P1 | Поверителност и retention на телеметрията; `.gitignore`/`.dockerignore` | ✅ частично: `mailbox-data/` **вече** е игнорирана (`.gitignore:21`, `.dockerignore:20`) | Ignore частта е **отхвърлена с доказателство**. Поверителността и retention са добавени като критерии (§7) |
| R5 | P1 | Таб „Hook coverage“ е неизпълним: контейнерът няма `.claude`/`.codex` | ✅ `.dockerignore:2-3`, `Dockerfile:3-5`, `compose.yaml:12` | Махнат от дашборда и **преместен в preflight** (§8, т.4) |
| R6 | P1 | §8 т.2 („approved_by“ + hook за G2) противоречи на изричната инструкция за G2 merge authorization от 2026-11-15 | ✅ `workspace/AGENTS.md`, „G2 merge authorization“ | Не е задача, а **решение на потребителя** (§10) |
| R7 | P2 | Gate ledger: грешен източник и речник | ✅ `delivery-protocol.md:33` | Източник е `decisions/` с реалния речник; етикет „решения на оркестратора“ (§8) |
| R8 | P2 | Праговете се дублират и разминават със сървъра | ✅ `server.py:298,302,310,404-406`, `status_round.py:44` | Детекторът **импортира същите константи и проекция**; тест за паритет на граничните стойности |
| R9 | P2 | Дашбордът не може да чете голям JSONL (лимит 4 MB, `json.loads` на целия файл) | ✅ `server.py:92-96` | Ротация под 4 MB + ограничен построчен reader (§7) |
| R10 | P2 | Фалшиви тревоги; неясни източници за „wake без ack“ и „warnings“ | ✅ в `pending_wake_work.py` няма директория за ack | Хистерезис, точен източник на всеки детектор; „wake без ack“ и „warnings“ **отпадат** до доказан източник |
| R11 | P2 | Липсват критерии за приемане, tier, тестове, rollout и rollback | — | Добавени за всяка фаза (§6–§8) |
| R12 | P2 | O7 е преувеличена | ✅ виж O7 | Преформулирана (раздел 2) |
| R13 | P3 | Неточни цитати; `make test` на macOS runner без Docker | ✅ `adr-gate-hook.mjs:5`, `server.py:871`, `team-setup.yml:12` | Цитатите са поправени; `make test` върви само на ubuntu (§8, т.1) |
| R14 | P3 | TraceId само от task id слива повторните цикли на задачата | логически | Seed = task id + dispatch message id (за бъдещ етап 3) |

### Повторно ревю на v2 → v3
Резултат за v2: **BLOCK** с 1 P1, 4 P2 и 1 P3. R3–R7, R9, R10, R12 и R14 са **RESOLVED**; R1, R2, R8, R11 и R13 бяха **PARTIAL**.

| # | Сев. | Находка | Проверка | Решение във v3 |
|---|---|---|---|---|
| N1 | P1 | `last_seen`, `duration` и `resolved_at` не могат да са в immutable `opened.json` | логически | Полетата са разделени между `opened.json` и `resolved.json`; хистерезисът е в `watch-runs/` (AC2.3, AC2.3a) |
| N2 | P2 | Споделените константи изискват lazy import и ясно поведение при неуспех | ✅ `context_pack.py:62-70`, `status_round.py:44` | AC2.1a: отказ `unknown`, без копирани константи; subprocess тест K04 |
| N3 | P2 | Възпроизводимо id: namespace, формат на ключа, `EEXIST` | ✅ `status_round.py:42` | AC2.3 |
| N4 | P2 | `watch-runs/<slot>.json` колидира при повторен скан в същия слот | логически | `uuid5(NAMESPACE, slot)` + поле `slot`; `EEXIST` е no-op (AC2.3a) |
| N5 | P2 | Фази 3 и 4 са с твърде нисък tier | ✅ `SKILL.md:117-118` | И двете са **HIGH**; данните отиват само към колектор на `127.0.0.1` |
| N6 | P3 | Lock-ът не е описан | — | Празен `incidents/.lock` с `flock`, без самоличност |
| R2 | — | Кой пуска `scan`/`record` | ✅ `status_round_runner.py:449` | Самостоятелен `watch_factory.py run`, независим от оркестратора; остатъчният риск е записан |
| R8/R13 | — | Грешни цитати на константите | ✅ `grep -n` → `server.py:298,302,310,404` | Поправени навсякъде |
| R11 | — | Фаза 4 няма AC; тестовете на Фаза 3 са непълни | — | AC4.1–AC4.3, тестове и rollback за Фаза 4; тестове и rollback за Фаза 3 |

### Финално ревю на v3
**VERDICT=PASS** (0 блокиращи). N1–N4, N6, R1, R2, R8/R13 и R11 са RESOLVED. Остатъчните забележки са приложени:
| # | Сев. | Находка | Решение |
|---|---|---|---|
| F1 | P2 | §7 все още казваше „Етап 1 (MEDIUM)“ | Сменено на HIGH, като в §6.3 |
| F2 | P2 | Липсва hardening на контейнера на колектора | Добавен AC3.6 |
| F3 | P3 | Лимитът 4 MB е на `server.py:96`, не на `:94` | Цитатът е сменен на `server.py:94-97` |

## 5. Обща архитектура v3 (Claude Code първо)

```
 слой 0  дашборд (винаги включен, само чете) ── проекция "Factory health" от съществуващи записи
 слой 1  watch_factory.py scan  (детерминистичен CLI, stdlib, само чете, изход JSON)
 слой 2  watch_factory.py run    (самостоятелен процес без LLM; на всеки слот: scan → watch-runs/ → incidents/)
 слой 3  Claude Code агент mailbox-watcher (обяснява на български и праща PushNotification; не поправя, не dispatch-ва, не пише в Jira)
```
Наблюдение на самия наблюдател: всяко пускане на слой 2 публикува `watch-runs/<slot>.json`. Слой 0 показва „Watcher мълчи от X“, когато най-новият слот е по-стар от прозореца за свежест. Така спирането на агента се вижда без агента.
Кой пуска слой 2: самостоятелен процес, стартиран от team launcher-а и **независим от живота на оркестратора**. Това е умишлено различно от status-round runner-а, който спира заедно с оркестратора (✅ `status_round_runner.py:449`, `while ... orchestrator_alive`). Агентът от слой 3 върви в **собствена** Claude Code сесия, а не в сесията на оркестратора; ако той спре, слоеве 0–2 продължават.
Остатъчен риск (приет): ако целият хост е изключен, няма кой да алармира. Това е извън обхвата на локално решение.
Фаза 1 чете `watch-runs/` преди Фаза 2 да го създаде; дотогава `watcher` е `absent` и това не е грешка.

## 6. Фази, критерии за приемане и проверка

### 6.1 Фаза 1 — проекция „Factory health“ в дашборда (MEDIUM: нови read-only API полета; без нови записи)
Покрива O8 и R2, без да чака Watcher-а.
- **AC1.1** `/api/dashboard` връща `factory_health` с `status_runner` (`fresh|stale|absent`, най-нов слот), `unresponsive_workers[]`, `orphaned_tasks[]`, `watcher` (`fresh|stale|absent`).
- **AC1.2** Свежестта използва **същите** `FRESH_TICK_WINDOW`, `MISSED_ROUNDS_THRESHOLD` и `floor_to_slot` (`server.py:298,302,310,404-406`); не се въвежда втори праг.
- **AC1.3** Банер в Overview и подсекция „Heartbeats“ в таб Health; без суров текст на грешка (`SKILL.md:126`).
- **AC1.4** Мутиращите методи остават 405; нов маршрут няма.
- **Тестове:** `test_server.py` за граници 29:59 / 30:00 / 45:00 (по модела на `test_server.py:1387`), за липсващи `status-rounds/` и `watch-runs/`, за повреден запис → warning; `node --test` за банера; покритие ≥85% за докоснатите модули; `make test` зелен.
- **Rollback:** revert на един commit; няма промяна в данните.

### 6.2 Фаза 2 — Watcher и регистър на инциденти (HIGH: нов формат на mailbox запис + протокол в workspace skill)
- **AC2.1** `watch_factory.py scan` е само за четене (тест: при read-only mount минава без запис) и връща JSON с текущите аномалии.
- **AC2.1a** Константите и проекцията се вземат от `server` с lazy import по модела на `context_pack.py:62-70`. Ако импортът се провали, `scan` връща отказ `code_not_loaded` и статус `unknown`; **никога** не ползва копирани константи. Тест: subprocess в инсталирана подредба (урок K04).
- **AC2.2** Детектори само с проверен източник:
  | Детектор | Източник | Отваряне / затваряне |
  |---|---|---|
  | Спрял status runner | `status-rounds/` + `ticks_are_fresh` логиката | 2 поредни скана / 2 чисти |
  | Неотговарящ воркър | `missed_rounds ≥ MISSED_ROUNDS_THRESHOLD` | 1 скан (прагът вече е 4 слота) / 1 чист |
  | Осиротяла задача | нов файл в `orphans/` (`reconcile_sessions.py:236-249`) | при поява / при takeover |
  | Блокиран воркър | последният `status_report.status=blocked` на воркъра | 2 слота без нов report или решение в `decisions/` / при промяна на статуса |
  | Отказан или подправен receipt | `dispatch-gates/` с denied или `validate` refusal (`dispatch_gate.py:555-557,612`) | при поява / след нов успешен dispatch за задачата |
  | Дашбордът е недостъпен | `GET /healthz` | 2 поредни / 1 успешен |
- **AC2.3** Регистър: `incidents/<id>/opened.json` и `incidents/<id>/resolved.json`. И двата са immutable и се публикуват атомично без презапис (`os.link`, както `dispatch_gate.py:471-482`).
  - `id = uuid5(NAMESPACE, "detector|subject|first_seen")` с фиксиран `NAMESPACE` (по модела на `status_round.py:42`). `first_seen` е слотът на скана, който отваря инцидента (`floor_to_slot`, `server.py:310`). `EEXIST` при `os.link` означава „вече отворен“ и е успех, не грешка.
  - `opened.json`: `detector`, `subject`, `first_seen`, `cause` (фиксиран текст от детектора), `evidence[]` (относителни пътища).
  - `resolved.json`: `last_seen`, `resolved_at`, `duration` (изчислена от `first_seen` и `resolved_at`).
  - Наблюденията от всеки скан и броячите за хистерезис са в `watch-runs/`, не в `incidents/`.
  - Един writer под `flock` на `incidents/.lock`. Lock файлът остава празен и не съдържа самоличност на притежателя (урок K06 не се прилага).
- **AC2.3a** `watch-runs/<uuid5(NAMESPACE, slot)>.json` с поле `slot`: по един запис на слот, а втори опит в същия слот е no-op (`EEXIST`). Съдържа резултата от скана и броячите за хистерезис, от които следващият скан продължава.
- **AC2.4** „Временен проблем“ = инцидент с `resolved.json`. Агентът го докладва в обобщение: начало, край, продължителност, причина, доказателства.
- **AC2.5** PushNotification **само** при ново отваряне на инцидент или при обобщение на възстановени инциденти; без повторение за вече докладван инцидент (дедупликация по `id`).
- **AC2.6** Форматът се документира в README и в workspace `AGENTS.md`; Jira политиката, dependency gate и G1/G2 не се отслабват (§K8.1).
- **Тестове:** почти-съвпадения (near-miss) за всеки праг; хистерезис; два паралелни writer-а → един запис; тест за паритет с проекцията от фаза 1; повреден, symlink и external запис → refusal; покритие ≥85%.
- **Rollback:** спиране на агента; `incidents/` е адитивна директория и дашбордът работи и без нея.

### 6.3 Фаза 3 — OTel за Claude Code (HIGH: етап 1 променя team launcher-а, т.е. workspace протокола, и изнася данни извън процеса; етап 2 добавя нова runtime зависимост, нужно е одобрение по §K9.1)
Описано в §7. Данните отиват **само** към локален колектор на `127.0.0.1`; изнасяне извън хоста не се предвижда.
- **Тестове:** env-ът на launcher-а (AC3.1, AC3.2); reader-ът на телеметрия: ротиран, празен, повреден ред, symlink, файл > 4 MB, non-finite (AC3.4); проекцията в секцията (AC3.5); покритие ≥85%.
- **Rollback:** изключване на env-а в launcher-а; спиране на колектора; дашбордът показва „няма телеметрия“.

### 6.4 Фаза 4 — таб Governance (HIGH: нов маршрут засяга read-only границата на сървъра, `SKILL.md:118`)
- **AC4.1** `GET /api/governance` връща `decisions[]` от `decisions/<task-id>/<UUID>.json` с verdict `accepted|changes_requested|blocked`, gate, task, решил (оркестратор), време и относителен път. Етикетът в UI е „Решения на оркестратора“, не „човешко одобрение“.
- **AC4.2** `dispatch_audit[]` от `dispatch-gates/`: allowed/denied по задача и проект, плюс причините за отказ като фиксиран текст.
- **AC4.3** Мутиращите методи към маршрута → 405 `read_only`; същите защитни хедъри (CSP, nosniff, no-store) като останалите маршрути; повреден запис → warning, не 500; без суров текст на грешка.
- **Тестове:** по модела на `test_server.py:596,1107` (405), `:184,312` (traversal/symlink); празни състояния; node тест за таба; покритие ≥85%.
- **Rollback:** revert на един commit; данни не се променят.

## 7. OpenTelemetry v3 (Claude Code)

Източник: https://code.claude.com/docs/en/monitoring-usage (проверено от подагент; събития `api_error` и `tool_result`, `session.id` във всичко, `OTEL_RESOURCE_ATTRIBUTES`).
- **Етап 1 (HIGH: променя team launcher-а, т.е. workspace протокола):** team launcher-ът задава за Claude Code сесиите `CLAUDE_CODE_ENABLE_TELEMETRY=1`, OTLP exporter и `OTEL_RESOURCE_ATTRIBUTES=mailbox.endpoint=<uuid>,mailbox.project=<p>,mailbox.role=<role>`.
  - **AC3.1** Текстът на промптовете и детайлите на инструментите **не се изнасят**: `OTEL_LOG_USER_PROMPTS` и подобните не се задават. Тест проверява env-а на launcher-а. Имената на тези флагове се проверяват срещу документацията при G1.
  - **AC3.2** Ако колекторът липсва, сесията продължава; телеметрията е best-effort.
- **Етап 2 (HIGH, нужно одобрение):** OpenTelemetry Collector (pin-нат image) със **собствен** rw mount към `<MAILBOX_ROOT>/telemetry/`. Дашбордът остава `:ro`.
  - **AC3.3** Ротация под 4 MB на файл (съвместимо с `server.py:94-97`) и retention с ограничен брой файлове и дни. Точните параметри на file exporter-а се проверяват в pin-натата версия при G1.
  - **AC3.4** Дашбордът чете само последните N файла, построчно, с отказ при symlink, non-finite стойности и файлове извън root-а. Повреден ред дава warning, не 500.
  - **AC3.6** Hardening на колектора, както при дашборда (`compose.yaml:4,13,18-20`): порт само на `127.0.0.1`, `read_only: true` + tmpfs, `cap_drop: ALL`, `no-new-privileges`, потребител, различен от root; rw mount само към `telemetry/`. Тест: проверка на `compose.yaml` и на това, че mount-ът на дашборда остава `:ro`; записан build/run.
  - **AC3.5** Секция „Claude Code telemetry“ в Health: `api_error` и неуспешни `tool_result` по воркър (`mailbox.endpoint`), токени и цена, активно време.
- **Етап 3 (структурирани събития от mailbox скриптовете): отложен** (R3). При бъдещо връщане: едно събитие = един immutable файл, trace seed = task id + dispatch message id (R14).
- **Rollback:** изключване на env-а; спиране на колектора.

## 8. Дашборд v3 — секции

| Таб / секция | Фаза | Източник | Tier |
|---|---|---|---|
| Overview → банер „Factory health“ | 1 | съществуващи записи (без нови) | MEDIUM |
| Health → Heartbeats (оркестратор, status runner, воркъри, watcher) | 1 | `sessions/`, `status-rounds/`, `watch-runs/` | MEDIUM |
| Health → Active incidents | 2 | `incidents/*/opened.json` без `resolved.json` | HIGH (формат) |
| Health → Resolved (временни проблеми): хронология, продължителност, причина | 2 | `incidents/*/resolved.json` | HIGH (формат) |
| Health → Claude Code telemetry | 3 | `telemetry/` | HIGH (протокол + зависимост) |
| Governance → Orchestrator decisions (G1/G2): `accepted|changes_requested|blocked`, кой, кога, линк | 4 | `decisions/` (`delivery-protocol.md:33`) | HIGH (нов маршрут) |
| Governance → Dispatch audit: allowed, denied, stale, tampered | 4 | `dispatch-gates/` | HIGH (нов маршрут) |
| Factory → маркер за инцидент върху лентата на воркъра | 2 | `incidents/` | MEDIUM |
| ~~Governance → Hook coverage~~ | — | **Преместено** в `preflight.mjs --hooks` (R5) | LOW |

Общи критерии: всички маршрути остават GET и read-only; без суров текст на грешка; празни състояния с обяснение; ≥85% покритие; `node --check` за `app.js`.

## 9. Отпаднало или отложено след ревюто
- OTel етап 3 (JSONL от всички скриптове): R3.
- Детекторите „wake без ack“ и „промяна в броя warnings“: R10, нямат проверен източник.
- Табът Hook coverage в дашборда: R5.
- §8 т.2 от v1 като задача: R6.

## 10. Официален `make test` (Linux контейнери)

✅ `make test` → exit 0. Python `tests/`: `Ran 977 tests … OK (skipped=11)`. Workspace скриптове: `Ran 708 tests … OK`. JS: `# tests 246 # pass 246 # fail 0`. Изводът: грешките на macOS хоста от раздел 1 са несъвместимост на тестовете с платформата, а не продуктови дефекти.

## 11. Други подобрения на управлението (по приоритет)

1. **CI (MEDIUM):** `make test` в job на `ubuntu-latest` (на macOS runner-ите няма Docker, `team-setup.yml:12`); `make lint` и coverage; `node --test` за hooks; `render-agents.mjs --check`. После тези проверки стават required в ruleset-а (G1, G2).
2. **ADR гейт (LOW):** добавяне на SubagentStop hook в `da-python-writer.md` или премахване на мъртвия код (G6).
3. **Проектен `.claude/settings.json` (MEDIUM):** базовите hooks да не зависят от заредения skill (G7); hooks да падат шумно, ако няма `node` (G9).
4. **`preflight.mjs --hooks` (LOW):** матрица host × гейт, по модела на `render-agents --check` (замества таба Hook coverage).
5. **Тест за `g1-spec-review-hook.mjs` (LOW):** G11.
6. **Тестове на macOS (LOW):** `resolve()` на tmp root (раздел 1).

## 12. Отворено решение за потребителя (R6)
Да се изисква ли записано `approved_by` (човек) за G2 преди merge? Това **променя** инструкцията от 2026-11-15 („локалното G2 приемане от оркестратора е достатъчно“). Затова е решение само на потребителя, не задача.

**Решение (2026-12-02):** потребителят реши да остане както е: G2 приемането от оркестратора е достатъчно за merge, без допълнително `approved_by` от човек. Кой е взел решението вече се вижда в таба Governance (`decided_by`).


## 13. Статус на находките (2026-12-03)

Ревю на анализа спрямо кода на `main` (база `9bfc814`) и поправки в същия цикъл. Статуси: **ПОПРАВЕНО** (с доказателство), **РЕШЕНО** (изрично решение на потребителя или отлагане в този документ), **ПРИЕТ РИСК** (решение на потребителя от 2026-12-03), **ПО ДИЗАЙН**.

### Наблюдаемост
| # | Статус | Доказателство |
|---|---|---|
| O1 | ПОПРАВЕНО | `server.py` логва през `logging` (логер `dashboard`, един JSON ред на заявка). CLI скриптовете умишлено завършват с един фиксиран ред (README, раздел Validation) |
| O2 | ПОПРАВЕНО | `log_request`/`log_error`/`log_message` в `server.py`; заглавие `X-Request-Id` във всеки отговор |
| O3 | ПОПРАВЕНО | четирите 500 пътя логват traceback (`logger.exception`); тялото остава фиксиран текст |
| O4 | ПОПРАВЕНО | нов `GET /readyz` (503 `not_ready`, когато `MAILBOX_ROOT` не е четима директория). `/healthz` остава liveness по §K5.2 |
| O5 | ПРИЕТ РИСК (частично невярна находка) | compose наследява `HEALTHCHECK` от `Dockerfile:8`, т.е. healthcheck има. Docker не рестартира контейнер само защото е unhealthy; статусът се вижда в `make health`, `docker ps` и от watcher-а (`dashboard_unreachable`). Решение на потребителя от 2026-12-03 |
| O6 | ПОПРАВЕНО | нов `GET /metrics` (Prometheus текст, затворен набор етикети за route) |
| O7 | ПОПРАВЕНО | `PendingWork.gate_loadable()`; tick записът получава `errors` ред `dispatch gate could not be loaded` |
| O8 | ПОПРАВЕНО | `factory_health` + детектор `status_runner_stale` (фази 1–2) |
| O9 | РЕШЕНО (отложено) | OTel етап 3, раздел 9 (R3, R14) |
| O10 | ПОПРАВЕНО | `mailbox-watcher` + PushNotification; оркестраторът вече също получава инцидентите (L1) |
| O11 | ПОПРАВЕНО | колектор и `TelemetryReader` (фаза 3) |

### Управление
| # | Статус | Доказателство |
|---|---|---|
| G1 | ПОПРАВЕНО | `team-setup.yml`: `make check`, `make coverage`, node тестове на hooks, `render-agents --check` |
| G2 | ПРИЕТ РИСК | директни push-ове в `main` без задължителни checks и без CODEOWNERS (единствен собственик); ruleset-ът не се променя |
| G3 | ПОПРАВЕНО (проверка за присъствие) | `run-close-hook.mjs` не затваря `done` HIGH run (loop ≥ `da.loop@2026-12-03.1`) без ред `G2: approved|authorized` в `## Gates` |
| G4 | ПРИЕТ РИСК | run логовете с G1/G2 одобренията остават локални и git-ignored |
| G5 | РЕШЕНО | раздел 12 (2026-12-02) |
| G6 | ПОПРАВЕНО | Stop hook `writer-done` в `.claude/agents/da-python-writer.md` |
| G7 | ПОПРАВЕНО | проектен `.claude/settings.json` |
| G8 | ПО ДИЗАЙН | `.claude/skills/da.loop/references/hosts.md` и `preflight.mjs --hooks` (`none` by design) |
| G9 | ПОПРАВЕНО | hooks завършват с `da.loop hook not run: node is not on PATH` |
| G10 | ПРИЕТ РИСК | записано в `references/hosts.md`; компенсиращи контроли: ролева граница, diff проверка, reviewer |
| G11 | ПОПРАВЕНО | `g1-spec-review-hook.test.mjs` |

### Цикълът на оркестратора (ревю 2026-12-03)
| # | Находка | Статус | Доказателство |
|---|---|---|---|
| L1 | Оркестраторът не чете `incidents/` | ПОПРАВЕНО | `receive.py` връща `incidents`; reminder `review_incident`; playbook по детектори в orchestrator `SKILL.md` |
| L2 | Уроците не стигат до правилата на оркестратора | ПОПРАВЕНО | книга `references/rulebook.md` (§O1–§O3); `learn.mjs` приема `orchestrator §O<n>` със същото ревю, прилагане и валидиране |
| L3 | Телеметрията само се показва | ПОПРАВЕНО | детектор `telemetry_errors` |
| L4 | Няма лимит за чакащи G1/G2 | ПОПРАВЕНО | детектор `gate_request_waiting` (60 мин) |
| L5 | Неравномерни хостове | = G8/G10 | |
| L6 | Watcher/status runner не тръгват след рестарт | ПРИЕТ РИСК | README и SKILL-овете го описват; status runner-ът остава вързан за оркестратора |
