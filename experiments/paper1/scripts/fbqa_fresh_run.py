"""FoodBench-QA T1/T2 on recipes never used in development: positions 1000 onwards of the seed-20261203 shuffle,
skipping recipes whose ingredient text equals one of positions 0-999. Per recipe: one parser call, then weight tool
and nutrition three ways: "parser" (current code), "parser_nofix" (same model answer, database-name step off) and
"no_parser" (regex split, quantities literal). Resumable; stops before the spend limit.
FBQA_FAKE=1 replaces the model with a stand-in for an offline test.
Usage: fbqa_fresh_run.py OUT.json N"""
import json, os, random, re, sys, urllib.request
from collections import Counter

FAKE = os.getenv("FBQA_FAKE") == "1"
LIMIT_USD = float(os.getenv("FBQA_LIMIT_USD", "2.0"))  # the amount the owner approved
WORST_USD_PER_TOKEN = 0.72e-6  # dearest listed provider for this model on 2026-12-03
if not FAKE:
    os.environ["FBQA_ALLOW_OPENROUTER"] = "1"
os.environ.update(WEIGHT_LLM_SOURCE="openrouter", PARSE_LLM="meta-llama/llama-3.3-70b-instruct",
                  PARSE_LLM_MAX_TOKENS="8192", OPENROUTER_BASE_URL="https://openrouter.ai/api/v1",
                  LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false")
from fbqa_run import (LINE, NUTRIENTS, SPLIT, ingredient_weight_tool_usda, load,  # noqa: E402
                      nutritional_tool_vector, profile)
from langchain_core.callbacks import get_usage_metadata_callback  # noqa: E402
from langchain_core.runnables import RunnableLambda  # noqa: E402
from langchain_core.tracers.context import collect_runs  # noqa: E402
from recipe_wrangler.matching.source_evidence import unique_source_lines  # noqa: E402
from recipe_wrangler.tools import parse_recipe_tool as p  # noqa: E402

if FAKE:
    def _answer(prompt):
        lines = re.findall(r"^\d+\. (.+)$", prompt.to_messages()[-1].content, re.M)
        return p.ParsedIngredientLines(ingredients=[
            {"name": line.split(" ", 2)[-1].split(",")[0], "measurement": " ".join(line.split(" ")[:2]),
             "display": "", "note": ""} for line in lines])

    _fake = type("Fake", (), {"with_structured_output": lambda self, *a, **k: RunnableLambda(_answer)})()
    p._parser_llm = lambda *a, **k: (_fake, "function_calling")

STEP = p.restore_database_name


def key_usage():  # account spend in USD; the key may be shared with other work
    if FAKE:
        return 0.0
    req = urllib.request.Request("https://openrouter.ai/api/v1/key",
                                 headers={"Authorization": "Bearer " + os.environ["OPENROUTER_API_KEY"]})
    return json.load(urllib.request.urlopen(req, timeout=30))["data"]["usage"]


def fresh_cases(n):
    cases = list(load())
    random.Random(20261203).shuffle(cases)
    text = lambda c: " ".join(c["body"].casefold().split())
    seen = {text(c) for c in cases[:1000]}
    picked = []
    for position in range(1000, len(cases)):
        if len(picked) == n:
            break
        if text(cases[position]) not in seen:
            seen.add(text(cases[position]))
            picked.append({**cases[position], "position": position})
    return picked


def after_parser(case, entries, step_on):
    """prepare_entries_for_weights -> salt/pepper split -> weight tool -> nutrition, as the profiling chain does."""
    p.restore_database_name = STEP if step_on else (lambda name, line: None)
    try:
        names, measures, originals = p.prepare_entries_for_weights(entries, case["lines"])
    finally:
        p.restore_database_name = STEP
    names, measures, _, _ = p.split_salt_and_pepper_rows(names, measures, list(names))
    if len(originals) == len(names):
        counts = Counter(originals)
        originals = [line if line and counts[line] == 1 else "" for line in originals]
    else:
        originals = unique_source_lines(names, originals)
    w = ingredient_weight_tool_usda.func(names, measures, return_details=True)
    weights = [float(v or 0.0) for v in w["weights"]]
    out = {"names": names, "measurements": measures, "weights": weights,
           "match_types": [d.get("match_type") for d in w["details"]],
           "unresolved_weight": [n for n, d in zip(names, w["details"]) if d.get("weight_grams") is None]}
    mass = sum(weights)
    if mass <= 0:
        return out
    r = nutritional_tool_vector.func(f"recipe {case['case_id']}", names, weights, measurements=measures,
                                     original_texts=originals, source="eu")
    per100 = lambda t: {k: None if t.get(v) is None else (t[v] * 2.5 / 1000 if k == "salt_g" else t[v]) * 100 / mass
                        for k, v in NUTRIENTS.items()}
    out.update(release=r.get("catalogue_release"), status=r.get("nutrition_status"),
               matched=[d.get("matched_nutritional_ingredient") for d in r["details"]],
               why=[[d.get("match_confidence"), d.get("match_reason")] for d in r["details"]],
               filled=[sorted(d.get("nutrients_filled") or {}) for d in r["details"]],
               ids=[d.get("canonical_food_id") for d in r["details"]],
               kcal_per_100g=[d.get("energy_kcal_per_100g") for d in r["details"]],
               pred=per100({v: r.get(f"total_{v}_eu") for v in NUTRIENTS.values()}),
               partial=per100(r.get("supported_partial_totals") or {}))
    return out


def safely(function, *args):
    try:
        return function(*args)
    except Exception as e:  # one recipe must not stop the run
        return {"error": repr(e)}


def main():
    out, n = sys.argv[1], int(sys.argv[2])
    results = json.load(open(out)) if os.path.exists(out) else []
    done = {r["case_id"] for r in results}
    cases = fresh_cases(n)
    profile({"case_id": "warm-up"}, [LINE.match("1 cup rice, white, raw")], False, False)
    spent0, spent = key_usage(), 0.0
    for i, case in enumerate(cases, 1):
        if case["case_id"] in done:
            continue
        # Stop on whichever is larger: the key total (lags, shared) or our own tokens at the dearest list price.
        worst = WORST_USD_PER_TOKEN * sum(sum(r.get("tokens", {}).values()) for r in results)
        spent = max(key_usage() - spent0, worst)
        if spent >= LIMIT_USD - 0.02:
            print("stopped at spend limit, recipes", len(results), "usd", round(spent, 4), flush=True)
            break
        parts = SPLIT.split(case["body"])
        parsed = [m for m in map(LINE.match, parts) if m]
        rec = {**case, "lines": parts, "unparsed": [x for x in parts if not LINE.match(x)]}
        rec["no_parser"] = safely(profile, case, parsed, True, False)
        with get_usage_metadata_callback() as usage:
            try:
                with collect_runs() as runs:
                    entries = p.parse_ingredient_lines(parts)
                rec["raw"] = runs.traced_runs[-1].outputs["output"].model_dump()["ingredients"]
                rec["parser"] = safely(after_parser, rec, entries, True)
                rec["parser_nofix"] = safely(after_parser, rec, entries, False)
            except Exception as e:
                rec["parser"] = rec["parser_nofix"] = {"error": repr(e)}
        rec["tokens"] = {k: sum(u[k] for u in usage.usage_metadata.values()) for k in ("input_tokens", "output_tokens")}
        results.append(rec)
        json.dump(results, open(out, "w"))
        if i % 20 == 0 or i <= 3 or i == len(cases):
            print(i, len(cases), "usd", round(spent, 4), "worst-case", round(worst, 4), flush=True)
    if not FAKE:
        print("key usage delta USD", round(key_usage() - spent0, 4), flush=True)


if __name__ == "__main__":
    main()
