"""Evaluate food-table label revisions through their original USDA identifiers."""
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'experiments/paper1/matching/foodmapper'))
import run_production_path as runner

RESULTS = Path(__file__).resolve().parent / 'data'
BENCHMARK = runner.ASA.parent
USDA = Path('data/nutrition/composition_tables/usda/raw/FOOD_DES.txt')


def key(text):
    return ' '.join(text.casefold().split())


def fields(label):
    return tuple(re.sub(r'[^a-z0-9/]+', ' ', field).strip() for field in key(label).split(','))


def allowed_revision(source, target):
    """Recognize documented label changes only after record lineage agrees."""
    a, b = fields(source), fields(target)
    if a[0] != b[0]:
        return None
    if a[1:] == ('sugar free',) and b[1:] == ('dietetic',):
        return 'clarified_sugar_claim'
    if (a[0] == 'soup' and 'ready to serve' in a
            and b.count('canned') == 1 and 'canned' not in a):
        compact_a = tuple(x for x in a if x != 'ready to serve')
        compact_b = tuple(x for x in b if x not in {'canned', 'ready to serve'})
        if compact_a == compact_b:
            return 'broth_package_wording'
    if (a[0] == 'beans' and len(a) >= 3 and a[2] == 'mature seeds'
            and b == (a[0], a[1] + ' soup', *a[2:])):
        return 'dry_bean_variety_wording'
    if a[0] == 'cereals ready to eat' and len(a) == 2 and len(b) == 3 and b[2] == 'single brand':
        # The current title identifies the brand of the same single-brand record.
        # Keep every named product word and require one extra leading brand token.
        old = b[1].split()
        new = a[1].split()
        if len(new) == len(old) + 1 and new[1:] == old:
            return 'single_brand_cereal_wording'
    return None


def source_codes():
    codes = defaultdict(set)
    with USDA.open(encoding='latin-1', newline='') as stream:
        for record in csv.reader(stream, delimiter='^', quotechar='~'):
            codes[key(record[2])].add(record[0])
    return codes


def catalogue_by_code():
    targets, _ = runner.load_asa()
    names = defaultdict(set)
    for label in targets:
        names[key(label)].add(label)
    links = defaultdict(set)
    path = BENCHMARK / 'archive/FooDB_Unique_Descriptions.csv'
    with path.open(encoding='utf-8-sig', newline='') as stream:
        for record in csv.DictReader(stream):
            code = record['orig_food_id']
            if record['citation'] == 'USDA' and code.isdecimal() and len(code) <= 5:
                links[code.zfill(5)].update(names[key(record['orig_food_common_name_uncleaned'])])
    return links


def read(path):
    with path.open(newline='') as stream:
        return list(csv.DictReader(stream))


def reviewed_revisions():
    with (RESULTS / 'reviewed-usda-revisions.json').open() as stream:
        entries = json.load(stream)
    reviewed = {}
    for entry in entries:
        code = entry['ndb']
        pair = (key(entry['current_label']), key(entry['archive_label']))
        if code in reviewed or not entry['sources']:
            raise ValueError(f'A unique sourced revision is required for USDA {code}')
        reviewed[code] = pair
    return reviewed


def reviewed_agreement(reviewed, code, source, target):
    return reviewed.get(code) == (key(source), key(target))


def main():
    source_index, catalogue = source_codes(), catalogue_by_code()
    with (RESULTS / 'verified-products.json').open() as stream:
        verified = {key(a): b for record in json.load(stream) for a, b in [record['names']]}
    reviewed = reviewed_revisions()
    counts = Counter()
    for half in (0, 1):
        stem = f'predictions_half{half}_top25_precut_specific'
        baseline = read(RESULTS / 'asa24' / f'{stem}_variants.csv')
        source_checks = read(Path('analysis/paper-1-source-evidence/asa24') / f'{stem}_source.csv')
        for row, check in zip(baseline, source_checks, strict=True):
            source, gold = row['input'], row['gold']
            assert source == check['input']
            current = row['pred_guarded_embedding'] or row['pred']
            if check.get('source_evidence') == 'source_edible_part':
                current = check['pred']
            current = verified.get(key(source), current)
            choice = current
            structural_choice = current
            source_ids = source_index.get(key(source), set())
            if row['exact_label'] != 'True' and len(source_ids) == 1:
                code = next(iter(source_ids))
                options = catalogue.get(code, set())
                if len(options) == 1:
                    candidate = next(iter(options))
                    reason = allowed_revision(source, candidate)
                    if reason:
                        structural_choice = candidate
                    elif reviewed_agreement(reviewed, code, source, candidate):
                        reason = 'reviewed_usda_revision'
                    if reason:
                        choice = candidate
                        if choice != current:
                            print(code, reason, source, '|', current, '=>', choice, '| target', gold)
            counts['before'] += current.casefold() == gold.casefold()
            counts['structural'] += structural_choice.casefold() == gold.casefold()
            counts['after'] += choice.casefold() == gold.casefold()
            counts['changed'] += choice != current
            counts['total'] += 1
    print(dict(counts))


if __name__ == '__main__':
    main()
