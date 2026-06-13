"""
Elite Dangerous Status Dashboard
Reads all local ED status files and displays them in a rich terminal UI.
Run with:  python ed_dashboard.py
Options:
  --web        launch a Flask web dashboard instead (visit http://localhost:5000)
  --once       print once and exit (no live refresh)
  --dir PATH   override the journal directory
"""

import json
import os
import sys
import glob
import time
import argparse
import threading
from datetime import datetime
from pathlib import Path

# ─── File locations ────────────────────────────────────────────────────────────

def get_journal_dir() -> Path:
    """Return the default ED journal directory for the current OS."""
    if sys.platform == "win32":
        base = Path(os.environ.get("USERPROFILE", "~")).expanduser()
        return base / "Saved Games" / "Frontier Developments" / "Elite Dangerous"
    # Linux (Proton/Wine)
    return Path.home() / ".steam/steam/steamapps/compatdata/359320/pfx" \
           / "drive_c/users/steamuser/Saved Games/Frontier Developments/Elite Dangerous"

STATUS_FILES = [
    "Status.json",
    "Cargo.json",
    "Market.json",
    "Outfitting.json",
    "Shipyard.json",
    "NavRoute.json",
    "ModulesInfo.json",
    "Backpack.json",
    "ShipLocker.json",
]

# ─── Status flag decoder ───────────────────────────────────────────────────────

STATUS_FLAGS = {
    0:  "Docked",
    1:  "Landed",
    2:  "Landing Gear Down",
    3:  "Shields Up",
    4:  "Supercruise",
    5:  "FlightAssist Off",
    6:  "Hardpoints Deployed",
    7:  "In Wing",
    8:  "Lights On",
    9:  "Cargo Scoop Deployed",
    10: "Silent Running",
    11: "Scooping Fuel",
    12: "Srv Handbrake",
    13: "Srv Using Turret View",
    14: "Srv Turret Retracted",
    15: "Srv DriveAssist",
    16: "FSD MassLocked",
    17: "FSD Charging",
    18: "FSD Cooldown",
    19: "Low Fuel (<25%)",
    20: "Overheating (>100%)",
    21: "Has Lat Long",
    22: "IsInDanger",
    23: "Being Interdicted",
    24: "In MainShip",
    25: "In Fighter",
    26: "In SRV",
    27: "HUD in Analysis Mode",
    28: "Night Vision",
    29: "Altitude from Average Radius",
    30: "FSD Jump",
    31: "Srv High Beam",
}

FLAGS2 = {
    0:  "On Foot",
    1:  "In Taxi",
    2:  "In Multicrew",
    3:  "On Foot In Station",
    4:  "On Foot On Planet",
    5:  "Aim Down Sight",
    6:  "Low Oxygen",
    7:  "Low Health",
    8:  "Cold",
    9:  "Hot",
    10: "Very Cold",
    11: "Very Hot",
    12: "Glide Mode",
    13: "On Foot In Hangar",
    14: "On Foot Social Space",
    15: "On Foot Exterior",
    16: "Breathable Atmosphere",
}

def decode_flags(flags: int, flag_map: dict) -> list:
    return [name for bit, name in flag_map.items() if flags & (1 << bit)]

# ─── Data reader ──────────────────────────────────────────────────────────────

def read_json_file(path: Path) -> dict | None:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return None

def get_latest_journal(journal_dir: Path) -> Path | None:
    files = list(journal_dir.glob("Journal.*.log"))
    return max(files, key=lambda p: p.stat().st_mtime) if files else None

def get_current_system(journal_dir: Path) -> dict:
    journal = get_latest_journal(journal_dir)
    if not journal:
        return {}
    state = {}
    try:
        with open(journal, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                match ev.get("event"):
                    case "Commander":
                        state["commander"] = ev.get("Name")
                    case "LoadGame":
                        state["ship"] = ev.get("Ship_Localised") or ev.get("Ship", "")
                        state["ship_name"] = ev.get("ShipName", "")
                        state["commander"] = ev.get("Commander")
                        state["credits"] = ev.get("Credits")
                    case "FSDJump" | "Location" | "CarrierJump":
                        state["system"] = ev.get("StarSystem")
                        state["system_address"] = ev.get("SystemAddress")
                        state["star_class"] = ev.get("StarClass", "")
                        state["economy"] = ev.get("SystemEconomy_Localised", "")
                        state["security"] = ev.get("SystemSecurity_Localised", "")
                        state["population"] = ev.get("Population")
                        state["station"] = None
                        state["body"] = None
                    case "Docked":
                        state["station"] = ev.get("StationName")
                        state["station_type"] = ev.get("StationType", "")
                    case "Undocked":
                        state["station"] = None
                    case "ApproachBody" | "Touchdown":
                        state["body"] = ev.get("Body")
                    case "LeaveBody" | "Liftoff":
                        state["body"] = None
                    case "Died":
                        state["system"] = None
                        state["station"] = None
    except Exception:
        pass
    return state

def read_all_status(journal_dir: Path) -> dict:
    data = {}
    for filename in STATUS_FILES:
        path = journal_dir / filename
        content = read_json_file(path)
        key = filename.replace(".json", "").lower()
        data[key] = content
    data["journal"] = get_current_system(journal_dir)
    return data

# ─── Terminal dashboard (using rich) ─────────────────────────────────────────

def run_terminal(journal_dir: Path, once: bool):
    try:
        from rich.console import Console
        from rich.table import Table
        from rich.panel import Panel
        from rich.columns import Columns
        from rich.text import Text
        from rich import box
        from rich.live import Live
        from rich.layout import Layout
    except ImportError:
        print("Installing 'rich'...")
        os.system(f"{sys.executable} -m pip install rich -q")
        from rich.console import Console
        from rich.table import Table
        from rich.panel import Panel
        from rich.columns import Columns
        from rich.text import Text
        from rich import box
        from rich.live import Live

    console = Console()

    ORANGE  = "bold dark_orange"
    CYAN    = "bold cyan"
    DIM     = "dim white"
    GREEN   = "bold green"
    RED     = "bold red"
    YELLOW  = "bold yellow"

    def fmt_credits(n):
        if n is None: return "—"
        if n >= 1_000_000_000: return f"{n/1_000_000_000:.2f} B"
        if n >= 1_000_000:     return f"{n/1_000_000:.2f} M"
        if n >= 1_000:         return f"{n/1_000:.1f} K"
        return str(n)

    def make_layout(data: dict):
        journal  = data.get("journal", {})
        status   = data.get("status") or {}
        cargo    = data.get("cargo") or {}
        navroute = data.get("navroute") or {}
        modules  = data.get("modulesinfo") or {}
        backpack = data.get("backpack") or {}

        flags   = status.get("Flags", 0)
        flags2  = status.get("Flags2", 0)
        active  = decode_flags(flags, STATUS_FLAGS)
        active2 = decode_flags(flags2, FLAGS2)
        fuel    = status.get("Fuel", {})
        heat    = status.get("Heat", 0)
        oxygen  = status.get("Oxygen", 0)
        health  = status.get("Health", 0)
        grav    = status.get("Gravity", 0)
        cargo_t = status.get("Cargo", 0)
        legal   = status.get("LegalState", "—")
        lat     = status.get("Latitude")
        lon     = status.get("Longitude")
        alt     = status.get("Altitude")
        heading = status.get("Heading")
        sel_body = status.get("SelectedWingman") or status.get("Focus", "—")

        ts = status.get("timestamp", "")

        panels = []

        # ── Commander / System ─────────────────────────────────────────────
        t = Table.grid(padding=(0, 2))
        t.add_column(style=DIM, justify="right")
        t.add_column(style=CYAN)
        t.add_row("CMDR",     journal.get("commander") or "—")
        t.add_row("Ship",     f"{journal.get('ship','—')}  {journal.get('ship_name','')}")
        t.add_row("Credits",  fmt_credits(journal.get("credits")))
        t.add_row("System",   journal.get("system") or "—")
        t.add_row("Star",     journal.get("star_class") or "—")
        t.add_row("Security", journal.get("security") or "—")
        t.add_row("Economy",  journal.get("economy") or "—")
        pop = journal.get("population")
        t.add_row("Pop.",     f"{pop:,}" if pop else "—")
        t.add_row("Station",  journal.get("station") or "—")
        t.add_row("Body",     journal.get("body") or "—")
        panels.append(Panel(t, title="[bold]◈ CMDR & LOCATION", border_style="dark_orange"))

        # ── Live Status ────────────────────────────────────────────────────
        t2 = Table.grid(padding=(0, 2))
        t2.add_column(style=DIM, justify="right")
        t2.add_column()
        fm  = fuel.get("FuelMain", 0)
        fr  = fuel.get("FuelReservoir", 0)
        bar = lambda v, total, w=20: "[green]" + "█" * int(v/total*w) + "[dim]" + "░" * (w - int(v/total*w)) + "[/]" if total else "—"
        t2.add_row("Fuel Main",  f"{bar(fm,32)} {fm:.1f} t")
        t2.add_row("Fuel Res",   f"{bar(fr,0.63)} {fr:.2f} t")
        t2.add_row("Heat",       f"{bar(heat,1)} {heat*100:.0f}%")
        t2.add_row("Cargo",      f"{cargo_t} t")
        t2.add_row("Legal",      f"[{'green' if legal=='Clean' else 'red'}]{legal}[/]")
        if lat is not None:
            t2.add_row("Lat/Lon",  f"{lat:.4f} / {lon:.4f}")
        if alt is not None:
            t2.add_row("Altitude", f"{alt:.0f} m")
        if heading is not None:
            t2.add_row("Heading",  f"{heading}°")
        if oxygen:
            t2.add_row("O₂",       f"{oxygen*100:.0f}%")
        if health:
            t2.add_row("Health",   f"{health*100:.0f}%")
        if grav:
            t2.add_row("Gravity",  f"{grav:.2f} g")
        t2.add_row("Updated",    ts[11:19] if len(ts) > 18 else ts)
        panels.append(Panel(t2, title="[bold]◈ LIVE STATUS", border_style="dark_orange"))

        # ── Active Flags ───────────────────────────────────────────────────
        all_flags = active + active2
        flag_text = Text()
        for f in all_flags:
            flag_text.append(f"  ● {f}\n", style="green")
        if not all_flags:
            flag_text.append("  (none)", style=DIM)
        panels.append(Panel(flag_text, title="[bold]◈ ACTIVE FLAGS", border_style="dark_orange"))

        # ── Cargo manifest ─────────────────────────────────────────────────
        inventory = cargo.get("Inventory", [])
        if inventory:
            ct = Table("Item", "Qty", "Stolen", box=box.SIMPLE, style=DIM)
            ct.columns[0].style = "white"
            ct.columns[1].style = CYAN
            ct.columns[2].style = "red"
            for item in sorted(inventory, key=lambda x: -x.get("Count", 0)):
                ct.add_row(
                    item.get("Name_Localised") or item.get("Name", ""),
                    str(item.get("Count", 0)),
                    str(item.get("Stolen", 0)) if item.get("Stolen") else "—",
                )
            panels.append(Panel(ct, title="[bold]◈ CARGO", border_style="dark_orange"))

        # ── Nav Route ──────────────────────────────────────────────────────
        route = navroute.get("Route", [])
        if route:
            rt = Table("#", "System", "Star", box=box.SIMPLE, style=DIM)
            rt.columns[0].style = DIM
            rt.columns[1].style = "white"
            rt.columns[2].style = YELLOW
            for i, hop in enumerate(route, 1):
                rt.add_row(str(i), hop.get("StarSystem", ""), hop.get("StarClass", ""))
            panels.append(Panel(rt, title=f"[bold]◈ NAV ROUTE ({len(route)} hops)", border_style="dark_orange"))

        # ── Modules ────────────────────────────────────────────────────────
        mod_list = modules.get("Modules", [])
        if mod_list:
            mt = Table("Slot", "Module", "Health", "Power", box=box.SIMPLE, style=DIM)
            mt.columns[2].style = GREEN
            mt.columns[3].style = CYAN
            for m in mod_list[:16]:  # cap for display
                mt.add_row(
                    m.get("Slot", ""),
                    m.get("Item_Localised") or m.get("Item", ""),
                    f"{m.get('Health',0)*100:.0f}%" if "Health" in m else "—",
                    f"{m.get('Power',0):.1f} MW" if "Power" in m else "—",
                )
            panels.append(Panel(mt, title="[bold]◈ MODULES", border_style="dark_orange"))

        # ── Backpack ───────────────────────────────────────────────────────
        bp_inv = backpack.get("Items", []) or backpack.get("Consumables", [])
        if bp_inv:
            bt = Table("Item", "Qty", "Type", box=box.SIMPLE, style=DIM)
            bt.columns[0].style = "white"
            bt.columns[1].style = CYAN
            for item in bp_inv[:10]:
                bt.add_row(
                    item.get("Name_Localised") or item.get("Name", ""),
                    str(item.get("Count", 1)),
                    item.get("Type", "—"),
                )
            panels.append(Panel(bt, title="[bold]◈ BACKPACK", border_style="dark_orange"))

        return Columns(panels, equal=False, expand=True)

    def render(data):
        now = datetime.now().strftime("%H:%M:%S")
        header = Panel(
            f"[bold dark_orange]ELITE DANGEROUS  [dim]|[/]  [cyan]Status Dashboard[/]  [dim]|[/]  [dim]{now}[/]",
            style="on grey7", border_style="dark_orange"
        )
        console.clear()
        console.print(header)
        console.print(make_layout(data))
        console.print(f"[dim]  Journal dir: {journal_dir}   Ctrl+C to quit[/]")

    if once:
        render(read_all_status(journal_dir))
        return

    with Live(console=console, refresh_per_second=1, screen=True) as live:
        while True:
            data = read_all_status(journal_dir)
            now = datetime.now().strftime("%H:%M:%S")
            header = Panel(
                f"[bold dark_orange]ELITE DANGEROUS  [dim]|[/]  [cyan]Status Dashboard[/]  [dim]|[/]  [dim]{now}  (live, refreshes every 1s)[/]",
                style="on grey7", border_style="dark_orange"
            )
            from rich.console import Group
            live.update(Group(header, make_layout(data)))
            time.sleep(1)

# ─── Web dashboard ─────────────────────────────────────────────────────────────

WEB_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Elite Dangerous — Status</title>
<style>
  @import url('https://fonts.googleapis.com/css2?family=Orbitron:wght@400;700;900&family=Share+Tech+Mono&display=swap');
  :root{
    --bg:#050a0f; --panel:#090f17; --border:#1a3a4a; --accent:#ff6a00;
    --cyan:#00d4ff; --green:#00ff88; --red:#ff3040; --dim:#3a5a6a;
    --text:#c8e8f0;
  }
  *{box-sizing:border-box;margin:0;padding:0}
  body{background:var(--bg);color:var(--text);font-family:'Share Tech Mono',monospace;
       font-size:13px;padding:12px;min-height:100vh;
       background-image:repeating-linear-gradient(0deg,transparent,transparent 29px,#0a1520 29px,#0a1520 30px);}
  h1{font-family:'Orbitron',sans-serif;color:var(--accent);letter-spacing:.2em;
     font-size:1.4rem;text-transform:uppercase;margin-bottom:2px;}
  .subtitle{color:var(--dim);letter-spacing:.1em;font-size:.75rem;margin-bottom:14px;}
  .grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:10px;}
  .card{background:var(--panel);border:1px solid var(--border);padding:14px;position:relative;}
  .card::before{content:'';position:absolute;top:0;left:0;right:0;height:2px;background:var(--accent);}
  .card-title{font-family:'Orbitron',sans-serif;color:var(--accent);font-size:.65rem;
              letter-spacing:.2em;text-transform:uppercase;margin-bottom:10px;padding-bottom:6px;
              border-bottom:1px solid var(--border);}
  .row{display:flex;justify-content:space-between;align-items:center;padding:2px 0;}
  .label{color:var(--dim);}
  .value{color:var(--cyan);}
  .green{color:var(--green);}
  .red{color:var(--red);}
  .orange{color:var(--accent);}
  .bar-wrap{display:flex;align-items:center;gap:6px;width:100%;}
  .bar-track{flex:1;height:6px;background:#0a1a24;border:1px solid var(--border);}
  .bar-fill{height:100%;background:var(--green);transition:width .4s;}
  .bar-fill.hot{background:var(--red);}
  .flag{display:inline-block;padding:1px 6px;margin:2px;background:#0d1f2d;
        border:1px solid var(--border);color:var(--green);font-size:.75rem;}
  table{width:100%;border-collapse:collapse;}
  td{padding:2px 4px;}
  td:first-child{color:var(--dim);}
  td:last-child{color:var(--cyan);text-align:right;}
  tr:nth-child(even){background:#070d14;}
  #ts{color:var(--dim);font-size:.72rem;margin-top:10px;}
  #error{color:var(--red);margin:10px 0;}
</style>
</head>
<body>
<h1>◈ Elite Dangerous</h1>
<div class="subtitle">STATUS DASHBOARD — live refresh every 2s</div>
<div id="error"></div>
<div class="grid" id="grid">Loading…</div>
<div id="ts"></div>
<script>
function bar(v,max,hot=false){
  const pct=max>0?Math.min(100,v/max*100):0;
  const cls=hot&&pct>80?'bar-fill hot':'bar-fill';
  return `<div class="bar-wrap"><div class="bar-track"><div class="${cls}" style="width:${pct.toFixed(1)}%"></div></div>${v.toFixed?v.toFixed(2):v}</div>`;
}
function fmtCredits(n){
  if(!n)return '—';
  if(n>=1e9)return (n/1e9).toFixed(2)+' B';
  if(n>=1e6)return (n/1e6).toFixed(2)+' M';
  if(n>=1e3)return (n/1e3).toFixed(1)+' K';
  return n;
}
function row(label,value,cls=''){
  return `<div class="row"><span class="label">${label}</span><span class="value ${cls}">${value}</span></div>`;
}
async function refresh(){
  try{
    const r=await fetch('/api/status');
    const d=await r.json();
    document.getElementById('error').textContent='';
    render(d);
  }catch(e){document.getElementById('error').textContent='Error: '+e.message;}
}
function render(d){
  const j=d.journal||{}, s=d.status||{}, c=d.cargo||{};
  const fuel=s.Fuel||{}, flags=d.flags||[], flags2=d.flags2||[];
  const grid=document.getElementById('grid');
  let html='';

  // CMDR card
  html+=`<div class="card"><div class="card-title">◈ Commander & Location</div>`;
  html+=row('CMDR',j.commander||'—');
  html+=row('Ship',(j.ship||'—')+' '+(j.ship_name||''));
  html+=row('Credits',fmtCredits(j.credits));
  html+=row('System',`<span class="orange">${j.system||'—'}</span>`);
  html+=row('Star Class',j.star_class||'—');
  html+=row('Security',j.security||'—');
  html+=row('Economy',j.economy||'—');
  html+=row('Population',j.population?j.population.toLocaleString():'—');
  html+=row('Station',j.station||'—');
  html+=row('Body',j.body||'—');
  html+='</div>';

  // Live status card
  html+=`<div class="card"><div class="card-title">◈ Live Status</div>`;
  html+=`<div class="row"><span class="label">Fuel Main</span>${bar(fuel.FuelMain||0,32)}</div>`;
  html+=`<div class="row"><span class="label">Fuel Res</span>${bar(fuel.FuelReservoir||0,0.63)}</div>`;
  const heat=(s.Heat||0)*100;
  html+=`<div class="row"><span class="label">Heat</span>${bar(heat,100,true)}</div>`;
  html+=row('Cargo',(s.Cargo||0)+' t');
  const legal=s.LegalState||'—';
  html+=row('Legal',`<span class="${legal==='Clean'?'green':'red'}">${legal}</span>`);
  if(s.Latitude!=null) html+=row('Lat/Lon',s.Latitude.toFixed(4)+' / '+s.Longitude.toFixed(4));
  if(s.Altitude!=null) html+=row('Altitude',s.Altitude.toFixed(0)+' m');
  if(s.Heading!=null)  html+=row('Heading',s.Heading+'°');
  if(s.Oxygen)   html+=row('Oxygen',(s.Oxygen*100).toFixed(0)+'%');
  if(s.Health)   html+=row('Health',(s.Health*100).toFixed(0)+'%');
  if(s.Gravity)  html+=row('Gravity',s.Gravity.toFixed(2)+' g');
  html+='</div>';

  // Flags card
  const allFlags=[...flags,...flags2];
  html+=`<div class="card"><div class="card-title">◈ Active Flags</div>`;
  html+=allFlags.length
    ? allFlags.map(f=>`<span class="flag">${f}</span>`).join('')
    : '<span style="color:var(--dim)">(none)</span>';
  html+='</div>';

  // Cargo card
  const inv=(c.Inventory||[]).sort((a,b)=>b.Count-a.Count);
  if(inv.length){
    html+=`<div class="card"><div class="card-title">◈ Cargo (${c.Count||0} t)</div><table>`;
    inv.forEach(i=>{
      html+=`<tr><td>${i.Name_Localised||i.Name}</td><td>${i.Count} t</td><td style="color:var(--red)">${i.Stolen?i.Stolen+' stolen':''}</td></tr>`;
    });
    html+='</table></div>';
  }

  // Nav route
  const route=(d.navroute||{}).Route||[];
  if(route.length){
    html+=`<div class="card"><div class="card-title">◈ Nav Route (${route.length} hops)</div><table>`;
    route.forEach((h,i)=>{
      html+=`<tr><td>${i+1}</td><td class="orange">${h.StarSystem}</td><td>${h.StarClass}</td></tr>`;
    });
    html+='</table></div>';
  }

  // Modules
  const mods=((d.modulesinfo||{}).Modules||[]).slice(0,18);
  if(mods.length){
    html+=`<div class="card"><div class="card-title">◈ Ship Modules</div><table>`;
    mods.forEach(m=>{
      const hp=m.Health!=null?(m.Health*100).toFixed(0)+'%':'—';
      const pw=m.Power!=null?m.Power.toFixed(1)+' MW':'—';
      html+=`<tr><td>${m.Item_Localised||m.Item}</td><td>${hp}</td><td>${pw}</td></tr>`;
    });
    html+='</table></div>';
  }

  // Market (top items)
  const mkt=((d.market||{}).Items||[]).slice(0,12);
  if(mkt.length){
    html+=`<div class="card"><div class="card-title">◈ Market (last visited)</div><table>`;
    mkt.forEach(item=>{
      html+=`<tr><td>${item.Name_Localised||item.Name}</td><td class="green">${item.BuyPrice?item.BuyPrice.toLocaleString()+' ⊡':''}</td><td class="orange">${item.SellPrice?item.SellPrice.toLocaleString()+' ⊡':''}</td></tr>`;
    });
    html+='</table></div>';
  }

  grid.innerHTML=html;
  document.getElementById('ts').textContent='Last updated: '+new Date().toLocaleTimeString();
}
refresh();
setInterval(refresh,2000);
</script>
</body>
</html>"""

def run_web(journal_dir: Path):
    try:
        from flask import Flask, jsonify
    except ImportError:
        print("Installing flask...")
        os.system(f"{sys.executable} -m pip install flask -q")
        from flask import Flask, jsonify

    app = Flask(__name__)

    @app.route("/")
    def index():
        return WEB_HTML

    @app.route("/api/status")
    def api_status():
        data = read_all_status(journal_dir)
        status = data.get("status") or {}
        data["flags"]  = decode_flags(status.get("Flags", 0),  STATUS_FLAGS)
        data["flags2"] = decode_flags(status.get("Flags2", 0), FLAGS2)
        return jsonify(data)

    print(f"\n  Elite Dangerous Web Dashboard")
    print(f"  Open → http://localhost:5000\n")
    app.run(host="0.0.0.0", port=5000, debug=False)

# ─── Entry point ───────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Elite Dangerous Status Dashboard")
    parser.add_argument("--web",  action="store_true", help="Launch web dashboard on port 5000")
    parser.add_argument("--once", action="store_true", help="Print once and exit")
    parser.add_argument("--dir",  type=str, default=None, help="Override journal directory path")
    args = parser.parse_args()

    journal_dir = Path(args.dir) if args.dir else get_journal_dir()

    if not journal_dir.exists():
        print(f"[!] Journal directory not found:\n    {journal_dir}")
        print("    Use --dir PATH to specify a custom location.")
        sys.exit(1)

    print(f"  Using journal dir: {journal_dir}")

    if args.web:
        run_web(journal_dir)
    else:
        try:
            run_terminal(journal_dir, once=args.once)
        except KeyboardInterrupt:
            print("\nDone.")

if __name__ == "__main__":
    main()