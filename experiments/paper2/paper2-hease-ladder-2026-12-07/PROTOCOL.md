# HeASe's 300 queries (already used): ladder A and C (written before the run, 2026-12-07)

- HeASe and B (course + 100 most similar titles, their score): taken from paper2-hease-coursetags-2026-12-07/results.csv, unchanged.
- A: B without title similarity. 100 drawn at random (one draw, seed 20261207) from the same pool: shared course tag; without a course tag the title-word dish type; unknown type: whole catalogue. Their score.
- C: B's 100 candidates; most similar title that has higher WHO score, sustainability at least 10% higher, calories at most query + 100, and is not a near-duplicate. No pass: no answer, counted as not acceptable. C describes production, not the head-to-head.
- Judge only after the owner approves the cost.

## Added before its run: C with title words first (our catalogue's dish rule)

- Dish type: title words, else course tag (`rn.dish_type`); unknown: title only. Then C unchanged. One run, free; judge only after the owner approves the cost.
