"""Check the eval index reproduces pFoodReQ gold: apply their rules to indexed recipes. No LLM."""

import json, collections, re
from recipe_wrangler.api.config import get_settings
from recipe_wrangler.utils.http_pool import get_http_session
s=get_settings(); h=get_http_session(); u=s.elastic_url+'/recipes_eval_pfoodreq'
F={'calories':'calories','protein':'protein','carbohydrates':'carbohydrates','saturated fat':'saturated_fat','fat':'fat'}
pool=collections.defaultdict(dict); after=None
while True:
    body={"size":5000,"sort":[{"recipe_id":"asc"}],"_source":True}
    if after: body["search_after"]=after
    hits=h.post(u+'/_search',json=body,timeout=60).json()['hits']['hits']
    if not hits: break
    for x in hits:
        d=x['_source']
        for t in d['foodkg_tags']: pool[t][d['title']]=d
    after=hits[-1]['sort']
nutri=re.compile(r'with desired range|^(low|medium|high) (calories|protein|carbohydrates|fat)$')
def ok(d,q):
    ce=q['persona']['constrained_entities']; have=set(d['ingredient_names'])
    if not {x for x in ce.get('1',[]) if not nutri.search(x)} <= have: return False
    if set(ce.get('2',[])) & have: return False
    for e in q.get('explicit_nutrition',[]):
        lo,hi=e['range']
        if not lo<=d[F[e['nutrition']]]<=hi: return False
    g=q['guideline']
    for item in (g if isinstance(g,list) else [g]):
        for n,v in item.items():
            if n not in F: continue
            a=d[F[n]]; lo,hi=float(v['meal']['lower']),float(v['meal']['upper'])
            if 'unit' not in v:
                b=d[F[v['percentage']]]
                if b==0: continue
                a=100*float(v['multiplier'])*a/b
            if not lo<=a<=hi: return False
    return True
for f in ['090820','150820']:
    c=collections.Counter(); ex=[]
    for line in open(f'data/pfoodreq/PFoodReq-Data/kbqa_data/test_qas_{f}.json'):
        q=json.loads(line); tags=[x.rsplit('/',1)[1] for x in q['topicKey']]; m=q['multi_tag_type']
        merged={}
        for t in tags: merged.update(pool[t])
        if m=='and':
            keep=set.intersection(*(set(pool[t]) for t in tags)); merged={k:v for k,v in merged.items() if k in keep}
        got={t for t,d in merged.items() if ok(d,q)}; gold=set(q['answers'])
        c[(m,'total')]+=1; c[(m,'exact')]+=got==gold
        c['tp']+=len(got&gold); c['fp']+=len(got-gold); c['fn']+=len(gold-got)
        if got!=gold and len(ex)<3: ex.append((q['qId'],m,sorted(gold-got)[:3],sorted(got-gold)[:3],q['qText']))
    print(f,dict(c))
    for e in ex: print(e)
