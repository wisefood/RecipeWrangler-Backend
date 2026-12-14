import re,json,random,time,sys,urllib.request
UA="research-script"
def get(u):
    return urllib.request.urlopen(urllib.request.Request(u,headers={"User-Agent":UA}),timeout=30).read().decode()
sm=open("hf_raw/sitemap.xml").read()
urls=re.findall(r"<loc>([^<]*/recipes/[^<]*)</loc>",sm)
random.seed(2)
used={r["url"] for f in ("hf100.json","hf100b.json") for r in json.load(open(f))}
urls=[u for u in urls if u not in used and not re.search(r"bundle|variety|test|\bgu-|mccain|tonys|slooow",u,re.I)]
random.shuffle(urls)
import os
out=json.load(open('hf1000.json')) if os.path.exists('hf1000.json') else []
done={r['url'] for r in out}
urls=[u for u in urls if u not in done]
n=0
for u in urls:
    if len(out)>=1100 or n>=1300: break
    n+=1
    try:
        h=get(u)
        d=json.loads(re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>',h,re.S).group(1))
        r=d["props"]["pageProps"]["ssrPayload"]["recipe"]
        if re.search(r"g[üϋ]\b|mccain|tony's|slooow|carr's|bundle|\btest\b",r["name"]+" "+" ".join(i["name"] for i in r["ingredients"]),re.I): continue
        y=r["yields"][0]; amt={i["id"]:i for i in y["ingredients"]}
        ings=[{"name":i["name"],"amount":amt[i["id"]]["amount"],"unit":amt[i["id"]]["unit"],
               "allergens":sorted({a["type"] for a in i["allergensNew"] or i["allergens"] or []}),"shipped":i.get("shipped",True)}
              for i in r["ingredients"] if i["id"] in amt]
        out.append({"url":u,"title":r["name"],"headline":r.get("headline"),"ingredients":ings,
                    "allergens":sorted({a["type"] for a in r["allergens"] or []})})
    except Exception as e:
        print("skip",u,repr(e)[:80],flush=True)
    time.sleep(2)
    json.dump(out,open("hf1000.json","w"))
print("done",len(out),"of",n)
