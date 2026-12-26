"""Local, offline replay history. No server, account data or network calls."""
import json
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile


def dashboard(db, limit):
    rows = []
    for rid, raw, summary in db.execute("SELECT run_id,config,summary FROM runs ORDER BY rowid DESC"):
        cfg = json.loads(raw)
        if "mode" in cfg:
            continue
        s = json.loads(summary)
        metrics = s.get("metrics", {})
        size = f"{cfg['allocation']}%" if cfg.get("allocation") else f"{cfg.get('shares', 1)} 股"
        model = cfg.get("fill", "touch")
        interval = cfg.get("interval", "5m")
        costs = f"{cfg['fee']} / {cfg.get('commission', '0')} / {cfg.get('minimum', '0')} / {cfg.get('platform', '0')}"
        fields = [cfg["symbol"], cfg["strategy"], cfg["series"].split("/")[1],
                  cfg["start"]+" – "+cfg["end"], "样本外" if "training" in cfg else "全段",
                  size, costs, cfg.get("slippage_bps", "0"), s["filled"],
                  s["net"], metrics.get("total_return") or "—", s["max_drawdown"], interval, model, cfg.get("participation") or "—", cfg.get("batch") or "—", cfg.get("storage", "full"), rid]
        cells = "".join(f"<td>{escape(str(field))}</td>" for field in fields)
        rows.append(f"<tr>{cells}</tr>")
        if len(rows) >= limit:
            break
    if not rows:
        raise ValueError("没有离线记录，请先完成 replay")
    directory = Path("data/reports")
    directory.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=directory, prefix="dashboard-", suffix=".html",
                            encoding="utf-8", delete=False) as out:
        out.write(PAGE.replace("__ROWS__", "".join(rows)))
    return out.name


PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>回测研究 · 运行记录</title>
<style>
body{margin:4vw;background:#f4f7f7;color:#19313c;font:15px system-ui}
small{letter-spacing:2px;color:#186d64}section{overflow:auto;max-height:65vh;border-radius:12px}
table{background:white;border-collapse:collapse;width:100%;white-space:nowrap;font-size:14px}
th{background:#143d46;position:sticky;top:0;color:white;cursor:pointer}
th,td{padding:14px;text-align:left;border-bottom:1px solid #dde6e6}
td:nth-child(n+7){text-align:right;font-variant-numeric:tabular-nums}
td:last-child{font:12px monospace;color:#566a7a}tr:hover{background:#edf9f6}
input{padding:12px;width:min(70%,400px);border:1px solid #c6d3d2;border-radius:8px;margin:12px 12px 18px 0}
</style>
<small>FUTU QUANT BOT / REPLAY</small><h1>离线回测记录</h1>
<p>每行独立计算。比较前请核对时段、日期、仓位、费用和滑点。点击列名排序。</p>
<input type="search" aria-label="筛选记录" placeholder="搜索标的、策略、日期或运行 ID"><output></output>
<section><table><thead><tr><th>标的<th>策略<th>时段<th>美东日期<th>样本<th>仓位<th>固定/每股/最低/平台 $<th>滑点 bp<th>成交<th>净盈亏 $<th>收益率<th>最大回撤<th>信号周期<th>成交模型<th>量上限 %<th>批次<th>存储<th>运行 ID
</tr></thead><tbody>__ROWS__</tbody></table></section>
<p>查看逐根曲线可使用 <code>uv run python -m futu_quant_bot report --run-id RUN_ID --chart</code></p>
<script>
const body=document.querySelector('tbody'), rows=[...body.rows], search=document.querySelector('input');
function filter(){
 let count=0;
 for(const row of rows){
   row.hidden=!row.textContent.toLowerCase().includes(search.value.toLowerCase());
   if(!row.hidden)count++;
 }
 document.querySelector('output').textContent=count+' / '+rows.length+' 条记录';
}
search.oninput=filter;filter();
let column=-1,direction=1;
document.querySelectorAll('th').forEach((th,i)=>th.onclick=()=>{
 direction=column===i?-direction:1;column=i;
 rows.sort((a,b)=>{
  const x=a.cells[i].textContent,y=b.cells[i].textContent;
  if(x==='—'||y==='—')return Number(x==='—')-Number(y==='—');
  return direction*((i>=7&&i<=11)||i===14?parseFloat(x)-parseFloat(y):x.localeCompare(y));
 });
 body.replaceChildren(...rows);
});
</script></html>"""
