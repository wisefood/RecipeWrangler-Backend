"""What kind of dish a recipe is: title words first, else its course tag."""
import re

TITLE_TYPES = [  # first match wins; whole words, lower case
    ('drink', ('smoothie', 'juice', 'milkshake', 'lemonade', 'cocktail', 'tea ')),
    ('soup', ('soup', 'broth', 'chowder', 'bisque')),
    ('main', ('pasta', 'pizza', 'curry', 'stew', 'casserole', 'risotto', 'stir-fry', 'stir fry', 'noodle', 'lasagne', 'meatball', 'meat loaf', 'fish cake', 'fishcake', 'goulash', 'tagine', 'stuffed', 'chicken', 'beef', 'pork', 'lamb', 'turkey', 'salmon', 'cod', 'tuna', 'prawn', 'fish', 'sausage', 'bacon')),
    ('sweet', ('banana bread', 'bananabread', 'banana-bread', 'cake', 'cookie', 'biscuit', 'brownie', 'dessert', 'pudding', 'crumble', 'tart ', 'sweet ', 'jam', 'chutney', 'ice cream', 'sorbet', 'truffle', 'pancake', 'waffle', 'cobbler', 'fudge', 'bars', 'balls')),
    ('sandwich', ('sandwich', 'wrap', 'burger', 'pitta', 'pita ', 'toastie', 'sub ', 'bagel', 'quesadilla', 'taco', 'burrito', 'fajita')),
    ('bread', ('bread', 'scone', 'bun', 'roll', 'flatbread', 'crispbread', 'cracker', 'oatcake', 'muffin', 'focaccia', 'bagel', 'loaf', 'chapati', 'naan', 'toast')),
    ('dip_sauce', ('dip', 'hummus', 'guacamole', 'salsa', 'sauce', 'spread', 'dressing', 'pesto', 'bolognese', 'gravy', 'relish', 'tapenade', 'vinaigrette')),
    ('breakfast', ('porridge', 'overnight', 'granola', 'muesli', 'oatmeal', 'breakfast', 'omelette', 'frittata', 'yogurt', 'yoghurt', 'cereal')),
    ('salad', ('salad', 'slaw', 'coleslaw')),
    ('main', ('pasta', 'pizza', 'curry', 'stew', 'casserole', 'risotto', 'stir-fry', 'stir fry', 'noodle', 'pie', 'bake', 'roast', 'chilli', 'lasagne', 'meatball', 'meat loaf', 'fish cake', 'fishcake', 'kebab', 'steak', 'chicken', 'beef', 'pork', 'lamb', 'cod', 'salmon', 'tagine', 'dumpling', 'goulash', 'stuffed', 'rice', 'couscous', 'bean')),
]
TAG_TYPES = {'desserts': 'sweet', 'dessert': 'sweet', 'breakfast': 'breakfast', 'type:breakfast': 'breakfast', 'snacks': 'snack', 'type:snack': 'snack', 'beverages': 'drink',
             'side': 'side', 'side dish': 'side', 'soup': 'soup', 'main-dish': 'main', 'main-meals': 'main', 'main course': 'main', 'type:lunch': 'main', 'type:dinner': 'main'}
COMPATIBLE = {frozenset({'salad', 'side'})}


def dish_type(title, tags):
    t = (title or '').lower()
    for kind, words in TITLE_TYPES:
        if any(re.search(rf'\b{re.escape(w.strip())}(e?s)?\b', t) for w in words):
            return kind
    return next((TAG_TYPES[x] for x in sorted(tags or ()) if x in TAG_TYPES), 'unknown')


def same_type(a, b):
    return a == b != 'unknown' or frozenset({a, b}) in COMPATIBLE
