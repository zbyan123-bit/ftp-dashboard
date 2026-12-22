"""Build index.html from template.html and data/*.json.

Run:  python3 build.py
Daily inputs (appended by the morning check-in): data/rides.json, data/whoop.json, data/week.json.
Everything in data/static.json is a snapshot from 20 Nov 2026 and is not recomputed here.
"""
import json, datetime as dt, pathlib

ROOT = pathlib.Path(__file__).parent
FTP = 275  # working FTP in W. Change here when FTP changes.
KG = 71  # body weight for W/kg. Change when the athlete gives a new weight.
GOAL_WKG = 4.3  # target W/kg
GOAL_BY = 'June 2027'
D = dt.date.fromisoformat
load = lambda f: json.loads((ROOT / 'data' / f).read_text(encoding='utf-8'))

static = load('static.json')
base = load('fitness_base.json')
rides = sorted(load('rides.json'), key=lambda r: r['date'])
try:  # prefer NP from the full 1-second power data (ride_metrics.json) when the sync job has it
    _met = load('ride_metrics.json')
    for _r in rides:
        _m = _met.get(str(_r.get('strava_id')))
        if _m and _m.get('np'):
            _r['np'] = _m['np']
except FileNotFoundError:
    pass
whoop = sorted(load('whoop.json'), key=lambda r: r['date'])
week = sorted(load('week.json'), key=lambda r: r['date'])


def tss(r):
    np_ = r.get('np') or r.get('avg_w')
    return r['moving_h'] * (np_ / FTP) ** 2 * 100


# ---- daily load per date (rides after the base series)
day_load, day_rides = {}, {}
for r in rides:
    day_load[r['date']] = day_load.get(r['date'], 0) + tss(r)
    day_rides.setdefault(r['date'], []).append(r)

# ---- as-of date: latest ride or WHOOP morning
asof = max([base[-1]['date']] + [r['date'] for r in rides] + [w['date'] for w in whoop])

# ---- fitness (CTL 42 d, ATL 7 d)
# From the first day with full 1-second ride analysis (data/ride_metrics.json) the daily load is
# recomputed from that data; days before it keep the older series in fitness_base.json.
try:
    _met_all = {k: v for k, v in load('ride_metrics.json').items() if 'mmp' in v}
except FileNotFoundError:
    _met_all = {}
met_load = {}
for _m in _met_all.values():
    met_load[_m['date']] = met_load.get(_m['date'], 0) + _m['moving_s'] / 3600 * (_m['np'] / FTP) ** 2 * 100
met_ids = {int(k) for k in _met_all}
for r in rides:  # rides not analysed yet (new today) fall back to rides.json
    if r.get('strava_id') not in met_ids:
        met_load[r['date']] = met_load.get(r['date'], 0) + tss(r)
day_load = dict(met_load) if met_load else day_load
cut = min(_m['date'] for _m in _met_all.values()) if _met_all else None
base_cut = [dict(r) for r in base if cut is None or r['date'] < cut]
fd = base_cut if base_cut else [dict(r) for r in base]
c, a = fd[-1]['ctl'], fd[-1]['atl']
day = D(fd[-1]['date']) + dt.timedelta(1)
while day <= D(asof):
    ds = day.isoformat(); l = day_load.get(ds, 0.0)
    c += (l - c) / 42; a += (l - a) / 7
    fd.append(dict(date=ds, load=round(l, 1), ctl=round(c, 1), atl=round(a, 1), tsb=round(c - a, 1)))
    day += dt.timedelta(1)
fdm = {r['date']: r for r in fd}

# ---- WHOOP: fill load of the day before
for w in whoop:
    if w.get('load_day_before') is None:
        prev = (D(w['date']) - dt.timedelta(1)).isoformat()
        w['load_day_before'] = round(fdm[prev]['load']) if prev in fdm else None

# ---- week: fill actuals from rides for dates after 20 Nov
def hm(h):
    m = round(h * 60); return f'{m // 60}:{m % 60:02d}'

seen = {r['date'] for r in week}
for d in day_rides:  # rides on dates with no plan row
    if d not in seen and d > '2026-11-20':
        week.append(dict(date=d, dow=D(d).strftime('%a'), type='ride', plan='(not in plan)', planned_h_max=0,
                         indoor=False, actual_h=None, np=None, max_w=None, tss=None, actual='', flags='', status='upcoming'))
week.sort(key=lambda r: r['date'])
for r in week:
    d = r['date']
    if d <= '2026-11-20' or d > asof:
        continue
    rs = day_rides.get(d, [])
    if not rs:
        if d < asof or (d == asof and any(w['date'] > d for w in whoop)):
            r.update(actual_h=0, np=None, max_w=None, tss=None, actual='No ride', flags='',
                     status='on plan' if r['type'] == 'rest' else 'skipped')
        continue
    h = sum(x['moving_h'] for x in rs); t = sum(tss(x) for x in rs)
    np_ = round((sum(x['moving_h'] * (x.get('np') or x['avg_w']) ** 4 for x in rs) / h) ** 0.25)
    mw = max((x.get('max_w') or 0) for x in rs) or None
    ind = all(x.get('indoor') for x in rs)
    flags = []
    is_test = 'ftp test' in (r.get('short') or r['plan']).lower()
    if r['type'] == 'rest': flags.append('rest day ridden')
    if r['planned_h_max'] and h > r['planned_h_max'] + 0.1 and not is_test: flags.append('longer than planned')
    if mw and mw >= 500 and not is_test: flags.append('kick over 500 W')
    status = 'rest ridden' if r['type'] == 'rest' else ('off plan' if 'longer than planned' in flags else 'on plan')
    r.update(actual_h=round(h, 2), np=np_, max_w=mw, tss=round(t), indoor=ind,
             actual=('Indoor ' if ind else '') + f'{hm(h)} at NP {np_} W' + (f' ({len(rs)} rides)' if len(rs) > 1 else ''),
             flags=', '.join(flags), status=status)

# ---- "Today" panel at the top of the page
import html as _h

def fday(s):
    d = D(s); return f'{d:%a} {d.day} {d:%b}'

def today_panel():
    last = fd[-1]
    w = whoop[-1] if whoop else None
    ad = D(asof); mon = ad - dt.timedelta(ad.weekday())
    wk_r = [r for r in week if mon.isoformat() <= r['date'] <= asof and (r.get('actual_h') or 0) > 0]
    wk_tss = sum(fdm[(mon + dt.timedelta(i)).isoformat()]['load'] for i in range((ad - mon).days + 1)
                 if (mon + dt.timedelta(i)).isoformat() in fdm)
    wk_h = sum(r['actual_h'] for r in wk_r)
    lr = rides[-1] if rides else None
    nxt = next((r for r in week if r['status'] == 'upcoming' and r['date'] >= asof), None)
    cards = []
    if w:
        rc = w['recovery']; cls = 'ok' if rc >= 66 else ('warn' if rc >= 50 else 'bad')
        cards.append(('WHOOP recovery', f'<span class="{cls}">{rc}%</span>',
                      f'{fday(w["date"])} · HRV {w["hrv"]} · RHR {w["rhr"]}'))
        cards.append(('Sleep', f'{w["asleep_h"]:.1f} h', f'bed {w["bedtime"]} · {w["sleep_perf"]}% performance'))
    tsb = last['tsb']; tcls = 'ok' if tsb >= -10 else ('warn' if tsb >= -25 else 'bad')
    cards.append(('Form (TSB)', f'<span class="{tcls}">{int(tsb + 0.5) if tsb >= 0 else -int(-tsb + 0.5):+d}</span>', f'fitness {last["ctl"]:.0f} · fatigue {last["atl"]:.0f}'))
    n_r = sum(1 for x in rides if mon.isoformat() <= x['date'] <= asof)
    cards.append(('This week', f'{wk_tss:.0f} TSS', f'{wk_h:.1f} h · {n_r} ride{"s" if n_r != 1 else ""} since {fday(mon.isoformat())}'))
    g = ''.join((f'<div class="t-c t-btn" id="t-form" role="button" tabindex="0" aria-label="Form (TSB): open the form chart">' if l == 'Form (TSB)' else '<div class="t-c">')
                + f'<div class="l">{l}</div><div class="v">{v}</div><div class="s">{_h.escape(s)}</div></div>' for l, v, s in cards)
    fx = ('<script>(function(){var b=document.getElementById("t-form");if(!b)return;'
          'function go(){var s=document.getElementById("form");if(!s)return;if(s.classList.contains("mc")){document.querySelectorAll(".fd section.mc").forEach(function(o){if(o!==s)o.classList.add("closed");});}s.classList.remove("closed");requestAnimationFrame(function(){s.scrollIntoView({behavior:"smooth",block:"start"});});}'
          'b.addEventListener("click",go);b.addEventListener("keydown",function(e){if(e.key==="Enter"||e.key===" "){e.preventDefault();go();}});})();</script>')
    parts = [f'<div class="t-h"><b>Today</b><span>updated {fday(asof)}</span></div>', f'<div class="t-g">{g}</div>', fx]
    if lr:
        t_ = tss(lr)
        parts.append(f'<div class="t-n"><b>Last ride · {fday(lr["date"])}</b>{hm(lr["moving_h"])} · NP {lr.get("np") or lr["avg_w"]} W · {t_:.0f} TSS</div>')
    return '<div class="today">' + ''.join(parts) + '</div>'

def cal_kind(r):
    ti = (r.get('short') or r['plan'].split(' (')[0].split('. ')[0]).lower()
    if r['type'] == 'rest': return 'rest'
    if 'ftp test' in ti or 'ftp retest' in ti: return 'test'
    if any(k in ti for k in ('sweet spot', 'threshold', 'vo2', 'over-under', 'quality')): return 'hard'
    return 'easy'

KIND_NAME = {'rest': 'Rest', 'easy': 'Endurance', 'hard': 'Quality', 'test': 'FTP test'}

def ride_html(r):
    if not r.get('ride_sum'): return ''
    q = json.loads(r['ride_sum'])
    kv = lambda a, b: f'<span class="kv"><span>{a}</span><b>{b}</b></span>'
    h = '<div class="pbk"><span class="ks">' + kv('Time', hm(r['actual_h'])) + ''.join(kv(*x) for x in q['m']) + '</span>'
    if q['reps']:
        h += '<span class="ks rp"><span class="kv rh"><span>Efforts</span><span>W · bpm</span></span>' + ''.join(kv(f'{int(s // 60)}:{int(s % 60):02d}', f'{w:.0f}' + (f' · {hr:.0f}' if hr else '')) for s, w, hr in q['reps']) + '</span>'
    return h + '</div>' + (f'<p class="wa">{_h.escape(r["flags"])}</p>' if r.get('flags') else '')

def week_panel():
    """Month calendar of the plan (Mon-Sun grid). Tap a day for its details. Arrows switch month."""
    try:
        notes = load('week_notes.json')
    except FileNotFoundError:
        notes = {}
    esc = _h.escape
    byd = {r['date']: r for r in week}
    if not byd:
        return ''
    nxt = next((r for r in week if r['status'] == 'upcoming' and r['date'] >= asof), None)
    months = sorted({r['date'][:7] for r in week})
    a0 = D(asof)
    # open on the month of the next planned day; in the last week of a month, open on the next month if it has a plan
    cur = (nxt['date'][:7] if nxt else months[-1])
    nm = (a0.replace(day=28) + dt.timedelta(5)).replace(day=1)
    if (nm - a0).days <= 7 and nm.strftime('%Y-%m') in months:
        cur = nm.strftime('%Y-%m')
    draft_from = next((r['date'] for r in week if r['status'] == 'upcoming' and ('ftp test' in r['plan'].lower() or 'ftp retest' in r['plan'].lower())), None)

    def cell(d, in_m, sel):
        r = byd.get(d)
        dd = D(d)
        cls = ['cd'] + ([] if in_m else ['out']) + (['sel'] if sel else [])
        if not r:
            return f'<button type="button" class="{" ".join(cls)} k-none" data-d="{d}" onclick="calSel(this)"><span class="n">{dd.day}</span></button>'
        k = cal_kind(r)
        past = r['status'] != 'upcoming'
        st = {'on plan': 'ok', 'off plan': 'warn', 'rest ridden': 'bad', 'skipped': 'warn'}.get(r['status'], '')
        title = r.get('short') or r['plan'].split(' (')[0].split('. ')[0]
        lab = 'Rest' if k == 'rest' else title.split(',')[0]
        if past:
            hrs = f'{r["actual_h"]:.1f} h' if r.get('actual_h') else ''
        else:
            hrs = '' if k == 'rest' else f'{r["planned_h_max"]:g} h'
        cls += [f'k-{k}'] + ([f'st-{st}'] if st else []) + (['nx'] if nxt and d == nxt['date'] else [])
        dot = '<i class="sd"></i>' if st else ''
        return (f'<button type="button" class="{" ".join(cls)}" data-d="{d}" onclick="calSel(this)" title="{esc(title)}">'
                f'<span class="n">{dd.day}</span>{dot}<span class="l">{esc(lab)}</span><span class="h">{hrs}</span></button>')

    def detail(d, sel_d=None):
        hid = '' if d == sel_d else ' hidden'
        r = byd.get(d)
        dd = D(d)
        head = f'{dd:%A} {dd.day} {dd:%B}'
        if not r:
            return f'<div class="cdet" data-d="{d}"{hid}><b>{head}</b><p>No plan yet.</p></div>'
        k = cal_kind(r)
        title = r.get('short') or r['plan'].split(' (')[0].split('. ')[0]
        past = r['status'] != 'upcoming'
        chip = (f'<span class="wc {({"on plan": "ok", "off plan": "warn", "rest ridden": "bad", "skipped": "warn"}).get(r["status"], "ok")}">{esc(r["status"])}</span>' if past
                else f'<span class="kc k-{k}">{KIND_NAME[k]}</span>')
        done = (f'<p class="wa">Ridden: {esc(r["actual"])}{" · " + str(r["tss"]) + " TSS" if r.get("tss") else ""}{" · " + esc(r["flags"]) if r.get("flags") else ""}</p>' if past else '')
        return f'<div class="cdet" data-d="{d}"{hid}><b>{head}</b> {chip}<div class="ct">{esc(title)}</div>{ride_html(r) or f"<p>{esc(r['plan'])}</p>{done}"}</div>'

    bodies, titles = [], []
    for mi, m in enumerate(months):
        y, mo = int(m[:4]), int(m[5:])
        first = dt.date(y, mo, 1)
        last_d = (dt.date(y + (mo == 12), mo % 12 + 1, 1) - dt.timedelta(1))
        start = first - dt.timedelta(first.weekday())
        end = last_d + dt.timedelta(6 - last_d.weekday())
        sel_d = nxt['date'] if nxt and nxt['date'][:7] == m else next((r['date'] for r in week if r['date'][:7] == m), first.isoformat())
        rows_html, details = [], []
        day = start
        mon_h = mon_t = 0.0; est = False
        while day <= end:
            days = [(day + dt.timedelta(i)).isoformat() for i in range(7)]
            cells = ''.join(cell(d, d[:7] == m, d == sel_d) for d in days)
            details += [detail(d, sel_d) for d in days]
            h = t = 0.0; has_est = False; any_row = False
            for d in days:
                r = byd.get(d)
                if not r: continue
                any_row = True
                if r['status'] == 'upcoming':
                    has_est = True
                    h += r.get('planned_h_max') or 0
                    t += est_tss(r)[0]
                else:
                    h += r.get('actual_h') or 0
                    t += r.get('tss') or 0
                if d[:7] == m:
                    if r['status'] == 'upcoming':
                        mon_h += r.get('planned_h_max') or 0; mon_t += est_tss(r)[0]; est = True
                    else:
                        mon_h += r.get('actual_h') or 0; mon_t += r.get('tss') or 0
            note = notes.get(days[0], '')
            if any_row:
                tot = f'{"up to " if has_est else ""}{h:.1f} h · {"about " if has_est else ""}{t:.0f} TSS'
                strip = f'<div class="cws"><b>Week of {D(days[0]).day} {D(days[0]):%b}</b> {tot}{" · " + esc(note) if note else ""}</div>'
            else:
                strip = ''
            rows_html.append(f'<div class="cw">{cells}</div>{strip}')
            day += dt.timedelta(7)
        title = f'{first:%B %Y}'
        titles.append(title)
        drafty = draft_from and any(r['date'] > draft_from and r['date'][:7] == m for r in week)
        foot = ('<p class="cfoot">Days after the FTP test are a first draft. Quality sessions are set in % of FTP, so the watts are fixed once the test is done. '
                'Hours and TSS for planned days are estimates (hours are maximums, TSS is at the plan\'s NP cap).</p>') if drafty else \
               '<p class="cfoot">Hours and TSS for planned days are estimates (hours are maximums, TSS is at the plan\'s NP cap).</p>'
        summ = f'<div class="csum">{title}: {"up to " if est else ""}<b>{mon_h:.0f} h</b> · {"about " if est else ""}<b>{mon_t:.0f} TSS</b></div>'
        hd = ''.join(['<span>Mon</span><span>Tue</span><span>Wed</span><span>Thu</span><span>Fri</span><span>Sat</span><span>Sun</span>'])
        bodies.append(f'<div class="cal-body" data-i="{mi}" data-title="{title}"{"" if m == cur else " hidden"}>{summ}<div class="chd">{hd}</div>'
                      f'{"".join(rows_html)}<div class="cdets">{"".join(details)}</div>{foot}</div>')
    ci = months.index(cur)
    legend = ('<div class="clg"><span><i class="k-easy"></i>Endurance</span><span><i class="k-hard"></i>Quality</span><span><i class="k-test"></i>FTP test</span>'
              '<span><i class="k-rest"></i>Rest</span><span><i class="dot ok"></i>on plan</span><span><i class="dot warn"></i>off plan</span></div>')
    js = ('<script>function calSel(b){var c=b.closest(".cal-body");c.querySelectorAll(".cd").forEach(function(x){x.classList.toggle("sel",x===b)});'
          'c.querySelectorAll(".cdet").forEach(function(x){x.hidden=x.getAttribute("data-d")!==b.getAttribute("data-d")});}'
          'function calMonth(b,d){var c=b.closest(".cal"),bs=c.querySelectorAll(".cal-body"),i=+c.getAttribute("data-i")+d;if(i<0||i>=bs.length)return;'
          'c.setAttribute("data-i",i);bs.forEach(function(x,j){x.hidden=j!==i});c.querySelector(".cal-t").textContent=bs[i].getAttribute("data-title");'
          'c.querySelector(".cal-p").disabled=i===0;c.querySelector(".cal-n").disabled=i===bs.length-1;}'
          'document.addEventListener("DOMContentLoaded",function(){document.querySelectorAll(".cal-body:not([hidden]) .cd.sel").forEach(function(b){calSel(b)})});</script>')
    head = (f'<div class="cal-h"><button type="button" class="cal-p" onclick="calMonth(this,-1)" aria-label="Previous month"{" disabled" if ci == 0 else ""}>‹</button>'
            f'<b class="cal-t">{titles[ci]}</b><button type="button" class="cal-n" onclick="calMonth(this,1)" aria-label="Next month"{" disabled" if ci == len(months) - 1 else ""}>›</button></div>')
    return f'<div class="today cal" data-i="{ci}">{head}{legend}{"".join(bodies)}{js}</div>'


def hero_panel():
    """Orange header band: FTP now, progress to the W/kg goal, next test."""
    goal_w = round(GOAL_WKG * KG)
    pct = min(100, round(FTP / goal_w * 100))
    test = next((r for r in week if r['date'] >= asof and r['status'] == 'upcoming'
                 and 'ftp' in (r.get('short') or r['plan']).lower() and 'test' in (r.get('short') or r['plan']).lower()), None)
    nt = f'Next FTP test {fday(test["date"])}' if test else ''
    mark = ('<svg class="mark" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 18l5-6 4 3 7-9" fill="none" stroke="currentColor" '
            'stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/><circle cx="19" cy="6" r="2.2" fill="currentColor"/></svg>')
    return (f'<header class="hero"><div class="hero-in">'
            f'<div class="hero-top"><div class="brand">{mark}<span>FTP Dashboard</span></div><div class="upd">Strava + WHOOP · updated {fday(asof)}</div></div>'
            f'<div class="hero-main"><div class="hm-ftp"><div class="k">Working FTP</div>'
            f'<div class="big">{FTP}<small>W</small></div><div class="sub">{FTP / KG:.2f} W/kg at {KG} kg</div></div>'
            f'<div class="hm-goal"><div class="row"><b>Road to {GOAL_WKG} W/kg</b><span>{goal_w} W by {GOAL_BY}</span></div>'
            f'<div class="bar" role="img" aria-label="{pct}% of goal power"><i style="width:{pct}%"></i></div>'
            f'<div class="row sm"><span>{pct}% of goal power · {goal_w - FTP} W to go</span><span>{nt}</span></div></div></div>'
            f'</div></header>')

data = dict(static)
try:
    ss_extra = load('sweet_spot_extra.json')
except FileNotFoundError:
    ss_extra = []
have = {r['key'] for r in data.get('sweet_spot', [])}
data['sweet_spot'] = data.get('sweet_spot', []) + [r for r in ss_extra if r['key'] not in have]
data.update(fitness_daily=fd, whoop=whoop, week=week)

# ---- Load section: weekly hours/fitness, ramp and stress, and the "today" tiles, kept current
day_hours = {}
for _m in _met_all.values():
    day_hours[_m['date']] = day_hours.get(_m['date'], 0) + _m['moving_s'] / 3600
for r in rides:
    if r.get('strava_id') not in met_ids:
        day_hours[r['date']] = day_hours.get(r['date'], 0) + r['moving_h']

def _weeks():
    """(monday, sunday) pairs covering the fitness series, last one may be partial."""
    d0 = D(fd[0]['date']); m = d0 - dt.timedelta(d0.weekday())
    if m < d0: m += dt.timedelta(7)
    out = []
    while m <= D(asof):
        out.append((m, m + dt.timedelta(6))); m += dt.timedelta(7)
    return out

def live_weekly(old):
    keep = {w['week_end']: w for w in old}
    new = []; prev_ctl = None
    for w in old:
        if w['week_end'] < _weeks()[0][1].isoformat():
            new.append(w); prev_ctl = w['fitness_ctl']
    for mon, sun in _weeks():
        days = [(mon + dt.timedelta(i)).isoformat() for i in range(7) if (mon + dt.timedelta(i)).isoformat() <= asof]
        endr = fdm[days[-1]]
        ld = sum(fdm[d]['load'] for d in days if d in fdm)
        if cut and mon.isoformat() < cut and sun.isoformat() in keep:
            hrs = keep[sun.isoformat()]['hours']
        else:
            hrs = round(sum(day_hours.get(d, 0) for d in days), 1)
        chg = None if prev_ctl is None else round(endr['ctl'] - prev_ctl, 1)
        flag = 'ramp' if chg is not None and chg > 7 else ('low' if hrs < 5 and '06' <= sun.isoformat()[5:7] <= '09' else '')
        new.append(dict(week_end=sun.isoformat(), hours=hrs, load=round(ld), fitness_ctl=endr['ctl'], fatigue_atl=endr['atl'],
                        ctl_change=chg, flag=flag, partial=len(days) < 7))
        prev_ctl = endr['ctl']
    return new

def live_load_weekly(old):
    first = _weeks()[0][0].isoformat()
    new = [w for w in old if w['week_start'] < first]
    prev = None
    for w in new: prev = w['ctl_end']
    for mon, sun in _weeks():
        days = [(mon + dt.timedelta(i)).isoformat() for i in range(7) if (mon + dt.timedelta(i)).isoformat() <= asof]
        loads = [fdm[d]['load'] for d in days if d in fdm]
        endr = fdm[days[-1]]
        tot = sum(loads); mean = tot / len(loads)
        sd = (sum((x - mean) ** 2 for x in loads) / len(loads)) ** 0.5
        mono = round(mean / sd, 2) if sd > 0 else None
        ramp = None if prev is None else round(endr['ctl'] - prev, 1)
        part = len(days) < 7
        new.append(dict(week_start=mon.isoformat(), week_end=days[-1], days=len(days), tss=round(tot), ctl_end=endr['ctl'],
                        atl_end=endr['atl'], tsb_end=endr['tsb'], ramp=ramp if ramp is not None else 0.0, monotony=mono,
                        strain=round(tot * mono) if mono else None,
                        flag='partial week' if part else ('ramp over 7' if ramp and ramp > 7 else ''), partial=part))
        prev = endr['ctl']
    return new

def live_kpis(old):
    lastd = fd[-1]; ad_ = D(asof)
    l7 = round(sum(day_hours.get((ad_ - dt.timedelta(i)).isoformat(), 0) for i in range(7)), 1)
    pk = max(fd, key=lambda r: r['ctl'])
    pk_old = max((w for w in static.get('weekly', []) if w['week_end'] < fd[0]['date']), key=lambda w: w['fitness_ctl'], default=None)
    if pk_old and pk_old['fitness_ctl'] > pk['ctl']:
        pk_v, pk_d = pk_old['fitness_ctl'], pk_old['week_end']
    else:
        pk_v, pk_d = pk['ctl'], pk['date']
    upd = {'ctl': (lastd['ctl'], 'Fitness (CTL)'), 'atl': (lastd['atl'], 'Fatigue (ATL)'), 'tsb': (lastd['tsb'], 'Form (TSB)'),
           'last7': (l7, f'Last 7 days to {fday(asof)}, all rides'), 'peak_ctl': (pk_v, f'Peak fitness ({fday(pk_d)})')}
    out = []
    for k in old:
        k = dict(k)
        if k.get('metric') in upd:
            k['value'], k['label'] = upd[k['metric']]
        out.append(k)
    return out

data['weekly'] = live_weekly(static.get('weekly', []))
data['load_weekly'] = live_load_weekly(static.get('load_weekly', []))
data['kpis'] = live_kpis(static.get('kpis', []))

def live_elite(old, lw):
    full = [w for w in lw if not w['partial']]
    cur = lw[-1] if lw and lw[-1]['partial'] else None
    lf = full[-1] if full else None
    def sgn(v): return ('+' if v >= 0 else '−') + f'{abs(v):.1f}'
    def lab(a, b):
        a, b = D(a), D(b)
        return f'{a.day}–{b.day} {b:%b}' if a.month == b.month else f'{a.day} {a:%b} – {b.day} {b:%b}'
    upd = {'ctl_now': round(fd[-1]['ctl']), 'tsb_now': ('+' if fd[-1]['tsb'] >= 0 else '−') + str(round(abs(fd[-1]['tsb'])))}
    if lf:
        upd.update(ramp_last=sgn(lf['ramp']), ramp_last_lab=f'Week of {D(lf["week_start"]).day} {D(lf["week_start"]):%b}',
                   tss_last=lf['tss'], mono_last=f'{lf["monotony"]:.2f}' if lf['monotony'] else '–')
    upd['tss_cur'] = cur['tss'] if cur else 0
    upd['cur_lab'] = lab(cur['week_start'], cur['week_end']) if cur else 'new week'
    out = [dict(k, value=upd[k['metric']]) if k.get('metric') in upd else dict(k) for k in old]
    have = {k['metric'] for k in out}
    out += [dict(metric=m, value=v) for m, v in upd.items() if m not in have]
    return out

data['elite_kpis'] = live_elite(static.get('elite_kpis', []), data['load_weekly'])

# ---- Sections kept current from the sync (activity list, year totals, ride metrics)
try:
    ACTS = load('acts.json')
except FileNotFoundError:
    ACTS = []
_metid = {int(k): v for k, v in _met_all.items()}

def live_monthly(old):
    """October on: rides, hours, km and load count all rides; elevation, power, heart rate and EF are outdoor only."""
    out = [m for m in old if m['month'] < '2026-10']
    oct_ = next((m for m in old if m['month'] == '2026-10'), None)
    for mon in sorted({a['date'][:7] for a in ACTS if a['date'] >= '2026-10-01'}):
        A = [a for a in ACTS if a['date'][:7] == mon]; O = [a for a in A if not a['indoor']]
        def wav(k):
            v = [(a['hours'], a[k]) for a in O if a.get(k)]
            return round(sum(h * x for h, x in v) / sum(h for h, _ in v), 1) if v else None
        nps = [(_metid.get(a['id']) or {}).get('np') or a['np'] for a in O if a.get('np')]
        efs = [e['ef'] for e in data['efficiency'] if e['date'][:7] == mon]
        row = dict(month=mon, rides=len(A), hours=round(sum(a['hours'] for a in A), 1), km=round(sum(a['km'] for a in A), 1),
                   elev_m=sum(a['elev_m'] for a in O), avg_power_w=wav('avg_w'), avg_np_w=round(sum(nps) / len(nps), 1) if nps else None,
                   avg_hr_bpm=wav('avg_hr'), load=round(sum(r['load'] for r in fd if r['date'][:7] == mon)),
                   ef=round(sum(efs) / len(efs), 3) if efs else None, ef_rides=len(efs), power_at_150bpm=None)
        if mon == '2026-10' and oct_:
            row.update(ef=oct_['ef'], ef_rides=oct_['ef_rides'], power_at_150bpm=oct_['power_at_150bpm'], avg_np_w=oct_['avg_np_w'])
        out.append(row)
    return out

def live_efficiency(old):
    """Steady outdoor rides: 1.5 h or more with NP at or under 191 W, the same cut as the earlier rows."""
    out = [e for e in old if e['date'] < '2026-11-21']
    for a in ACTS:
        m = _metid.get(a['id'])
        if a['date'] >= '2026-11-21' and not a['indoor'] and m and a['hours'] >= 1.5 and m['np'] <= 191 and a.get('avg_hr'):
            out.append(dict(date=a['date'], ef=round(m['np'] / a['avg_hr'], 3), np=m['np'], avg_hr=a['avg_hr'], hours=a['hours']))
    return out

def live_indoor(old):
    last = max(r['date'] for r in old)
    new = [a for a in ACTS if a['indoor'] and a['date'] > last]
    return old + [dict(key=f'{a["date"]} {a["id"]}', date=a['date'], name=a['name'].replace(' - ', ' '), hours=a['hours'], avg_w=a['avg_w'],
                       np=(_metid.get(a['id']) or {}).get('np') or a['np'], max_w=(_metid.get(a['id']) or {}).get('max_w'), avg_hr=a['avg_hr'],
                       tss=round(a['hours'] * (((_metid.get(a['id']) or {}).get('np') or a['np']) / FTP) ** 2 * 100), note='') for a in new]

def live_decoupling(old):
    last = max(r['date'] for r in old)
    add = []
    for a in ACTS:
        m = _metid.get(a['id'])
        if a['indoor'] and a['date'] > last and m and m.get('decoupling') is not None and m['np'] <= 191:
            add.append(dict(key=f'{a["date"]} {a["id"]}', date=a['date'], name=a['name'].replace(' - ', ' '), minutes=round(m['moving_s'] / 60),
                            w1=None, hr1=None, w2=None, hr2=None, ef1=None, ef2=None, decoupling=m['decoupling'] + 0.0, setting='Indoor'))
    return old + add

# ---------- climbs and VAM
def kg_on(d):
    """Logged weight on that day (latest entry on or before it)."""
    W = sorted((w for w in static.get('weight', []) if w.get('weight_kg')), key=lambda w: w['date'])
    past = [w for w in W if w['date'] <= d]
    return (past[-1] if past else W[0])['weight_kg']

def climb_row(key, name, d, sec, up, km, w, hr, note='', est=False):
    grade = up / km / 10
    vam = up / sec * 3600
    return dict(key=key, segment=name, date=d, time=f'{int(sec // 60)}:{int(sec % 60):02d}', seconds=sec, minutes=round(sec / 60, 2), up_m=round(up), km=round(km, 2),
                grade=round(grade, 1), vam=round(vam), vam_wkg=round(vam / (200 + 10 * grade), 2), measured_w=None if est or not w else round(w), est_w=round(w) if est and w else None,
                wkg=round(w / kg_on(d), 2) if w else None, avg_hr=round(hr) if hr else None, note=note)

def live_climbs(old):
    try:
        C = load('climbs_live.json')
    except FileNotFoundError:
        return old
    S = {s['name']: s for s in C['segments'].values()}
    notes = {(r['segment'], r['date']): r.get('note', '') for r in old}
    out, have = [], set()
    for e in C['efforts']:
        s = S[e['seg']]
        out.append(climb_row(f'{e["seg"]} {e["date"]} {e["sec"]}', e['seg'], e['date'], e['sec'], s['high'] - s['low'], s['km'], e['w'] if e['date'] >= '2026-03-01' else None, e.get('hr'),
                             notes.get((e['seg'], e['date']), '') or ('Stopped on the climb' if e['elapsed'] > e['sec'] + 60 else '')))
        have.add((e['seg'], e['date']))
    for r in old:  # 2025 reference rows and anything Strava did not return
        if r['segment'] in S and (r['segment'], r['date']) not in have:
            s = S[r['segment']]
            out.append(climb_row(r['key'], r['segment'], r['date'], r['seconds'], s['high'] - s['low'], s['km'], r.get('measured_w') or r.get('est_w'), None, r.get('note', ''), est=not r.get('measured_w')))
    for l in C['laps']:
        out.append(climb_row('lap ' + l['key'], f'Lap, {l["km"]:.1f} km at {l["up"] / l["km"] / 10:.1f}%', l['date'], l['sec'], l['up'], l['km'], l.get('w'), l.get('hr')))
    return sorted(out, key=lambda r: (r['date'], r['key']), reverse=True)

data['climbs'] = live_climbs(static.get('climbs', []))

if ACTS:
    data['efficiency'] = live_efficiency(static.get('efficiency', []))
    data['monthly'] = live_monthly(static.get('monthly', []))
    data['indoor'] = live_indoor(static.get('indoor', []))
    data['decoupling'] = live_decoupling(static.get('decoupling', []))
    _dl = data['decoupling'][-1]
    _k = {k['metric']: k for k in data['elite_kpis']}
    _k['dec_latest']['value'] = f'{_dl["decoupling"]:.1f}'
    data['elite_kpis'].append(dict(metric='dec_lab', value=f'Latest decoupling ({D(_dl["date"]).day} {D(_dl["date"]):%b}, indoor)'))
    _em = [m for m in data['monthly'] if m.get('ef') and (m.get('ef_rides') or 0) >= 3][-1]
    data['kpis'].append(dict(metric='ef_last', label=f'Efficiency factor, {D(_em["month"] + "-01"):%B}', value=_em['ef'], unit='NP/HR'))
try:
    _y = load('ytd.json')['ytd']
    for k in data['kpis']:
        if k['metric'] in _y: k['value'] = _y[k['metric']]
except FileNotFoundError:
    pass

ad = D(asof)
asof_s = f'{ad.day} {ad:%b}'
asof_l = f'{ad.day} {ad:%B %Y}'
html = (ROOT / 'template.html').read_text(encoding='utf-8')
import sys as _sys
_sys.path.insert(0, str(ROOT / 'scripts'))
import pro as _pro
try:
    _rm = load('ride_metrics.json')
except FileNotFoundError:
    _rm = {}
# ---- Power zones section (follows FTP automatically)
HR_MAX = 202  # estimated maximum heart rate (not measured; no longer used for the zone table)
# Heart-rate zones set from this athlete's own rides (30 Nov 2026): steady Z2 power gives 140-152 bpm, threshold HR about 190 bpm.
HR_ZONES = [(0, 137), (138, 153), (154, 167), (168, 189), (190, None), (None, None), (None, None)]
ZONES = [  # name, lower %, upper %, what it is for
    ('Z1', 'Recovery', 0, 55, 'Spinning. Active recovery, warm-up and cool-down.'),
    ('Z2', 'Endurance', 56, 75, 'Base miles. You can talk. Most of your hours should be here.'),
    ('Z3', 'Tempo', 76, 90, 'Comfortably hard. Useful in small doses; too much is the grey zone.'),
    ('Z4', 'Threshold', 91, 105, 'Around FTP. Sweet spot (88–94%) sits at its lower edge. Intervals of 10–20 min.'),
    ('Z5', 'VO2max', 106, 120, 'Hard 3–8 min efforts. Raises your ceiling.'),
    ('Z6', 'Anaerobic', 121, 150, 'Short 30 s–2 min efforts.'),
    ('Z7', 'Sprint', 151, None, 'Under 30 s, all-out.'),
]
ZCOL = ['#7fb8a4', '#3fa37a', '#e0a020', '#ef6420', '#d9483b', '#a3304f', '#6b2a6b']

def _w(pct):
    return int(FTP * pct / 100 + 0.5)

def zones_section():
    scale = 400
    rows = []
    for i, (z, name, lo, hi, use) in enumerate(ZONES):
        wlo = 0 if lo == 0 else _w(lo)
        whi = None if hi is None else _w(hi)
        watts = f'under {whi + 1} W' if lo == 0 else (f'{wlo}+ W' if whi is None else f'{wlo}–{whi} W')
        pct = f'under 56%' if lo == 0 else (f'{lo}%+' if hi is None else f'{lo}–{hi}%')
        a, b = wlo, (scale if whi is None else min(whi, scale))
        bar = (f'<div class="zt"><i style="left:{a / scale * 100:.1f}%;width:{max(b - a, 6) / scale * 100:.1f}%;background:{ZCOL[i]}"></i></div>')
        h_lo, h_hi = HR_ZONES[i]
        hr = '' if h_lo is None and h_hi is None else (f'under {h_hi + 1}' if h_lo == 0 else (f'{h_lo}+' if h_hi is None else f'{h_lo}–{h_hi}'))
        rows.append(f'<tr><td><span class="zdot" style="background:{ZCOL[i]}"></span><b>{z}</b> {name}</td><td class="n"><b>{watts}</b></td>'
                    f'<td class="n zp">{pct}</td><td class="zbar">{bar}</td><td class="n zh">{hr}</td><td class="wrap zu">{_h.escape(use)}</td></tr>')
    ssl, ssh = _w(88), _w(94)
    table = ('<div class="tbl"><table class="zt-t"><thead><tr><th>Zone</th><th class="n">Power</th><th class="n zp">% FTP</th><th class="zbar"></th>'
             '<th class="n zh">Heart rate</th><th class="zu">Use</th></tr></thead><tbody>' + ''.join(rows) + '</tbody></table></div>')
    # time in zones, last 28 days
    cutoff = (D(asof) - dt.timedelta(28)).isoformat()
    tot = [0] * 7
    n_r = 0
    for v in _rm.values():
        if 'zones' in v and v.get('date', '') > cutoff and len(v['zones']) == 7:
            n_r += 1
            for i in range(7): tot[i] += v['zones'][i]
    tsum = sum(tot)
    if tsum:
        pc = [t / tsum * 100 for t in tot]
        segs = ''.join(f'<i style="width:{p:.2f}%;background:{ZCOL[i]}" title="Z{i + 1} {p:.0f}%"></i>' for i, p in enumerate(pc) if p > 0.2)
        leg = ''.join(f'<span><i style="background:{ZCOL[i]}"></i>Z{i + 1} <b>{pc[i]:.0f}%</b> · {tot[i] / 3600:.1f} h</span>' for i in range(7))
        easy, tempo, hard = pc[0] + pc[1], pc[2], sum(pc[3:])
        flag = ('Tempo is above 20%: that is the grey zone, hard enough to tire you but not hard enough to push FTP.' if tempo > 20
                else 'Tempo share is under 20%, so the grey zone is not a problem.')
        tz = (f'<div class="card"><h3>Time in each zone, last 28 days</h3>'
              f'<p class="note">{n_r} rides, indoor and outdoor, from 1-second power at FTP {FTP} W.</p>'
              f'<div class="zstack">{segs}</div><div class="zleg">{leg}</div>'
              f'<p class="zsum"><b>{easy:.0f}%</b> easy (Z1–Z2) · <b>{tempo:.0f}%</b> tempo (Z3) · <b>{hard:.0f}%</b> hard (Z4+). {flag}</p></div>')
    else:
        tz = ''
    zs = ('<section id="zones" aria-labelledby="zn-h"><div class="sec-head"><span class="eyebrow">Power zones</span>'
          f'<h2 id="zn-h">Your zones at FTP {FTP} W ({FTP / KG:.2f} W/kg)</h2></div>'
          f'<div class="card">{table}<p class="note">Based on % of FTP (Coggan). Sweet spot is {ssl}–{ssh} W (88–94%). '
          'Heart-rate zones are estimates from your own rides, not a percentage of max: steady Z2 power gives about 140–152 bpm (heat adds to this) and your 30 Nov test averaged 190 bpm. '
          'Go by power first and use heart rate to check drift and fatigue. Power zones change by themselves when FTP is updated.</p></div></section>')
    zt = (f'<section id="zonetime" aria-labelledby="zq-h"><div class="sec-head"><span class="eyebrow">Time in zones</span>'
          f'<h2 id="zq-h">Where your last 28 days of riding went</h2></div>{tz}</section>') if tz else ''
    return zs + zt


# ---- Form zones + forecast, weekly time in zones, auto-detected intervals
import re as _re
FORM_BANDS = [  # lower, upper, label, colour (same bands as intervals.icu)
    (20, 60, 'Transition', '#d9a21f'), (5, 20, 'Fresh', '#3b9ac4'), (-10, 5, 'Grey zone', '#9a938c'),
    (-30, -10, 'Optimal', '#3fa37a'), (-80, -30, 'High risk', '#d9483b')]

def form_label(v):
    for lo, hi, lab, _ in FORM_BANDS:
        if lo <= v < hi: return lab
    return 'Transition' if v >= 60 else 'High risk'

def est_tss(r):
    """Estimated TSS for a planned day: hours x (NP cap / FTP)^2. The NP cap in the plan text is an upper limit."""
    if r['type'] == 'rest' or not r.get('planned_h_max'): return 0.0, ''
    pl = r['plan'].lower()
    if 'ftp test' in pl or 'ftp retest' in pl: return 95.0, 'test, estimated'
    m = _re.search(r'np ≤(\d+)', pl)
    if not m: return 0.0, 'no NP cap in plan, counted as 0'
    return r['planned_h_max'] * (int(m.group(1)) / FTP) ** 2 * 100, 'at the NP cap'

# ---- Week board: workout shape, planned TSS, WHOOP and week label on every plan row
def plan_shape(r):
    """[seconds, % of FTP] blocks read from the plan text."""
    tot = (r.get('planned_h_max') or 0) * 3600
    pl = r['plan']
    if r['type'] == 'rest' or not tot: return []
    rng = _re.search(r'(\d{3})[–-](\d{3}) W', pl)
    cap = _re.search(r'NP ≤(\d+)', pl)
    base = (int(rng[1]) + int(rng[2])) / 2 if rng else (int(cap[1]) - 5 if cap else 160)
    P = lambda w: round(w / FTP * 100)
    wu = [[600, P(125)], [600, P(160)]]
    ou = _re.search(r'(\d+) sets of (\d+) × \((\d+) min at (\d+) W \+ (\d+) min at (\d+) W\)', pl)
    m = _re.search(r'(\d+) ?× ?(\d+)(?:–\d+)? min', pl)
    out = []
    mi = _re.search(r'(\d+) sets of (\d+) × \((\d+) s at (\d+)–(\d+) W \+ (\d+) s at (\d+)–(\d+) W\)', pl)
    if mi:
        a, b, s1, lo, hi, s2, l2, h2 = map(int, mi.groups())
        for i in range(a):
            out += [[s1, P((lo + hi) / 2)], [s2, P((l2 + h2) / 2)]] * b + ([[180, P(120)]] if i < a - 1 else [])
    elif ou:
        a, b, m1, w1, m2, w2 = map(int, ou.groups())
        for i in range(a):
            out += [[m1 * 60, P(w1)], [m2 * 60, P(w2)]] * b + ([[360, P(120)]] if i < a - 1 else [])
    elif m and cal_kind(r) in ('hard', 'test'):
        n, mins = int(m[1]), int(m[2])
        w = _re.search(r'(\d{3})[–-](\d{3}) W', pl[m.end():])
        hi = (int(w[1]) + int(w[2])) / 2 if w else FTP * .95
        e = _re.search(r'(\d+) min easy', pl); e = int(e[1]) if e else 5
        for i in range(n):
            out += [[mins * 60, P(hi)]] + ([[e * 60, P(120)]] if i < n - 1 else [])
    if out:
        left = tot - 1200 - sum(x[0] for x in out)
        return wu + out + ([[left, P(162)]] if left > 120 else [])
    return [[tot * .1, P(base * .85)], [tot * .8, P(base)], [tot * .1, P(base * .8)]]

def ridden_shape(d):
    """Real power through the day's rides, averaged into short bins by the sync."""
    ms = [m for _, m in sorted(_met_all.items()) if m['date'] == d]
    if not ms or any(not m.get('prof') for m in ms): return []
    out = []
    for m in ms:
        step = m['moving_s'] / len(m['prof'])
        out += [[round(step), round(w / FTP * 100)] for w in m['prof']]
    return out

try:
    _wn = load('week_notes.json')
except FileNotFoundError:
    _wn = {}
_wh = {w['date']: w['recovery'] for w in whoop}
for r in week:
    rs_ = ridden_shape(r['date']) if (r.get('actual_h') or 0) > 0 else []
    r['shape'] = json.dumps(rs_ or plan_shape(r), separators=(',', ':'))
    r['shape_src'] = 'ridden' if rs_ else 'plan'
    r['est_tss'] = round(est_tss(r)[0])
    r['whoop'] = _wh.get(r['date'])
    r['wk_note'] = _wn.get((D(r['date']) - dt.timedelta(D(r['date']).weekday())).isoformat(), '')

def q_done(d):
    """Minutes ridden in hard blocks that day: [sweet spot, threshold, VO2max], against the FTP in force on the day."""
    f = 275 if d >= '2026-11-30' else 255
    if d >= '2026-12-23': f = FTP
    ss = sum(x['minutes'] for x in data['sweet_spot'] if x['date'] == d); th = vo = det = 0
    for m in _met_all.values():
        if m['date'] != d: continue
        for i in m.get('intervals') or []:
            pc, mi = i['w'] / f, i['dur'] / 60
            if pc > 1.05 and i['dur'] >= 110: vo += mi
            elif i['t'] == 'A' and pc >= .95: th += mi
            elif i['t'] == 'A' and pc >= .82: det += mi
    return [round(ss or det, 1), round(th, 1), round(vo, 1)]

def q_plan(r):
    """Planned minutes in hard blocks, read from the plan text."""
    out = [0, 0, 0]
    if cal_kind(r) not in ('hard', 'test'): return out
    over = 'over-under' in (r.get('short') or r['plan']).lower()
    for s, pc in plan_shape(r):
        if pc < 82: continue
        out[1 if over else (0 if pc < 95 else 1 if pc <= 105 else 2)] += s / 60
    return [round(x, 1) for x in out]

def ride_sum(d):
    """Numbers for a ridden day: whole-day totals, plus the hard efforts (Garmin laps when marked, else detected)."""
    rs = day_rides.get(d, []); ms = [m for _, m in sorted(_met_all.items()) if m['date'] == d]
    src = [dict(h=x['moving_h'], w=x.get('avg_w'), hr=x.get('avg_hr'), mx=x.get('max_hr'), km=x.get('km')) for x in rs] or \
          [dict(h=m['moving_s'] / 3600, w=m.get('avg_w'), hr=m.get('avg_hr'), mx=None, km=None) for m in ms]
    def avg(k):
        v = [(x['h'], x[k]) for x in src if x.get(k)]
        return sum(a * b for a, b in v) / sum(a for a, _ in v) if v else None
    mx = max((x['mx'] for x in src if x.get('mx')), default=None); km = sum(x['km'] or 0 for x in src)
    out = dict(avg_w=avg('w'), hr=avg('hr'), mx=mx, km=km)
    reps = [[x['minutes'] * 60, x['avg_w'], x.get('avg_hr')] for x in data['sweet_spot'] if x['date'] == d]
    if not reps:
        reps = [[i['dur'], i['w'], i.get('hr')] for m in ms for i in sorted(m.get('intervals') or [], key=lambda i: i['start'])]
    return out, reps[:8]

for r in week:
    r['ride_sum'] = ''
    r['q'] = json.dumps(q_done(r['date']) if (r.get('actual_h') or 0) > 0 else [0, 0, 0]); r['qp'] = json.dumps(q_plan(r))
    if (r.get('actual_h') or 0) > 0:
        q, reps = ride_sum(r['date'])
        m_ = [['NP', f'{r["np"]} W' if r.get('np') else None], ['Avg power', f'{q["avg_w"]:.0f} W' if q['avg_w'] else None],
              ['Avg HR', f'{q["hr"]:.0f} bpm' if q['hr'] else None], ['Max HR', f'{q["mx"]:.0f} bpm' if q['mx'] else None],
              ['TSS', str(r['tss']) if r.get('tss') else None], ['Distance', f'{q["km"]:.0f} km' if q['km'] else None],
              ['Best VAM', (lambda v: f'{max(v):,} m/h' if v else None)([c['vam'] for c in data['climbs'] if c['date'] == r['date'] and c.get('vam')])]]
        r['ride_sum'] = json.dumps(dict(m=[x for x in m_ if x[1]], reps=reps), separators=(',', ':'))

_act = {a['id']: a for a in ACTS}
for r in week:
    L = []
    for k, m in sorted(_met_all.items(), key=lambda kv: int(kv[0])):
        if m['date'] != r['date'] or not (r.get('actual_h') or 0): continue
        a = _act.get(int(k), {})
        L.append(dict(n=m.get('name', ''), s=m['moving_s'], np=m['np'], aw=m['avg_w'], hr=m.get('avg_hr'), mx=a.get('max_hr'), tss=round(m['tss']), vi=m.get('VI'), kj=m.get('kj'), cb=m.get('carbs_g'),
                      km=a.get('km'), up=None if m.get('indoor') else a.get('elev_m'), dc=m.get('decoupling'), f=m.get('ftp', FTP), z=m.get('zones'), p=m.get('prof'),
                      m={d: m['mmp'][d] for d in ('5', '60', '300', '600', '1200', '3600') if d in m['mmp']}, **{'if': m['IF']}))
    r['detail'] = json.dumps(L, separators=(',', ':'), ensure_ascii=False)
    f_ = fdm.get(r['date'])
    r.update(ctl=f_['ctl'] if f_ else None, atl=f_['atl'] if f_ else None, tsb=f_['tsb'] if f_ else None)

# ---- personal records: outdoor and indoor kept apart
PR_DURS = [(5, '5 s'), (60, '1 min'), (300, '5 min'), (1200, '20 min'), (3600, '60 min')]
try:
    _old = [r for r in load('pr_hist.json')['rides'].values() if r.get('mmp')]
except FileNotFoundError:
    _old = []
_all = sorted([dict(date=r['date'], indoor=r['indoor'], mmp=r['mmp']) for r in _old]
              + [dict(date=m['date'], indoor=m['indoor'], mmp=m['mmp']) for m in _met_all.values() if m.get('mmp')], key=lambda r: r['date'])
records, _pr = [], {}
for sec, lab in PR_DURS:
    top = {}
    for ind in (False, True):
        rs = [(r['mmp'].get(str(sec)), r['date']) for r in _all if r['indoor'] == ind]
        best = None
        for i, (w, d) in enumerate(rs):
            if not w: continue
            if best is not None and i >= 5 and round(w) > round(best):
                env = 'Indoor' if ind else 'Outdoor'
                records.append(dict(key=f'{d} {lab} {env}', kind='set', sec=sec, dur=lab, w1=w, w2=best, d1=d, env=env))
                _pr.setdefault(d, []).append([lab, int(w + .5), int(best + .5), env])
            best = max(best or 0, w)
        top[ind] = sorted((x for x in rs if x[0]), reverse=True)
    o, n = top[False], top[True]
    g_ = lambda L, i, j: L[i][j] if len(L) > i else None
    records.append(dict(key=f'best {lab}', kind='best', sec=sec, dur=lab, w1=g_(o, 0, 0), d1=g_(o, 0, 1), k1=round(o[0][0] / kg_on(o[0][1]), 2),
                        w2=g_(o, 1, 0), d2=g_(o, 1, 1), w3=g_(o, 2, 0), d3=g_(o, 2, 1),
                        wi=g_(n, 0, 0), di=g_(n, 0, 1), ki=round(n[0][0] / kg_on(n[0][1]), 2) if n else None))
data['records'] = records
for r in week:
    r['pr'] = json.dumps(_pr.get(r['date'], []) if (r.get('actual_h') or 0) else [], separators=(',', ':'), ensure_ascii=False)

# ---- season plan: weeks in week.json are added up from the daily plan, later ones are the targets in season.json
def season_rows():
    import datetime as _d
    dd = _d.date.fromisoformat
    by = {r['date']: r for r in week}
    f = {x['date']: x for x in fd}
    ctl, day, out = fd[-1]['ctl'], dd(fd[-1]['date']), []
    for s in load('season.json'):
        m0 = dd(s['m']); ds = [(m0 + _d.timedelta(i)).isoformat() for i in range(7)]
        P = [by[d] for d in ds if d in by]
        if 'h' not in s or len(P) == 7:
            h = sum(r.get('planned_h_max') or 0 for r in P) + (s.get('xh', 0) if len(P) < 7 else 0)
            t = sum(r['est_tss'] for r in P) + (s.get('xt', 0) if len(P) < 7 else 0)
        else:
            h, t = s['h'], s['t']
        known = {r['date']: r['est_tss'] for r in P}
        rest = [d for d in ds if d not in known]
        fill = max(0, t - sum(known.values())) / len(rest) if rest else 0
        for d in ds:
            if dd(d) > day:
                ctl += (known.get(d, fill) - ctl) / 42
        end = f.get(ds[6])
        out.append(dict(week=s['m'], phase=s['ph'], focus=s['f'], hours=round(h, 1), tss=round(t),
                        done_h=round(sum(r.get('actual_h') or 0 for r in P), 1), done_tss=round(sum(f[d]['load'] for d in ds if d in f)),
                        fitness=round(end['ctl'] if end else ctl, 1), test=s.get('test', ''), goal=s.get('goal', '')))
    return out
data['season'] = season_rows()

def board_panel():
    rows = json.dumps(week, ensure_ascii=False).replace('</', '<\\/')
    return ('<div class="today go" id="go-box"></div><div class="today" id="board"><div id="board-month" hidden>' + week_panel() + '</div></div>'
            + (ROOT / 'board.html').read_text(encoding='utf-8')
            + f'<script>PlanBoard.mount(document.getElementById("board"),{rows},{{month:document.getElementById("board-month")}});</script>')

def form_section():
    _h0 = (D(fd[-1]['date']) - dt.timedelta(56)).isoformat()
    hist = [r for r in fd if r['date'] >= _h0]  # last 8 weeks, so the forecast is readable
    c, a = fd[-1]['ctl'], fd[-1]['atl']
    fc = []
    for r in week:
        if r['date'] <= fd[-1]['date'] or r['status'] != 'upcoming': continue
        l, how = est_tss(r)
        c += (l - c) / 42; a += (l - a) / 7
        fc.append(dict(date=r['date'], load=l, how=how, ctl=c, atl=a, tsb=c - a, short=r.get('short') or r['plan'][:30]))
    W, Hh, l_, r_, t_, b_ = 640, 280, 40, 78, 12, 28
    n_f = len(fc)
    d0 = D(hist[0]['date']); d1 = D(fc[-1]['date']) if fc else D(hist[-1]['date'])
    span = max((d1 - d0).days, 1)
    vals = [x['tsb'] for x in hist] + [x['tsb'] for x in fc]
    ylo, yhi = min(-35, min(vals) - 5), max(25, max(vals) + 5)
    sx = lambda d: l_ + (D(d) - d0).days / span * (W - l_ - r_)
    sy = lambda v: t_ + (1 - (v - ylo) / (yhi - ylo)) * (Hh - t_ - b_)
    o = [f'<svg viewBox="0 0 {W} {Hh}" width="100%" role="img" aria-label="Form (TSB) with fresh, grey, optimal and high-risk bands" class="psvg">']
    for lo, hi, lab, col in FORM_BANDS:
        top, bot = min(hi, yhi), max(lo, ylo)
        if top <= bot: continue
        o.append(f'<rect x="{l_}" y="{sy(top):.1f}" width="{W - l_ - r_}" height="{sy(bot) - sy(top):.1f}" fill="{col}" opacity=".16"/>')
        o.append(f'<text x="{W - r_ + 6}" y="{(sy(top) + sy(bot)) / 2 + 4:.1f}" class="ax">{lab}</text>')
    for v in range(int(-30), int(yhi) + 1, 10):
        if v < ylo: continue
        o.append(f'<line x1="{l_}" x2="{W - r_}" y1="{sy(v):.1f}" y2="{sy(v):.1f}" class="g"/><text x="{l_ - 6}" y="{sy(v) + 4:.1f}" text-anchor="end" class="ax">{v:+d}</text>')
    m = d0.replace(day=1)
    while m <= d1:
        if m >= d0:
            o.append(f'<text x="{sx(m.isoformat()):.1f}" y="{Hh - 8}" class="ax">{m:%b}</text>')
        m = (m.replace(day=28) + dt.timedelta(5)).replace(day=1)
    _zc = {'Transition': '#d9a21f', 'Fresh': '#3b9ac4', 'Grey zone': '#8a837c', 'Optimal': '#2f9a6c', 'High risk': '#d9483b'}
    def _segs(arr, dash=''):
        for p, q in zip(arr, arr[1:]):
            o.append(f'<path d="M{sx(p["date"]):.1f},{sy(p["tsb"]):.1f} L{sx(q["date"]):.1f},{sy(q["tsb"]):.1f}" fill="none" stroke="{_zc[form_label((p["tsb"] + q["tsb"]) / 2)]}" stroke-width="3" stroke-linecap="round"{dash}/>')
    _segs(hist)
    for x in hist:
        o.append(f'<circle cx="{sx(x["date"]):.1f}" cy="{sy(x["tsb"]):.1f}" r="2.2" fill="{_zc[form_label(x["tsb"])]}"/>')
    if fc:
        pts = [hist[-1]] + fc
        _segs(pts, ' stroke-dasharray="6 5"')
        for x in fc:
            o.append(f'<circle cx="{sx(x["date"]):.1f}" cy="{sy(x["tsb"]):.1f}" r="3.5" fill="var(--panel,#fff)" stroke="{_zc[form_label(x["tsb"])]}" stroke-width="1.5"><title>{fday(x["date"])}: form {x["tsb"]:+.0f}</title></circle>')
        o.append(f'<line x1="{sx(hist[-1]["date"]):.1f}" x2="{sx(hist[-1]["date"]):.1f}" y1="{t_}" y2="{Hh - b_}" class="ref"/>')
        o.append(f'<circle cx="{sx(hist[-1]["date"]):.1f}" cy="{sy(hist[-1]["tsb"]):.1f}" r="6" fill="{_zc[form_label(hist[-1]["tsb"])]}"/><text x="{sx(hist[-1]["date"]) - 9:.1f}" y="{sy(hist[-1]["tsb"]) - 10:.1f}" text-anchor="end" class="ax" font-weight="700">Now {hist[-1]["tsb"]:+.0f}</text>')
    o.append('</svg>')
    chart = ''.join(o)
    # top panel: fitness and fatigue, same x scale as the form chart
    HA = 170
    allp = hist + fc
    ya_lo = int(min(min(x['ctl'], x['atl']) for x in allp) // 20 * 20); ya_hi = int(-(-max(max(x['ctl'], x['atl']) for x in allp) // 20) * 20)
    sya = lambda v: 10 + (1 - (v - ya_lo) / (ya_hi - ya_lo)) * (HA - 10 - 6)
    pa = [f'<svg viewBox="0 0 {W} {HA}" width="100%" role="img" aria-label="Fitness and fatigue" class="psvg">']
    for v in range(ya_lo, ya_hi + 1, 20):
        pa.append(f'<line x1="{l_}" x2="{W - r_}" y1="{sya(v):.1f}" y2="{sya(v):.1f}" class="g"/><text x="{l_ - 6}" y="{sya(v) + 4:.1f}" text-anchor="end" class="ax">{v}</text>')
    for key, col, wd in (('atl', '#8a4fd0', 1.75), ('ctl', '#2a78d6', 2.5)):
        pa.append(f'<path d="M' + ' L'.join(f'{sx(x["date"]):.1f},{sya(x[key]):.1f}' for x in hist) + f'" fill="none" stroke="{col}" stroke-width="{wd}"/>')
        if fc:
            pa.append(f'<path d="M' + ' L'.join(f'{sx(x["date"]):.1f},{sya(x[key]):.1f}' for x in [hist[-1]] + fc) + f'" fill="none" stroke="{col}" stroke-width="{wd}" stroke-dasharray="6 5"/>')
        end = (fc or hist)[-1]
        pa.append(f'<text x="{W - r_ + 6}" y="{sya(end[key]) + (-7 if (key == "ctl") == (end["ctl"] >= end["atl"]) else 7):.1f}" class="ax" fill="{col}" font-weight="700">{"Fitness" if key == "ctl" else "Fatigue"}</text>')
    if fc:
        pa.append(f'<line x1="{sx(hist[-1]["date"]):.1f}" x2="{sx(hist[-1]["date"]):.1f}" y1="10" y2="{HA - 6}" class="ref"/>')
    pa.append('</svg>')
    chart = ''.join(pa) + chart
    last = hist[-1]
    rows = [f'<tr class="now"><td>{fday(last["date"])} <span class="chip">now</span></td><td class="wrap">Actual</td><td class="n">{last["load"]:.0f}</td>'
            f'<td class="n">{last["ctl"]:.0f}</td><td class="n">{last["atl"]:.0f}</td><td class="n"><b>{last["tsb"]:+.0f}</b></td><td>{form_label(last["tsb"])}</td></tr>']
    for x in fc[:7]:
        rows.append(f'<tr><td>{fday(x["date"])}</td><td class="wrap">{_h.escape(x["short"])}</td><td class="n">{x["load"]:.0f}</td>'
                    f'<td class="n">{x["ctl"]:.0f}</td><td class="n">{x["atl"]:.0f}</td><td class="n"><b>{x["tsb"]:+.0f}</b></td><td>{form_label(x["tsb"])}</td></tr>')
    wk_groups = {}
    for x in fc[7:]:
        d = D(x['date']); wk_groups.setdefault((d - dt.timedelta(d.weekday())).isoformat(), []).append(x)
    for mon, g in wk_groups.items():
        e = g[-1]
        lab = f'Week of {D(mon).day} {D(mon):%b}' + (f' (to {fday(e["date"])[4:]})' if len(g) < 7 else '')
        rows.append(f'<tr class="wkr"><td>{lab}</td><td class="wrap">{sum(1 for x in g if x["load"] > 0)} rides planned, week end</td><td class="n">{sum(x["load"] for x in g):.0f}</td>'
                    f'<td class="n">{e["ctl"]:.0f}</td><td class="n">{e["atl"]:.0f}</td><td class="n"><b>{e["tsb"]:+.0f}</b></td><td>{form_label(e["tsb"])}</td></tr>')
    tbl = ('<div class="tbl"><table class="pt"><thead><tr><th>Day</th><th>Planned</th><th class="n">TSS</th><th class="n">Fitness</th>'
           '<th class="n">Fatigue</th><th class="n">Form</th><th>Zone</th></tr></thead><tbody>' + ''.join(rows) + '</tbody></table></div>') if fc else ''
    if fc:
        tot = sum(x['load'] for x in fc)
        lo_f = min(fc, key=lambda x: x['tsb'])
        summ = (f'Plan to {fday(fc[-1]["date"])}: about <b>{tot:.0f} TSS</b> over {n_f} days. Form dips to <b>{lo_f["tsb"]:+.0f}</b> on {fday(lo_f["date"])} '
                f'({form_label(lo_f["tsb"]).lower()}) and ends at <b>{fc[-1]["tsb"]:+.0f}</b> ({form_label(fc[-1]["tsb"]).lower()}). '
                f'Fitness goes {fd[-1]["ctl"]:.0f} → {fc[-1]["ctl"]:.0f}. ')
    else:
        summ = 'No planned days after today, so there is nothing to forecast yet. '
    note = ('This is an estimate. Planned TSS = planned hours × (NP cap in the plan ÷ FTP)², with hours as maximums. Your recent easy rides ran above their NP caps (about 175 W against 150 W), so real fitness is likely to come out higher than shown. The FTP test is counted as 95 TSS. '
            f'It uses FTP {FTP} W and will change when FTP is updated. Bands as in intervals.icu: above +20 transition, +5 to +20 fresh, −10 to +5 grey, −30 to −10 optimal, below −30 high risk.')
    leg = '<div class="lg"><span><i class="k" style="background:#2a78d6"></i>Fitness</span><span><i class="k" style="background:#8a4fd0"></i>Fatigue</span><span><i class="k" style="background:linear-gradient(90deg,#3b9ac4 0 33%,#8a837c 33% 66%,#2f9a6c 66%)"></i>Form, coloured by zone</span><span><i class="k k2"></i>Forecast (dashed)</span></div>'
    return ('<section id="form" aria-labelledby="fm-h"><div class="sec-head"><span class="eyebrow">Form and forecast</span>'
            '<h2 id="fm-h">Form (TSB) in zones, and where the plan takes it</h2></div>'
            f'<div class="card"><h3>Fitness, fatigue and form: last 8 weeks and the plan ahead</h3>{leg}{chart}<p class="zsum">{summ}</p>{tbl}<p class="zsum fine">{note}</p></div></section>')

def weekzones_section():
    wk = {}
    for v in _rm.values():
        if 'zones' not in v or len(v['zones']) != 7: continue
        d = D(v['date']); mon = (d - dt.timedelta(d.weekday())).isoformat()
        z = wk.setdefault(mon, [0] * 7)
        for i in range(7): z[i] += v['zones'][i]
    mons = sorted(wk)[-12:]
    if len(mons) < 2: return ''
    W, Hh, l_, r_, t_, b_ = 640, 260, 36, 8, 22, 30
    mx = max(sum(wk[m]) for m in mons) / 3600
    top = (int(mx / 2) + 1) * 2
    bw = (W - l_ - r_) / len(mons)
    sy = lambda h: t_ + (1 - h / top) * (Hh - t_ - b_)
    o = [f'<svg viewBox="0 0 {W} {Hh}" width="100%" role="img" aria-label="Hours in each power zone by week" class="psvg">']
    for h in range(0, top + 1, 2):
        o.append(f'<line x1="{l_}" x2="{W - r_}" y1="{sy(h):.1f}" y2="{sy(h):.1f}" class="g"/><text x="{l_ - 6}" y="{sy(h) + 4:.1f}" text-anchor="end" class="ax">{h}</text>')
    for k, m in enumerate(mons):
        x = l_ + k * bw + bw * .15; w_ = bw * .7; acc = 0
        for i in range(7):
            hh = wk[m][i] / 3600
            if hh <= 0: continue
            y1, y0 = sy(acc + hh), sy(acc)
            o.append(f'<rect x="{x:.1f}" y="{y1:.1f}" width="{w_:.1f}" height="{y0 - y1:.1f}" fill="{ZCOL[i]}"><title>Week of {fday(m)} · Z{i + 1}: {hh:.1f} h</title></rect>')
            acc += hh
        o.append(f'<text x="{x + w_ / 2:.1f}" y="{sy(acc) - 5:.1f}" text-anchor="middle" class="ax">{acc:.1f}</text>')
        o.append(f'<text x="{x + w_ / 2:.1f}" y="{Hh - 10}" text-anchor="middle" class="ax">{D(m).day} {D(m):%b}</text>')
    o.append('</svg>')
    leg = ''.join(f'<span><i style="background:{ZCOL[i]}"></i>Z{i + 1}</span>' for i in range(7))
    # last full-ish weeks: easy / tempo / hard share
    tail = []
    for m in mons[-4:]:
        z = wk[m]; t = sum(z) or 1
        tail.append(f'<tr><td>{fday(m)}</td><td class="n">{t / 3600:.1f} h</td><td class="n">{(z[0] + z[1]) / t * 100:.0f}%</td><td class="n">{z[2] / t * 100:.0f}%</td><td class="n">{sum(z[3:]) / t * 100:.0f}%</td></tr>')
    tt = ('<div class="tbl"><table class="pt"><thead><tr><th>Week of</th><th class="n">Hours</th><th class="n">Z1–Z2</th><th class="n">Z3 (grey)</th><th class="n">Z4+</th></tr></thead><tbody>'
          + ''.join(tail) + '</tbody></table></div>')
    return ('<section id="weekzones" aria-labelledby="wz-h"><div class="sec-head"><span class="eyebrow">Weekly time in zones</span>'
            '<h2 id="wz-h">Hours in each power zone, week by week</h2></div>'
            f'<div class="card"><h3>Moving time by zone, last {len(mons)} weeks</h3><div class="zleg">{leg}</div>{chart_wrap(o)}'
            f'{tt}<p class="zsum fine">From 1-second power, all rides with a power meter, zones at FTP {FTP} W (rides are re-scored when FTP changes). '
            'The sync keeps about 13 weeks of rides, so older weeks are not shown. Weeks are Monday to Sunday.</p></div></section>')

def chart_wrap(o):
    return ''.join(o)

def mmss(s):
    return f'{s // 60}:{s % 60:02d}'

def intervals_section():
    rows = []
    for rid, v in sorted(_rm.items(), key=lambda kv: kv[1].get('date', ''), reverse=True):
        iv = v.get('intervals')
        if not iv: continue
        laps = [x for x in data['sweet_spot'] if x['date'] == v.get('date') and x['date'] >= '2026-12-21']  # blocks marked with the Garmin lap button
        if laps:
            iv = [dict(t='A', start=0, dur=round(x['minutes'] * 60), w=round(x['avg_w']), pct=round(x['avg_w'] / FTP * 100), hr=round(x['avg_hr'])) for x in laps] + [x for x in iv if x['t'] == 'B']
        A = [x for x in iv if x['t'] == 'A']; B = [x for x in iv if x['t'] == 'B']
        parts = []
        if A:
            parts.append(f'{len(A)} × {mmss(round(sum(x["dur"] for x in A) / len(A)))} at {round(sum(x["w"] for x in A) / len(A))} W ({round(sum(x["pct"] for x in A) / len(A))}% FTP)')
        if B:
            parts.append(f'{len(B)} hard effort{"s" if len(B) > 1 else ""}, avg {round(sum(x["w"] for x in B) / len(B))} W')
        fade = ''
        if len(A) >= 2:
            d = (A[-1]['w'] - A[0]['w']) / A[0]['w'] * 100
            hd = (A[-1]['hr'] - A[0]['hr']) if A[0].get('hr') and A[-1].get('hr') else None
            fade = f'First to last: {d:+.0f}% power' + (f', {hd:+d} bpm' if hd is not None else '')
        chips = ''.join(
            f'<span class="ivc {"a" if x["t"] == "A" else "b"}" title="starts at {mmss(x["start"])} of moving time">{mmss(x["dur"])} · {x["w"]} W'
            + (f' · {x["hr"]} bpm' if x.get('hr') else '') + '</span>' for x in iv)
        rows.append(f'<tr><td>{fday(v["date"])}</td><td class="wrap"><b>{_h.escape(v.get("name", ""))}</b>{" · indoor" if v.get("indoor") else ""}'
                    f'<div class="ivs">{chips}</div></td><td class="wrap">{"; ".join(parts)}<div class="fine">{fade}</div></td></tr>')
        if len(rows) >= 8: break
    if rows:
        body = ('<div class="tbl"><table class="pt"><thead><tr><th>Date</th><th>Ride and efforts found</th><th>Summary</th></tr></thead><tbody>'
                + ''.join(rows) + '</tbody></table></div>')
    else:
        body = '<p class="zsum">No intervals found yet. The sync is re-analysing past rides and they will appear after the next one or two runs (every 30 minutes).</p>'
    return ('<section id="intervals" aria-labelledby="iv-h"><div class="sec-head"><span class="eyebrow">Interval detection</span>'
            '<h2 id="iv-h">Hard efforts found inside your recent rides</h2></div>'
            f'<div class="card"><h3>Efforts in your latest rides</h3>{body}'
            '<p class="zsum fine">Sweet spot blocks you mark with the Garmin lap button are used as they are (from 21 Dec). The rest is detected from 1-second power. Orange = sustained effort: 30-s power at 82% of FTP or more for 4 min or longer (sweet spot and above). '
            'Blue = short hard effort: 106% of FTP or more for 1 min or longer. Short coasts under 20 s do not split an interval. Times are moving time. '
            'Rides with no such effort (steady Z2) are not listed.</p></div></section>')

pro_sec, pro_today = _pro.build(_rm, whoop, static.get('power_curve', []), FTP, KG, asof, week)
_tp = today_panel()
if pro_today:
    _tp = _tp[:-len('</div>')] + pro_today + '</div>'
html = html.replace('__PRO__', pro_sec + zones_section() + weekzones_section() + intervals_section())
html = html.replace('<section id="ytd"', form_section() + '<section id="ytd"', 1)
html = html.replace('__TODAY__', hero_panel() + '<div class="top">' + _tp + board_panel() + '</div>')
html = html.rstrip() + '\n' + (ROOT / 'extras.html').read_text(encoding='utf-8') + (ROOT / 'season.html').read_text(encoding='utf-8') + (ROOT / 'skin.html').read_text(encoding='utf-8') + (ROOT / 'app.html').read_text(encoding='utf-8') if '</body>' not in html else html.replace('</body>', (ROOT / 'extras.html').read_text(encoding='utf-8') + (ROOT / 'season.html').read_text(encoding='utf-8') + (ROOT / 'skin.html').read_text(encoding='utf-8') + (ROOT / 'app.html').read_text(encoding='utf-8') + '</body>', 1)
html = html.replace('__ASOF_LONG__', asof_l).replace('__ASOF__', asof_s)
html = html.replace('__DATA__', json.dumps(data, ensure_ascii=False).replace('</', '<\\/'))
(ROOT / 'index.html').write_text(html, encoding='utf-8')
last = fd[-1]
print(f'built index.html as of {asof}: CTL {last["ctl"]}, ATL {last["atl"]}, TSB {last["tsb"]}')

# ---- exports for the Claude dashboard (same rows as this page)
out = ROOT / 'out'; out.mkdir(exist_ok=True)
for name in ('fitness_daily', 'whoop', 'week', 'sweet_spot', 'kpis', 'elite_kpis', 'monthly', 'efficiency', 'indoor', 'decoupling',
             'durability', 'events', 'hr_zones_weekly', 'tests', 'goal_by_weight', 'weight', 'power_curve', 'retest', 'plan', 'climbs', 'notes', 'weekly', 'load_weekly', 'season', 'records'):
    (out / f'{name}.json').write_text(json.dumps(data[name], ensure_ascii=False), encoding='utf-8')
(out / 'asof.txt').write_text(asof, encoding='utf-8')
