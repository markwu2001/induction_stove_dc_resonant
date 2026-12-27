import re,collections,sys
t=open(sys.argv[1] if len(sys.argv)>1 else '/tmp/drc.rpt').read()
types=sys.argv[2].split(',') if len(sys.argv)>2 else ['clearance','hole_near_hole','solder_mask_bridge','courtyards_overlap','shorting_items','copper_edge_clearance','track_width','via_diameter','annular_width','hole_clearance']
blocks=re.split(r"(?=^\[\w+\]:)",t,flags=re.M)
for typ in types:
    bl=[b for b in blocks if b.startswith('['+typ+']')]
    if not bl: continue
    print('=====',typ,len(bl))
    seen=collections.Counter()
    for b in bl:
        lines=[l.strip() for l in b.split('\n') if l.strip()]
        head=lines[0].replace('['+typ+']: ','')
        items=[re.sub(r' on [\w.]+$','',l) for l in lines[2:]]
        key=(head[:60],tuple(re.sub(r'@\([^)]*\): ','',i) for i in items))
        seen[key]+=1
    for (h,it),c in seen.most_common(14): print(c,h,'|',' || '.join(it)[:200])
