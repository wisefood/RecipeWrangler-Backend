"""Run our natural-language recipe search on pFoodReQ questions.

    uv run python experiments/paper2/pfoodreq/run.py --n 50

Configurations, all against the `recipes_eval_pfoodreq` index:

- oracle:   the dataset's structured constraints, no LLM.
- asis:     our production extractor and ES query builder.
- extended: asis plus a second LLM call for numeric nutrient limits, which
            production search cannot express.
- fixed:    one call to the evaluation-only extractor in fixed_extractor.py.

`--sample dev` is the 50 questions whose failures motivated `fixed`;
`--sample fresh` is a disjoint set used to check it generalises, and
`--sample fresh2` a third set, untouched by any later prompt change.

Adapters (all configurations): the recipe tag comes from the question's
`topicKey`, every hit is returned, and filters the benchmark records hold no
data for (diet, cuisine, claims, ...) are not applied.
"""

from __future__ import annotations

import argparse
import dataclasses
import functools
import hashlib
import json
import os
import random
import re
import signal
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()
os.environ["ELASTIC_INDEX"] = "recipes_eval_pfoodreq"

from langchain_core.callbacks import BaseCallbackHandler  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from fixed_extractor import FixedOutput, NutrientLimit, fixed_extractor, human_prompt  # noqa: E402

from recipe_wrangler.api.config import get_settings  # noqa: E402
from recipe_wrangler.tools.es_recipe_search import (  # noqa: E402
    RecipeSearchConstraints,
    _ingredient_clause,
    _ingredients_is_nested,
    build_es_query,
)
from recipe_wrangler.tools.recipe_search_constraints import (  # noqa: E402
    RecipeConstraintExtractor,
    resolve_ingredient_allergen_conflicts,
)
from recipe_wrangler.utils.http_pool import get_http_session  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
QAS = ROOT / "data/pfoodreq/PFoodReq-Data/kbqa_data"
FIELDS = {
    "calories": "calories",
    "protein": "protein",
    "carbohydrates": "carbohydrates",
    "fat": "fat",
    "saturated fat": "saturated_fat",
}
KCAL_PER_GRAM = {"protein": 4, "carbohydrates": 4, "fat": 9, "saturated fat": 9}
# pFoodReQ's meaning of "low/medium/high" (data_config.LIMIT_NUTRIENT_VALUES).
LEVELS = {
    "protein": {"low": (0, 15.33), "medium": (15.33, 18.67), "high": (18.67, 10000)},
    "carbohydrates": {"low": (0, 45), "medium": (45, 60), "high": (60, 10000)},
    "fat": {"low": (0, 14.67), "medium": (14.67, 25.67), "high": (25.67, 10000)},
}
NUTRIENT_PHRASE = re.compile(
    r"with desired range|^(low|medium|high) (calories|protein|carbohydrates|fat)$"
)
# Wall-clock limit per question and config; the slowest healthy call took 50 s.
DEADLINE_SECONDS = 120


class Deadline(BaseException):
    """BaseException so the LLM client's own retry handlers do not swallow it."""


def with_deadline(fn, seconds: int = DEADLINE_SECONDS):
    # Signals work only in the main thread; workers rely on the request timeout.
    if threading.current_thread() is not threading.main_thread():
        return fn()

    def expire(*_):
        raise Deadline

    signal.signal(signal.SIGALRM, expire)
    signal.alarm(seconds)
    try:
        return fn()
    finally:
        signal.alarm(0)


# Per HTTP request; production builds its client with no timeout at all.
REQUEST_TIMEOUT_SECONDS = 60
MAX_PRICE = (0.06, 0.36)  # USD per million input and output tokens


def add_request_timeout(extractor, seconds: float = REQUEST_TIMEOUT_SECONDS) -> None:
    """Rebuild the OpenRouter client: a timeout set after construction is ignored."""
    old = extractor.llm
    if not hasattr(old, "openai_api_base"):  # groq source: deadline only
        return
    extractor.llm = type(old)(
        model=old.model_name,
        temperature=old.temperature,
        base_url=old.openai_api_base,
        api_key=old.openai_api_key,
        max_retries=1,
        timeout=seconds,
        # Only providers that honour the schema, and never above this price.
        extra_body={
            "provider": {
                "require_parameters": True,
                "max_price": {"prompt": MAX_PRICE[0], "completion": MAX_PRICE[1]},
            }
        },
    )


class NutrientLimits(BaseModel):
    limits: list[NutrientLimit] = Field(default_factory=list)


LIMITS_PROMPT = (
    "Extract every nutrient requirement stated in this recipe search question. "
    "Do not add requirements that are not stated. Ingredient names such as "
    "'low-fat cheese' are not nutrient requirements.\n\nQuestion: "
)


class Usage(BaseCallbackHandler):
    """Run totals, plus per-thread counts so each question gets its own."""

    def __init__(self) -> None:
        self.input_tokens = self.output_tokens = 0
        self.local = threading.local()
        self.lock = threading.Lock()

    def on_llm_end(self, response, **kwargs) -> None:
        calls, read, written = self.snapshot()
        calls += 1
        for batch in response.generations:
            for generation in batch:
                used = getattr(generation.message, "usage_metadata", None) or {}
                read += used.get("input_tokens", 0)
                written += used.get("output_tokens", 0)
                with self.lock:
                    self.input_tokens += used.get("input_tokens", 0)
                    self.output_tokens += used.get("output_tokens", 0)
        self.local.counts = calls, read, written

    def snapshot(self) -> tuple[int, int, int]:
        return getattr(self.local, "counts", (0, 0, 0))


def nutrient_filter(nutrient: str, low: float, high: float, percent: bool) -> dict | None:
    field = FIELDS.get(nutrient)
    if field is None:  # sugar: the benchmark records have none, as in their gold
        return None
    if not percent:
        return {"range": {field: {"gte": low, "lte": high}}}
    if nutrient not in KCAL_PER_GRAM:
        return None
    return {
        "script": {
            "script": {
                "source": (
                    "double c = doc['calories'].value; if (c == 0) return true; "
                    "double p = 100 * params.m * doc[params.f].value / c; "
                    "return p >= params.lo && p <= params.hi;"
                ),
                "params": {"f": field, "m": KCAL_PER_GRAM[nutrient], "lo": low, "hi": high},
            }
        }
    }


def exact_clause(name: str) -> dict:
    return {"term": {"ingredient_names": {"value": name, "case_insensitive": True}}}


@functools.cache
def is_known_ingredient(name: str) -> bool:
    response = get_http_session().post(
        f"{get_settings().elastic_url}/{get_settings().elastic_index}/_count",
        json={"query": exact_clause(name)},
        timeout=60,
    )
    response.raise_for_status()
    return response.json()["count"] > 0


def linked_clause(name: str) -> dict:
    """A name the catalogue has means that ingredient only; others match as a phrase."""
    if is_known_ingredient(name):
        return exact_clause(name)
    return _ingredient_clause(name, nested=_ingredients_is_nested(get_settings().elastic_index))


def search(
    question: dict,
    constraints: RecipeSearchConstraints,
    extra: list[dict],
    link: bool = True,
) -> list[str]:
    """Production query body, plus the tag filter, returning every hit's title.

    With `link`, ingredient filters use `linked_clause` instead of production's
    phrase match.
    """
    include, exclude = [], []
    if link:
        include, exclude = constraints.include_ingredients, constraints.exclude_ingredients
        constraints = dataclasses.replace(constraints, include_ingredients=[], exclude_ingredients=[])
    body = build_es_query(constraints)
    tags = [uri.rsplit("/", 1)[1] for uri in question["topicKey"]]
    filters = body["query"]["bool"]["filter"]
    if question["multi_tag_type"] == "and":
        filters.extend({"term": {"foodkg_tags": t}} for t in tags)
    else:
        filters.append({"terms": {"foodkg_tags": tags}})
    filters.extend(extra)
    filters.extend(linked_clause(x.strip()) for x in include or [])
    body["query"]["bool"].setdefault("must_not", []).extend(
        linked_clause(x.strip()) for x in exclude or []
    )
    body.update({"from": 0, "size": 10000, "_source": ["title"]})
    body.pop("aggs", None)
    response = get_http_session().post(
        f"{get_settings().elastic_url}/{get_settings().elastic_index}/_search",
        json=body,
        timeout=60,
    )
    response.raise_for_status()
    hits = response.json()["hits"]
    assert hits["total"]["value"] <= 10000, "predictions truncated"
    return list(dict.fromkeys(h["_source"]["title"] for h in hits["hits"]))


def oracle(question: dict) -> list[str]:
    entities = question["persona"]["constrained_entities"]
    extra = []
    for item in question.get("explicit_nutrition", []):
        extra.append(nutrient_filter(item["nutrition"], *item["range"], False))
    guideline = question["guideline"]
    for entry in guideline if isinstance(guideline, list) else [guideline]:
        for nutrient, rule in entry.items():
            extra.append(
                nutrient_filter(
                    nutrient,
                    float(rule["meal"]["lower"]),
                    float(rule["meal"]["upper"]),
                    "unit" not in rule,
                )
            )
    constraints = RecipeSearchConstraints(
        include_ingredients=[
            x for x in entities.get("1", []) if not NUTRIENT_PHRASE.search(x)
        ],
        exclude_ingredients=entities.get("2", []),
    )
    return search(question, constraints, [f for f in extra if f])


def asis_constraints(text: str, extracted: dict) -> RecipeSearchConstraints:
    title_only = extracted.get("search_intent") == "title"
    requested, allergens = resolve_ingredient_allergen_conflicts(
        question=text,
        requested_ingredients=extracted.get("preferred_ingredients") or [],
        inferred_allergens=extracted.get("allergens") or [],
        explicit_allergens=[],
    )
    return RecipeSearchConstraints(
        include_ingredients=[] if title_only else requested,
        # No allergen assessment in the benchmark records: exclude by name.
        exclude_ingredients=[]
        if title_only
        else list(
            dict.fromkeys([*(extracted.get("excluded_ingredients") or []), *allergens])
        ),
        title_keywords=[] if title_only else extracted.get("title_keywords") or [],
        title_query=extracted.get("title_query"),
        rank_query=text,
    )


def limit_filters(limits: list[NutrientLimit]) -> list[dict]:
    filters = []
    for limit in limits:
        if limit.level and limit.min is None and limit.max is None:
            bounds = LEVELS.get(limit.nutrient, {}).get(limit.level)
            if bounds is None:
                continue
            built = nutrient_filter(limit.nutrient, *bounds, False)
        elif limit.min is not None or limit.max is not None:
            built = nutrient_filter(
                limit.nutrient,
                limit.min if limit.min is not None else 0,
                limit.max if limit.max is not None else 100000,
                limit.percent_of_calories,
            )
        else:
            continue
        if built:
            filters.append(built)
    return filters


def normalize(title: str) -> str:  # their normalize_answer
    return " ".join(re.sub(r"\b(a|an|the)\b", " ", title.lower()).split())


def score(gold: list[str], predicted: list[str]) -> dict[str, float]:
    """pFoodReQ's definitions: calc_f1 per question and ml_metrics.apk(k=10)."""
    gold_n = [normalize(x) for x in gold]
    pred_n = [normalize(x) for x in predicted]
    if not pred_n:
        recall, precision, f1 = 0.0, 1.0, 0.0  # their convention
    else:
        precision = sum(p in set(gold_n) for p in pred_n) / len(pred_n)
        recall = sum(g in set(pred_n) for g in gold_n) / len(gold_n)
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    hits, total = 0, 0.0
    top = predicted[:10]
    for i, title in enumerate(top):
        if title in gold and title not in top[:i]:
            hits += 1
            total += hits / (i + 1)
    return {"precision": precision, "recall": recall, "f1": f1, "map": total / min(len(gold), 10)}


def sample_questions(n: int, sample: str) -> list[dict]:
    """`test`: the main test set. Others: from the older release, absent from it."""
    if sample == "test":
        with open(QAS / "test_qas_150820.json") as handle:
            return [json.loads(line) for line in handle][:n]
    held_out = {
        json.loads(line)["qText"] for line in open(QAS / "test_qas_150820.json")
    }
    pool = [json.loads(line) for line in open(QAS / "test_qas_090820.json")]
    pool = [q for q in pool if q["qText"] not in held_out]
    dev = random.Random(0).sample(pool, 50)
    if sample == "dev":
        return dev[:n]
    seen = {q["qId"] for q in dev}
    rest = [q for q in pool if q["qId"] not in seen]
    if sample == "fresh":
        return random.Random(1).sample(rest, n)
    seen |= {q["qId"] for q in random.Random(1).sample(rest, 50)}
    rest = [q for q in pool if q["qId"] not in seen]
    if sample == "fresh2":
        return random.Random(2).sample(rest, n)
    seen |= {q["qId"] for q in random.Random(2).sample(rest, 50)}
    return random.Random(3).sample([q for q in pool if q["qId"] not in seen], n)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--n", type=int, default=50)
    parser.add_argument("--sample", choices=("dev", "fresh", "fresh2", "fresh3", "test"), default="dev")
    parser.add_argument("--model", help="override the production search model")
    parser.add_argument("--configs", default="oracle,asis,extended,fixed")
    parser.add_argument("--max-usd", type=float, help="stop here, priced at MAX_PRICE")
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()
    names = args.configs.split(",")
    suffix = f"_{args.model.rsplit('/', 1)[-1]}" if args.model else ""
    out = Path(__file__).parent / f"results/{args.sample}_{args.n}_{'-'.join(names)}{suffix}"
    if "fixed" in names:  # saved answers are reused only for the same prompt and schema
        version = human_prompt() + json.dumps(FixedOutput.model_json_schema(), sort_keys=True)
        out = out.with_name(f"{out.name}_{hashlib.sha256(version.encode()).hexdigest()[:8]}")
    if {"fixed", "oracle"} & set(names):
        out = out.with_name(f"{out.name}_linked")
    out.mkdir(parents=True, exist_ok=True)

    settings = get_settings()
    usage = Usage()
    llm_args = {
        "model": args.model or settings.search_main_model,
        "temperature": settings.search_temperature,
        "source": settings.search_llm_source,
    }
    production = RecipeConstraintExtractor(**llm_args)
    add_request_timeout(production)
    production.llm.callbacks = [usage]
    production._build_chains()
    limits_chain = production.llm.with_structured_output(
        NutrientLimits, method="function_calling"
    )
    fixed = fixed_extractor(**llm_args)
    add_request_timeout(fixed)
    fixed.llm.callbacks = [usage]
    fixed.bind(fixed.llm)

    def no_fallback(*_):
        # The fallback uses the production prompt, which would be scored as `fixed`.
        raise RuntimeError("structured output failed")

    fixed._extract_constraints_with_json_text = no_fallback
    fixed._is_unsupported_response_format_error = lambda exc: False

    def extract(extractor, text: str) -> dict:
        return extractor.run_extract_constraints(text)["query_constraints"]

    def run_config(name: str, question: dict) -> tuple[list[str], dict]:
        text = question["qText"]
        if name == "oracle":
            return oracle(question), {}
        extracted = extract(fixed if name == "fixed" else production, text)
        constraints = asis_constraints(text, extracted)
        if name == "fixed":
            limits = [NutrientLimit(**x) for x in extracted.get("nutrient_limits") or []]
        elif name == "extended":
            limits = limits_chain.invoke(LIMITS_PROMPT + text).limits
            extracted["nutrient_limits"] = [x.model_dump() for x in limits]
        else:
            limits = []
        # asis and extended measure production search, phrase matching included.
        return search(question, constraints, limit_filters(limits), link=name == "fixed"), {
            k: v for k, v in extracted.items() if v
        }

    def evaluate(question: dict) -> dict:
        row = {
            "qId": question["qId"],
            "question": question["qText"],
            "gold": question["answers"],
            "configs": {},
        }
        for name in names:
            for attempt in range(3):
                before, start = usage.snapshot(), time.perf_counter()
                try:
                    predicted, extracted = with_deadline(
                        lambda: run_config(name, question)
                    )
                    break
                except (Exception, Deadline) as exc:  # one bad question must not end the run
                    error = f"{name}: {type(exc).__name__}: {exc}"[:300]
            else:
                row["error"] = error
                print(question["qId"], error, flush=True)
                return row
            used = [x - y for x, y in zip(usage.snapshot(), before)]
            row["configs"][name] = {
                "predicted": predicted,
                "extracted": extracted,
                **score(question["answers"], predicted),
                "seconds": time.perf_counter() - start,
                "retries": attempt,
                "llm_calls": used[0],
                "input_tokens": used[1],
                "output_tokens": used[2],
            }
        return row

    # Resume: keep finished questions, redo failed ones.
    path = out / "predictions.jsonl"
    rows = []
    if path.exists():
        with open(path) as handle:
            rows = [r for r in map(json.loads, handle) if "error" not in r]
    done = {r["qId"] for r in rows}
    questions = sample_questions(args.n, args.sample)
    todo = [q for q in questions if q["qId"] not in done]
    print(f"{len(done)} already done, {len(todo)} to run", flush=True)
    with open(path, "w") as handle:
        handle.writelines(json.dumps(r) + "\n" for r in rows)
        handle.flush()
        pool = ThreadPoolExecutor(args.workers)
        # One worker runs inline, so the wall-clock deadline still applies.
        if args.workers == 1:
            results = map(evaluate, todo)
        else:
            results = (f.result() for f in as_completed([pool.submit(evaluate, q) for q in todo]))
        for count, row in enumerate(results, 1):
            handle.write(json.dumps(row) + "\n")
            handle.flush()
            if "error" not in row:
                rows.append(row)
            spent = (MAX_PRICE[0] * usage.input_tokens + MAX_PRICE[1] * usage.output_tokens) / 1e6
            if count % 100 == 0:
                print(f"{count}/{len(todo)}, at most {spent:.3f} USD", flush=True)
            if args.max_usd and spent >= args.max_usd:
                print(f"stopping: cost cap reached ({spent:.3f} USD)")
                break
        pool.shutdown(cancel_futures=True)

    summary = {"questions": len(rows), "errors": len(questions) - len(rows), "model": llm_args["model"]}
    for name in names:
        values = [r["configs"][name] for r in rows]
        summary[name] = {
            key: statistics.mean(v[key] for v in values)
            for key in ("precision", "recall", "f1", "map", "seconds", "llm_calls", "input_tokens", "output_tokens")
        }
        summary[name]["median_seconds"] = statistics.median(v["seconds"] for v in values)
        summary[name]["retries"] = sum(v.get("retries", 0) for v in values)
        summary[name]["empty_results"] = sum(not v["predicted"] for v in values)
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
