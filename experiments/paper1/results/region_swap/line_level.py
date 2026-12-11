import csv,json,collections,statistics as st
S='/tmp/claude-1001/s/579796465981/scratchpad'
reg=json.load(open(S+'/ids.json'))
L=collections.defaultdict(dict)
for r in csv.reader(open(S+'/lines.csv')):
    L[r[0]][r[1]]={x['p']:x for x in json.loads(r[2] or '[]')}
tot=collections.Counter()
for nat in ['irish','hungarian','slovenian']:
    ids=[i for i,r in reg.items() if r==nat]
    srcs=collections.Counter()
    for i in ids:
        for x in L[i][nat].values(): srcs[x['s']]+=1
    print(nat,'native-table of matched lines',srcs.most_common(6))
    for oth in ['eu','irish','hungarian','slovenian']:
        if oth==nat: continue
        n=same=difrec=difen=0;rec_rcp=0;diffw=0
        for i in ids:
            c=0
            for p,x in L[i][nat].items():
                y=L[i][oth].get(p)
                if not y: continue
                n+=1
                if x['rid']==y['rid']: same+=1
                else:
                    c+=1
                    if x['k'] is not None and y['k'] is not None and abs(x['k']-y['k'])>0.5: difen+=1
                if x['w']!=y['w']: diffw+=1
            rec_rcp+= c>0
        print(f"  vs {oth}: lines {n}, same record {same} ({100*same/n:.1f}%), different record {n-same}, of which energy/100g differs {difen}; recipes with >=1 different record {rec_rcp}/{len(ids)}; weight differs {diffw}")
