# RecipeWrangler API

FastAPI entrypoint: `recipe_wrangler.api.main:app`. Runs on port 8001 by default.

## Start the API
```bash
# activate your venv first
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True   # helps avoid CUDA fragmentation/OOM
PYTHONPATH=src uvicorn recipe_wrangler.api.main:app --reload --port 8001
# or
python -m recipe_wrangler.api.main  # also defaults to port 8001
```
Swagger UI: http://127.0.0.1:8001/docs

Environment:
- `NEO4J_URI` (and `NEO4J_USERNAME`/`NEO4J_PASSWORD` if auth)
- `SEARCH_LLM_SOURCE`, `SEARCH_MAIN_MODEL`, and the selected provider API key
  for natural-language recipe-search routing
- `ELASTIC_URL` and `ELASTIC_VECTOR_INDEX` for vector search

## Endpoints
- `GET /health` — liveness: static, never waits on a store or a worker
- `GET /ready` — readiness: 200 once the startup warmups (service tables,
  search app, swap pools, /simulate release records, embedding model) have
  each finished once, 503 + `Retry-After` before; the body lists each one
- `GET /api/v1/recipes/{recipe_id}` — fetch recipe metadata by recipe_id
- `POST /api/v1/recipes/search` — intent-aware Elasticsearch recipe search
- `POST /api/v1/recipes/search/stream` — the same search as Server-Sent
  Events: `step` events (`understand` → `needs` → `search` → `broaden`), then
  `results` (the `/search` body + `relaxed`, `lexical_fallback`) and `done`,
  or one `error {code, message, retryable, status}`; every frame carries `seq`
  and `search_id`. 401/403/422/429 are refused before the stream opens.
- `POST /api/v1/recipes/param_search` — deterministic source, annotation,
  convenience, nutrition-claim and selected-region Nutri-Score filters
- `POST /api/v1/recipes/profile` — run the parsing + profiling chain on raw recipe text (may be GPU-heavy)
- `POST /api/v1/recipes/url/preview` — safely extract schema.org Recipe JSON-LD
  from a public URL; missing values stay missing
- `POST /api/v1/recipes/url/import` — import only a complete URL preview
- `POST /api/v2/tools/food_safety` — retrieve topic-ranked, cited SafeFood
  Ireland guidance
- `POST /api/v2/recipes/search` — direct catalog search with `q` and ANDed
  Lucene `fq` clauses

## Substitution Mechanism
- Load recipe from Neo4j.
- Confirm requested ingredient exists.
- Find candidates from `HAS_SUBSTITUTION` edges first, then FoodOn taxonomy fallback.
- Replace ingredient name, keep original measurements.
- Try structured profiling chain on modified recipe.
- If profiling stack unavailable or too slow, return `modified_recipe_profile.status="profiling_unavailable"` instead of `503`.

## Experimental Adaptation Service
Mounted on the main backend and also runnable as a standalone app.

Run:
```bash
PYTHONPATH=src uvicorn recipe_wrangler.services.adaptation.app:app --reload --port 8101
```

Endpoints:
- `GET /api/v1/recipes/{recipe_id}/adaptations?mode=&region=` with optional `allergens` and `diet` — the stored adaptation (see docs/ADAPTATION.md).
- `POST /api/v1/recipes/{recipe_id}/adapt/enhance` — controlled pipeline (cost).

## Curl examples
```bash
BASE="${BASE:-http://127.0.0.1:8001}"

# -sS keeps output clean but still shows request errors.
curl -sS "$BASE/health"; echo

curl -sS -X GET "$BASE/api/v1/recipes/123"; echo

curl -sS -X POST "$BASE/api/v1/recipes/search" \
  -H "Content-Type: application/json" \
  -d '{"question":"chicken and rice under 30 minutes","exclude_allergens":["peanut"]}'; echo

curl -sS -X POST "$BASE/api/v1/recipes/profile" \
  -H "Content-Type: application/json" \
  -d '{"raw_recipe":"Garlic Butter Shrimp...","region":"IE"}'; echo

curl -sS -X POST "$BASE/api/v1/recipes/url/preview" \
  -H "Content-Type: application/json" \
  -d '{"url":"https://www.bbcgoodfood.com/recipes/easy-pancakes","region":"EU"}'; echo

curl -sS -X POST "$BASE/api/v2/tools/food_safety" \
  -H "Content-Type: application/json" \
  -d '{"query":"How should I store leftover chicken and rice?","ingredients":["chicken","rice"]}'; echo
```

## Who may call what

Caller identity comes from wisefood-api:

- `RECIPEWRANGLER_ASSERTION_SECRET` **set**: only from a valid
  `X-WiseFood-Identity: v1.<payload_b64>.<sig_hex>` header the gateway signs
  with the same secret (`api/assertion.py`; HMAC-SHA256 over
  `"v1." + payload_b64`, payload `{aud: "recipewrangler", exp, member, roles, sub}`
  as compact sorted JSON, base64url without padding; `exp` within now-30 s and
  now+600 s). `X-User-*` headers are ignored. No assertion means anonymous;
  an invalid one is logged and treated as anonymous (writes then answer 401
  with `InvalidIdentityAssertion`).
- **unset**: from `X-User-Sub` / `X-User-Roles` / `X-User-Name`, as before.
  Any pod that can reach the service can set those, so startup logs a warning.

| Who | May |
|---|---|
| anyone, anonymous included (FoodChat's candidate client, CronJobs) | every read: recipe details, search, param search, autocomplete, details, foodchat candidates, `/api/v2/*`, tools, adaptations, simulate, `/profile` (never persisted) |
| `admin`, `expert`, `agent` | also withdrawn recipes (`include_disabled`, `include_inactive`) and `creator` |
| `admin`, `expert` | create, PATCH, disable/enable (single and bulk), disable-by-query, url/preview, url/import, ingest, `/profile` with `persist_trace` **and** an explicit `recipe_id` |
| `admin` | disable-by-query with no filter: also `allow_unfiltered: true` and `confirm: "disable-every-recipe"` |

Anonymous callers get 401 on these, others 403.

## Limits and timeouts (environment)

| Variable | Default | What |
|---|---|---|
| `RW_MAX_BODY_BYTES` | 4194304 | request bodies above this answer 413 |
| `RW_PROFILE_CONCURRENCY` | 4 | `/profile` runs at once, then 429 |
| `RW_PROFILE_RUN_SLOTS` | 4 | structured profiling runs (create, substitute), then 503 |
| `RW_LIVE_PROFILE_WORKERS` / `RW_LIVE_PROFILE_MAX_JOBS` | 2 / 16 | background profiling started by `GET /recipes/{id}?region=` |
| `ADAPT_LIVE_MAX_QUEUED` / `ADAPT_LIVE_MAX_JOBS` / `ADAPT_LIVE_MAX_WAITERS` | 32 / 256 / 16 | live adaptation runs per lane, registry size, requests blocking on a run |
| `RW_REJECT_UNKNOWN_ALLERGENS` | off | adaptation/simulate allergens outside the 15 identifiers: dropped, or 422 when on |
| `RW_MODEL_CALLS_PER_MINUTE_PER_CALLER` / `_ANONYMOUS` / `RW_MODEL_CALLS_PER_MINUTE` / `RW_MODEL_CALLS_PER_DAY` | 30 / 120 / 240 / 20000 | model-call caps (0 = off), then 429 |
| `RW_LLM_TIMEOUT_S` / `RW_LLM_MAX_RETRIES` | 30 / 1 | parser, search extractor, weight and annotation model clients |
| `RW_SEARCH_STREAM_DEADLINE_S` / `RW_SEARCH_STREAM_HEARTBEAT_S` | 45 / 10 | one `/search/stream` from start to end (then `error: timeout`), and the keep-alive comment while it is quiet |
| `NLQ_CACHE_ENABLED` / `NLQ_CACHE_TTL_S` | on / 604800 | the search's cached reading of a question (Redis db 7, `nlq:v2:*`, needs `RECIPE_CACHE_ENABLED`); a hit makes no model call and charges no model budget |
| `NLQ_CACHE_L1_SIZE` / `NLQ_CACHE_L1_TTL_S` | 1024 / 3600 | the same cache inside each pod |
| `ADAPT_JUDGE_TIMEOUT` | 30 | the `use_llm` adaptation judge |
| `NUTRITION_STATEMENT_TIMEOUT_MS` | 60000 | Postgres statement timeout per connection (0 = off) |
| `NUTRITION_POOL_SIZE` / `NUTRITION_MAX_OVERFLOW` / `NUTRITION_POOL_TIMEOUT_S` | 10 / 20 / 10 | Postgres pool |
| `NEO4J_TX_TIMEOUT_SECONDS` / `NEO4J_POOL_ACQUISITION_TIMEOUT_SECONDS` | 60 / 20 | Neo4j |
| `RW_USAGE_COUNT_TIMEOUT_S` | 900 | the `/simulate/foods` usage count (background; the route answers 503 + `Retry-After` until it lands) |
| `RW_URL_FETCH_DEADLINE_S` | 20 | one whole URL fetch, redirects included |
| `RW_ADAPT_ANALYSIS_MAX_BYTES` | 2000000 | the `/adapt` analysis |
| `RW_STARTUP_DDL` | on | create/upgrade the service's tables at startup; off when migrations own them |
| `RW_DISABLE_DOCS` | off | hide `/docs` and `/openapi.json` |
| `HF_HUB_OFFLINE` | (warned when unset) | load the embedding model from the image only |
