from recipe_wrangler.utils.food_ontology import CLASSIFICATION_VERSION

from recipe_wrangler.repositories.neo4j_recipes import (
    detect_allergen_evidence_from_names,
    detect_allergens_from_names,
    infer_diet_tags,
)


def test_detects_missing_eu_allergen_groups() -> None:
    ingredients = [
        "celeriac mash",
        "Dijon mustard",
        "sodium metabisulphite",
        "lupini beans",
        "steamed mussels",
    ]

    assert detect_allergens_from_names(ingredients) == [
        "celery",
        "lupin",
        "molluscs",
        "mustard",
        "sulphites",
    ]


def test_satay_ingredients_trigger_peanut() -> None:
    # Satay/sate sauce is peanut-based but recipes routinely name the dish
    # without ever listing "peanut", which let a nut-allergy profile through.
    assert "peanut" in detect_allergens_from_names(["satay sauce"])
    assert "peanut" in detect_allergens_from_names(["sate paste"])
    assert "peanut" in detect_allergens_from_names(["saté sauce"])


def test_satay_keywords_do_not_overmatch() -> None:
    for benign in ["satsuma", "desiccated coconut", "tomato paste"]:
        assert "peanut" not in detect_allergens_from_names([benign]), benign


def test_compound_sauces_and_pastes_trigger_their_hidden_allergens() -> None:
    cases = {
        "mole sauce": "peanut",
        "mole paste": "peanut",
        "romesco sauce": "tree_nut",
        "hazelnut praline": "tree_nut",
        "worcestershire sauce": "fish",
        "worcester sauce": "fish",
        "caesar dressing": "fish",
    }
    for ingredient, allergen in cases.items():
        evidence = detect_allergen_evidence_from_names([ingredient])
        presence = 'contains'  # owner 28 Nov: compound/umbrella products are definite, not possible
        assert any(row['allergen'] == allergen and row['presence'] == presence for row in evidence), ingredient


def test_compound_keywords_keep_word_boundaries() -> None:
    for benign in ["mole poblano pepper", "romanesco", "Caesarea"]:
        assert detect_allergens_from_names([benign]) == [], benign


def test_unpersisted_analysis_evidence_preserves_ingredient_pairing() -> None:
    evidence = detect_allergen_evidence_from_names(
        ["Caesar dressing", "fresh tomatoes"]
    )
    assert evidence == [
        {
            "allergen": "fish",
            "ingredient": "Caesar dressing",
            "ingredient_id": "",
            "declaration_id": "",
            "presence": "contains",
            "evidence_status": "inferred",
            "sources": ["keyword"],
            "foodon_ids": [],
            "keyword_matches": ["caesar dressing"],
            "classification_version": CLASSIFICATION_VERSION,
        }
    ]


def test_molluscs_are_not_classified_as_crustaceans() -> None:
    assert detect_allergens_from_names(["scallops", "oysters"]) == ["molluscs"]
    assert detect_allergens_from_names(["shrimp", "crab"]) == [
        "crustacean_shellfish"
    ]


def test_pescatarian_safety_is_not_inferred_from_allergens() -> None:
    # Seafood is allowed for pescatarians; meat/poultry composition determines
    # this tag, not the presence or absence of a fish-family allergen.
    assert "pescatarian_safe" not in infer_diet_tags(set())
    assert "pescatarian_safe" not in infer_diet_tags({"molluscs"})


def test_plant_dairy_alternatives_do_not_trigger_milk() -> None:
    ingredients = [
        "coconut milk",
        "reduced-fat coconut milk",
        "soy milk",
        "oat cream",
        "almond yogurt",
        "peanut butter",
        "butter beans",
        "butternut squash",
        "vegan parmesan cheese",
        "cream substitute",
    ]
    assert "milk" not in detect_allergens_from_names(ingredients)


def test_genuine_dairy_still_triggers_milk() -> None:
    ingredients = [
        "whole milk",
        "cheddar cheese",
        "unsalted butter",
        "double cream",
        "Greek yogurt",
    ]
    assert "milk" in detect_allergens_from_names(ingredients)


def test_gluten_free_flours_and_tamari_are_not_flagged() -> None:
    ingredients = [
        "gluten-free flour",
        "buckwheat flour",
        "rice flour",
        "tapioca flour",
        "potato flour",
        "almond flour",
        "coconut flour",
        "besan flour",
        "tamari soy sauce",
        "fresh ginger",
        "white wine vinegar",
    ]
    allergens = detect_allergens_from_names(ingredients)
    assert "gluten" not in allergens
    assert "wheat" not in allergens


def test_genuine_gluten_sources_still_trigger() -> None:
    ingredients = [
        "wheat flour",
        "rye bread",
        "barley",
        "spelt flour",
        "ordinary pasta",
    ]
    allergens = detect_allergens_from_names(ingredients)
    assert "gluten" in allergens
    assert "wheat" in allergens


def test_lossy_gluten_free_canonical_names_are_not_flagged() -> None:
    ingredients = [
        "gluten baking flour",
        "gluten self raising flour",
        "gluten soy sauce",
        "gluten bread",
        "gluten pasta",
        "rice noodle",
        "pulse pasta",
    ]
    allergens = detect_allergens_from_names(ingredients)
    assert "gluten" not in allergens
    assert "wheat" not in allergens


def test_allergen_keywords_use_word_boundaries() -> None:
    ingredients = ["eggplant", "butternut squash", "butter beans"]
    allergens = detect_allergens_from_names(ingredients)
    assert "egg" not in allergens
    assert "milk" not in allergens


# Known failures from the 3 November 2026 tagging-evaluation hard cases
# (analysis/tagging-eval-2026-11-03/hard_cases.json, category known_failure).
import pytest


@pytest.mark.parametrize("line, allergens", [
    ("500g hoki fillets, cut in chunks", {"fish"}),
    ("4 x 175g (6oz) hake fillets from sustainable sources", {"fish"}),
    ("250g wholemeal penne", {"wheat", "gluten"}),
    ("250g penne", {"wheat", "gluten"}),
    ("225g pre-made plain sponge cake", {"wheat", "gluten", "egg"}),
    ("200g low-fat vanilla yoghurt", {"milk"}),
    ("2 squid tubes, thinly sliced", {"molluscs"}),
    ("800g large calamari hoods", {"molluscs"}),
])
def test_known_failure_lines_are_detected(line: str, allergens: set[str]) -> None:
    assert allergens <= set(detect_allergens_from_names([line]))


@pytest.mark.parametrize("line, allergen", [
    ("900g butternut squash", "tree_nut"),
    ("1/4 teaspoon ground nutmeg", "tree_nut"),
    ("1 cup shredded coconut", "tree_nut"),
    ("2 tablespoons cornflour", "gluten"),
    ("150g gluten-free penne", "gluten"),
    ("250g gluten-free pasta such as spaghetti", "wheat"),
    ("200g rice noodles", "gluten"),
    ("250 g buckwheat flour", "gluten"),
    ("1 cup lingonberries", "fish"),
    ("4 potato dumplings", "fish"),
    ("½ cup oat milk", "milk"),
    ("vegan basil pesto", "milk"),
])
def test_known_failure_rules_do_not_overmatch(line: str, allergen: str) -> None:
    assert allergen not in detect_allergens_from_names([line])


def test_helloFresh_gaps_hard_italian_cheese_dukkah_burger_sauce_jus_paste() -> None:
    def got(name):
        return {r["allergen"]: r["presence"] for r in detect_allergen_evidence_from_names([name])}

    assert got("40 g Grated Hard Italian Style Cheese")["egg"] == "contains"
    assert got("Grana Padano")["egg"] == "contains"
    dukkah = got("2 Dukkah Mix")
    assert dukkah["tree_nut"] == dukkah["sesame"] == "contains" and dukkah["peanut"] == "possible"
    assert got("45 g Burger Sauce")["mustard"] == "contains"
    assert got("22 g Red Wine Jus Paste")["celery"] == "contains"


def test_mayonnaise_balsamic_crispy_onions_gaps() -> None:
    def got(name):
        return {r["allergen"]: r["presence"] for r in detect_allergen_evidence_from_names([name])}

    assert got("2 tbsp Mayonnaise")["mustard"] == "contains"
    assert got("Balsamic Glaze")["sulphites"] == "contains"
    crispy = got("Crispy Onions")
    assert crispy["gluten"] == crispy["wheat"] == "contains"


def test_sauce_and_bread_gaps_from_hellofresh_second_pass() -> None:
    def got(name):
        return {r["allergen"]: r["presence"] for r in detect_allergen_evidence_from_names([name])}

    assert got("Ciabatta")["wheat"] == "contains"
    assert got("Greek Style Flatbreads")["gluten"] == "contains"
    assert got("Worcester Sauce")["gluten"] == "contains"
    assert got("Teriyaki Sauce")["soy"] == "contains"
    assert got("Ketjap Manis")["soy"] == "contains"


def test_third_pass_fish_bakery_hoisin_granola_gaps() -> None:
    def got(name):
        return {r["allergen"]: r["presence"] for r in detect_allergen_evidence_from_names([name])}

    assert got("Basa Fillets")["fish"] == "contains"
    naan = got("Plain Naans")
    assert naan["wheat"] == naan["gluten"] == naan["milk"] == "contains"
    brioche = got("Brioche Bun")
    assert brioche["egg"] == brioche["milk"] == brioche["wheat"] == "contains"
    assert got("Seeded Roll")["gluten"] == "contains"
    assert got("Vegetable Gyozas")["wheat"] == "contains"
    assert got("Hoisin Sauce")["soy"] == "contains"
    assert got("Granola")["gluten"] == "contains"


def test_fourth_pass_plain_products_and_uk_sausages() -> None:
    def got(name):
        return {r["allergen"]: r["presence"] for r in detect_allergen_evidence_from_names([name])}

    assert got("Pappardelle")["gluten"] == "contains"
    pancakes = got("Pancakes")
    assert pancakes["egg"] == pancakes["milk"] == pancakes["wheat"] == "contains"
    assert got("Vegetable Spring Rolls")["wheat"] == "contains"
    assert got("Caramel Panna Cotta")["milk"] == "contains"
    ranch = got("Ranch Dressing")
    assert ranch["egg"] == ranch["milk"] == "contains"
    assert got("Gochujang Paste")["soy"] == "contains"
    assert got("Bulgogi Sauce")["soy"] == "contains"
    assert got("White Chocolate Chips")["soy"] == "contains"
    sausage = got("British Cumberland Sausages")
    assert sausage["sulphites"] == sausage["wheat"] == sausage["gluten"] == "contains"
