# Layer 3: proposals, shadow first (step 2 of the executor-review order)

**2026-12-28: the visible card is now `todo_l3_recommendation_cards.md`**, for every predictor. This replay
stays the read-only way to judge a predictor before trusting it.

Status 2026-11-20: **the shadow replay is built** (`sa/proposal_shadow.py`, read-only, nothing shown,
stored or commanded). The visible level-0 proposal card is **not built**, for the reason below, and
waits for the owner. Follows `todo_l3_executor_spec.md` (review and order of work).

**Update 2026-12-28:** the predictor was replaced (`switch_next_change`) and the replay follows it:
see "Second result" below. Still read-only, still no card. **Replayed on the production lake from the
branch, then merged as #547 and deployed the evening of 2026-12-27.**

## Why shadow first

The planned step was "proposal cards at level 0, so real outcomes start to exist". Two things
changed the order:

- **A new card is not a backend-only change.** The Deck (`SituationalInsights.kt`, one parser per
  mode) and the web frontend (`SituationalAwareness.jsx`, an icon per mode) each render cards by
  `mode`. A `switch_habit` card needs Kotlin and JSX, a Deck release to Play, and `MAX_DISPLAYS` and
  the engine safety net move from 26 to 27. That is not an overnight, no-owner change.
- **The evidence about whether proposals are worth showing exists already.** The state history says
  what the household did after every hour the predictor would have spoken. Replaying that costs no
  card and no risk, and answers "would a proposal have been right, and better than chance?" first.

## What the replay does

For each switch and each of the last N days (default 14): fit the predictor only on what was known
when that day began; then every half hour a resident is home, if the predictor is at least 80 % sure
the household will change the switch within the hour (`PROPOSE_AT`, the same bar
`proposals.recommend` judges a promotion by), with confidence at least 0.3, a would-be `switch_on` or
`switch_off` proposal exists (no repeat inside 3 hours). It is labelled by `outcomes.label_action`
against the next 60 minutes of real state history (whoever changed it), the counts go through
`outcomes.evidence_from_labels`, and `proposals.recommend` says what a promotion screen would show.
Changes made by a routine, the system or autonomy are
excluded from training, and one that follows a proposal counts as Alfr3d's, not the household's. The report puts each switch's **base rate** (how often
the household makes that change within the hour anyway) beside the acted-on share, because a lamp turns on within the
hour often without any help.

Run it: `python -m sa.proposal_shadow --lake /lake --days 14` (read-only; on the NUC with the same
temp-copy technique as the parity runs until it is deployed).

## First real result (production lake, 2026-11-20, 14 days)

**Zero proposals.** Across the six switches the predictor was willing to speak on 1 evaluation day in
total, for one switch (`switch.living_room_little_lamp_socket`), and made no proposal that day. The
other five never spoke: too little history, or no skill over the usual rate. The recommendation is
the contract's own: "only 0 proposals (need 20)". This agrees with the earlier measurement (one of
six switches shows a pattern) and says the same thing more strongly: **a proposal card would have
shown nothing in the last two weeks, so there is nothing to learn from yet by showing one.**

## Second result (production lake, 35 days to 2026-12-26): old predictor against new

Same lake, same window, one run; the new code was held in memory, nothing on the NUC was changed.

| | proposals | acted on | "off" | "on" | weekend/holiday |
|---|---|---|---|---|---|
| `switch_usual_state` (before) | 25 | 15 (60 %) | 14 of 17 | 1 of 8 | none proposed |
| `switch_next_change` (after) | 49 | 41 (84 %) | 41 of 49 | none proposed | 4 of 6 |

- The base rate for "off" is about 15 % of the half hours asked, so 84 % is real lift.
- All three lamps are the same habit: they go off together around midnight. **49 proposals are only 23
  evenings**, so the sample is smaller than it looks.
- The 8 misses fall on 4 evenings, and each lamp did go off later that night, 11 to 47 minutes after
  the window closed: late nights, not a wrong habit.
- No "on" is proposed. Two lamps have a little skill there (0.13 and 0.22), never enough to be 80 %
  sure, and since 2026-12-07 a routine does most of the switching on.
- The summed counts now clear `recommend`'s bar (20 proposals, 80 % accepted). That is a replay, just
  over the bar and on one correlated habit: **not grounds to promote anything.** It is grounds to ask
  the owner about the visible level-0 card.

## What changes the answer, and what to do next (written 2026-11-20)

- More history (a few more weeks) and more regular switches. Re-run the replay weekly; it is cheap.
- A lower HIGH/LOW bar would produce proposals, but that is tuning to get an answer; the bars stay
  as placeholders until there is evidence to set them against.
- If, after several weeks, the replay shows proposals acted on well above their base rate, the
  visible level-0 card becomes worth the Deck and web work, and this doc's plan resumes there.
- Until then Layer 3 has nothing to propose, so the executor has nothing to do. That is the
  honest state, not a gap to fill.

## Tests

`tests/test_sa_proposal_shadow.py`: a regular lamp gets proposals the household acts on, in the hour
before it comes on; the base rate is reported; an irregular lamp, too little history and a lamp the
executor runs all get none; a day is judged only from the days before it (a day the routine breaks
is labelled ignored); a proposal whose outcome is not yet knowable is not counted; and the module
cannot reach a device or a network. Added 2026-12-28: weekends get proposals, an empty house gets none,
and a routine that got there first is not the household agreeing.
