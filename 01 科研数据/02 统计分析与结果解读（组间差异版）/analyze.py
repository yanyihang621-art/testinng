"""Auditable continuous endpoint contrasts. Python 3.10+, NumPy and SciPy."""
import csv, sys, json, sqlite3, hashlib, math, shutil, platform, html
from pathlib import Path
from collections import Counter, defaultdict
from itertools import combinations
from datetime import datetime, timezone
import numpy as np
import scipy
from scipy import stats

def check(ok,reason):
    if not ok: raise ValueError(reason)

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def save(p,x):
    p.write_text(json.dumps(x,ensure_ascii=False,indent=2,allow_nan=False,default=float),encoding="utf8")

def read(p,c):
    if "table" in c:
        with sqlite3.connect(p.resolve().as_uri()+"?mode=ro",uri=True) as db:
            db.execute("PRAGMA query_only=ON")
            table=c["table"]
            check((table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(),"missing table")
            quoted='"'+table.replace('"','""')+'"'
            sql="SELECT * FROM "+quoted
            cur=db.execute(sql)
            h=[a[0] for a in cur.description]
            rows=cur.fetchall()
            meta=dict(sql=sql,schema=db.execute("PRAGMA table_info("+quoted+")").fetchall(),sqlite=sqlite3.sqlite_version)
    else:
        with p.open(encoding=c.get("encoding","utf-8-sig"),newline="") as f:
            reader=csv.reader(f,delimiter=c.get("delimiter",","),strict=True)
            h=next(reader,[])
            rows=list(reader)
        meta=dict(columns=h)
    check(len(h)==len(set(h)) and set([c["id"],c["group"],c["outcome"]])<=set(h),"ambiguous or missing columns")
    check(all(len(r)==len(h) for r in rows),"ragged input")
    return [dict(zip(h,r)) for r in rows],meta

def prepare(rows,c):
    by=defaultdict(list)
    audit=[]
    for i,r in enumerate(rows,1):
        rid,g,v=[r[k] for k in [c["id"],c["group"],c["outcome"]]]
        t=dict(row=i,id=rid,group=g,raw=v,action="include",flags=[])
        audit.append(t)
        if rid is None or not str(rid).strip(): t["action"]="no_id"
        elif g not in c["groups"]: t["action"]="other_group"
        else: by[(rid,g if c["design"]=="paired" else None)].append(t)
        if t["action"]!="include": continue
        if v is None or str(v).strip() in c["missing"]:
            t["action"]="missing"
            continue
        try: x=float(v)
        except (ValueError,TypeError): t["action"]="invalid"; continue
        if not math.isfinite(x) or not c.get("minimum",-math.inf)<=x<=c.get("maximum",math.inf):
            t["action"]="invalid"
        else: t["value"]=x
    for group in by.values():
        if len(group)<2: continue
        same=all(rows[t["row"]-1]==rows[group[0]["row"]-1] for t in group)
        collapse=same and c["dedup"]=="equal_first"
        for j,t in enumerate(group):
            t["flags"].append("repeat")
            t["prior"]=t["action"]
            if not collapse:t["action"]="conflict"
            elif j:t.update(action="duplicate",peer=group[0]["row"])
    if c["design"]=="paired":
        counts=Counter(t["id"] for t in audit if t["action"]=="include")
        for t in audit:
            if t["action"]=="include" and counts[t["id"]]!=2:t["action"]="incomplete_pair"
    data=[]
    for g in c["groups"]:
        members=sorted([t for t in audit if t["group"]==g and t["action"]=="include"],key=lambda t:str(t["id"]))
        x=np.asarray([t["value"] for t in members])
        if len(x)>=4:
            lo,hi=np.quantile(x,[.25,.75])
            for t in members:
                if not lo-1.5*(hi-lo)<=t["value"]<=hi+1.5*(hi-lo):t["flags"].append("IQR_keep")
        data.append(x)
    return data,audit

def normal(x):
    if not 3<=len(x)<=5000 or np.ptp(x)==0:return None
    return dict(zip(["W","p"],stats.shapiro(x)))

def describe(x,alpha):
    d=dict(n=len(x))
    if not len(x):return d
    d.update(mean=np.mean(x),min=min(x),max=max(x),shapiro=normal(x))
    d.update(zip(["q1","median","q3"],np.quantile(x,[.25,.5,.75])))
    d["iqr"]=d["q3"]-d["q1"]
    if len(x)>1:
        d["sd"]=np.std(x,ddof=1)
        if d["sd"]>0:
            d["mean_ci_t"]=list(stats.t.interval(1-alpha,len(x)-1,loc=d["mean"],scale=stats.sem(x)))
            if len(x)>2:d["skew"]=stats.skew(x,bias=False)
    return d

def compare(a,b,paired,alpha,m,method):
    if min(len(a),len(b))<2:return dict(reason="insufficient observations")
    if paired:
        d=a-b
        df=len(d)-1
        se=stats.sem(d)
        scale=np.std(d,ddof=1)
    else:
        va,vb=np.var(a,ddof=1),np.var(b,ddof=1)
        if min(va,vb)==0:return dict(reason="constant group")
        u,v=va/len(a),vb/len(b)
        df=(u+v)**2/(u*u/(len(a)-1)+v*v/(len(b)-1))
        se=math.sqrt(u+v)
        scale=math.sqrt(((len(a)-1)*va+(len(b)-1)*vb)/(len(a)+len(b)-2))
    if not se:return dict(reason="zero difference variance")
    delta=float(np.mean(a-b) if paired else np.mean(a)-np.mean(b))
    t=delta/se
    p=float(2*stats.t.sf(abs(t),df))
    # Independent implementation checks the signed contrast.
    reference=stats.ttest_rel(a,b) if paired else stats.ttest_ind(a,b,equal_var=False)
    check(np.allclose([t,p],[reference.statistic,reference.pvalue],rtol=1e-9,atol=1e-13),"test crosscheck")
    width=stats.t.isf(alpha/(2*m),df)*se
    ci=[delta-width,delta+width]
    result=dict(method="paired t" if paired else "Welch t",difference=delta,se=se,df=df,t=t,p=p,
                p_bonferroni=min(1,p*m),ci=ci,confidence=1-alpha/m,standardized=delta/scale,
                standardizer="dz" if paired else "pooled SD (Cohen d)",excludes_zero=bool(ci[0]>0 or ci[1]<0))
    if abs(p*m-alpha)>1e-10:
        check(result["excludes_zero"]==(p*m<alpha),"CI and adjusted p disagree")
    if method=="rank":
        if paired:
            z=stats.wilcoxon(d,alternative="two-sided",zero_method="wilcox")
            result["rank"]=dict(method="Wilcoxon",statistic=z.statistic,p=z.pvalue)
        else:
            z=stats.mannwhitneyu(a,b,alternative="two-sided")
            result["rank"]=dict(method="Mann-Whitney",U=z.statistic,p=z.pvalue,
                                rank_biserial=2*z.statistic/(len(a)*len(b))-1)
        result["rank"]["p_bonferroni"]=min(1,z.pvalue*m)
        result["mean_analysis"]="sensitivity only; CI targets mean, not ranks"
    return result

def plot(path,data,labels,unit,paired):
    vals=[float(x) for xs in data for x in xs]
    if not vals:return
    a,b=min(vals),max(vals)
    def y(v):return 320-260*(v-a)/(b-a or 1)
    w=160*len(labels)+110
    out=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="390"><rect width="100%" height="100%" fill="white"/><text x="12" y="22">{html.escape(unit)}</text>']
    for tick in np.linspace(a,b,5) if a!=b else [a]:
        out.append(f'<path d="M85 {y(tick)}H{w}" stroke="#ddd"/><text x="4" y="{y(tick)}">{tick:.5g}</text>')
    if paired:
        for x,z in zip(*data):out.append(f'<path d="M160 {y(x)} L320 {y(z)}" stroke="#8294ab" opacity=".45"/>')
    for i,xs in enumerate(data,1):
        out.append(f'<text x="{160*i}" y="357" text-anchor="middle">{html.escape(str(labels[i-1]))} (n={len(xs)})</text>')
        for j,x in enumerate(xs):
            shift=0 if paired else (j*37%71)-35
            out.append(f'<circle cx="{160*i+shift}" cy="{y(x)}" r="3" fill="#006e75" opacity=".6"/>')
    path.write_text("".join(out)+"</svg>",encoding="utf8")

def run(src,cfg,out):
    c=json.loads(cfg.read_text(encoding="utf-8-sig"))
    labels=c["groups"]
    paired=c["design"]=="paired"
    alpha=c["alpha"]
    check(0<alpha<1 and len(labels)==len(set(labels))>=2 and (not paired or len(labels)==2),"check groups/alpha")
    check(c["design"] in ("paired","independent") and c["method"] in ("mean","rank","describe"),"unsupported design")
    check(c["unit"].strip() and c["source"].strip() and c["dedup"] in ("review","equal_first"),"rules")
    check(len({c["id"],c["group"],c["outcome"]})==3,"field roles overlap")
    check(all(str(v).strip() not in {"0","0.0"} for v in c["missing"]),"check zero sentinel")
    rows,meta=read(src,c)
    data,audit=prepare(rows,c)
    if paired:
        ids=[{t["id"] for t in audit if t["action"]=="include" and t["group"]==g} for g in labels]
        check(ids[0]==ids[1] and len(ids[0])==len(data[0])==len(data[1]),"pair alignment")
    out.mkdir(parents=True,exist_ok=False)
    save(out/"audit.json",audit)
    save(out/"fields.json",meta)
    shutil.copyfile(cfg,out/"plan.json")
    shutil.copyfile(__file__,out/"analyze.py")
    with (out/"included.csv").open("w",encoding="utf8",newline="") as f:
        w=csv.writer(f)
        w.writerow(["source_row","id","group","value"])
        w.writerows([t["row"],t["id"],t["group"],t["value"]] for t in audit if t["action"]=="include")
    counts=Counter(t["action"] for t in audit)
    check(counts["include"]==sum(map(len,data)) and len(rows)==sum(counts.values()),"accounting")
    result=dict(n_input=len(rows),actions=counts,unit=c["unit"],groups=[dict(label=g,**describe(x,alpha)) for g,x in zip(labels,data)],
                alpha=alpha,primary=c["method"],comparisons=[],outliers_retained=[t["row"] for t in audit if "IQR_keep" in t["flags"]])
    if paired: result["difference_diagnostics"]=describe(data[0]-data[1],alpha)
    elif all(len(x)>1 and np.ptp(x)>0 for x in data):
        if sum(np.var(abs(x-np.median(x))) for x in data)>0:
            result["brown_forsythe"]=dict(zip(["F","p"],stats.levene(*data,center="median")))
        if len(labels)>2 and c["method"]!="describe":
            if c["method"]=="rank": result["kruskal"]=dict(zip(["H","p"],stats.kruskal(*data)))
            else:
                n=np.array(list(map(len,data)))
                weights=n/np.array([np.var(x,ddof=1) for x in data])
                k=len(n)
                s=sum((1-weights/sum(weights))**2/(n-1))
                z=stats.f_oneway(*data,equal_var=False)
                result["welch_anova"]=dict(F=z.statistic,p=z.pvalue,df1=k-1,df2=(k*k-1)/(3*s))
    if c["method"]!="describe":
        for i,j in combinations(range(len(labels)),2):
            result["comparisons"].append(dict(first=labels[i],second=labels[j],
                **compare(data[i],data[j],paired,alpha,math.comb(len(labels),2),c["method"])))
    if c.get("figure")=="strip":plot(out/"points.svg",data,labels,c["unit"],paired)
    save(out/"analysis.json",result)
    save(out/"run.json",dict(utc=datetime.now(timezone.utc).isoformat(),python=platform.python_version(),
        scipy=scipy.__version__,numpy=np.__version__,source_sha256=sha(src),source=src.name,
        seed=c.get("seed"),random_used=False,files={p.name:sha(p) for p in out.iterdir()}))
    print("verified",len(rows),dict(counts))

if __name__=="__main__":
    run(*map(Path,sys.argv[1:]))
