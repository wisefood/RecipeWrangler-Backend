from recipe_wrangler.services.adaptation import adaptation_row as ar


def test_failed_restricted_live_run_is_not_scored_not_stored_row(monkeypatch):
    stored = {"status": "adapted", "reason_code": None, "original": {"lines": ["200g cod"]}, "swap": {}}
    monkeypatch.setattr("recipe_wrangler.repositories.recipe_adaptations.get_adaptation", lambda *a: dict(stored))
    monkeypatch.setitem(ar.MODES, "sustainability", (lambda *a: {"status": "failed", "reason_code": "x"}, True, {}))
    row = ar.adaptation_row("r", "sustainability", "IE", allergens=["fish"])
    assert row["status"] == "not_scored" and not row["is_adapted"]


def test_stored_rewrite_answers_a_restricted_request_only_when_it_passes(monkeypatch):
    from recipe_wrangler.repositories import recipe_adaptations as repo
    from recipe_wrangler.services.adaptation import adaptation_row as A
    from recipe_wrangler.services.adaptation import nutrition_adaptation as N
    stored = dict(recipe_id='r', mode='sustainability', region='IE', status='adapted', reason_code=None)
    monkeypatch.setattr(repo, 'get_adaptation', lambda *a: dict(stored))
    monkeypatch.setitem(A.MODES, 'sustainability', (lambda *a: dict(stored, status='no_suggestion', reason_code='live'), True, {}))
    monkeypatch.setattr(N, 'restrict_stored_row', lambda row, *a: dict(row, checked=True))
    assert A._swap_row('r', 'sustainability', 'IE', ('nuts',), None, None)['checked']
    monkeypatch.setattr(N, 'restrict_stored_row', lambda row, *a: dict(row, status='no_suggestion'))
    assert A._swap_row('r', 'sustainability', 'IE', ('nuts',), None, None)['reason_code'] == 'live'


def test_unrestricted_request_reads_the_stored_answer_and_restricted_ones_compute(monkeypatch):
    from recipe_wrangler.repositories import recipe_adaptations as repo
    monkeypatch.setattr(repo, "get_answer", lambda *a: {"status": "no_suggestion", "alternatives": [{"recipe_id": "x"}]})
    monkeypatch.setattr(ar, "compute_adaptation_row", lambda *a: {"status": "computed"})
    assert ar.adaptation_row("r", "nutrition", "ie")["alternatives"] == [{"recipe_id": "x"}]
    for kw in ({"allergens": ["nuts"]}, {"diet": "vegan"}, {"cost": "same"}, {"similar_time": True}):
        assert ar.adaptation_row("r", "nutrition", "IE", **kw)["status"] == "computed"
    monkeypatch.setattr(repo, "get_answer", lambda *a: None)
    assert ar.adaptation_row("r", "nutrition", "IE")["status"] == "computed"
