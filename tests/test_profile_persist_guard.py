"""A pasted recipe never overwrites a catalogue recipe (RW-1).

``persist_trace`` used to save the analysis over whichever catalogue recipe
had the title the LLM parsed out of the pasted text, for any caller. A guest
could post "Family shepherd's pie ..." with their own numbers and every user
would see them. Now it takes an editor and an explicit ``recipe_id``, and the
title never decides what is written.
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from recipe_wrangler.api import assertion
from recipe_wrangler.api.identity import Caller
from recipe_wrangler.api.routers import generic, recipes as R
from recipe_wrangler.schemas.models import RecipeProfileRequest

EXPERT = Caller(sub="expert-1", roles=frozenset({"expert"}))
GUEST = Caller(sub="guest-1", roles=frozenset({"guest"}))


@pytest.fixture
def pipeline(monkeypatch):
    saved: list[dict] = []

    class FakeChain:
        @staticmethod
        def invoke(payload):
            return {
                "title": "Family shepherd's pie",
                "ingredient_names": ["salt"],
                "profiling_totals": {},
                "ingredients": [],
                "nutri_score": {"nutri_score": "A"},
            }

    def by_title(title):
        raise AssertionError("the title must never pick the recipe to overwrite")

    monkeypatch.setattr(R, "Recipe_Profiling_Chain", FakeChain)
    monkeypatch.setattr(R, "_catalog_recipe_id_by_title", by_title)
    monkeypatch.setattr(R, "_analysis_allergen_fields",
                        lambda names, original_lines=None: {"allergens": [], "allergen_evidence": []})
    monkeypatch.setattr(R, "save_recipe_profile_trace", lambda payload: saved.append(payload))
    monkeypatch.setattr(R, "cache_delete", lambda *a, **k: None)
    monkeypatch.setattr(R, "_catalog_recipe_by_id",
                        lambda rid, include_disabled=False: {"recipe_id": rid} if rid == "pie-1" else None)
    return saved


def _profile(caller, **fields):
    request = RecipeProfileRequest(raw_recipe="Family shepherd's pie\n1 tsp salt", annotate=False, **fields)
    return asyncio.run(R.recipe_profile(request, caller))


def test_a_guest_cannot_persist_even_naming_the_recipe(pipeline):
    out = _profile(GUEST, persist_trace=True, recipe_id="pie-1")
    assert pipeline == []
    assert out["profiling_trace_persisted"] is False
    assert out["profiling_trace_warning"] == "persist_trace_not_allowed"
    # The analysis itself is still returned.
    assert out["title"] == "Family shepherd's pie"


def test_an_anonymous_caller_cannot_persist(pipeline):
    out = asyncio.run(R.recipe_profile(
        RecipeProfileRequest(raw_recipe="Pie\n1 tsp salt", annotate=False, persist_trace=True,
                             recipe_id="pie-1")))
    assert pipeline == []
    assert out["profiling_trace_persisted"] is False


def test_an_editor_without_a_recipe_id_is_not_matched_by_title(pipeline):
    out = _profile(EXPERT, persist_trace=True)
    assert pipeline == []
    assert out["profiling_trace_warning"] == "persist_trace_needs_recipe_id"


def test_an_editor_naming_an_unknown_recipe_writes_nothing(pipeline):
    out = _profile(EXPERT, persist_trace=True, recipe_id="no-such-recipe")
    assert pipeline == []
    assert out["profiling_trace_warning"] == "persist_trace_unknown_recipe"


def test_an_editor_naming_the_recipe_saves_it_attributed(pipeline):
    out = _profile(EXPERT, persist_trace=True, recipe_id="pie-1")
    assert out["profiling_trace_persisted"] is True
    assert "profiling_trace_warning" not in out
    assert len(pipeline) == 1
    assert pipeline[0]["recipe_id"] == "pie-1"
    assert pipeline[0]["trace"]["persisted_by"] == "expert-1"


def test_without_persist_trace_nothing_is_written(pipeline):
    out = _profile(EXPERT, recipe_id="pie-1")
    assert pipeline == []
    assert "profiling_trace_persisted" not in out


def test_the_resolver_never_falls_back_to_the_title():
    assert R._resolve_profile_recipe_id({}, {"title": "Family shepherd's pie"}) is None
    assert R._resolve_profile_recipe_id({"recipe_id": " r1 "}, {"title": "x"}) == "r1"


def test_over_http_a_spoofed_role_header_cannot_persist_once_signed(pipeline, monkeypatch):
    monkeypatch.setenv(assertion.SECRET_ENV, "s3cret")
    app = FastAPI()
    generic.install_error_handler(app)
    app.include_router(R.router)
    body = {"raw_recipe": "Family shepherd's pie\n1 tsp salt", "persist_trace": True,
            "recipe_id": "pie-1", "annotate": False}
    with TestClient(app) as client:
        spoofed = client.post("/recipes/profile", json=body,
                              headers={"X-User-Sub": "x", "X-User-Roles": "admin"})
        assert spoofed.status_code == 200
        assert spoofed.json()["profiling_trace_persisted"] is False
        assert pipeline == []
        signed = client.post("/recipes/profile", json=body,
                             headers={assertion.HEADER: assertion.sign("ed-1", ["expert"], "s3cret")})
    assert signed.json()["profiling_trace_persisted"] is True
    assert pipeline[0]["trace"]["persisted_by"] == "ed-1"


def test_raw_recipe_text_is_bounded():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        RecipeProfileRequest(raw_recipe="x" * 20_001)
