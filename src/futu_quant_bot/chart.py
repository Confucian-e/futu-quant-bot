"""Self-contained offline equity and drawdown chart from immutable run snapshots."""
import json
from datetime import datetime
from decimal import Decimal
from html import escape

from .domain import NY


def render(db, run_id, cfg):
    peak = initial = Decimal(cfg["initial"])
    points = []
    for stamp, qty, equity in db.execute(
        "SELECT stamp,quantity,equity FROM positions WHERE run_id=? ORDER BY stamp", (run_id,)
    ):
        value = Decimal(equity)
        peak = max(peak, value)
        label = datetime.fromisoformat(stamp).astimezone(NY).strftime("%Y-%m-%d %H:%M")
        points.append([label, int(qty), float(value), float(100*(1-value/peak))])
    if not points:
        raise ValueError("该回放没有权益记录")
    title = escape(f"{cfg['symbol']} · {cfg['strategy']} · {cfg['series']}")
    title += " · " + escape(cfg.get("interval", "5m")) + " · " + escape(cfg.get("fill", "touch"))
    return (PAGE.replace("__POINTS__", json.dumps(points)).replace("__INITIAL__", str(float(initial)))
            .replace("__ID__", escape(run_id)).replace("__TITLE__", title))


PAGE = """<!doctype html>
<html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
body{background:#f3f6f6;color:#152e38;font:15px system-ui;margin:5vw auto;padding:0 4%;max-width:1100px}
header,section{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:12px}
small,footer{color:#516770}h1{font-size:clamp(18px,3vw,30px)}
article{padding:3%;background:white;border-radius:16px;border:1px solid #dce5e7}
strong{display:block;font:600 clamp(17px,2.5vw,28px) monospace;margin:5px 0 14px}
canvas{width:100%;height:440px;cursor:crosshair;touch-action:pan-y}
output{display:block;min-height:42px;font-variant-numeric:tabular-nums;color:#075c56}
footer{margin-top:18px;overflow-wrap:anywhere}
</style>
<header><h1>__TITLE__</h1><small>离线回放 · 美东时间 · 5 分钟</small></header>
<article><section>
<div>期末权益 USD<strong id="end"></strong></div>
<div>净收益率<strong id="ret"></strong></div>
<div>最大回撤<strong id="dd"></strong></div>
<div>窗口数量<strong id="count"></strong></div>
</section><output></output>
<canvas tabindex="0" aria-label="权益和回撤，使用左右方向键逐根查看"></canvas>
<small>横轴按交易窗口等距排列，跳过休市。移动指针或使用左右方向键查看持仓。</small>
</article><footer>Run · __ID__</footer>
<script>
const data=__POINTS__, initial=__INITIAL__, n=data.length, c=document.querySelector('canvas');
const ctx=c.getContext('2d'), last=data[n-1][2], fmt=x=>x.toFixed(2);
let hi=initial,lo=initial,maxDD=0,index=n-1;
for(const [,q,v,d] of data){hi=Math.max(hi,v);lo=Math.min(lo,v);maxDD=Math.max(maxDD,d)}
const pad=Math.max(.01,(hi-lo)*.08);hi+=pad;lo-=pad;
document.querySelector('#end').textContent=fmt(last);
document.querySelector('#ret').textContent=(100*(last/initial-1)).toFixed(4)+'%';
document.querySelector('#dd').textContent=maxDD.toFixed(4)+'%';
document.querySelector('#count').textContent=n;
const left=80, right=()=>c.clientWidth-12;
function draw(){
 const w=c.clientWidth,h=c.clientHeight,r=devicePixelRatio||1;
 c.width=w*r;c.height=h*r;ctx.scale(r,r);ctx.font='12px system-ui';
 const x=i=>left+(right()-left)*i/Math.max(1,n-1);
 function line(a,b,u,v,color){ctx.beginPath();ctx.moveTo(a,b);ctx.lineTo(u,v);ctx.strokeStyle=color;ctx.stroke()}
 for(const [k,top,height,color,name] of [[2,28,214,'#047b72','权益 USD'],[3,292,107,'#c14f31','回撤 %']]){
   const low=k===2?lo:0,high=k===2?hi:maxDD||.01;
   const y=v=>top+height*(k===2?(high-v)/(high-low):v/high);
   ctx.fillStyle=color;ctx.fillText(name,0,top-14);
   for(let i=0;i<=2;i++){
     const v=low+(high-low)*i/2;
     line(left,y(v),right(),y(v),'#dfe8ea');ctx.fillStyle='#516770';
     ctx.fillText(v.toFixed(k===2?2:4),0,y(v)+4);
   }
   if(k===2){ctx.setLineDash([5,4]);line(left,y(initial),right(),y(initial),'#8c9ba1');ctx.setLineDash([])}
   ctx.beginPath();data.forEach((p,i)=>ctx.lineTo(x(i),y(p[k])));
   ctx.strokeStyle=color;ctx.lineWidth=1.6;ctx.stroke();ctx.lineWidth=1;
   ctx.fillStyle=color;ctx.beginPath();ctx.arc(x(index),y(data[index][k]),4,0,2*Math.PI);ctx.fill()
 }
 line(x(index),28,x(index),399,'#81969b');
 ctx.fillStyle='#516770';ctx.fillText(data[0][0].slice(0,10),left,425);
 ctx.textAlign='right';ctx.fillText(data[n-1][0].slice(0,10),right(),425);
 const [time,q,v,d]=data[index];
 document.querySelector('output').textContent=time+'   ·   '+q+' 股   ·   权益 $'+fmt(v)+'   ·   回撤 '+d.toFixed(4)+'%';
}
function select(i){index=Math.min(n-1,Math.max(0,i));draw()}
c.onpointermove=e=>select(Math.round((e.offsetX-left)/(right()-left)*(n-1)));
c.onkeydown=e=>{if(['ArrowLeft','ArrowRight'].includes(e.key)){e.preventDefault();select(index+(e.key==='ArrowLeft'?-1:1))}};
window.onresize=draw;draw();
</script></html>"""
