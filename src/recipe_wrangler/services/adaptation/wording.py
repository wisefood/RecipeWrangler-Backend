"""Say the swapped-in foods of an adaptation row as a cook would: 'Sausages, pork, reduced fat, raw' -> 'reduced-fat pork sausages'.

Only the foods the row itself swapped in are renamed, only in the shown text (`adapted`, `benefit`, `serve_with`), and the recipe's own
lines and steps are never touched."""
from __future__ import annotations

import re

from .combined_live import ADJECTIVES
from .nutrition_adaptation import cook_name

TRAILING = re.compile(rf'(.+?),? {ADJECTIVES}(?:,.*)?')
SHOWN = {'adapted', 'benefit', 'serve_with'}
RECORDS = {'from_record', 'to_record', 'record_label', 'matched_label', 'candidate_label', 'source_line'}


def values(node, key):
    """Every value stored under `key`, at any depth."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k == key:
                yield v
            yield from values(v, key)
    elif isinstance(node, list):
        for v in node:
            yield from values(v, key)


def strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, (dict, list)):
        for v in node.values() if isinstance(node, dict) else node:
            yield from strings(v)


def renamer(row, old_name=None):
    """A function rewording one string of this row, or None when there is nothing to rename. `old_name`: the wording function the
    stored text was written with, when it differs from today's."""
    names = {}
    for label in {v for v in values(row, 'candidate_label') if isinstance(v, str)}:
        new = cook_name(label)
        if new != label.lower():
            names[label.lower()] = new
        old = old_name(label) if old_name else new
        if old != new:
            names[old.lower()] = new
            # the combined answers moved a trailing adjective to the front ('flour wheat, wholemeal' -> 'wholemeal flour wheat')
            moved = TRAILING.fullmatch(old)
            variant = f'{moved[2]} {moved[1]}'.lower() if moved else None
            words = iter(re.findall(r'[\w-]+', new.lower()))
            if variant and not all(w in words for w in re.findall(r'[\w-]+', variant)):  # 'brown rice' already reads well inside 'brown basmati rice'
                names[variant] = new
    if not names:
        return None
    pattern = re.compile(r'(?<![\w-])(' + '|'.join(map(re.escape, sorted(names, key=len, reverse=True))) + r')(?![\w-])', re.IGNORECASE)
    # the recipe's own words, longest first
    own = sorted({s for o in values(row, 'original') for s in strings(o) if len(s) > 3}, key=len, reverse=True)
    keep = re.compile('(' + '|'.join(map(re.escape, own)) + ')') if own else None

    def word(match, done):
        name = names[match[1].lower()]
        before = (done + match.string[:match.start()]).rstrip()
        return name[0].upper() + name[1:] if not before or before.endswith(('.', '!', '?')) else name

    def rename(value):
        done = ''
        for n, part in enumerate(keep.split(value) if keep else [value]):
            done += part if n % 2 else pattern.sub(lambda m, before=done: word(m, before), part)  # odd parts are the recipe's own words
        return done

    return rename


def reword(node, rename, changes, shown=False):
    if isinstance(node, str):
        new = rename(node) if shown else node
        if new != node:
            changes.append((node, new))
        return new
    if isinstance(node, list):
        return [reword(v, rename, changes, shown) for v in node]
    if isinstance(node, dict):
        return {k: v if k in RECORDS or k == 'original' else reword(v, rename, changes, shown or k in SHOWN) for k, v in node.items()}
    return node


def readable(row):
    """The row with its swapped foods said plainly."""
    rename = renamer(row)
    return reword(row, rename, []) if rename else row
