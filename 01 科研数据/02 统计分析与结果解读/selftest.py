"""Run from any directory. Synthetic interface tests, never official cases."""
import sys,json,sqlite3,csv,tempfile,math
from pathlib import Path
sys.dont_write_bytecode=True
from analyze import run,check
base=Path(__file__).resolve().parent
source=base/"example.csv"
def load(p):return json.loads(p.read_text(encoding="utf8"))
with tempfile.TemporaryDirectory() as temp:
    root=Path(temp)
    def test(name,rows=None,**extra):
        cfg=load(base/"plan.json")
        cfg.update(extra)
        f=root/(name+".json")
        f.write_text(json.dumps(cfg),encoding="utf8")
        p=source
        if rows:
            p=root/(name+".csv")
            p.write_text("id,arm,response\n"+rows,encoding="utf8")
        if "table" in cfg:
            p=root/"test.db"
            with sqlite3.connect(p) as db,source.open(encoding="utf8") as stream:
                db.execute("create table measurements(id text,arm text,response text)")
                db.executemany("insert into measurements values(?,?,?)",list(csv.reader(stream))[1:])
            db.close()
        run(p,f,root/name)
        return load(root/name/"analysis.json")
    a=test("gold")
    z=a["comparisons"][0]
    check(a["actions"]==dict(include=8,invalid=1,missing=1,duplicate=1),"counts")
    for k,x in dict(difference=2,df=6,t=math.sqrt(24/5),standardized=2/math.sqrt(5/3),p=23/324).items():
        check(abs(z[k]-x)<1e-10,k)
    check(z["ci"][0]<0<z["ci"][1],"interval")
    check(test("db",table="measurements")==a,"CSV/SQLite")
    check(test("again")==a,"replay")
    b=test("pairs","1,A,1\n2,A,2\n3,A,1\n2,B,5\n3,B,3\n1,B,2\n4,A,0\n",design="paired")
    check(b["comparisons"][0]["difference"]==2 and b["actions"]["incomplete_pair"]==1,"pairs")
    c=test("multi",source.read_text().split("\n",1)[1].rstrip()+"\n11,C,6\n12,C,7\n13,C,8\n",groups=["B","A","C"])
    check(c["welch_anova"]["df1"]==2 and len(c["comparisons"])==3,"multi")
    check(test("rank",method="rank")["comparisons"][0]["rank"]["U"]==14,"rank")
    d=test("conflict","1,A,2\n1,A,4\n2,A,4\n3,B,1\n4,B,1\n")
    check(d["actions"]["conflict"]==2 and "reason" in d["comparisons"][0],"conflict")
    e=test("outlier","1,A,1\n2,A,2\n3,A,3\n4,A,4\n5,A,99\n6,B,1\n7,B,1\n")
    check(e["outliers_retained"]==[5] and e["comparisons"][0]["reason"]=="constant group","outlier")
    print("TEST PASS: reference, SQLite, replay, pairs, multiple groups, ranks, conflict, outlier")
