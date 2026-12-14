"""Sustainability factors: reviewed ingredient name -> AGRIBALYSE 3.2 food_key rules (first match wins), kg CO2e/kg, no-preparation scenario (3 Nov release policy).
Note: AGRIBALYSE gives cod, haddock, pollock, whiting and plaice one shared proxy value (12.0), so fish-for-fish differences are indicative.
Fallback only for recipe totals: CONCITO for a few foods AGRIBALYSE lacks, then the role average (estimate). Never a swap source or target."""
import json, re
from collections import Counter
from pathlib import Path

DATA = Path(__file__).resolve().parent / 'data'
KEYS = DATA / 'agribalyse_keys.json'
_REFS = dict(json.loads(KEYS.read_text()))
# Same records, other AGRIBALYSE 3.2 indicators per kg (built by scripts/sustainability/build_agribalyse_indicators.py).
# Units are AGRIBALYSE's own: land use is a soil-quality index (Pt), water is AWARE scarcity (m3 world-eq deprived), not litres.
INDICATOR_NAMES = ('ef_score_mpt', 'land_use_pt', 'water_scarcity_m3_deprived')
INDICATORS = json.loads((DATA / 'agribalyse_indicators.json').read_text())
RULES = [  # (regex on lowercased name, food_key, note)
    (r'chocolate (dairy |cream |milk |custard )+dessert|chocolate custard|chocolate pudding', 'custard dessert chocolate refrigerated', ''),  # 9 Dec: desserts and ice cream before the bare 'chocolate' rule
    (r'(dairy|cream|milk|custard) dessert|custard|cr[eè]me br[uû]l[eé]e', 'custard dessert vanilla refrigerated', ''),
    (r'ice cream cone', 'ice cream cone normal size', ''), (r'ice cream|sundae|gelato', 'ice cream in box', ''),
    (r'^(sea |table |rock |kosher )?salt\b(?![- ]reduced)|^salt,', 'pure sea salt no enrichment', ''),
    (r'black pepper|^pepper, black|white pepper|ground pepper|^pepper$', 'black pepper powder', ''),
    (r'tap water|boiling water|^water\b|water, municipal|cold water|hot water', 'tap water', ''),
    (r'extra virgin olive oil|olive oil|oil, olive', 'olive oil extra virgin', ''),
    (r'sunflower oil|oil, sunflower|high oleic', 'sunflower oil', ''),
    (r'rapeseed oil|oil, rapeseed|canola', 'rapeseed oil', ''),
    (r'vegetable oil|unsaturated oil|cooking oil|^oil$|^oil,', 'combined oil blended vegetable oils', 'approx'),
    (r'sesame oil', 'sesame oil', ''),
    (r'coconut oil', 'virgin coconut oil', ''),
    (r'low[- ]fat spread|light spread|margarine|baking fat|(?<!cheese )spread', 'vegetable fat margarine type 80 fat unsalted', 'approx'),
    (r'(?<!peanut )(?<!nut )butter(?!.*(bean|nut|milk))|butter,', 'butter 82 fat unsalted', ''),
    (r'lard|dripping', 'lard or pork fat', ''),
    (r'egg yolk', 'egg yolk raw', ''), (r'egg white', 'egg white raw', ''),
    (r'\beggs?\b|chicken egg', 'egg raw', ''),
    (r'parsley', 'parsley fresh', ''), (r'(?<!ground )coriander(?!.*(ground|seed|powder))', 'coriander fresh', ''), (r'basil', 'basil fresh', ''),
    (r'thyme', 'thyme fresh', ''), (r'rosemary', 'rosemary fresh', ''), (r'\bdill', 'dill fresh', ''), (r'\bmint', 'mint fresh', ''),
    (r'tarragon', 'tarragon fresh', ''), (r'marjoram', 'marjoram dried', ''), (r'oregano|mixed herbs|bay lea|\bbay\b|\bsage\b', 'provence herbs dried', 'approx'),
    (r'chive|spring onion|scallion', 'chive or spring onion fresh', ''),
    (r'leek(?!.*soup)', 'leek raw', ''),
    (r'red onion|onion|shallot', 'onion raw', ''),
    (r'garlic', 'garlic', ''), (r'ginger', 'ginger raw', ''),
    (r'sweet potato', 'sweet potato raw', ''),
    (r'potato', 'potato peeled raw', ''),
    (r'cherry tomato', 'tomato cherry raw', ''),
    (r'tomato (puree|paste)|tomato purée', 'tomato paste concentrated canned', ''),
    (r'tomato sauce|passata', 'tomato sauce for pizza base', 'approx'),
    (r'tomato|chopped tomatoes', 'tomato raw', ''),
    (r'courgette|zucchini', 'courgette or zucchini pulp and peel raw', ''),
    (r'aubergine|eggplant', 'eggplant raw', ''),
    (r'cucumber', 'cucumber pulp raw', ''), (r'celery', 'celery stalk raw', ''), (r'carrot', 'carrot raw', ''),
    (r'broccoli', 'broccoli raw', ''), (r'cauliflower', 'cauliflower raw', ''), (r'spinach', 'spinach raw', ''),
    (r'kale', 'curly kale raw', ''), (r'lettuce|salad leaves|rocket', 'lettuce raw', ''), (r'cabbage|sauerkraut', 'white cabbage raw', 'approx'),
    (r'beetroot', 'beetroot raw', ''), (r'parsnip', 'parsnip raw', ''), (r'turnip|swede', 'turnip peeled raw', ''),
    (r'pumpkin(?! seed)|squash', 'pumpkin raw', ''), (r'radish', 'radish raw', ''), (r'asparagus', 'asparagus green raw', ''),
    (r'brussels? sprout', 'white cabbage raw', ''),
    (r'(red|green|yellow|orange|bell|sweet)? ?pepper(s)?(, capsicum.*)?$|capsicum|bell pepper|red pepper|green pepper|yellow pepper', 'sweet pepper green yellow or red raw', ''),
    (r'chill?i(?!.*(powder|sauce))', 'chili pepper raw', ''),
    (r'chill?i powder|cayenne|paprika|smoked paprika|mild red pepper', 'paprika', ''),
    (r'cumin', 'cumin seed', ''), (r'cinnamon', 'cinnamon powder', ''), (r'turmeric', 'turmeric powder', ''),
    (r'curry powder|garam masala', 'curry powder', ''), (r'nutmeg', 'nutmeg', ''), (r'ground coriander|coriander seeds?|coriander powder', 'coriander seed', ''),
    (r'sweetcorn|sweet corn', 'sweet corn frozen raw', ''),
    (r'green beans?|french beans?', 'french bean frozen raw', ''), (r'kidney bean', 'red kidney bean dried', ''),
    (r'chick ?peas?|beans, chick', 'chick pea canned drained', ''), (r'lentil', 'lentil dried', ''),
    (r'\bpeas\b|frozen peas', 'garden peas frozen raw', ''), (r'\bbeans?\b|haricot|cannellini|butter bean', 'haricot bean dry', 'approx'),
    (r'lemon juice', 'lemon juice pure juice', ''), (r'lemon (peel|zest)|lime (peel|zest)', 'lemon zest raw', ''),
    (r'lime juice', 'lemon juice pure juice', 'approx'), (r'lemon', 'lemon pulp raw', ''), (r'lime', 'lime pulp raw', ''),
    (r'orange juice', 'orange juice home made', ''), (r'orange', 'orange pulp raw', ''),
    (r'apple', 'apple pulp and peel raw', ''), (r'banana', 'banana pulp raw', ''), (r'strawberr', 'strawberry raw', ''),
    (r'raspberr', 'raspberry raw', ''), (r'blueberr', 'blueberry raw', ''), (r'cherr', 'cherry pitted raw', ''), (r'pear', 'pear pulp and peel raw', ''),
    (r'raisin|sultana', 'raisin', ''), (r'dried apricot', 'apricot pitted dried', ''), (r'apricot', 'apricot pitted raw', ''), (r'avocado', 'avocado pulp raw', ''),
    (r'walnut', 'walnut dried husked', ''), (r'almond', 'almond with peel', ''), (r'cashew', 'cashew nut grilled salted', 'approx'),
    (r'peanut butter', 'peanut butter or peanut paste', ''), (r'tahini', 'tahini sesame paste', ''), (r'pine nut', 'pine nuts', ''),
    (r'pumpkin seed|sunflower seed', 'sunflower seed', 'approx'), (r'sesame', 'sesame seed', ''),
    (r'honey', 'honey', ''), (r'maple syrup', 'syrup maple', ''), (r'brown sugar|light brown|dark brown|muscovado|demerara', 'sugar brown', ''),
    (r'sugar(?![- ]snap)|caster|castor|icing|powdered', 'sugar white', ''), (r'jam|marmalade', 'jam strawberry', 'approx'),
    (r'cocoa', 'cocoa powder without sugar powder instant non rehydrated', ''), (r'chocolate', 'milk chocolate bar', 'approx'),
    (r'baking powder|bicarbonate|raising agent|bread soda|baking soda', 'baking powder or raising agent', ''), (r'gelatin', 'gelatine dried', ''),
    (r'cornflour|corn flour|cornstarch|corn starch', 'maize corn starch', ''),
    (r'self[- ]raising', 'wheat flour self raising', ''), (r'wholemeal flour|whole ?wheat flour|wheat flour, wholemeal', 'wheat flour type 150', ''),
    (r'flour|t500|t55', 'wheat flour type 55 for pastry', ''),
    (r'porridge oats|rolled oats|oats|oat flakes|oatmeal', 'oat raw', ''),
    (r'breadcrumb|bread crumb', 'bread french bread baguette', 'approx'),
    (r'wholemeal bread|wholegrain bread|brown bread|bread, wholemeal|bread, brown|multigrain', 'bran grain bread', 'approx'),
    (r'tortilla|wrap', 'wheat tortilla wrap to be filled', ''), (r'pitta|pita', 'pita bread', ''),
    (r'bread(?! soda)|baguette|ciabatta|toast|bread roll|burger bun', 'bread french bread baguette', 'approx'),
    (r'puff pastry|filo|pastry', 'biscuit puff pastry', 'approx'),
    (r'penne|spaghetti|pasta|macaroni|noodle|lasagne|tagliatelle|fusilli', 'dried pasta raw', ''),
    (r'basmati', 'basmati rice raw', ''), (r'\brice\b(?! vinegar| wine| paper)', 'rice raw', ''), (r'couscous', 'couscous durum wheat semolina pre cooked with steam raw', ''),
    (r'quinoa', 'quinoa raw', ''), (r'bulgur', 'wheat bulgur raw', ''), (r'barley', 'barley whole raw', ''), (r'semolina', 'durum wheat semolina raw', ''),
    (r'semi[- ]skimmed milk|low[- ]fat milk|1[.,]5', 'milk semi skimmed uht', ''), (r'skimmed milk', 'milk skimmed uht', ''),
    (r'coconut milk', 'coconut milk or coconut cream', ''), (r'\bmilk\b|milk,', 'milk whole uht', ''),
    (r'single cream|light cream|cream, single|half[- ]fat (cream|cr[eè]me)|(cream|cr[eè]me)\b.*\bhalf[- ]fat|reduced[- ]fat cream|light sour cream|(low|reduced)[- ]fat cr[eè]me|cr[eè]me fra[iî]che,? (half|low|light|reduced)', 'liquid cream light 15 20 fat uht', ''),
    (r'sour cream|soured cream|cream, sour|cream sour|tejföl', 'liquid cream light 15 20 fat uht', 'approx: soured cream about 20% fat'),
    (r'creme fraiche|crème fraîche|cream', 'liquid cream 30 fat uht', ''),
    (r'greek yog|yoghurt|yogurt', 'yogurt fermented milk or dairy specialty plain', ''),
    (r'cottage|quark|cream cheese|soft cheese|curd', 'fresh cream cheese plain around 3 fat', 'approx'),
    (r'ricotta|queso fresco|fresh cheese|cheese, fresh', 'fresh cream cheese plain creamy around 8 fat', 'approx: fresh cheese'), (r'mozzarella', 'mozzarella cheese from cow s milk', ''), (r'feta', 'feta cheese from ewe s milk', ''), (r'parmesan|grana', 'parmesan cheese from cow s milk', ''),
    (r'cheddar|low-fat cheddar', 'cheddar cheese from cow s milk', ''), (r'emmental|gruy', 'emmental cheese from cow s milk', ''),
    (r'gouda|edam', 'gouda cheese from cow s milk', ''), (r'camembert|brie', 'camembert cheese from cow s milk', ''),
    (r'goats? cheese|cheese,? goat', 'cheese from goat s milk', ''), (r'blue cheese|stilton|gorgonzola', 'blue cheese from cow s milk', ''), (r'cheese', 'cheddar cheese from cow s milk', 'approx: generic cheese'),
    (r"(pig|pork)'?s? liver|liver,? (pig|pork)", 'liver pork raw', ''), (r'chicken liver|liver,? chicken', 'liver chicken raw', ''),
    (r'lambs?\'?s? liver|liver,? lamb', 'liver lamb raw', ''), (r'(calf|calves|veal)\'?s? liver|liver,? (calf|veal)', 'liver calf raw', ''),
    (r'salami', 'salami', ''), (r'anchov(y|ies)', 'common anchovy raw', ''),
    (r'minced beef|beef mince|ground beef', 'beef minced steak 15 fat raw', ''), (r'(?<!tomato )beef(?! tomato)', 'beef round raw', 'approx'), (r'beef tomato|tomato,? beef', 'tomato raw', ''),
    (r'lamb|mutton', 'lamb leg raw', ''), (r'veal', 'veal fillet raw', ''),
    (r'bacon|rasher|lardon', 'bacon back', ''), (r'ham', 'cooked ham choice', ''), (r'sausage', 'sausage meat pure pork raw', ''),
    (r'pork', 'pork loin raw', ''), (r'duck', 'duck meat raw', ''), (r'goose', 'goose meat raw', ''), (r'turkey', 'turkey meat raw', ''),
    (r'chicken breast', 'chicken breast without skin raw', ''), (r'chicken|poultry', 'chicken meat raw', ''),
    (r'salmon', 'salmon raw farmed', ''), (r'tuna', 'tuna raw', ''), (r'\bcod\b', 'cod raw', ''), (r'hake', 'european hake raw', ''), (r'saithe|coley', 'saithe raw', ''), (r'haddock', 'haddock raw', ''),
    (r'pollock|pollack', 'alaska pollock raw', ''), (r'whiting', 'whiting raw', ''), (r'plaice', 'european plaice raw', ''), (r'mackerel', 'mackerel raw', ''),
    (r'herring', 'atlantic herring raw', ''), (r'sardine|pilchard', 'european pilchard or sardine raw', ''), (r'mussel', 'mussel common raw', ''), (r'squid|calamari', 'squid raw', ''), (r'trout', 'trout farmed raw', ''),
    (r'prawn|shrimp', 'shrimp or prawn raw', ''),
    (r'stock cubes?|bouillon (cube|powder|granule)|gravy granules|stock powder|stock pot', 'aromatic stock cube for fish dehydrated', 'approx: stock cube'),
    (r'stock|broth|bouillon', 'tap water', 'approx: liquid stock counted as water (understates, so it cannot create a false gain)'),
    (r'soy sauce', 'soy sauce prepacked', ''), (r'mustard', 'mustard', ''), (r'ketchup', 'ketchup', ''), (r'mayonnaise|mayo', 'mayonnaise 70 fat and more', ''),
    (r'balsamic', 'vinegar balsamic', ''), (r'vinegar', 'vinegar', ''), (r'wine(?! vinegar)', 'sparkling fruit wine', 'approx: no plain wine in the catalogue'),
    (r'hummus', 'hummus', ''), (r'tofu', 'soybean whole grain', 'approx: no tofu record'),
    # 17 Nov gap rules (foods the Living Lab recipes use that had no factor)
    (r'blackberr', 'blackberry raw', ''), (r'cranberr', 'cranberry raw', ''), (r'nectarine', 'nectarine pulp and peel raw', ''),
    (r'bagel', 'bagel', ''), (r'crispbread', 'crispbread extruded and grilled', ''), (r'breadsticks?|grissini', 'grissini or bread stick', ''),
    (r'crackers?', 'salty snacks crackers plain', ''), (r'dandelion', 'dandelion raw', ''), (r'chicory', 'chicory raw', ''),
    (r'horseradish', 'horseradish fresh', ''), (r'cuttle ?fish', 'squid raw', 'approx: cuttlefish as squid'), (r'rabbit', 'rabbit meat raw', ''),
    (r'brownshrimp', 'shrimp or prawn raw', 'approx: brown shrimp'), (r'catfish|pangasius', 'trout farmed raw', 'approx: farmed freshwater fish'),
    (r'cloves?', 'cloves', ''), (r'agave', 'syrup agave', ''), (r'hamburger buns?|burger buns?|buns', 'rolls for hamburger hotdog buns prepacked', ''),
    (r'frankfurters?|hot ?dogs?', 'sausage meat pure pork raw', 'approx: frankfurter as pork sausage'),
    (r'muesli', 'muesli crunchy with fruits and or dried fruits grains not fortified with vitamins and chemical elements', 'approx'),
    (r'mixed nuts?', 'almond with peel', 'approx: mixed nuts as almond'), (r'poppy ?seeds?', 'sesame seed', 'approx'),
    (r'buttermilk', 'milk skimmed uht', 'approx: buttermilk as skimmed milk'), (r'^semi[- ]skimmed$', 'milk semi skimmed uht', ''),
    (r'boiled water|ice[- ]cubes?|^ice$', 'tap water', ''),
    (r'kiwi', 'kiwi fruit pulp and seeds raw', ''), (r'peach(?!.*dried)', 'peach pulp and peel raw', ''), (r'grapes?(?!fruit|seed)', 'grape raw', ''),
    (r'pineapple', 'pineapple pulp raw', ''), (r'chard', 'swiss chard raw', ''), (r'buckwheat flour', 'buckwheat flour', ''), (r'buckwheat', 'buckwheat whole raw', ''),
    (r'sugar[- ]snap|mange ?tout|snow peas?', 'garden peas frozen raw', 'approx: pods as garden peas'),
    # 9 Dec gap rules, ranked by grams across stored recipe lines (names the matcher left without a factor); every key already in the catalogue
    (r'mangos?|mangoes', 'mango pulp raw', ''), (r'rhubarb', 'rhubarb stalk raw', ''), (r'dates?|medjool', 'date pulp and peel dried', ''),
    (r'water ?melon', 'watermelon pulp raw', ''), (r'honeydew', 'melon honeydew pulp raw', ''), (r'plums?(?!.*(tomato|jam))', 'plum raw', ''),
    (r'kiwi ?fruit', 'kiwi fruit pulp and seeds raw', ''), (r'prunes?', 'prune', ''), (r'persimmon', 'persimmon pulp raw', ''), (r'lychee', 'lychee pulp raw', ''),
    (r'broccolini|tenderstem', 'broccoli raw', 'approx: broccolini as broccoli'), (r'bok choy|pak choi|choy sum|chinese cabbage|asian greens', 'chinese cabbage nappa cabbage or bok choy raw', ''),
    (r'silver ?beet', 'swiss chard raw', 'approx: silverbeet is chard'), (r'fennel bulbs?|^fennel$', 'fennel raw', ''), (r'watercress|cress', 'watercress raw', ''),
    (r'kumara', 'sweet potato raw', ''), (r'beets\b', 'beetroot raw', ''),
    (r'(sweet ?)?corn kernels?|whole kernel corn|baby corn|^corn$|corn on the cob|sweet ?corn', 'sweet corn frozen raw', 'approx'), (r'polenta|cornmeal|maize semolina', 'polenta or maize corn semolina pre cooked dried', ''),
    (r'(rump|sirloin|blade|chuck|scotch fillet|porterhouse|t-bone|flank|skirt) steaks?|beef steaks?', 'beef steak or beef steak raw', 'approx: cut-specific beef record where one exists, else generic steak'),
    (r'edamame', 'soybean whole grain', 'approx: edamame as soybean'), (r'desiccated coconut|shredded coconut|coconut flakes', 'coconut kernel dried', ''), (r'^coconut$', 'coconut ripe kernel fresh', ''),
    (r'peanuts?(?! butter| oil)', 'peanut', ''), (r'applesauce|apple sauce', 'apple compote', 'approx'), (r'^(mixed |frozen |stir[- ]fry |steamed |green |salad |assorted )*vegetables?$', 'mixed vegetables frozen raw', 'approx: unspecified vegetables as the frozen mix'),
    (r'^(firm |mild |white |boneless )*fish( fillets?| steaks?)?$|gurnard|sea bass|sea bream|basa', 'cod raw', 'approx: unspecified white fish as cod'),
    (r'soda water|sparkling water|mineral water|tonic water|club soda', 'tap water', 'approx: carbonated water as tap water'),
    (r'mesclun|coleslaw mix|slaw mix', 'mesclun or salads mix of baby leaves', 'approx'), (r'coleslaw', 'coleslaw w sauce prepacked', ''),
    (r'salsa', 'tomato sauce for pizza base', 'approx: salsa as tomato sauce'), (r'fettuccine|fettucine|linguine|tagliatelle|pappardelle|penne|rigatoni|fusilli', 'dried pasta raw', ''),
]
# Priority by what the matched record is: stock first (beef stock is not beef), then animal products, then everything else.
def _priority(rule):
    from recipe_wrangler.services.adaptation.food_roles import role_of
    role = role_of(rule[1])
    return 0 if role == 'stock' or 'stock' in rule[0] else 1 if role in ('red_meat', 'poultry', 'fish') else 2


RULES.sort(key=_priority)  # stable: the original order is kept inside each class
# whole-word matching (plural 's' allowed): 'bread' must not match 'breaded', 'ham' must not match 'hamburger'
COMPILED = [(re.compile(r'(?<![a-z])(?:' + rx + r')(?:e?s|ies)?(?![a-z])'), key, note) for rx, key, note in RULES]


MEAT_FREE = re.compile(r'vegetarian|vegan|meat[- ]?free|meatless|plant[- ]based')
VEGAN = re.compile(r'vegan|plant[- ]based|dairy[- ]free')  # vegetarian is not here: vegetarian cheese and butter are dairy
MEAT_RECORD = re.compile(r'\b(beef|veal|lamb|mutton|pork|bacon|ham|sausages?|salami|chicken|turkey|duck|goose|liver|rabbit|meat|fish|salmon|tuna|cod|hake|haddock|pollock|shrimp|prawn|mussel|squid|anchovy|sardine|trout|mackerel|herring)\b')
DAIRY_EGG_RECORD = re.compile(r'\b(milk|cream|butter|cheese|yogurt|eggs?|custard|mayonnaise|mozzarella|honey|gelatine|lard)\b')
PLANT_RECORD = re.compile(r'plant based|\bsoya?\b|coconut|peanut butter|stock cube')
PLANT_CHEESE = 'plant based cheese without soybean prepacked shredded'


def animal_clash(name, record):
    """True when a meat-free name would get a meat or fish record, or a vegan name a dairy or egg record. Better unscored than wrong."""
    n, r = name.lower().split(' or ')[0], str(record or '').lower()  # 'milk or plant-based alternative' is milk
    if PLANT_RECORD.search(r):
        return False
    return bool((MEAT_FREE.search(n) and MEAT_RECORD.search(r)) or (VEGAN.search(n) and DAIRY_EGG_RECORD.search(r)))


def map_name(name):
    """(food_key, note) for a name, or (None, None). Never an animal record for a meat-free or vegan name."""
    from recipe_wrangler.services.adaptation.food_roles import role_of
    n = name.lower()
    if VEGAN.search(n) and role_of(n) == 'cheese' and not re.search(r'\bsauce\b', n):
        return PLANT_CHEESE, 'approx: plant-based cheese'
    key, note = _map_name(name)
    if not animal_clash(name, key):
        return key, note
    return ('soy drink plain prepacked', 'approx: plant milk as soy drink') if key.startswith('milk ') and not key.startswith('milk chocolate') else (None, None)


def _map_name(name):
    """Liquid-stock rules first (beef stock is not beef); generic catch-alls last; then the first rule (list order, specific first)
    whose food type matches the name's own ("mozzarella, from cow's milk" is cheese, not milk); else the first rule that matches."""
    n = name.lower().strip()
    from recipe_wrangler.services.adaptation.food_roles import role_of
    n = re.sub(r'\b(in|with|fried in|roasted in|cooked in)\s+(\w+\s+)?oil\b|\b(without|no|no added)\s+(added\s+)?sugar\b', ' ', n)  # cooking medium, not the food
    oil = re.search(r'\b([a-z]+) oil\b', n)  # '<plant> oil' is that oil, whatever the plant word would otherwise map to (avocado oil is not avocado)
    if oil and (oil.group(1) + ' oil') in _REFS:
        return oil.group(1) + ' oil', ''
    if re.search(r'\b(turkey|chicken|poultry) (ham|salami|bacon|sausages?)\b|\b(ham|salami|bacon|sausages?),? (turkey|chicken|poultry)\b|poultry sausage', n):
        return 'turkey cooked ham in slices', 'approx: processed poultry product as AGRIBALYSE turkey ham'
    if re.search(r'\by(o|og)h?urt\b', n):  # food_roles reads "yoghurt, skimmed milk" as milk; yogurt names take the yogurt rule
        return 'yogurt fermented milk or dairy specialty plain', ''
    if re.search(r'ketchup', n):
        return 'ketchup', ''
    hits = [(i, key, note) for i, (rx, key, note) in enumerate(COMPILED) if rx.search(n)]
    if not hits:
        return None, None
    stock = [h for h in hits if 'stock' in RULES[h[0]][0] or _key_role(h[1]) == 'stock']
    if stock:
        return stock[0][1], stock[0][2]
    own = 'herb_spice' if SPICE_PEPPER.search(n) else role_of(n)  # food_roles reads "black pepper" as a vegetable
    specific = [h for h in hits if 'generic' not in (h[2] or '') and _key_role(h[1]) == own]
    hits = [h for h in hits if 'generic' not in (h[2] or '')] if specific else hits  # catch-all ('cheese') only without a specific rule of the same type
    best = next((h for h in hits if own and _key_role(h[1]) == own), hits[0])  # within a type, list order: specific rules come first
    return best[1], best[2]


SPICE_PEPPER = re.compile(r'\b(black|white|ground|cayenne|chill?i|mild red|pink) pepper|pepper,? (black|white|ground)|pepper\b.*\bground\b')
_KEY_ROLES = {}


def _key_role(key):
    if key not in _KEY_ROLES:
        from recipe_wrangler.services.adaptation.food_roles import role_of
        _KEY_ROLES[key] = role_of(key)
    return _KEY_ROLES[key]


# Gap fill (8 Dec 2026): names no rule above covers. Consulted only after them, so no factor that already existed changes.
# Marked 'approx' where AGRIBALYSE has no record of that food. Used for recipe totals; never a swap source or target in the adaptation route.
GAP_RULES = [  # (regex, food_key or 'avg:<role>', note); first match wins
    (r'(soda|sparkling|mineral|warm|ice|iced) water|sparkling (soda|mineral) water', 'tap water', ''),
    (r'coconut water', 'coconut water', ''), (r'(desiccated|shredded|flaked)? ?coconut( flakes| flesh)?', 'coconut kernel dried', ''),
    (r'corn chips|tortilla chips|taco shells?', 'corn chips or tortilla chips', ''),
    (r'creamed corn|baby corn|corn kernels|(whole )?kernel corn|corn cobs?|canned corn|hominy|corn', 'sweet corn canned drained', ''),
    (r'cornmeal|corn meal|maize grits|masa harina|polenta', 'polenta or maize corn semolina pre cooked dried', ''),
    (r'broccolini|gai lan', 'broccoli raw', 'approx'),
    (r'bok ?choy|pak ?cho[iy]|choy sum', 'chinese cabbage nappa cabbage or bok choy raw', ''),
    (r'silver ?beet( leaves)?|collards?', 'swiss chard raw', ''), (r'watercress', 'watercress raw', ''), (r'arugula', 'roman rocket raw', ''),
    (r'(cole|kale)?slaw( mix| kit)?', 'white cabbage raw', 'approx: slaw as cabbage'),
    (r'(salad (greens|mix|vegetables|leaves)|(mixed |green |garden |mixed green )salad|mixed leaves|mesclun|salad|crudités)', 'green salad raw without seasoning', 'approx'),
    (r'kumara', 'sweet potato raw', ''), (r'beets', 'beetroot raw', ''), (r'kohlrabi', 'turnip cabbage raw', ''), (r'bean ?sprouts?', 'mung bean sprouted or soy spouts raw', ''),
    (r'bamboo shoots', 'bamboo shoots canned drained', ''), (r'(mixed (frozen )?veg(etable|gie|e)s?|soup vegetables|stir[- ]fry mix|salad or steamed vegetables)', 'mixed vegetables frozen raw', ''),
    (r'edamame', 'soybean whole grain', 'approx: edamame as soybean'),
    (r'rhubarb', 'rhubarb stalk raw', ''), (r'watermelon( cubes| flesh)?', 'watermelon pulp raw', ''), (r'rock ?melon|cantaloupe', 'melon cantaloupe ex cavaillon or charentais melon pulp raw', ''),
    (r'honeydew', 'melon honeydew pulp raw', ''), (r'kiwifruit', 'kiwi fruit pulp and seeds raw', ''), (r'mandarins?|clemengold', 'mandarin pulp raw', ''),
    (r'grapefruits?', 'grapefruit pulp raw', ''), (r'pomegranate( seeds| arils)?', 'pomegranate pulp and pips raw', ''), (r'papaya|paw ?paw', 'papaya pulp raw', ''),
    (r'plantains?', 'plantain banana raw', ''), (r'passionfruit', 'passion fruit pulp and pips raw', ''), (r'gooseberr(y|ies)', 'gooseberry raw', ''),
    (r'blackcurrants?', 'black currant raw', ''), (r'applesauce', 'apple compote', ''), (r'feijoa( flesh)?|boysenberr(y|ies)|tamarillos?', 'avg:fruit', ''),
    (r'fruit salad', 'fruit salad raw', ''),
    (r'peanuts', 'peanut', ''), (r'(ground )?(hazelnuts?|halzenuts?)( meal)?', 'hazelnut', ''), (r'pecans?', 'pecan nut', ''), (r'pistachio( kernels)?s?', 'pistachio nut grilled', ''),
    (r'chestnuts', 'chestnut raw', ''), (r'chia( seeds)?', 'seeds chia dried', ''), (r'(mixed )?seeds|lsa', 'flaxseed', 'approx'), (r'nuts', 'almond with peel', 'approx: nuts as almond'),
    (r'hoki|blue grenadier', 'blue grenadier raw', ''), (r'snapper|tarakihi|terakihi', 'snapper raw', 'approx'), (r'john dory|dory', 'john dory raw', ''), (r'ling', 'ling raw', ''),
    (r'carp', 'carp raw farmed', ''), (r'perch', 'european perch raw', ''), (r'monkfish', 'anglerfish raw', ''),
    (r'tilapia|barramundi', 'nile perch raw', 'approx'), (r'flathead|flounder|walleye', 'avg:fish', ''),
    (r'(seafood|marinara)( marinara)?( mix)?|seafood', 'avg:fish', ''),
    (r'fett?uc+ine|linguine|rigatoni|orecchiette|pappardelle|risoni', 'dried pasta raw', ''), (r'bulgar( wheat)?', 'wheat bulgur raw', ''), (r'sorghum', 'sorghum whole raw', ''),
    (r'english muffins?', 'english muffin prepacked', ''), (r'(wholegrain |wholemeal |grainy |sourdough |dinner )(rolls?|loaf|cob loaf)|sourdough|flatbread|roti', 'bread french bread baguette', 'approx'),
    (r'gammon', 'cooked ham choice', 'approx'), (r'scotch fillet', 'beef rib steak raw', ''), (r'(beef |pork |lean )?(stew|ground) meat|lean ground meat|meat', 'avg:red_meat', ''),
    (r'bocconcini( balls)?', 'mozzarella cheese from cow s milk', ''), (r'halou?mi', 'feta cheese from ewe s milk', 'approx'), (r'mascarpone', 'liquid cream 30 fat uht', 'approx'),
    (r'(vanilla )?(fromage frais|fruche)|quarg', 'fresh cream cheese plain around 3 fat', 'approx'), (r'(vanilla )?custard', 'pastry cream or custard', ''),
    (r'tzatziki', 'yogurt fermented milk or dairy specialty plain', 'approx'),
    (r'cilantro', 'coriander fresh', ''), (r'cr[eè]me fra[iî]che', 'liquid cream 30 fat uht', ''),
    (r'(italian |salad )?dressing|vinaigrette( dressing)?', 'salad dressing prepacked', ''), (r'(green or red )?salsa( sauce)?|enchilada sauce|marinara sauce', 'tomato sauce for pizza base', 'approx'),
    (r'barbecue sauce', 'barbecue sauce prepacked', ''), (r'tamari|hoisin( sauce)?|kecap manis|teriyaki( sauce| marinade)?|worcestershire( sauce)?', 'soy sauce prepacked', 'approx'),
    (r'miso( paste)?', 'miso', ''), (r'golden syrup', 'sugar white', 'approx'), (r'molasses', 'cane molasses', ''), (r'vanilla (extract|essence)', 'vanilla aqueous extract', ''),
]
GAP = [(re.compile(r'(?<![a-z])(?:' + rx + r')(?:e?s)?(?![a-z])'), key, note) for rx, key, note in GAP_RULES]


# Ready products. AGRIBALYSE publishes most of these only with a reheating or baking scenario, so they are outside the no-preparation
# catalogue; the values are copied from AGRIBALYSE 3.2 (Synthese sheet) and are estimates for recipe totals only.
READY_RULES = [  # (regex, kg CO2e/kg, AGRIBALYSE record or stand-in); first match wins
    (r'(cream of )?mushroom soup', 3.69, 'Soup, mushrooms, prepacked'), (r'(cream of )?chicken (noodle )?soup', 0.91, 'Soup, chicken and vermicelli'),
    (r'tomato\b.*\bsoup', 0.43, 'Soup, tomatoes, prepacked'), (r'pumpkin soup', 0.77, 'Soup, pumpkin, prepacked'),
    (r'onion soup', 2.32, 'Soup, onions, prepacked'), (r'minestrone( soup)?', 1.67, 'Soup, minestrone, prepacked'),
    (r'(vegetable |condensed )?soup(?! vegetables)', 0.50, 'Soup, mixed vegetables, prepacked'),
    (r'puff pastry', 3.93, 'Puff pastry, raw'), (r'(strudel|filo|phyllo) (dough|pastry)', 1.90, 'Phyllo or filo dough, raw'),
    (r'(pie crust|short ?crust( pastry)?)', 3.59, 'Short crust pastry, raw'),
    (r'(pizza (dough|base)(es|s)?)', 1.40, 'stand-in: French bread'), (r'sponge fingers|ladyfingers', 2.20, 'Biscuit, sponge fingers or lady fingers'),
    (r'sponge( cake)?', 2.94, 'Soft cake, plain'), (r'fruit cake', 3.28, 'Fruit cake'), (r'(\w+ )?biscuits?', 3.59, 'Biscuit, cookie'),
    (r'marshmallows?', 1.52, 'Candies, marshmallows'), (r'meringues?', 2.05, 'Meringue'),
    (r'(wonton|dumpling) wrappers?', 1.30, 'stand-in: fresh egg pasta'), (r'ravioli|tortellini', 3.62, 'Fresh pasta, stuffed with cheese'),
    (r'falafels?( mix)?', 1.44, 'Falafel, prepacked'), (r'bolognese sauce', 13.20, 'Tomato sauce with meat or Bolognese'),
    (r'(sweet )?chill?i sauce', 1.23, 'stand-in: sweet and sour sauce'), (r'curry paste', 1.07, 'stand-in: curry sauce'),
    (r'harissa( paste)?', 1.36, 'Harissa, prepacked'), (r'white sauce', 2.33, 'Bechamel sauce'), (r'cranberry sauce', 1.63, 'stand-in: cranberry'),
    (r'mirin', 1.33, 'stand-in: cider'), (r'(alcoholic )?cider(?! vinegar)', 1.33, 'Cider'), (r'rum|brandy', 1.26, 'Rum'), (r'beer|stout', 1.35, 'Beer'),
    (r'granola', 2.55, 'Muesli'), (r'cereal', 3.40, 'Breakfast cereals'), (r'okra', 2.03, 'Okra, cooked'),
    (r'(gluten[- ]free )?baking mix', 1.00, 'stand-in: wheat flour'), (r'(hot )?liquid', 0.0, 'stand-in: water'),
    (r'currants', 2.00, 'stand-in: raisin'), (r'lemongrass|fresh herbs|herbs', 1.03, 'stand-in: fresh herb'),
    (r'(diced )?green chil(e|i|li)(e?s)?', 0.71, 'Chili pepper, raw'),
]
READY = [(re.compile(r'(?<![a-z])(?:' + rx + r')(?![a-z])'), cf, record) for rx, cf, record in READY_RULES]


def ready_factor(name):
    n = name.lower()
    return next(((cf, 'estimate', record) for rx, cf, record in READY if rx.search(n) and not animal_clash(n, record)), (None, None, None))


def gap_factor(name):
    """(kg CO2e/kg, source, record) from the gap table, or (None, None, None). Exact records are 'agribalyse', the rest 'estimate'."""
    n = name.lower()
    for rx, key, note in GAP:
        if rx.search(n):
            if animal_clash(n, key):
                break
            if key.startswith('avg:'):
                if MEAT_FREE.search(n):
                    break  # 'meat-free mince' is not the red meat average
                cf = role_averages()[key[4:]]
                return cf, 'estimate', key[4:]
            return _REFS[key], 'estimate' if note else 'agribalyse', key
    return ready_factor(name)


# Generalised fallback for names no rule covers: the average factor of the catalogue's plain records with the same culinary role
# (fruit -> fruit average, vegetable -> vegetable average ...), clearly marked as an estimate.
_ROLE_AVG = None


def role_averages():
    global _ROLE_AVG
    from recipe_wrangler.services.adaptation.food_roles import role_of
    if _ROLE_AVG is None:
        acc = {}
        for key, cf in json.loads(KEYS.read_text()):
            role = role_of(key)
            if role and role not in ('ready_dish', 'baby_food', 'stock') and (role == 'beverage' or key.endswith(' raw') or ' raw ' in key):
                acc.setdefault(role, []).append(cf)
        _ROLE_AVG = {r: sum(v) / len(v) for r, v in acc.items() if len(v) >= 3}
    return _ROLE_AVG


def role_average(name):
    from recipe_wrangler.services.adaptation.food_roles import role_of
    if MEAT_FREE.search(name.lower()):
        return None, None  # a meat role average would invert a vegetarian dish
    _ROLE_AVG = role_averages()
    role = role_of(name)
    return (role, _ROLE_AVG[role]) if role in _ROLE_AVG else (None, None)


# Fallback source: used only when AGRIBALYSE has no record, only to complete the recipe total of small ingredients.
# Never the swapped food or a swap target (different method, see evaluation/sustainability/README.md). Market: GB for Irish, FR otherwise.
CONCITO_CSV = DATA / 'concito-v1.2-public-table.csv'
CONCITO_RULES = [  # (regex on lowercased name, CONCITO product)
    (r'mushroom|champignon|chanterelle|porcini|cep\b', 'Mushroom, raw'), (r'\bwine\b|\bport\b|sherry|marsala|vermouth', 'Wine, red'),
    (r'olives?', 'Olives, green, pickled, canned'), (r'pesto', 'Pesto'), (r'pickle|gherkin', 'Gherkin, pickled'),
    (r'^wheat$|wheat grain|wheat kernels', 'Wheat, kernels, whole/cracked'),
]
# CONCITO's own records for meat-free and vegan foods; only for names that say so. First match wins.
MEAT_FREE_CONCITO = [
    (r'sausage', 'Vegan sausages, soy based'), (r'bacon|rasher|lardon', 'Vegan bacon'), (r'chorizo', 'Vegan chorizo'),
    (r'nugget', 'Vegan nuggets, soy based'), (r'schnitzel', 'Vegan schnitzels, soy based'), (r'meat ?ball', 'Vegan balls, soy based'),
    (r'burger(?! bun)|patty|patties', 'Vegan burgers, soy based'), (r'\bham\b|salami|cold cuts', 'Vegan cold cuts'),
    (r'chicken|turkey', 'Vegan fillet pieces'), (r'mince\b|beef', 'Vegan minced, pea based'),
]
VEGAN_CONCITO = [  # vegetarian mayonnaise, ice cream and butter keep their dairy or egg records
    (r'mayo|vegannaise', 'Vegan mayo'), (r'ice cream', 'Vegan ice cream, oats'),
    (r'(?<!peanut )\bbutter\b', 'Margarine, 70 % fat, table use, soft, vegetable fat'),
]
_CONCITO = None


def concito_factor(name, region):
    global _CONCITO
    if _CONCITO is None:
        import csv
        _CONCITO = {}
        for x in csv.DictReader(open(CONCITO_CSV, encoding='utf-8')):
            _CONCITO[(x['product'], x['market'])] = float(x['total_kg_co2e_per_kg'])
    n = name.lower()
    first = n.split(' or ')[0]
    rules = (VEGAN_CONCITO if VEGAN.search(first) else []) + (MEAT_FREE_CONCITO if MEAT_FREE.search(first) else [])
    for rx, product in rules + CONCITO_RULES:
        if re.search(rx, n):
            return _CONCITO.get((product, 'GB' if str(region).lower() in ('irish', 'ie') else 'FR'))
    return None


COMPOSITE = re.compile(r'\b(dough|cakes?|soups?(?! vegetables)|pies?|stews?(?! meat)|casseroles?|filling|pizza|sandwich\w*|marinade)\b', re.I)


def factor_for(name, weight_g=0.0, region=None):
    """(kg CO2e/kg, source, record) for an ingredient name, or (None, None, None). Source is 'agribalyse', 'concito' or 'estimate'."""
    n = (name or '').strip()
    if not n:
        return None, None, None
    if n.lower() in ('pepper', 'peppers'):  # a bare "pepper": over 10 g it is a bell pepper, otherwise ground black pepper
        key = 'sweet pepper green yellow or red raw' if weight_g > 10 else 'black pepper powder'
        return _REFS[key], 'agribalyse', key
    if COMPOSITE.search(n):
        return ready_factor(n)  # a dough, cake or soup is not its main ingredient
    key = map_name(n)[0]
    if key in _REFS and not (re.search(r'\bsauce\b', n) and _key_role(key) == 'herb_spice'):  # 'paprika sauce' is not the spice
        return _REFS[key], 'agribalyse', key
    cf = concito_factor(n, region)
    if cf is not None:
        return cf, 'concito', n
    cf, source, record = gap_factor(n)
    if cf is not None:
        return cf, source, record
    role, cf = role_average(n)
    return (cf, 'estimate', role) if cf is not None else (None, None, None)
