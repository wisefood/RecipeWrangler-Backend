"""FoodBench-QA with USDA SR Legacy as the composition table, matcher code unchanged. No model API: the saved
parser answers of fresh500.json are replayed.

SR Legacy is loaded as a table of its own, served through the matcher's "eu" path. Reviewed aliases and reviewed
selections are switched off (they point to European records). Writes one Elasticsearch index (INDEX) and files
under OUT; PostgreSQL is only read.

Usage: usda_table_run.py build [order]                (order: labels rewritten by name_order.natural_food_name)
       usda_table_run.py run ARM [N]
         eu          live European release
         eu_bare     the same without hand-made data (aliases, reviewed selections, reviewed fills)
         usda_off    SR Legacy, no selection by exact source label (usda_on: with it)
         usda_order  usda_off on the rewritten labels
       usda_table_run.py score"""
import copy, json, os, pickle, sys, time
from collections import Counter

os.environ["FBQA_FAKE"] = "1"  # fbqa_run then blanks every hosted key
import fbqa_fresh_run as fresh  # noqa: E402  (sets the offline flags before the pipeline is imported)
from langchain_core.runnables import RunnableLambda  # noqa: E402

import requests  # noqa: E402
from recipe_wrangler.matching import runtime  # noqa: E402
from recipe_wrangler.matching.evaluation.production_catalogue import COLLECTIONS  # noqa: E402
from recipe_wrangler.matching.foodex2 import FoodEx2Catalogue  # noqa: E402
from recipe_wrangler.matching.name_order import natural_food_name  # noqa: E402
from recipe_wrangler.matching.nutrition_policy import SourceNutrientPolicy  # noqa: E402
from recipe_wrangler.repositories import matching_store  # noqa: E402
from recipe_wrangler.repositories.elasticsearch_vectors import elastic_vector_url  # noqa: E402
from recipe_wrangler.tools.nutrition_completeness import native_values  # noqa: E402

p = fresh.p
SR = "data/nutrition/composition_tables/usda/raw"
OUT = "experiments/paper1/results/foodbench_qa/usda"
SAVED = "experiments/paper1/results/foodbench_qa/fresh500.json"
INDEX = "paper1-usda-sr-legacy"
RELEASE = "usda-sr-legacy"
LABELS = {"203": "Protein", "204": "Total lipid (fat)", "205": "Carbohydrate, by difference", "208": "Energy, kcal",
          "269": "Sugars, total", "291": "Fiber, total dietary", "307": "Sodium, Na", "606": "Fatty acids, total saturated"}


def sr_lines(name):
    with open(f"{SR}/{name}.txt", encoding="latin-1") as f:
        for line in f:
            yield [field.strip("~") for field in line.rstrip("\r\n").split("^")]


def live_manifest():
    return matching_store.release(matching_store.deployment()["release_id"])["manifest"]


def build(order=False):
    from sentence_transformers import SentenceTransformer
    import torch
    torch.set_num_threads(4)
    units = {r[0]: r[1] for r in sr_lines("NUTR_DEF")}
    nutrients = {}
    for ndb, number, value, *_ in sr_lines("NUT_DATA"):
        if number in LABELS:
            nutrients.setdefault(ndb, {})[LABELS[number]] = {"value": float(value), "unit": units[number]}
    index, rows_file = (INDEX + "-order4", "rows_order4.pkl") if order else (INDEX, "rows.pkl")
    name = natural_food_name if order else str
    foods = [("usda_sr:" + r[0], name(r[2]), nutrients.get(r[0], {})) for r in sr_lines("FOOD_DES")]
    print("renamed", sum(label != r[2] for (_, label, _), r in zip(foods, sr_lines("FOOD_DES"), strict=True)),
          "shared labels", len(foods) - len({label.casefold() for _, label, _ in foods}), flush=True)
    rows_by_id = {i: {"id": i, "source": "USDA SR Legacy", "food_name": label, "nutrients": n} for i, label, n in foods}

    class Provider:
        def nutrient(self, source, identifier):
            return rows_by_id.get(str(identifier))

    policy = SourceNutrientPolicy(Provider(), runtime.build_annotator(), {}, {},
                                  FoodEx2Catalogue(runtime.asset("foodex")), native_values)
    manifest = live_manifest()
    model = SentenceTransformer(manifest["embedding_model"], revision=manifest["embedding_revision"],
                                device="cpu", local_files_only=True)
    model.encode("warm-up")
    vectors = model.encode([label for _, label, _ in foods], batch_size=64, show_progress_bar=False)
    print("embedded", len(vectors), flush=True)

    rows, bulk = [], []
    for (identifier, label, _), vector in zip(foods, vectors, strict=True):
        candidate = {"id": identifier, "document": label,
                     "metadata": {"eu_id": identifier, "food_name": label, "source": "USDA SR Legacy"}}
        facts = policy.source(COLLECTIONS["eu"], candidate)
        rows.append({"collection": COLLECTIONS["eu"], "candidate_id": identifier, "native_id": identifier,
                     "candidate": candidate, "nutrient_row": rows_by_id[identifier], "source_record": None,
                     "source_profile": None, "annotation": facts})
        bulk += [json.dumps({"index": {"_id": identifier}}), json.dumps({
            "collection": COLLECTIONS["eu"], "source_id": identifier, "document": label,
            "metadata": candidate["metadata"], "embedding": vector.tolist(), "catalogue_release": RELEASE,
            "matching_facets": (facts.get("native_annotation") or facts["text_annotation"])["facets"]})]
    os.makedirs(OUT, exist_ok=True)
    with open(f"{OUT}/{rows_file}", "wb") as f:
        pickle.dump(rows, f)
    print("annotated", len(rows), flush=True)

    base = elastic_vector_url()
    live = requests.get(f"{base}/{manifest['search_index']}", timeout=30)
    live.raise_for_status()
    live = live.json()[manifest["search_index"]]
    settings = {k: v for k, v in live["settings"]["index"].items()
                if k in {"number_of_shards", "number_of_replicas", "analysis", "similarity"}}
    mappings = live["mappings"]  # the two fields below are added by publish_matching_release.py too
    mappings["properties"].update(matching_facets={"type": "flattened"}, catalogue_release={"type": "keyword"})
    requests.put(f"{base}/{index}", json={"settings": settings, "mappings": mappings},
                 timeout=30).raise_for_status()  # fails if the index exists: nothing is overwritten
    for start in range(0, len(bulk), 1000):
        r = requests.post(f"{base}/{index}/_bulk", data="\n".join(bulk[start:start + 1000]) + "\n",
                          headers={"Content-Type": "application/x-ndjson"}, timeout=120)
        r.raise_for_status()
        assert not r.json()["errors"], "bulk indexing failed"
    requests.post(f"{base}/{index}/_refresh", timeout=60).raise_for_status()
    print("indexed", requests.get(f"{base}/{index}/_count", timeout=30).json()["count"], flush=True)


def usda_engine(exact, order=False):
    runtime.REVIEWED_ALIASES, runtime.REVIEWED_SELECTIONS = [], {}
    live = live_manifest()
    index, rows_file = (INDEX + "-order4", "rows_order4.pkl") if order else (INDEX, "rows.pkl")
    manifest = {"aliases": [], "search_index": index, "legacy_index": index,
                "embedding_model": live["embedding_model"], "embedding_revision": live["embedding_revision"]}
    with open(f"{OUT}/{rows_file}", "rb") as f:
        engine = runtime.MatchingEngine(RELEASE, rows=pickle.load(f), manifest=manifest)
    if not exact:
        engine.source_descriptions.clear()
        engine.source_description_rows.clear()
    if order:  # the labels are reworded, so the ingredient name is reworded the same way
        resolve = engine.resolve
        engine.resolve = lambda name, region, original="": resolve(natural_food_name(name), region, original)
    runtime.engine = lambda release_id: engine


def eu_bare_engine():
    """The live release without data that points at specific records; matcher code unchanged."""
    runtime.REVIEWED_ALIASES, runtime.REVIEWED_SELECTIONS, runtime.RECORD_FILLS = [], {}, {}
    release = matching_store.deployment()["release_id"]
    engine = runtime.MatchingEngine(release, rows=matching_store.compositions(release),
                                    manifest={**live_manifest(), "aliases": []})
    runtime.engine = lambda release_id: engine


def replay(raw, lines):
    """The parser's own code on a saved model answer."""
    answer = RunnableLambda(lambda _: p.ParsedIngredientLines(ingredients=copy.deepcopy(raw)))
    saved = type("Saved", (), {"with_structured_output": lambda self, *a, **k: answer})()
    p._parser_llm = lambda *a, **k: (saved, "function_calling")
    return p.parse_ingredient_lines(lines, max_attempts=1)


ARMS = ("eu", "eu_bare", "usda_off", "usda_on", "usda_order")


def run(arm, n=None):
    assert arm in ARMS, arm
    if arm == "eu_bare":
        eu_bare_engine()
    elif arm != "eu":
        os.environ["NUTRITION_MATCHING_RELEASE"] = RELEASE
        usda_engine(exact=arm == "usda_on", order=arm == "usda_order")
    results, start = [], time.time()
    cases = json.load(open(SAVED))[:n]
    for i, saved in enumerate(cases, 1):
        case = {k: saved[k] for k in ("row", "case_id", "gold", "body", "position", "lines", "unparsed")}
        try:
            case["parser"] = fresh.after_parser(case, replay(saved["raw"], case["lines"]), True)
        except Exception as e:  # one recipe must not stop the run
            case["parser"] = {"error": repr(e)}
        results.append(case)
        if i % 50 == 0 or i == len(cases):
            print(arm, i, len(cases), round(time.time() - start), flush=True)
    os.makedirs(OUT, exist_ok=True)
    with open(f"{OUT}/{arm}{'' if n is None else '_smoke'}.json", "w") as f:
        json.dump(results, f)


def score():
    import re
    from fbqa_score import D, FSA, body, light, t1, value
    lights = {}
    for line in open(f"{D}/t2_ingredients_prompts.txt"):
        if line.startswith("[INST]"):
            prompt, answer = line.split("[/INST]")
            lights[body(prompt)] = dict(re.findall(r"(fat|salt|saturates|sugars) - (\w+)", answer))
    for arm in ARMS:
        rows = json.load(open(f"{OUT}/{arm}.json"))
        out = [r["parser"] for r in rows]
        print(f"\n######## {arm}: recipes {len(rows)}, errors {sum('error' in o for o in out)}, "
              f"releases {sorted({o.get('release') for o in out} - {None})}")
        t1(rows, "parser")
        joined = [(r, lights[r["body"]]) for r in rows if r["body"] in lights and len(lights[r["body"]]) == 4]
        for mode in ("strict", "partial"):
            f1s = []
            for n, (_, lo, hi) in FSA.items():
                pairs = [(g[FSA[n][0]], None if (v := value(r, "parser", n, mode)) is None else light(v, lo, hi))
                         for r, g in joined]
                for colour in ("green", "orange", "red"):
                    tp = sum(g == q == colour for g, q in pairs)
                    total = sum(g == colour for g, _ in pairs) + sum(q == colour for _, q in pairs)
                    f1s.append(2 * tp / total if total else 0.0)
            print(f"T2 {mode} macro F1 {sum(f1s) / 12:.2f} on {len(joined)}")
        matched = [m for o in out for m in o.get("matched", [])]
        print(f"lines {len(matched)}, unmatched {sum(m is None for m in matched)}, "
              f"complete recipes {sum(o.get('status') != 'incomplete' and 'pred' in o for o in out)}")
        reasons = Counter(why[1] for o in out for why, m in zip(o.get("why", []), o.get("matched", [])) if m is not None)
        print("match reasons", reasons.most_common())
        if rows and "filled" in out[0]:
            print("lines with reviewed fills", sum(bool(v) for o in out for v in o.get("filled", [])))
        blank = sum(o.get("status") == "incomplete" and all(m is not None for m in o.get("matched", []))
                    and not o.get("unresolved_weight") for o in out)
        print("incomplete with all lines matched and weighed", blank)


if __name__ == "__main__":
    if sys.argv[1] == "build":
        build(order=sys.argv[2:] == ["order"])
    elif sys.argv[1] == "run":
        run(sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else None)
    else:
        score()
