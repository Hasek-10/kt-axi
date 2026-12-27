import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from kt_axi.cli import parser
from kt_axi.clock_pages import blackhole_groups, decode, ORDER
from kt_axi.trace import execute, finish, graph, timeline


def span(name, lane, start, end, **kwargs):
    return dict(id=name, core=lane, start=start, end=end, stage=name, chip="0",
                layer=1, kind=kwargs.pop("kind","work"), **kwargs)


def fork():
    return dict(fixture="fixture",group=2,rows=4,spans=[
        span("send","A",0,5),span("math","B",0,4),
        span("remote","B",4,7,kind="wait",until=["send"]),
        span("out","A",8,10,after=["remote"])])


def pages():
    p = [[(2**32-10+i*100)%2**32,i+1]+[0]*20 for i in range(54)]
    for i in range(5,51):
        for j,k in enumerate(ORDER):
            p[i][k]=p[i-1][0]+2*j+1
    return dict(fixture="probe",group=0,rows=4,committed=2,host_ns=[i*10000000 for i in range(10)],
                chips=list(range(4)),mhz=[1]*4,pages=[p]*4,qsa=list(range(3,48,4)))


class Trace(unittest.TestCase):
    def test_wait_exposes_only_one(self):
        order=graph(fork())
        self.assertEqual(finish(order,None),10)
        self.assertEqual(finish(order,"send"),9)
        self.assertEqual(finish(order,"math"),10)
        self.assertEqual(finish(order,"remote"),8)

    def test_fail_closed(self):
        for change in [dict(start=1),dict(after=["missing"]),dict(id="send"),
                       dict(start=float("nan")),dict(until=["send"])]:
            g=fork()
            g["spans"][-1].update(change)
            with self.assertRaises(ValueError):
                graph(g)

    def test_wrap_alignment_and_missing(self):
        raw=pages()
        g=decode(raw)
        self.assertEqual(len(graph(g)),2124)
        self.assertEqual(g["relative_error_us"],4)
        self.assertEqual(finish(graph(g),None),90000)
        raw["pages"][0][6][1]=0
        with self.assertRaises(ValueError):
            decode(raw)

    def test_blackhole(self):
        from kt_axi.blackhole import COLUMNS
        rows=["ARCH: blackhole, CHIP_FREQ[MHz]: 1000\n",",".join(COLUMNS)+"\n"]
        for name,t,event in [("outer",0,"START"),("inner",3,"START"),("inner",5,"END"),("outer",8,"END")]:
            rows.append(f"0,2,1,TRISC1,3,{t},0,1,2,3,{name},ZONE_{event}\n")
        g,=blackhole_groups(rows,4,"lab")
        self.assertEqual([s["stage"] for s,_,_ in graph(g)],["outer","inner","outer"])
        self.assertEqual(finish(graph(g),None),0.008)
        with self.assertRaises(ValueError):
            list(blackhole_groups(rows[:-1],4,"lab"))

    def test_commands(self):
        with TemporaryDirectory() as tmp:
            src,base,out=[str(Path(tmp)/n) for n in ("raw","capture","timeline")]
            def call(op,*args):
                return execute(parser().parse_args(["trace",op,*args]))
            Path(src).write_text(json.dumps(fork()))
            self.assertEqual(call("capture",src,"-o",base)["spans"],4)
            with self.assertRaises(FileExistsError):
                call("capture",src,"-o",base)
            self.assertEqual(call("compare",base,base)["mean_saved_us"],0)
            self.assertEqual(call("critical-path",base)["modeled_groups"],1)
            self.assertEqual(call("stalls",base)["results"][0]["wait_lane_us_per_group"],3)
            self.assertEqual(call("utilization",base)["matched"],2)
            call("timeline",base,"-o",out)
            events=json.loads(Path(out).read_text())["traceEvents"]
            self.assertEqual(sum(e["ph"]=="s" for e in events),2)
            with self.assertRaises(ValueError):
                call("compare",base,base,"--chips","0,1")
            Path(src).write_text(json.dumps({**fork(),"committed":2}))
            with self.assertRaises(ValueError):
                call("compare",base,src)

    def test_transfer(self):
        from kt_axi.handoff import handoff
        opts=dict(fixture="f",group=1,rows=4,layer=3,generation=42,source=(0,"a"),destination=(1,"b"))
        order=graph(handoff(**opts,ticks=[0,1,3,10,14,25]))
        self.assertEqual(finish(order,"consumer_delay"),21)
        with self.assertRaises(ValueError):
            handoff(**opts,ticks=[0,1,3,10,9,25])

    def test_inconsistent_clocks(self):
        import copy
        raw=pages()
        p=copy.deepcopy(raw["pages"][0])
        for j in ORDER:
            p[5][j]+=20
        raw["pages"][0]=p
        g=decode(raw)
        self.assertEqual(g["source"],"host-bracket-only")
        self.assertFalse(any("until" in s for s in g["spans"]))
        graph(g)

    def test_export_precision_and_flows(self):
        g=decode(pages())
        events=timeline({("probe",0):(g,graph(g))})["traceEvents"]
        ends={}
        starts={}
        flows={}
        for e in events:
            if e["ph"]=="M":
                continue
            lane=e["pid"],e["tid"]
            t=round(e["ts"]*1000)
            if e["ph"]=="X":
                self.assertGreaterEqual(t,ends.get(lane,0))
                ends[lane]=t+round(e["dur"]*1000)
                starts[lane,t]=e["name"]
            elif e["ph"]=="s":
                flows[e["id"]]=t
            else:
                self.assertLessEqual(flows.pop(e["id"]),t)
        self.assertFalse(flows)
        for e in events:
            if e["ph"]=="f":
                key=(e["pid"],e["tid"]),round(e["ts"]*1000)
                self.assertIn(starts[key],("marker","return","low_rank_multicast","projection_multicast"))
