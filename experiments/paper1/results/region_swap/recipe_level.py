import csv,json,statistics as st,collections
S='/tmp/claude-1001/s/579796465981/scratchpad'
reg=json.load(open(S+'/ids.json'))
P=collections.defaultdict(dict)
for r in csv.reader(open(S+'/profiles.csv')):
    P[r[0]][r[1]]=(json.loads(r[2]) if r[2] else {}, json.loads(r[3]) if r[3] else {})
N=['energy_kcal','protein_g','carbohydrate_g','sugar_g','fibre_g','fat_g','saturated_fat_g','sodium_mg']
RN={'irish':'irish','hungarian':'hungarian','slovenian':'slovenian'}
out=[]
def pct(x):return f"{100*x:.0f}%"
for nat in ['irish','hungarian','slovenian']:
    ids=[i for i,r in reg.items() if r==nat]
    print(f"\n## native {nat} ({len(ids)} recipes)")
    for oth in ['eu','irish','hungarian','slovenian']:
        if oth==nat: continue
        print(f" vs {oth}:")
        for n in N:
            d=[];sg=[];ab=[]
            for i in ids:
                a=P[i][nat][0].get(n);b=P[i][oth][0].get(n)
                if a is None or b is None: continue
                if a==0 and b==0: d.append(0);sg.append(0);ab.append(0);continue
                if a==0: continue
                d.append(abs(b-a)/a);sg.append((b-a)/a);ab.append(b-a)
            if not d: continue
            w10=sum(x<=.10 for x in d)/len(d);w20=sum(x<=.20 for x in d)/len(d)
            out.append((nat,oth,n,len(d),st.median(d),st.median(sg),w10,w20,st.mean(map(abs,ab))))
            print(f"   {n:16s} n={len(d):3d} medAbs%={pct(st.median(d)):>4} medSigned={st.median(sg)*100:+.0f}% within10={pct(w10)} within20={pct(w20)} meanAbs={st.mean(map(abs,ab)):.2f}")
        L=[(P[i][nat][1].get('nutri_score'),P[i][oth][1].get('nutri_score')) for i in ids]
        L=[x for x in L if x[0] and x[1]]
        ag=sum(a==b for a,b in L)
        rk=lambda s:ord(s[-1])
        one=sum(abs(rk(a)-rk(b))<=1 for a,b in L)
        print(f"   Nutri-Score letter: both scored {len(L)}, same {ag} ({pct(ag/len(L))}), within one {pct(one/len(L))}, of {len(ids)}; native scored {sum(1 for i in ids if P[i][nat][1].get('nutri_score'))}")
json.dump(out,open(S+'/out.json','w'))
