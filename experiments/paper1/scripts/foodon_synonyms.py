"""FoodOn synonyms from our owl snapshot (release 2025-12-30): {FOODON_id: {type: [text]}}. Eval-only; no store is written."""
import xml.etree.ElementTree as ET
from collections import defaultdict

OWL = "data/retired/foodon/raw/foodon.owl"
RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}about"
OWL_CLASS = "{http://www.w3.org/2002/07/owl#}Class"
OBO = "{http://www.geneontology.org/formats/oboInOwl#}"
TYPES = ("hasExactSynonym", "hasRelatedSynonym", "hasNarrowSynonym", "hasBroadSynonym")


def load():
    out = defaultdict(lambda: defaultdict(list))
    for _, el in ET.iterparse(OWL, events=("end",)):
        if el.tag != OWL_CLASS:
            continue
        cid = (el.get(RDF) or "").rsplit("/", 1)[-1]
        if cid.startswith("FOODON_"):
            for t in TYPES:
                for s in el.findall(OBO + t):
                    if s.text and s.text.strip() and not s.text.startswith("http"):
                        out[cid][t].append(s.text.strip())
        el.clear()
    return out


if __name__ == "__main__":
    d = load()
    print(len(d), "classes with synonyms;", {t: sum(len(v[t]) for v in d.values()) for t in TYPES})
    print(dict(d["FOODON_00001"]) if "FOODON_00001" in d else {k: dict(v) for k, v in list(d.items())[:1]})


SYN_TAGS = {OBO + t for t in TYPES + ("hasSynonym",)} | {"{http://purl.obolibrary.org/obo/}IAO_0000118"}
RDFS_LABEL = "{http://www.w3.org/2000/01/rdf-schema#}label"


def load_all():
    """{id: (label, [every synonym-like annotation])} for every class in the owl, all namespaces."""
    out = {}
    for _, el in ET.iterparse(OWL, events=("end",)):
        if el.tag != OWL_CLASS:
            continue
        cid = (el.get(RDF) or "").rsplit("/", 1)[-1]
        lab = next((c.text.strip() for c in el if c.tag == RDFS_LABEL and c.text), None)
        syn = [c.text.strip() for c in el if c.tag in SYN_TAGS and c.text and c.text.strip() and not c.text.startswith("http")]
        if cid and (lab or syn):
            out[cid] = (lab, syn)
        el.clear()
    return out
