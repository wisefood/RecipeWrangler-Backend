#!/usr/bin/env python3
"""Extract FoodOn synonyms and obsolete class ids from the OWL file.

Writes the ``foodon_synonyms`` entry that import_pipeline_static_data.py loads.
"""

import json
import xml.etree.ElementTree as ET
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
OWL = REPO_ROOT / "data/retired/foodon/raw/foodon.owl"
OUT = REPO_ROOT / "data/nutrition/matching/vocabularies/foodon_synonyms.json"
NS = "{http://www.geneontology.org/formats/oboInOwl#}"
SYNONYM_TAGS = {NS + t for t in ("hasExactSynonym", "hasBroadSynonym")}
# Narrow and related add almost nothing and map "crumbs" to a particle-size class.
# "cob" names a fish in FoodOn; in recipes it is a bread roll.
# The rest name one species or a meat where recipe wording is broader.
BLOCKED = {"cob", "white fish", "spanish onion", "black cherries", "black cherry", "amaranth", "red beans",
           "red bean", "steak", "steaks", "burger", "burgers"}
ABOUT = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}about"
CLASS = "{http://www.w3.org/2002/07/owl#}Class"
DEPRECATED = "{http://www.w3.org/2002/07/owl#}deprecated"


def main() -> None:
    synonyms, obsolete = {}, []
    for _, el in ET.iterparse(OWL, events=("end",)):
        if el.tag != CLASS:
            continue
        class_id = (el.get(ABOUT) or "").rsplit("/", 1)[-1]
        if class_id.startswith("FOODON_"):
            if (el.findtext(DEPRECATED) or "").strip() == "true":
                obsolete.append(class_id)
            else:
                found = sorted({c.text.strip() for c in el if c.tag in SYNONYM_TAGS
                                and c.text and c.text.strip() and not c.text.startswith("http")
                                and c.text.strip().casefold() not in BLOCKED})
                if found:
                    synonyms[class_id] = found
        el.clear()
    OUT.write_text(json.dumps({"synonyms": synonyms, "obsolete": sorted(obsolete)}), encoding="utf-8")
    print(f"{len(synonyms)} classes with synonyms, {len(obsolete)} obsolete -> {OUT}")


if __name__ == "__main__":
    main()
