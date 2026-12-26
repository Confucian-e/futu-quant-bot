"""Bind a full offline run to matching cached bars and build a local trade viewer."""
import json
from datetime import datetime
from decimal import Decimal as D
from html import escape

from . import store
from .domain import NY
from .research import Average, rsi


def indicators(cfg):
    params = cfg.get("parameters", {})
    short, long = params.get("fast", 5), params.get("slow", 20)
    sma, ema = Average(short, "sma"), Average(long, "ema")
    fast = Average(params.get("fast", 12), "ema")
    slow = Average(params.get("slow", 26), "ema")
    signal = Average(params.get("signal", 9), "ema")
    strength = rsi(params.get("period", 14), 0, 0)

    def update(close):
        a, b = fast.add(close), slow.add(close)
        diff = a-b if b is not None else None
        trigger = signal.add(diff) if diff is not None else None
        value = strength(close)
        values = (sma.add(close), ema.add(close), diff, trigger, value[0] if value else None)
        return [None if x is None else float(x) for x in values]
    return update


def points(db, rid, cfg, digest, summary):
    bounds = [datetime.fromisoformat(summary[k]) for k in ("first", "last")]
    bars = store.load_bars(db, cfg["symbol"], bounds, cfg["series"])
    if store.digest_bars(bars) != digest:
        raise ValueError("行情缓存缺失或与原运行摘要不符，拒绝拼接图表")
    decisions = dict(db.execute("SELECT stamp,signal FROM decisions WHERE run_id=?", (rid,)))
    events = {}
    entry = None
    for stamp, side, price, end, status, qty, fill, fee, slip in db.execute("""
        SELECT o.stamp,o.side,o.price,e.stamp,e.status,f.quantity,f.price,f.fee,f.slippage
        FROM orders o JOIN order_events e USING(run_id,oid)
        LEFT JOIN replay_fills f USING(run_id,oid)
        WHERE o.run_id=? AND e.status IN ('filled','cancelled') ORDER BY o.oid""", (rid,)):
        events.setdefault(stamp, []).append(f"信号 {side} · 参考价 {price}")
        if status == "cancelled":
            label = f"撤销 {side}"
        else:
            if qty is None:
                raise ValueError("缺少成交明细，请使用新版 full 回放")
            label = f"成交 {side} {qty} 股 × {fill}"
            cost = D(fee) + D(slip)
            if side == "BUY":
                entry = D(fill)*qty + cost
            elif entry is not None:
                label += f" · 本笔净盈亏 {D(fill)*qty-cost-entry:+.2f} USD"
                entry = None
        events.setdefault(end, []).append(label)
    positions = db.execute("SELECT stamp,quantity,equity FROM positions WHERE run_id=? ORDER BY stamp", (rid,))
    peak = D(cfg["initial"])
    update, values = indicators(cfg), [None]*5
    rows = []
    for b, (stamp, qty, eq) in zip(bars, positions, strict=True):
        if b.end.isoformat() != stamp:
            raise ValueError("持仓与行情时间不一致")
        if b.reset:
            update, values = indicators(cfg), [None]*5
        if stamp in decisions:
            values = update(b.close)
        peak = max(peak, D(eq))
        labels = events.get(stamp, [])
        if decisions.get(stamp) in ("cross_up", "cross_down", "entry"):
            labels = [decisions[stamp], *labels]
        rows.append([b.end.astimezone(NY).strftime("%Y-%m-%d %H:%M"),
                     *map(float, (b.open, b.high, b.low, b.close)), qty, float(eq),
                     float(100*(1-D(eq)/peak)), *values, labels])
    return rows


def render_trades(db, rid, cfg, digest, summary):
    rows = points(db, rid, cfg, digest, summary)
    p = cfg.get("parameters", {})
    title = " · ".join([cfg["symbol"], cfg["strategy"], cfg.get("interval", "5m"), cfg.get("fill", "touch")])
    legend = (f"SMA {p.get('fast',5)} / EMA {p.get('slow',20)}　"
              f"MACD {p.get('fast',12)}/{p.get('slow',26)}/{p.get('signal',9)}　RSI {p.get('period',14)}")
    return (PAGE.replace("__TITLE__", escape(title)).replace("__LEGEND__", escape(legend))
            .replace("__ROWS__", json.dumps(rows, ensure_ascii=False, allow_nan=False).replace("<", r"\u003c")))


PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>交易复盘 · __TITLE__</title>
<style>
body{max-width:1280px;margin:24px auto;padding:0 3%;font:15px system-ui;background:#f2f5f6;color:#142e40}
h1{font-size:clamp(18px,3vw,27px)}small{color:#486177}
nav{display:flex;gap:6px;flex-wrap:wrap;align-items:center}
button{background:white;color:#164359;border:1px solid #acbec6;border-radius:6px;padding:7px 12px;cursor:pointer}
canvas{width:100%;height:640px;background:white;cursor:crosshair;touch-action:pan-y;border-radius:10px}
output{display:block;min-height:54px;padding:10px 0;font-variant-numeric:tabular-nums}
input{width:100%;accent-color:#087e73}b{color:#007969}
</style>
<small>交易复盘　/　美东时间　/　5 分钟成交与估值</small><h1>__TITLE__</h1>
<nav><button id="prev">上一事件</button><button id="next">下一事件</button>
<button id="plus">放大</button><button id="minus">缩小</button>
<small>__LEGEND__　·　参考指标仅在决策窗口收盘时更新</small></nav>
<output id="info"></output><canvas tabindex="0" aria-label="交易复盘，左右键逐根移动"></canvas>
<input id="seek" type="range" min="0" aria-label="定位窗口">
<p>◇ 信号　<b>▲ 买入成交</b>　<span style="color:#bd4f29">▼ 卖出成交</span>　× 撤单　·　浅绿为持仓期间</p>
<small>拖动平移，滚轮缩放，方向键逐根查看。日内休市间隔已折叠。成交标记位于撮合窗口结束时间。买卖均完成后显示扣除双边成本的单笔净盈亏。</small>
<script>
const rows=__ROWS__, $=id=>document.getElementById(id), canvas=document.querySelector('canvas'),
 ctx=canvas.getContext('2d'),seek=$('seek'), last=rows.length-1, clamp=(n,a,b)=>Math.max(a,Math.min(b,n));
const events=rows.flatMap((r,i)=>r[13].length?[i]:[]);
let count=Math.min(100,last+1),cur=events.find(i=>rows[i][13].some(e=>e.startsWith('成交')))??events[0]??last,start=0,drag=null,w,dx;
seek.max=last;
function line(x,y,a,b,c,width=1){ctx.strokeStyle=c;ctx.lineWidth=width;ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(a,b);ctx.stroke()}
function text(t,x,y,c='#35576a'){ctx.fillStyle=c;ctx.fillText(t,x,y)}
function draw(){
 const d=devicePixelRatio||1;w=canvas.clientWidth;canvas.width=w*d;canvas.height=640*d;ctx.scale(d,d);
 ctx.font='12px system-ui';dx=(w-88)/count;
 const a=rows.slice(start,start+count),X=i=>12+(i+.5)*dx;
 for(let i=0;i<count;i++)if(a[i][5]){ctx.fillStyle='#e7f6f1';ctx.fillRect(X(i)-dx/2,24,dx,250)}
 function panel(top,bottom,keys,title,limits){
  const vals=a.flatMap(r=>keys.map(k=>r[k])).filter(Number.isFinite);
  let [lo,hi]=limits??(vals.length?[Math.min(...vals),Math.max(...vals)]:[0,1]);
  if(hi===lo){lo-=.01;hi+=.01}
  const Y=v=>bottom-(bottom-top)*(v-lo)/(hi-lo);
  text(title,12,top-8);
  for(const v of [lo,hi]){line(12,Y(v),w-75,Y(v),'#dfebef');text(v.toFixed(2),w-71,Y(v)+4)}
  return Y
 }
 function curve(k,Y,c){for(let i=1;i<count;i++)if(a[i-1][k]!=null&&a[i][k]!=null)
  line(X(i-1),Y(a[i-1][k]),X(i),Y(a[i][k]),c,1.6)}
 const y=panel(35,258,[2,3,8,9],'价格   /   SMA 蓝 · EMA 金');
 a.forEach((r,i)=>{
   const x=X(i),c=r[4]>=r[1]?'#008873':'#c35132',bw=Math.max(1,dx*.68);
   line(x,y(r[2]),x,y(r[3]),c);ctx.fillStyle=c;ctx.fillRect(x-bw/2,Math.min(y(r[1]),y(r[4])),bw,Math.max(1,Math.abs(y(r[1])-y(r[4]))));
   for(const e of r[13]){
    if(e.startsWith('成交')){let buy=e.includes('BUY');text(buy?'▲':'▼',x-5,buy?y(r[3])+14:y(r[2])-5,buy?'#007969':'#bd4f29')}
    if(e.startsWith('撤销'))text('×',x-4,y(r[2])-6,'#a22');
    if(['cross_up','cross_down','entry'].includes(e))text('◇',x-5,y(r[3])+25,'#354abc')
   }
 });
 curve(8,y,'#4469db');curve(9,y,'#ca891d');
 const m=panel(315,370,[10,11],'MACD   /   差值蓝 · 信号线金');curve(10,m,'#4469db');curve(11,m,'#ca891d');
 curve(12,panel(404,450,[12],'RSI',[0,100]),'#8058b9');
 curve(6,panel(485,533,[6],'权益 USD'),'#007969');
 curve(7,panel(565,605,[7],'回撤 %'),'#bd4f29');
 ctx.setLineDash([4,4]);line(12,y(rows[cur][4]),w-75,y(rows[cur][4]),'#7999a3');ctx.setLineDash([]);
 line(X(cur-start),24,X(cur-start),607,'#547488');
 text(a[0][0],12,629);text(a.at(-1)[0],w-128,629);
 const r=rows[cur]; seek.value=cur;
 $('info').textContent=r[0]+'　开高低收 '+r.slice(1,5).join(' / ')+'　持仓 '+r[5]+'　权益 $'+r[6].toFixed(2)+'　回撤 '+r[7].toFixed(2)+'%　'+r[13].join(' · ');
}
function jump(i){cur=clamp(i,0,last);start=clamp(cur-Math.floor(count/2),0,last+1-count);draw()}
function zoom(scale){count=clamp(Math.round(count*scale),Math.min(12,last+1),Math.min(500,last+1));jump(cur)}
$('prev').onclick=()=>jump(events.findLast(i=>i<cur)??0);$('next').onclick=()=>jump(events.find(i=>i>cur)??last);
$('plus').onclick=()=>zoom(.7);$('minus').onclick=()=>zoom(1.5);seek.oninput=()=>jump(+seek.value);
canvas.onwheel=e=>{e.preventDefault();zoom(e.deltaY>0?1.25:.8)};
canvas.onkeydown=e=>{if(['ArrowLeft','ArrowRight'].includes(e.key)){e.preventDefault();jump(cur+(e.key==='ArrowLeft'?-1:1))}};
canvas.onpointerdown=e=>{canvas.setPointerCapture(e.pointerId);drag=[e.clientX,start]};
canvas.onlostpointercapture=()=>drag=null;
canvas.onpointermove=e=>{
 if(drag)start=clamp(drag[1]+Math.round((drag[0]-e.clientX)/dx),0,last+1-count);
 cur=start+clamp(Math.floor((e.clientX-canvas.getBoundingClientRect().left-12)/dx),0,count-1);draw()
};
window.onresize=draw;jump(cur);
</script></html>"""
