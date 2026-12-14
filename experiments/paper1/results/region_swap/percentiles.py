import csv,json,sys
S=sys.argv[1]
reg=json.load(open(S+'/ids.json'))
P={}
for r in csv.reader(open(S+'/profiles.csv')): P[(r[0],r[1])]=json.loads(r[2])
N=['energy_kcal','protein_g','carbohydrate_g','sugar_g','fibre_g','fat_g','saturated_fat_g','sodium_mg']
def pc(v,q): v=sorted(v); return v[min(len(v)-1,int(q*len(v)))]
for rg in ['irish','hungarian','slovenian']:
    print(f"\n### {rg} profile vs eu, all 537 recipes (abs % difference)")
    print("| nutrient | n | = identical | <=1% | <=5% | <=10% | <=20% | p50 | p90 | p95 | max |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for n in N:
        d=[]
        for i in reg:
            a=P[(i,'eu')].get(n);b=P[(i,rg)].get(n)
            if a is None or b is None or a==0: continue
            d.append(abs(b-a)/a*100)
        f=lambda t:f"{100*sum(x<=t for x in d)/len(d):.0f}%"
        print(f"| {n} | {len(d)} | {f(1e-9)} | {f(1)} | {f(5)} | {f(10)} | {f(20)} | {pc(d,.5):.2f} | {pc(d,.9):.2f} | {pc(d,.95):.2f} | {max(d):.1f} |")
