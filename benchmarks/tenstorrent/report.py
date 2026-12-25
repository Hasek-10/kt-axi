"""Build the self-contained, filterable report from the published CSVs."""
import csv
import json
from pathlib import Path


def value(text):
    try:
        return int(text)
    except ValueError:
        try:
            return float(text)
        except ValueError:
            return text


tables = {}
for name in ("metal", "metal_by_file", "matched", "scan", "ttnn", "forge", "stages", "kt"):
    with (Path(__file__).parent / "results" / (name + ".csv")).open(encoding="utf-8") as stream:
        tables[name] = [{k: value(v) for k, v in row.items()} for row in csv.DictReader(stream)]
template="""<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width, initial-scale=1">
<title>Tenstorrent operation benchmarks · kt-axi 0.7.0</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#162d32;font:15px/1.52 system-ui;background:#f6f7f3}
main{max-width:1260px;margin:auto;padding:32px 4%}header{background:#102e33;color:#f6f7f3}
h1{font-size:clamp(28px,4vw,48px);letter-spacing:-1.7px;line-height:1.12;margin:14px 0}h2{font-size:23px;margin:22px 0 6px;letter-spacing:-.5px}
small{font:600 12px monospace;letter-spacing:1px;color:#8ee4cc}p{max-width:920px;margin:7px 0 18px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(225px,1fr));gap:12px}
article{background:white;border:1px solid #dbe2dc;padding:16px;border-radius:6px}article b{display:block;font-size:25px;color:#006454}article span{color:#52696a;font-size:13px}
nav,.tools{display:flex;align-items:center;gap:7px;flex-wrap:wrap;margin:18px 0}
input,button,select{font:inherit;font-size:14px;color:inherit;background:white;border:1px solid #b6c6c4;padding:8px 11px;border-radius:5px}
button,select,th{cursor:pointer}button:hover,button[aria-pressed=true]{background:#006454;color:white}
#wrap{max-height:60vh;overflow:auto;border:1px solid #d3dfd8;background:white;border-radius:5px}
table{border-collapse:collapse;font:13px/1.4 ui-monospace,monospace;width:100%;white-space:nowrap;text-align:right}
td,th{padding:9px 12px;border-bottom:1px solid #e6ece6}th{position:sticky;top:0;background:#23444a;color:white;text-align:right;z-index:1}
tr:hover{background:#f5f5ed}td:first-child,th:first-child{text-align:left}#count{margin-left:auto;color:#607077}
footer{color:#506166;font-size:13px;margin:20px 0}a{color:#006454}
</style>
<header><main><small>KT-AXI 0.7.0 · LIBRARY STUDY  /  25 DEC 2026</small><h1>Tenstorrent operation benchmarks</h1>
QuietBox 2 · Blackhole traces and CPU measurements &nbsp; / &nbsp; Workstation · offline compiler</main></header>
<main><div class=grid>
<article>TT-Metal · recurrence<b>−41.36%</b><span>Median paired change for X2 vs X1 on TRISC_1. Gated normalization rose 22.30%.</span></article>
<article>TT-NN · BF16 import<b>119.77 µs</b><span>1024 × 1024 host tensor to tiled layout. Row-major took 37.37 µs.</span></article>
<article>Forge · TT-MLIR<b>6.32 ms</b><span>128 × 128 BF16 matmul lowering to the Blackhole TT-NN target. Compiler time only.</span></article>
<article>kt-axi · 680 rows<b>11,406 tokens</b><span>Fixed shared output tied the shortest Qwen response and took 1.89 ms to render.</span></article>
</div>
<nav id=nav></nav><h2 id=title></h2><p id=note></p>
<div class=tools><input type=search id=q placeholder="Filter operations…" aria-label="Search table"><select id=sel aria-label="Filter category"></select><button id=download>Download CSV</button><span id=count></span></div>
<div id=wrap><table><thead id=head></thead><tbody id=body></tbody></table></div>
<footer>Click a column to sort. Bars scale within the filtered rows. Durations across tabs cover different work and cannot be added together. P95 uses the nearest rank. With fewer than 20 samples it equals the maximum.
<h2>What the measurements cover</h2>
<p>Measured host operations and compiler passes used generated inputs. Device times come from archived traces. No new chip jobs were run. The profile captures vary in build and workload. Use the matched settings tab for within-experiment comparisons. Its directions are descriptive, without an independent significance claim.</p>
<p>TT-NN is the operator library above <a href="https://github.com/tenstorrent/tt-metal">TT-Metalium</a>. The <a href="https://github.com/tenstorrent/tt-forge">Forge compiler stack</a> includes TT-MLIR. This run starts with TTIR and omits framework capture, TT-XLA, device dispatch and numerical inference. The kt-axi costs tab uses v0.6.0 measurements. See the benchmark README for reproduction details.</p></footer></main>
<script>
const D=DATA;
const cfg={
matched:['Matched settings','TT-Metal · GDN phases, µs','Seven pairs of baseline profiles at X1 and X2. Each entry is the median across seven capture means. Paired % is the median of the seven within-pair changes. Lower counts how often X2 took less time. TRISC lanes overlap.','risc','x1_us'],
metal:['Device zones','TT-Metal · Blackhole zones, µs','Inclusive cycles divided by 1,350 MHz. Median and P95 summarize per-file means across all matching captures. n counts captures. Groups combine calls across cores and chips within each RISC. Fused zones include multiple operations.','risc','median'],
metal_by_file:['By capture','TT-Metal · capture means and peaks, µs','Select a file to inspect individual zones. Peaks are the largest individual paired durations. Processor and firmware intervals may overlap.','file','mean_us'],
ttnn:['TT-NN host','TT-NN · host tensor operations, µs','QuietBox Ryzen 7 9700X, one thread. 51 measured calls per case after nine warmups. Shapes include batch and channel. from_row and from_tile import Torch tensors. tilize and untilize change layouts. All 60 cases passed exact round trips.','dtype','median'],
forge:['Forge compiler','TT-MLIR · TTIR to TT-NN lowering, ms','31 measured passes per case after five warmups. BF16 input M × K and K × K weights where applicable. Blackhole and Wormhole B0 are mock descriptors. Parse time is separate in µs. The attention case is a three-op fragment, and mlp is a ten-op chain. Emitted lists exclude deallocation.','target','median'],
stages:['Qwen stages','TT-NN trace workflow · archived stage means, µs','Ten four-row verification runs. A uses inline draft advance and B changes prefix reading and buffering. Each arm has five run summaries. Replay includes the traced workload. Upload and readback are application stages. Wall and total timings include component work.','arm','median'],
scan:['Scan speed','kt-axi · streaming device profile reader','One pass per file at idle priority. File 11 has only headers. Reported seconds include CSV parsing and pairing. Files are numbered in sorted archive order.','MHz','seconds'],
kt:['kt-axi costs','kt-axi · Python queries, formatting and Qwen tokens','Query time excludes output rendering. Shared and select are separate median rendering times over 31 calls, excluding tokenizer load. The best column counts the shortest of five formats. Cached tests use pre-parsed profiles. Cursor returns 68 new rows from a 680-row ledger.','winner','median_us']};
const el=x=>document.getElementById(x);
let active,sort,dir,rows,keys;
function show(k){active=k;const [name,title,note,f,bar]=cfg[k];el('title').textContent=title;el('note').textContent=note;
sort=bar;dir=-1;keys=Object.keys(D[k][0]);el('q').value='';el('sel').replaceChildren(new Option('All · '+f,''));
for(let v of [...new Set(D[k].map(r=>r[f]))].sort((a,b)=>String(a).localeCompare(String(b),'en',{numeric:true})))el('sel').add(new Option(v,v));
if(k==='matched')el('sel').value='TRISC_1';
for(let b of el('nav').children)b.setAttribute('aria-pressed',b.textContent===name);render()}
function render(){const [,,,f,bar]=cfg[active],q=el('q').value.toLowerCase(),val=el('sel').value;
rows=D[active].filter(r=>(!val||String(r[f])===val)&&Object.values(r).join(' ').toLowerCase().includes(q));
rows.sort((a,b)=>dir*(typeof a[sort]==='number'?a[sort]-b[sort]:String(a[sort]).localeCompare(String(b[sort]))));
el('count').textContent=rows.length+' of '+D[active].length;const tr=document.createElement('tr');
for(let k of keys){const th=document.createElement('th');th.textContent=k+(sort===k?(dir===1?' ↑':' ↓'):'');th.onclick=()=>{dir=k===sort?-dir:1;sort=k;render()};tr.append(th)}
el('head').replaceChildren(tr);let mx=Math.max(1e-12,...rows.map(r=>r[bar]));const frag=document.createDocumentFragment();
for(let r of rows){let tr=document.createElement('tr');for(let k of keys){let cell=document.createElement('td');cell.textContent=r[k];if(k===bar)cell.style.background='linear-gradient(90deg,#c6ede2 '+(r[k]/mx*100)+'%,transparent 0)';tr.append(cell)}frag.append(tr)}
el('body').replaceChildren(frag);el('wrap').scrollTop=0}
for(let k in cfg){let b=document.createElement('button');b.textContent=cfg[k][0];b.onclick=()=>show(k);el('nav').append(b)}
el('q').oninput=render;el('sel').onchange=render;el('download').onclick=()=>{let a=document.createElement('a');a.download=active+'.csv';a.href=URL.createObjectURL(new Blob([[keys,...rows.map(r=>keys.map(k=>r[k]))].map(row=>row.map(v=>JSON.stringify(v)).join(',')).join('\\n')],{type:'text/csv'}));a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)};show('matched');
</script></html>"""
Path('Tenstorrent.html').write_text(template.replace('=DATA;', '='+json.dumps(tables,ensure_ascii=False).replace('</','<\\/')+';'))
