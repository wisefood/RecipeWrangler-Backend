"""Load the pFoodReQ recipe KG into a standalone Elasticsearch evaluation index.

    uv run python experiments/paper2/pfoodreq/ingest.py

Records are indexed as released: no profiling, matching or tagging of our own.
The production `recipes` alias is never read for writing or modified.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

from recipe_wrangler.api.config import get_settings
from recipe_wrangler.catalog.es_schema import recipe_index
from recipe_wrangler.utils.http_pool import get_http_session

DATA = Path(__file__).resolve().parents[3] / "data/pfoodreq/PFoodReq-Data"
PREFIX = "recipes_eval_"
INDEX = PREFIX + "pfoodreq"
NUTRIENTS = {
    "calories": "calories",
    "protein": "protein",
    "carbohydrates": "carbohydrates",
    "saturated fat": "saturated_fat",
    "monounsaturated fat": "mono_fat",
    "polyunsaturated fat": "poly_fat",
}


def build_docs(tag_entities: dict) -> list[dict]:
    """One document per recipe, tagged only where pFoodReQ's gold sees it.

    Their generator keys recipes by title within a tag, so when two recipes in a
    tag share a title the later one overwrites the earlier. A recipe therefore
    gets a tag only if it is the last with its title under that tag; a recipe
    that wins no tag is dropped.
    """
    docs: dict[str, dict] = {}
    tags: dict[str, set[str]] = defaultdict(set)
    for tag_uri, entity in tag_entities.items():
        tag = tag_uri.rsplit("/", 1)[1]
        winners = {}
        for dish in entity["neighbors"].get("tagged_dishes", []):
            for uri, graph in dish.items():
                winners[graph["name"][0]] = (uri, graph)
        for title, (uri, graph) in winners.items():
            values = graph["neighbors"]
            ingredients = [
                next(iter(i.values()))["name"][0] for i in values["contains_ingredients"]
            ]
            nutrients = {field: float(values[key][0]) for key, field in NUTRIENTS.items()}
            nutrients["fat"] = (
                nutrients["poly_fat"] + nutrients["mono_fat"] + nutrients["saturated_fat"]
            )
            docs[uri] = {
                "id": uri,
                "recipe_id": uri,
                "title": title,
                "ingredients": [{"name": n} for n in ingredients],
                "ingredient_names": ingredients,
                "ingredient_count": len(ingredients),
                "has_profile": True,  # build_es_query filters on it
                **nutrients,
            }
            tags[uri].add(tag)
    for uri, doc in docs.items():
        doc["foodkg_tags"] = sorted(tags[uri])
    return list(docs.values())


def index_body() -> dict:
    body = recipe_index()
    properties = body["mappings"]["properties"]
    properties["foodkg_tags"] = {"type": "keyword"}
    for field in (*NUTRIENTS.values(), "fat"):
        properties[field] = {"type": "double"}
    body["settings"] = {**body["settings"], "number_of_replicas": 0}
    return body


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", default=INDEX)
    parser.add_argument("--recreate", action="store_true", help="drop the eval index first")
    args = parser.parse_args()
    if not args.index.startswith(PREFIX):
        parser.error(f"index name must start with {PREFIX!r}")

    tag_entities: dict = {}
    with open(DATA / "recipe_kg/recipe_kg.json") as handle:
        for line in handle:
            if line.strip():
                tag_entities.update(json.loads(line))
    docs = build_docs(tag_entities)

    es = get_settings().elastic_url
    http = get_http_session()
    url = f"{es}/{args.index}"
    if args.recreate:
        response = http.delete(url, timeout=60)
        if response.status_code != 404:
            response.raise_for_status()
    http.put(url, json=index_body(), timeout=60).raise_for_status()

    for start in range(0, len(docs), 2000):
        lines = []
        for doc in docs[start : start + 2000]:
            lines.append(json.dumps({"index": {"_id": doc["id"]}}))
            lines.append(json.dumps(doc))
        response = http.post(
            f"{url}/_bulk",
            data=("\n".join(lines) + "\n").encode(),
            headers={"Content-Type": "application/x-ndjson"},
            timeout=120,
        )
        response.raise_for_status()
        if response.json()["errors"]:
            failed = [i for i in response.json()["items"] if "error" in i["index"]]
            raise SystemExit(f"bulk errors, first: {failed[0]}")

    http.post(f"{url}/_refresh", timeout=120).raise_for_status()
    count = http.get(f"{url}/_count", timeout=60).json()["count"]
    print(f"{args.index}: {count} documents (expected {len(docs)})")


if __name__ == "__main__":
    main()
