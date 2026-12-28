# Layer 3: recommendation cards for anything over 80 % confident

Layer: L3 / Roadmap: `SA_ROADMAP.md`. Code: `sa/recommendations.py`, `check_recommendation`
(`sa/learned_cards.py`), tests `tests/test_sa_recommendations.py`.

**Owner decision, 2026-12-28:** no card for one habit (lamps). One rule: anything Alfr3d is more than
80 % confident about becomes a recommendation card; accepting it raises its confidence, dismissing it
lowers it. This replaces the "visible level-0 proposal card" plan in `todo_l3_proposal_shadow.md`.

## How it works

1. **Nightly** (`sa-learner`, stage `habit_outlook`): every predictor in `predictors.REGISTRY` is
   asked what it expects per half hour and kind of day. What could reach the bar is stored in
   `sa_profiles` (learner `habit_outlook`). No migration.
2. **Each cycle** (`sa-awareness`): with a resident home, the stored half hour is checked against the
   live state. A device already in the target state, or unreachable, is not offered.
3. **Confidence** = `(p * W + accepted) / (W + accepted + dismissed)`, above 0.80 to show.
   `p` is the predictor's probability, `W` the comparable days behind it (at most 20). Dismiss counts
   1, "not useful" 2; answers fade with a 30-day half-life and together weigh at most `W / 2`,
   newest first.
4. **One card per kind of action**, so three lamps are one question. An answer is credited to each
   device on the card. An answered recommendation stays quiet for 12 hours.
5. **Accept** sends the commands through `POST /api/iot/devices/{id}/control` as the person's own
   (`origin = "user"`), then reports `tapped` with `detail = "accept"`. **Nothing acts without a tap**
   and no autonomy level changes.

Each offered recommendation is also a layer-3 `proposal` row in `sa_inferences`.

## Choices worth knowing

- **Why not the contract confidence** (`sa/confidence.py`)? It measures how far the data can be
  trusted and tops out at the 0.8 source quality, so nothing could ever pass 80 %. It stays as the
  0.3 floor, as in the shadow replay.
- **Dismiss is negative here only.** On every other card a swipe-away stays neutral
  (`todo_card_feedback_loop.md`). "Got it" is not offered on this card.
- **`p` must be over 0.80 by itself, on at least 5 comparable days.** Accepts add tolerance for later
  dismissals; they do not open new half hours. In the first replay they did, and brought the card
  forward to 23:00 and split it in two.
- **Why the answers are capped at `W / 2`.** So a long record of accepts cannot drown new dismissals.
- **A hidden habit can return**: answers fade, and the nightly fit keeps following what people do.
- **Guests** neither trigger a card nor count as an answer.

## Adding something new to recommend

Register the predictor (`predictors.REGISTRY`), give it an entry in `recommendations.OUTLOOKS`, and
register its action type in `outcomes.ACTION_TYPES` and `recommendations.ACTIONS`. A test fails if one is
missing. Today the only predictor is `switch_next_change`, so only Home Assistant switches can be
recommended. An action that is not a device command also needs a new `kind` in the web and Deck clients.

## Replay (production lake, 35 days to 2026-12-26, read-only)

Each day judged only from the days before it. "Right": the household changed most of the devices on the
card within the hour. "Answers" pretends every right card was accepted and every wrong one dismissed.

| | cards | right |
|---|---|---|
| without answers | 22 | 18 (82 %) |
| with simulated answers | 20 | 17 (85 %) |

- One card a night at most, always "turn off" at 23:30 or 00:00: the only habit over the bar today.
- The answers removed one wrong card and one right one. **This shows the loop works, not that it makes
  the cards more accurate**; the sample is far too small for that. There are no real answers yet.
- First version of the rule: 28 cards, 22 right, because accepts opened 23:00. Hence the `p` condition.
- Answers are stored against `smarthome_devices.id`. It survives going offline and a matched rename; a
  device removed from Home Assistant and added again starts afresh.

## Open

- [ ] After a few weeks of real answers: are the 20-day weight, the cap and the half-life right? They
      are reasoned, not tuned.
- [ ] More predictors (routines, media, climate, lights outside the `switch` domain).
