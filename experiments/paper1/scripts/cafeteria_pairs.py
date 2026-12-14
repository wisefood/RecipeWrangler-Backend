"""CafeteriaFCD FoodOn XML -> one row per unique (mention, accepted tag set), the 948 FoodOntoRAG evaluates."""
import csv, collections, sys
import xml.etree.ElementTree as ET

# usage: cafeteria_pairs.py [SRC_XML OUT_CSV]; default = CafeteriaFCD
SRC, OUT = sys.argv[1:3] if len(sys.argv) > 2 else ("experiments/paper1/matching/data/raw/cafeteriafcd/CafeteriaFCD_foodon.xml", "experiments/paper1/scripts/data/cafeteria_foodon_pairs.csv")

pairs = collections.Counter()
for a in ET.parse(SRC).getroot().iter("annotation"):
    tags = sorted(t.rsplit("/", 1)[1] for t in a.find("infon").text.split(";"))
    pairs[(a.findtext("text").strip().lower(), tuple(tags))] += 1

with open(OUT, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["mention", "foodon_ids", "other_ids", "n_occurrences"])
    for (m, tags), n in sorted(pairs.items()):
        w.writerow([m, ";".join(t for t in tags if t.startswith("FOODON_")),
                    ";".join(t for t in tags if not t.startswith("FOODON_")), n])
print(len(pairs), "pairs")
