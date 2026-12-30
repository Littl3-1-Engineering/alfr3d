# SA-1: Card feedback loop & suppression

> **Layer:** consumer feedback (SA-1) · **Roadmap:** [SA_ROADMAP.md](SA_ROADMAP.md) → LF-1a moves suppression into sa-awareness; interactions become a learning signal in LF-5

## Status: 🟢 Backend + React dashboard built and live-verified 2026-08-29; Android launcher reporting built 2026-10-04 (uncommitted, not yet verified on-device); deployed to production 2026-08-30

**Deployed to the household's real NUC 2026-08-30** via PR #156 (squash-merged to `main`). A real
`mysqldump` backup was taken first; migrations applied cleanly through 0035; affected services
rebuilt and redeployed; verified live with a clean cycle and a real authenticated API response.

Wave 1 of the situational-awareness expansion, following [[todo_household_event_log]] (SA-11)
and [[todo_attention_telemetry_history]] (SA-2). The only item on the list that improves the 16
rules already shipped rather than adding a new one.

## Phase 0 findings

- Cards flow `alfr3ddaemon.publish_sa()` → Kafka `situational-awareness` topic →
  `service_api`'s `consume_sa()` → `recent_sa` (cleared before every publish, not accumulated) →
  WebSocket broadcast → React's `SituationalAwareness.jsx` (`MAX_DISPLAY_CARDS = 9` client-side
  truncation) and the Nexus Launcher (not touched this session — see below). Neither surface had
  any prior notion of card identity across cycles.
- **Identity key is `(rule_id, subject_key)`, not `(mode, content_hash)`.** Two findings drove
  this:
  1. The card's own `"mode"` field collides across rules: `check_gatherings` (rule id `"music"`)
     and `check_now_playing` (rule id `"now_playing"`) both stamp `"mode": "music"` on their
     card. `DISPLAY_RULES`' own id is the thing that's actually unique per check.
  2. A pure content hash fragments identity for content that legitimately changes every cycle
     without being a "new" thing worth separate suppression state — `now_playing`'s content
     changes every track; dismissing "now playing" should mean "stop telling me what's playing
     for a while," not "I've seen this exact track's card before." So most rules are
     **singleton** — `subject_key = ""`, one suppressible slot per rule regardless of content.
     Only `rhythm_break_anomaly` (a specific device is overdue → `entity_name`) and
     `cross_surface_continuity` (a specific session to resume → `resume_type:resume_target`) get
     a real per-entity `subject_key`, via `CARD_SUBJECT_KEY_EXTRACTORS` — dismissing one device's
     card must not suppress a different device's.
- `check_party_advisory`'s existing cooldown (`PARTY_ADVISORY_COOLDOWN_MINUTES`,
  `PARTY_ADVISORY_LAST_NUDGE_TIME`) is **not a reusable pattern** — confirmed by reading it: it's
  an in-memory (not persisted, resets on restart), TTS-nudge-only gate that never suppresses the
  *card* itself (the card "refreshes every cycle like any other display" per its own docstring).
  SA-1 needed a persistent, per-card-identity, interaction-driven mechanism — a different shape
  entirely — so a new one was built rather than generalizing this one-off.
- Next-free migration number confirmed as **0031** at write time (the task doc's own "0027" was
  stale — SA-11/SA-2 had already taken 0028-0030 this session).
- `"context": {"*": _TECHNOKING_AND_RESIDENT}` in `auth/permissions.py` already wildcard-covers
  any action name under the `context` resource, so the new endpoint needed no new permissions
  entry.

## Phase 1 — Interaction capture

`card_interactions` (migration 0031): `rule_id`, `subject_key` (`NOT NULL DEFAULT ''`), `action`
(`ENUM('shown','tapped','dismissed','expired')`), `user_id` (nullable), `occurred_at`. Index on
`(rule_id, subject_key, occurred_at)`.

`POST /api/context/card-interaction` (`routes/context.py`) — plain INSERT, `require_permission
("context", "card_interaction")`. `shown` must be reported by the consumer only after actually
rendering the card (i.e. after `MAX_DISPLAY_CARDS` truncation) — never assumed by the daemon,
which has no way to know a truncated-away card's fate.

`decide_displays()` now stamps `rule_id`/`subject_key` onto every card it returns (new,
required) so consumers have something reliable to report against — the raw `"mode"` field isn't
enough given the collision above.

## Phase 2 — Suppression

Added to `decide_displays()`, after collection, before the sort:
- `card.get("urgent")` short-circuits straight past suppression entirely — no query, no
  cooldown, no repetition check. `household_composition`'s elevated variant (unrecognized
  device on the network) is the only rule using this today, but it's a generic field check, not
  a hardcoded rule-id allowlist, so any future rule can opt in the same way.
- **Cooldown**: if the identity's most recent `card_interactions` row is `dismissed` and inside
  `CARD_SUPPRESSION_DEFAULT_COOLDOWN_MINUTES` (60, per-rule override dict provided but empty for
  now), suppress.
- **Repetition damping**: count the unbroken run of `shown` rows from the most recent row
  backward (a `tapped`/`dismissed` breaks the run) — `>= CARD_SUPPRESSION_DEFAULT_REPETITION_
  CYCLES` (20) suppresses until a real interaction or a state change resets it.
- One query per card (`SELECT ... ORDER BY occurred_at DESC LIMIT 10`), reading only —
  `card_interactions` is never written by the daemon, only by consumers.
- Every suppression logs `logger.info(f"Suppressing {rule_id} card (subject={subject_key!r}):
  {reason}")`.

23 new daemon tests (`TestCardSuppression`, subclasses `TestDecideDisplays` to reuse its stub
helper/CARD constants): subject-key extraction per rule, cooldown/repetition/db-error paths, a
tap resetting the repetition run, the urgent override (including that it never even queries),
the ambient (non-urgent) household_composition variant still suppressing normally, and two
different `rhythm_break_anomaly` entities having independent suppression state.

**Blast-radius note**: every existing `TestDecideDisplays` test needed `pymysql.connect` mocked
once `decide_displays()` started making real DB queries — without it, an unmocked real-network
`pymysql.connect()` call hung the whole test file for the default timeout instead of raising.
Fixed with one class-level `autouse` fixture (`_no_card_interaction_history`, defaults to no
history / never suppress) rather than touching all ten pre-existing tests individually.

## React dashboard (Phase 1's "both surfaces report")

`SituationalAwareness.jsx`: `cardKey(card)` = `${rule_id}:${subject_key}` (falls back to `mode`
alone for a card from a backend that predates this stamping). Reports `shown` once per card per
broadcast (effect keyed on the `saData` array reference — a new fetch/socket push, not a
re-render) for whatever's in the top `MAX_DISPLAY_CARDS`, independent of local dismiss state. A
new "×" dismiss button (hidden for `urgent` cards, matching the backend's own never-suppress
rule) reports `dismissed` and hides the card locally immediately, without waiting for the next
server push. 4 new Vitest tests (shown reporting, `mode`-fallback identity, dismiss hides +
reports, urgent card has no dismiss button) — 15/15 passing, ESLint clean.

## Live verification (2026-08-29, real docker-compose stack)

- Ran `alembic upgrade head` (0030 → 0031) against the live dev MySQL; confirmed schema.
- Rebuilt and recreated `service-api`, `service-daemon`, and `service-frontend` with the new
  code.
- A real published cycle showed every card carrying its `rule_id`/`subject_key` stamp, including
  a live `cross_surface_continuity` card with `subject_key: 'routine:Sunrise'` — confirms the
  per-entity extractor works against real data, not just the mocked unit tests.
- Minted a real JWT, POSTed a real `dismissed` interaction for the `weather` card over HTTP,
  confirmed the row landed in `card_interactions`. Restarted the daemon and confirmed a real
  cycle logged `Suppressing weather card (subject=''): cooldown` and the published card list no
  longer contained a weather card, while `household_composition` (`urgent=True`, present every
  cycle) kept showing throughout. Cleaned up the seed row afterward.
- **Browser session against the live Nexus dashboard** (`http://localhost/`): Chrome network
  inspection showed the frontend firing one `POST /api/context/card-interaction` (`shown`) per
  visible card on each broadcast, exactly as designed. Confirmed visually: the `[TIME]` card
  carried a working "×" dismiss button; clicking it removed the card from the page immediately
  and fired an additional `dismissed` POST. The `[HOUSEHOLD_COMPOSITION]` card (urgent) correctly
  showed **no** dismiss button at all. All these requests correctly 401'd, since the browser
  session had no login token — proof the auth guard is wired, not a bug; the mechanism itself
  (report timing, card identity, dismiss-hides-immediately, urgent-exemption) is what this
  session verified, not a specific authenticated user's write ever landing from that browser.

## Android launcher reporting (built 2026-10-04, `alfr3d_deck`, uncommitted)

The Deck never renders raw backend cards: `ContextRules.kt` maps them into `ContextRecommendation`s
alongside locally derived ones. So identity is carried *through* that mapping rather than
reported from a card list:
- `SituationalAwarenessCard`/`SituationalSignal` parse `rule_id`/`subject_key`/`urgent`;
  `CardIdentity(ruleId, subjectKey, urgent).key` matches the web's `cardKey()`.
- `ContextRecommendation.card` is stamped by the rules that consume a backend card:
  `rhythm_break_anomaly`, `attention_focus`, `household_composition`, `weather_advisory`,
  `cross_surface_continuity`, `wind_down_signal`, `alfr3d_music_recommendation`, and the two
  generic `alfr3d_insight_*` rules. Locally derived recommendations have `card = null` and report
  nothing.
- `Alfr3dClient.reportCardInteraction()` -> `POST /api/context/card-interaction`.
- `ContextAwarenessWindow`: `shown` for visible cards only (after the brief's truncation), once
  per backend fetch via `CardInteractionTracker` (so expanding the brief doesn't inflate the
  backend's repetition count), and only while the screen is interactive; `tapped` alongside a
  card's action button; a "x" dismiss button (hidden for `urgent` and identity-less cards) that
  hides the card immediately and reports `dismissed`.
- 5 unit tests (`CardInteractionTrackerTest`); detekt, ktlint, full unit suite and
  `assembleDebug` pass. ktlint baseline regenerated for line shifts (+4 same-style
  `multiline-expression-wrapping`/`chain-method-continuation` entries in code I added).

**Known gaps:**
- **Not verified on-device** (none connected). Needs: dismiss a card on the Deck, then confirm a
  `card_interactions` row (`dismissed`, real `user_id`) lands and the daemon logs
  `Suppressing ... cooldown`.
- `mood` and `focus_needed` recommendations are not stamped (they're derived from
  `MoodInsight`/`FocusInsight`, not a single card lookup), so they never report.
- The web dashboard and the Deck both report `shown` per fetch, so with both open the backend's
  repetition run counts roughly double. Revisit the 20-cycle threshold when tuning.

## Finding 2026-10-11: repetition damping has never fired

`_card_suppression_reason` fetches `CARD_SUPPRESSION_HISTORY_LIMIT` (10) rows but the repetition
threshold is `CARD_SUPPRESSION_DEFAULT_REPETITION_CYCLES` (20), so the run can never reach it: zero
`Suppressing ... repetition` log lines against 7,000+ `shown` rows per card since 2026-08-31. The
unit tests pass because their mocked cursor returns 20 rows whatever the LIMIT. Cooldown after a
dismiss is unaffected (it needs one row). Not fixed, on purpose: making it work would start hiding
every non-urgent card (time, weather, mood, email) after about 20 minutes of display with no tap,
which is a product change. Needs a decision (threshold in distinct minutes, which rules opt in)
before anything is enabled; counting distinct minutes of `shown` rather than rows would also remove
the web + Deck double count.

## Impression capture (2026-10-31)

Phase 3 ("earned priority") was blocked on the data, not on a model: `shown` is reported every
refresh by every surface, so 110,000 rows in 8.5 weeks are about 900 real displays, with 13
explicit interactions among them (see [todo_lf5_more_learners.md](todo_lf5_more_learners.md)).
`POST /api/context/card-interaction` therefore takes, all optional so older clients keep working:

| field | meaning |
|---|---|
| `surface` | `web` or `deck` |
| `impression_id` | one id (1-36 letters, digits, dashes) per card display, shared by that display's `shown` / `tapped` / `dismissed` / `impression` rows |
| `visible_ms` | how long the card was on screen, 0 to 24 h |
| `detail` | what a tap opened, up to 64 chars |
| `action: "impression"` | new; sent once when a display ends, and must carry `impression_id` and `visible_ms` |

A display starts when a card first appears and ends when it leaves the payload, is dismissed, or
the page / app goes away. Time with the tab hidden or the app in the background does not count, and
a display under one second was never really seen, so it is not reported. Migration 0058 / 052 adds
the columns and the enum value. The suppression pass in `service_sa` ignores `impression` rows
(it reads `shown`/`tapped`/`dismissed` only). Web reports it from `SituationalAwareness.jsx`; the
Deck from `CardInteractionTracker`. A learner (Beta-Binomial of interaction per impression by
rule and hour, plus a visible-time scalar) is worth building once a few hundred impressions with
interactions exist.

## Feedback semantics (2026-11-14, branch `feat/card-feedback-semantics`)

Dismissal is not purely negative, and there is no "like". Three explicit actions, same meaning on
the web dashboard and the Deck:

| control | `action` | meaning | suppression |
|---|---|---|---|
| checkmark ("Got it") | `acked` | acknowledges and clears the card; a mild positive | normal cooldown (60 min) |
| x (swipe-away) | `dismissed` | "seen, no comment"; neutral | normal cooldown (60 min) |
| thumbs-down menu ("Not useful") | `not_useful` | the only clearly negative action; optional reason in `detail` | long cooldown (`CARD_SUPPRESSION_NOT_USEFUL_COOLDOWN_MINUTES`, 1440) |

- Reasons (`detail` for `not_useful`): `wrong_time`, `already_knew`, `not_relevant`, `other`; a
  present value outside that set is a 400, no reason is fine. The set lives in
  `routes/context.py` (`_NOT_USEFUL_REASONS`), `SituationalAwareness.jsx` and the Deck's
  `NotUsefulReason`.
- Migration 0061 / raw SQL 055 adds the two enum values. Old rows are not remapped; every historic
  `dismissed` row stays "neutral". Exception (owner, 2026-12-28): on a `recommendation` card a dismissal
  lowers that habit's confidence (`todo_l3_recommendation_cards.md`).
- `urgent` cards offer none of the three controls and are never suppressed, whatever was reported.
- A swipe or a checkmark still triggers the cooldown, but nothing counts against the rule: the
  cooldown is the only thing either does today. Only `not_useful` is meant to count against a rule
  once the learner exists (todo_lf5_more_learners.md).
- Both new values break a run of `shown` rows, like a tap or a dismissal.
- **Cooldown numbers are product defaults, not tuned**: 60 min is the existing one, the 24 h
  `not_useful` value is new and untested against real feedback (there is none: zero explicit
  interactions since the impression capture began 2026-11-01).
- The Deck has no swipe gesture today: its x button is the neutral action, exactly like the web's.
  A real swipe-to-dismiss was not added (cannot be verified without a device).
- Brief items (leave-by and the other backend cards in the home Brief) keep their own
  snooze/dismiss and still report `dismissed` with no `impression_id`: they are not tracked as
  impressions on the Deck at all.

**Found by the first live test on the phone, 2026-11-14 (fixed in the same PR).** After a `not_useful`
on a rhythm card and a checkmark on `now_playing`, both cards were still published a minute later.
Cause, in the 08-29 design and not in the new controls: `_card_suppression_reason` looked only at the
latest of the 10 most recent rows, so any later `shown` (the other surface, or the next refresh)
cancelled the cooldown, and with two surfaces reporting about once a minute the dismissal itself fell
out of the 10-row window within minutes. The cooldown now comes from its own query for the latest
`dismissed`/`acked`/`not_useful`/`tapped` row, with no row limit, so a later `shown` cannot cancel it;
only a later tap (re-engagement) ends it early. Not understood: why the Deck sent a `shown` for a card it
had just hidden locally (00:43:08 and 00:44:09 UTC); the backend no longer depends on that.
**Also found (Deck, predates this work), since fixed:** the "ALFR3D's music pick" rule matched any card with
`mode == "music"`, including plain `now_playing`, and always said "Gathering detected", so it claimed a
gathering that was not happening, and feedback on it landed on `now_playing`. Fixed in `alfr3d_deck`
`431733a` ("only a real gathering card gets the music-pick wording"): the rule now matches only
`isGathering`; now-playing falls through to the generic insight.

**Verified live 2026-11-14** against a throwaway MySQL 8.0 (empty volume, port 3307, removed
afterwards; production untouched): the full Alembic chain 0001 to 0061 applies, downgrade 0061
deletes the two new actions and restores the old enum, re-upgrade is idempotent; the real route
handler stored `shown`, `acked`, `impression`, `dismissed` (deck) and `not_useful` with and without
a reason as distinct rows carrying surface, impression id, visible time and user id, and returned 400 for
an unknown reason and an unknown action; the real `_card_suppression_reason` query returned
cooldown for all four, released the checkmark and the swipe after 61 minutes, kept `not_useful`
suppressed, and released it after 25 hours. **Unit-tested only**: the web controls (jsdom, 30 tests
including reduced motion) and the Deck's controls (wire-value tests; the Compose UI itself is
**not verified on a device**). Not run: the full docker stack, a browser session.

## Implicit "acted on" linkage (2026-11-14): not buildable yet

Checked on real data: too few card-to-action pairs in every rule (the one high-volume rule,
`rhythm_break_anomaly`, is about LAN devices nobody can switch off; `travel` 0 of 10; the command
log is 12 days old). Table and re-check triggers in [SA_ROADMAP.md](SA_ROADMAP.md) ("Phase 2 finding").

## Not yet done

- ~~**Android launcher (`alfr3d_deck`) reporting.**~~ Built, see above. Original note: The task requires both surfaces to report;
  only the React dashboard was built this session. Same precedent as SA-2's on-device work:
  flagged as a follow-up needing its own session (Kotlin/Gradle build, a connected device). The
  Nexus Launcher's own situational-awareness card consumption path needs the same `cardKey`
  logic and a `POST /api/context/card-interaction` call on shown/dismiss/tap.
- **Phase 3 (earned priority)** — explicitly gated on ≥2 weeks of real interaction data; not
  started, per the task doc's own "do not start speculatively" instruction.
- Tuning `CARD_SUPPRESSION_DEFAULT_COOLDOWN_MINUTES`/`_REPETITION_CYCLES` against real
  interaction data once enough accumulates — conservative starting points today.

## Out of scope (per the task doc, unchanged)

- Any ML ranking model — counters and thresholds only.
- Cross-household aggregation — interaction data stays household-local.
- Changing `MAX_DISPLAY_CARDS` or the frontend layout.
