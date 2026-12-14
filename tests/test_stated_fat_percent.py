import pytest

from recipe_wrangler.matching.source_suitability import fat_percent_record


def rows(*labels):
    return [{"candidate_id": str(i), "annotation": {"label": label, "values_per_100g": {}}}
            for i, label in enumerate(labels)]


@pytest.mark.parametrize(("name", "current", "labels", "expected"), [
    ("1% fat milk", "Milk whole fat", ["Goat milk, 1% fat", "Milk, 1% fat, UHT, fortified", "Milk, 1% fat"], "Milk, 1% fat"),
    ("2% greek yogurt", "Yogurt, whole milk, greek", ["Yogurt, Greek, 2% fat"], "Yogurt, Greek, 2% fat"),
    ("5% beef mince", "Beef, mince, raw", ["Beef, mince, 5% fat", "Pork, mince, 5% fat"], "Beef, mince, 5% fat"),
    ("2% milk", "Milk, 2% fat", ["Milk, 2% fat, UHT"], None),  # already right
    ("2% milk", "Milk", ["Milk, 1% fat", "Cottage cheese, 2% milkfat", "Milk powder, 2% fat"], None),
    ("70% dark chocolate", "Chocolate, dark", ["Chocolate, dark"], None),
    ("50% less fat cheese", "Cheese", ["Cheese, 50% fat"], None),
    ("2% milk", "CURD MILK, PLAIN, 2% FAT", ["Milk, 2% fat"], "Milk, 2% fat"),
    ("1% milk", "Milk, low sodium, fluid", ["fluid milk, 1% fat, without added vitamin A"], "fluid milk, 1% fat, without added vitamin A"),
    ("2% milk", "Milk", ["Milk, semi-skimmed, 1,2 % fat"], None),
    ("milk, fluid, 1% fat", "fluid milk, 1% fat", ["lowfat milk, fluid, 1% milkfat"], None),
    ("milk", "Milk", ["Milk, 1% fat"], None),
])
def test_stated_fat_percent(name, current, labels, expected):
    found = fat_percent_record(name, current, rows(*labels))
    assert (found and found["annotation"]["label"]) == expected
