import csv,json,collections
S='/tmp/claude-1001/s/579796465981/scratchpad'
reg=json.load(open(S+'/ids.json'))
P=collections.defaultdict(dict);T={}
for r in csv.reader(open(S+'/profiles.csv')):
    P[r[0]][r[1]]=json.loads(r[2]);
L=collections.defaultdict(dict)
for r in csv.reader(open(S+'/lines.csv')):
    L[r[0]][r[1]]={x['p']:x for x in json.loads(r[2] or '[]')}
for nat in ['irish','hungarian','slovenian']:
    ids=[i for i,r in reg.items() if r==nat]
    for oth in ['eu','irish','hungarian','slovenian']:
        if oth==nat: continue
        rows=[]
        for i in ids:
            a=P[i][nat].get('energy_kcal');b=P[i][oth].get('energy_kcal')
            if a and b is not None: rows.append((abs(b-a)/a,i,a,b))
        rows.sort(reverse=True)
        n10=sum(r[0]>.1 for r in rows);n20=sum(r[0]>.2 for r in rows)
        print(nat,oth,'energy >10%:',n10,'>20%:',n20,'max',f"{rows[0][0]*100:.0f}%")
        if nat=='irish' and oth=='hungarian' or (nat=='slovenian' and oth=='eu'):
            for d,i,a,b in rows[:3]:
                x=[(l['n'],l['k'],L[i][oth][p]['n'],L[i][oth][p]['k'],l['w']) for p,l in L[i][nat].items() if p in L[i][oth] and l['rid']!=L[i][oth][p]['rid'] and (l['k'] or 0)!=(L[i][oth][p]['k'] or 0)]
                x.sort(key=lambda t:-abs((t[1] or 0)-(t[3] or 0))*(t[4] or 0))
                print('  ',i[:8],f"{a:.0f}->{b:.0f} kcal/serv",x[:2])
