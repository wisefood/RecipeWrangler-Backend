"""Catalog-backed recipe endpoints — the uniform search contract.

Served from the ``recipes`` alias (recipes_v3) through the catalog entity layer,
alongside the ``/api/v1`` routes. Both
run at once so the read flip can be done per-consumer rather than as one
cut-over.

The contract is deliberately identical to wisefood-data-api's ``SearchSchema``
— ``q``, ``fq``, ``fl``, ``sort``, ``facets``, ``limit``, ``offset`` returning
``{results, facets, total, max_result_window}`` — so one client and one UI
search component work against the catalog and the recipe corpus alike.

Unlike ``/api/v1/recipes/search`` there is no LLM in the request path. That
endpoint sends every query to a constraint extractor first, which is why a bare
noun like "pasta" could come back with no constraints at all and match the whole
corpus. Here the caller states what it wants: ``q`` ranks, ``fq`` filters.
"""

from __future__ import annotations

import time

import logging
import re
from functools import lru_cache
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, model_validator

from recipe_wrangler.catalog import sources as S
from recipe_wrangler.catalog.entities import recipe_entity
from recipe_wrangler.api.exceptions import NotFoundError as HTTPNotFound
from recipe_wrangler.catalog.entity import NotFoundError, ValidationError

from recipe_wrangler.api.error_mapping import map_dependency_error
from recipe_wrangler.api.activity import report_search
from recipe_wrangler.api.exceptions import DataError
from recipe_wrangler.api.identity import (
    REDACTED_FIELDS,
    Caller,
    as_caller,
    get_caller,
    redact,
    status_filter,
    visible_to,
)
from recipe_wrangler.schemas.models import MAX_QUESTION_CHARS, MAX_RESULT_WINDOW, bounded_lists

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v2/recipes", tags=["catalog"])


class CatalogSearchRequest(BaseModel):
    """Contract-identical to wisefood-data-api's SearchSchema."""

    q: str | None = Field(None, max_length=MAX_QUESTION_CHARS, description="Free-text query. Ranks; never filters.")
    fq: list[str] = Field(
        default_factory=list,
        description=(
            "Filter queries in Lucene syntax, ANDed together. "
            'e.g. ["course_types:desserts", "food_groups:fruit", "duration:[* TO 30]"]'
        ),
    )
    fl: list[str] = Field(
        default_factory=list, description="Fields to return. Empty returns all."
    )
    sort: list[str] = Field(
        default_factory=list, description='e.g. ["default_nutri_rank:asc", "title.kw:asc"]'
    )
    facets: list[str] = Field(
        default_factory=list,
        description="Keyword fields to facet on. Any mapped keyword field works.",
    )
    facet_limit: int = Field(30, ge=1, le=200)
    limit: int = Field(20, ge=0, le=200)
    offset: int = Field(0, ge=0, le=MAX_RESULT_WINDOW)
    include_inactive: bool = False
    highlight: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _limits(self):
        if self.offset + self.limit > MAX_RESULT_WINDOW:
            raise ValueError(f"offset + limit may not pass the {MAX_RESULT_WINDOW} result window")
        return bounded_lists(self, max_items=50, max_chars=1000)


# --------------------------------------------------------------------------- #
# Which fields a caller may filter, sort, facet and highlight on (RW-11).
#
# `fq` goes into `query_string`, which lets a filter name any field. `creator`
# (a Keycloak subject) is stripped from responses for members, but filtering
# on it still answered: `creator:3f*` with limit 0 returned a count, and one
# character at a time that recovers the author of any user-created recipe.
# The filterable fields are now the index mapping's own (so a new field
# needs no change here) minus the redacted ones for anyone without a console
# role; wildcard field names are refused, and unfielded terms search
# `all_text` rather than every field.
# --------------------------------------------------------------------------- #
_IDENT_CHARS = re.compile(r"[A-Za-z0-9_.*?@\\-]")
_ALWAYS_SORTABLE = frozenset({"_score", "_doc"})


@lru_cache(maxsize=1)
def mapped_fields() -> frozenset[str]:
    from recipe_wrangler.catalog.es_schema import recipe_index

    def walk(props: dict, prefix: str = "") -> list[str]:
        out: list[str] = []
        for name, spec in props.items():
            out.append(prefix + name)
            for sub in (spec.get("fields") or {}):
                out.append(f"{prefix}{name}.{sub}")
            if "properties" in spec:
                out += walk(spec["properties"], prefix + name + ".")
        return out

    return frozenset(walk(recipe_index()["mappings"]["properties"]))


def _visible_fields(caller: Caller) -> frozenset[str]:
    fields = mapped_fields()
    if caller.is_privileged:
        return fields
    hidden = {f for f in fields if f.split(".")[0] in REDACTED_FIELDS}
    return fields - hidden


def lucene_fields(query: str) -> list[str]:
    """Every field a Lucene query string names (``field:``, ``_exists_:field``).

    Quoted phrases, escaped characters and /regex/ literals are skipped, so
    ``source_id:"urn:rcollection:x"`` names only ``source_id``.
    """
    text = str(query or "")
    fields: list[str] = []
    i, n = 0, len(text)
    expect_exists_field = False
    while i < n:
        char = text[i]
        if char == '"' or char == "/":
            end = i + 1
            while end < n and text[end] != char:
                end += 2 if text[end] == "\\" else 1
            i = end + 1
            continue
        if _IDENT_CHARS.match(char):
            start = i
            while i < n and _IDENT_CHARS.match(text[i]):
                i += 2 if text[i] == "\\" else 1
            token = text[start:i].replace("\\", "")
            rest = i
            while rest < n and text[rest] == " ":
                rest += 1
            if expect_exists_field:
                fields.append(token)
                expect_exists_field = False
            elif rest < n and text[rest] == ":":
                if token == "_exists_":
                    expect_exists_field = True
                else:
                    fields.append(token)
                i = rest + 1
            continue
        i += 1
    return fields


def _check_fields(names: list[str], caller: Caller, *, what: str, extra: frozenset[str] = frozenset()) -> None:
    allowed = _visible_fields(caller) | extra
    for name in names:
        if any(ch in name for ch in "*?") or name not in allowed:
            raise DataError(
                detail=f"{what}: {name!r} is not a field you can use here.",
                extra={"title": "UnknownField"},
            )


def _check_request(payload: "CatalogSearchRequest", caller: Caller) -> None:
    for entry in payload.fq:
        _check_fields(lucene_fields(entry), caller, what="fq")
    _check_fields([str(e).partition(":")[0].strip() for e in payload.sort if str(e).strip()],
                  caller, what="sort", extra=_ALWAYS_SORTABLE)
    if not caller.is_privileged:
        for what, names in (("facets", payload.facets), ("highlight", payload.highlight)):
            hidden = [n for n in names if str(n).split(".")[0] in REDACTED_FIELDS]
            if hidden:
                raise DataError(detail=f"{what}: {hidden[0]!r} is not a field you can use here.",
                                extra={"title": "UnknownField"})


def _sort_clauses(sort: list[str]) -> list[dict[str, Any]]:
    """Parse ``field:direction`` into Elasticsearch sort clauses."""
    out: list[dict[str, Any]] = []
    for entry in sort:
        field, _, direction = str(entry).partition(":")
        field = field.strip()
        if not field:
            continue
        direction = (direction or "asc").strip().lower()
        if direction not in {"asc", "desc"}:
            direction = "asc"
        out.append({field: {"order": direction}})
    return out


def _filter_clauses(fq: list[str], caller: Caller | None = None) -> list[dict[str, Any]]:
    """Lucene filter strings to ES clauses.

    ``query_string`` rather than hand-parsed terms so ranges, negation and
    boolean grouping all work without this layer needing to know about them.
    The field names were checked first (`_check_request`); for anyone without
    a console role, unfielded terms search ``all_text`` (not every field) and
    leading wildcards are off.
    """
    restricted = caller is not None and not caller.is_privileged
    options = {"default_field": "all_text", "allow_leading_wildcard": False} if restricted else {}
    return [
        {"query_string": {"query": entry, "default_operator": "AND", **options}}
        for entry in fq
        if str(entry).strip()
    ]


@router.post("/search", summary="Search recipes (catalog contract)")
def catalog_search(
    payload: CatalogSearchRequest, caller: Caller = Depends(get_caller)
) -> dict[str, Any]:
    """Search the catalog index. Returns {results, facets, total, max_result_window}."""
    caller = as_caller(caller)
    _check_request(payload, caller)
    started = time.perf_counter()
    entity = recipe_entity()
    try:
        # Withdrawn recipes are visible to experts only, and `include_inactive`
        # is honoured only for them — otherwise it is a self-service escalation.
        result = entity.search(
            q=payload.q or None,
            filters=_filter_clauses(payload.fq, caller)
            + status_filter(caller, include_inactive=payload.include_inactive),
            limit=payload.limit,
            offset=payload.offset,
            sort=_sort_clauses(payload.sort) or None,
            source_fields=payload.fl or None,
            facets=payload.facets or None,
            facet_limit=payload.facet_limit,
            include_inactive=True,  # scoping is done by status_filter above
            highlight_fields=payload.highlight or None,
        )
    except Exception as exc:  # noqa: BLE001
        raise map_dependency_error("Elasticsearch", exc) from exc
    hits = result.get("results") or []
    report_search(
        surface="catalog",
        raw_query=payload.q or None,
        filters={"fq": payload.fq or [], "sort": payload.sort or []},
        first_pass=len(hits),
        final=len(hits),
        started=started,
        caller=caller,
    )
    return redact(result, caller)


@router.get("/facets", summary="Facetable fields available on the index")
def catalog_facets() -> dict[str, Any]:
    """List every field that can be passed in `facets`.

    Derived from the mapping, so a newly added keyword field becomes facetable
    without a code change.
    """
    entity = recipe_entity()
    try:
        fields = entity.es.facet_fields(entity.alias)
    except Exception as exc:  # noqa: BLE001
        raise map_dependency_error("Elasticsearch", exc) from exc
    return {"index": entity.alias, "count": len(fields), "fields": fields}


@router.get("/browse", summary="Browse by category")
def catalog_browse(
    course_type: str | None = Query(None, max_length=100, description="e.g. desserts, main-dish, soup"),
    cuisine: str | None = Query(None, max_length=100),
    source: str | None = Query(None, max_length=100),
    q: str | None = Query(None, max_length=MAX_QUESTION_CHARS),
    limit: int = Query(24, ge=1, le=200),
    offset: int = Query(0, ge=0, le=MAX_RESULT_WINDOW),
    caller: Caller = Depends(get_caller),
) -> dict[str, Any]:
    """The query behind Browse-by-Category.

    Filter values are canonicalized on the way in, so a caller asking for
    ``dessert`` and an index holding ``desserts`` still agree.
    """
    started = time.perf_counter()
    entity = recipe_entity()
    try:
        result = entity.browse(
            course_type=course_type,
            cuisine=cuisine,
            source=source,
            q=q,
            limit=limit,
            offset=offset,
        )
        hits = result.get("results") or []
        report_search(
            surface="browse",
            raw_query=q or None,
            filters={
                key: value
                for key, value in (
                    ("course_type", course_type),
                    ("cuisine", cuisine),
                    ("source", source),
                )
                if value
            },
            first_pass=len(hits),
            final=len(hits),
            started=started,
            caller=caller,
        )
        return redact(result, caller)
    except ValidationError as exc:
        raise map_dependency_error("catalog browse", exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise map_dependency_error("Elasticsearch", exc) from exc


@router.get("/vocabulary", summary="Controlled vocabularies for filtering")
def catalog_vocabulary() -> dict[str, Any]:
    """The closed value sets the UI should offer, rather than free text."""
    from recipe_wrangler.catalog import vocabularies as V

    return {
        "classification_version": V.CLASSIFICATION_VERSION,
        "course_types": list(S.COURSE_TYPES),
        "sources": [
            {"slug": s.slug, "name": s.display_name, "curated": s.curated}
            for s in S.active_sources()
        ],
        **{
            facet: {
                "values": list(spec["values"]),
                "method": spec["method"],
                "authoritative": spec["authoritative"],
            }
            for facet, spec in V.FACETS.items()
        },
    }


@router.get("/{recipe_id}", summary="Get one recipe from the catalog index")
def catalog_get(
    recipe_id: str, caller: Caller = Depends(get_caller)
) -> dict[str, Any]:
    entity = recipe_entity()
    try:
        document = entity.get_or_raise(recipe_id)
    except NotFoundError:
        # A genuine 404, not a dependency failure. Routing this through
        # map_dependency_error returned 503, which tells a client the service
        # is broken when the recipe simply does not exist.
        raise HTTPNotFound(detail=f"recipe {recipe_id} not found") from None
    except Exception as exc:  # noqa: BLE001
        raise map_dependency_error("Elasticsearch", exc) from exc

    if not visible_to(document, caller):
        # Indistinguishable from absent: confirming that a withdrawn recipe
        # exists is itself a disclosure.
        raise HTTPNotFound(detail=f"recipe {recipe_id} not found")
    return redact(document, caller)


@router.get('/{recipe_id}/nutrition-matches', summary='Versioned nutrition matches and ingredient facets')
def catalog_nutrition_matches(recipe_id: str,
    source: Literal['eu','irish','hungarian','slovenian']='eu',
    caller: Caller=Depends(get_caller)) -> dict[str,Any]:
    # Apply the same recipe visibility policy; the match data itself comes
    # from PostgreSQL and never requires a Neo4j traversal.
    catalog_get(recipe_id,caller)
    from recipe_wrangler.repositories.matching_store import active_profile,latest_profile
    try:
        selected=active_profile(recipe_id,source)
        row=selected or latest_profile(recipe_id,source)
    except Exception as exc:
        raise map_dependency_error('PostgreSQL',exc) from exc
    if row is None:raise HTTPNotFound(detail='No versioned nutrition matching run exists for this recipe and source')
    return {'recipe_id':recipe_id,'nutrition_source':source,'active':selected is not None,**row}
