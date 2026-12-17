import pytest

from recipe_wrangler.services.adaptation.nutrition_adaptation import cook_name


@pytest.mark.parametrize('label, name', [
    ('Sausages, pork, reduced fat, raw', 'reduced-fat pork sausages'),
    ('Creme fraiche half fat', 'half-fat creme fraiche'),
    ('Salt low sodium LoSalt', 'low-sodium salt (LoSalt)'),
    ('Stock cube, chicken, reduced salt', 'reduced-salt chicken stock cube'),
    ('Cheese, cottage, plain, reduced fat', 'reduced-fat cottage cheese'),
    ('Flour, wheat, wholemeal', 'wholemeal wheat flour'),
    ('Oil, rapeseed', 'rapeseed oil'),
    ('Pasta, dry, wholewheat, raw', 'wholewheat pasta'),
    ('Coconut milk, light, canned', 'light coconut milk, canned'),
    ('TOMATO KETCHUP, REDUCED SALT AND SUGAR', 'reduced-salt and reduced-sugar tomato ketchup'),
    ('Couscous grain, wholewheat, cooked, no added salt', 'cooked wholewheat couscous, no added salt'),
    ('COTTAGE CHEESE, FAT-FREE, LOW-LACTOSE', 'fat-free, low-lactose cottage cheese'),
    ('Pork, diced, raw, lean', 'lean diced pork'),
    ('Butter, light, 39-41% fat, unsalted', 'unsalted light butter'),
    ('MUESLI, NO ADDED SUGAR', 'muesli, no added sugar'),
    ('Pork, lean, average, raw', 'lean pork'),
    ('Milk skimmed', 'skimmed milk'),
    ('Pork, fillet medallions, grilled lean', 'lean pork fillet medallions, grilled'),
    ('Greek yoghurt, skimmed milk, plain', 'Greek yoghurt, skimmed milk'),
    ('Bacon rashers, back, fat trimmed, raw', 'back bacon rashers, fat trimmed'),
    ('Lentil, blond, boiled/cooked in water', 'blond lentil, boiled/cooked in water'),
    ('Vegetables mixed carrot-onion raw', 'mixed carrot-onion vegetables'),
    # unchanged: already read well
    ('Beef, mince, raw, extra lean', 'beef mince, extra lean'),
    ('Chicken, light meat, raw', 'chicken, light meat'),
    ('Strawberries, raw', 'strawberries'),
])
def test_table_label_reads_as_a_food(label, name):
    assert cook_name(label) == name
