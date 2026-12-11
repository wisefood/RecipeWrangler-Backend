import csv,json,collections,statistics as st,sys
S=sys.argv[1]
reg=json.load(open(S+'/ids.json'))
P=collections.defaultdict(dict)
for r in csv.reader(open(S+'/profiles.csv')):
    P[r[0]][r[1]]=(json.loads(r[2] or '{}'),json.loads(r[3] or '{}'))
N=['energy_kcal','protein_g','carbohydrate_g','sugar_g','fibre_g','fat_g','saturated_fat_g','sodium_mg']
def run(label,ids,rg):
    print(f"\n### {rg} profile vs eu, {label} ({len(ids)} recipes)")
    print("| nutrient | n | median abs % | mean signed % | within 10% | within 20% | mean abs |")
    print("|---|---|---|---|---|---|---|")
    for n in N:
        d=[];sg=[];ab=[]
        for i in ids:
            a=P[i]['eu'][0].get(n);b=P[i][rg][0].get(n)
            if a is None or b is None or a==0: continue
            d.append(abs(b-a)/a);sg.append((b-a)/a);ab.append(abs(b-a))
        print(f"| {n} | {len(d)} | {st.median(d)*100:.1f} | {st.mean(sg)*100:+.1f} | {100*sum(x<=.1 for x in d)/len(d):.0f}% | {100*sum(x<=.2 for x in d)/len(d):.0f}% | {st.mean(ab):.2f} |")
    L=[(P[i]['eu'][1],P[i][rg][1]) for i in ids if P[i]['eu'][1].get('nutri_score') and P[i][rg][1].get('nutri_score')]
    r=lambda s:ord(s['nutri_score'][-1])
    sh=collections.Counter(r(b)-r(a) for a,b in L)  # +1 = worse letter
    sc=[b['score']-a['score'] for a,b in L]
    print(f"Nutri-Score: both scored {len(L)}/{len(ids)}; same letter {sh[0]}; better {sum(v for k,v in sh.items() if k<0)}; worse {sum(v for k,v in sh.items() if k>0)}; max shift {max(abs(k) for k in sh)} letter; numeric score diff median {st.median(sc):+.0f}, mean {st.mean(sc):+.2f}, |diff|>=3 pts {sum(abs(x)>=3 for x in sc)}")
    print("letter shift (regional minus eu, + = worse):",dict(sorted(sh.items())))
allids=list(reg)
for rg in ['irish','hungarian','slovenian']:
    run('all Living Lab',allids,rg)
    run(f'native {rg} only',[i for i in allids if reg[i]==rg],rg)
