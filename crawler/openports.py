"""OpenPortsGames (https://openportsgames.com/en/pc/) as a source of candidates.

The site's catalogue is open data (CC BY 4.0) in its GitHub repo,
Kymie131/openportsgames: one TypeScript file per port in src/content/ports/.
Each run downloads the repo as a tarball, keeps the entries the site lists
under PC (kind "game" with a Windows, Linux or macOS build) that link a GitHub
repo, classifies repos it has not seen with Claude, and renders
build/openports.html. Progress is saved to data/openports.json.

The weekly run classifies at most OPG_MAX_CLASSIFY new repos; openports.py
(the OpenPortsGames workflow) works through a larger backlog.
"""

import html
import io
import json
import os
import re
import tarfile
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

from .classify import AuthError, classify
from .config import CLAUDE_MODEL
from .github import slim
from . import portmaster
from .report import STYLE, ported_section, repo_pairs

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data", "openports.json")

REPO = "Kymie131/openportsgames"
TARBALL = f"https://codeload.github.com/{REPO}/tar.gz/HEAD"
PORTS_DIR = "src/content/ports/"
SITE = "https://openportsgames.com/en"
PC = {"windows", "linux", "macos"}
PORT_TYPES = ["decompilation", "recompilation", "reimplementation", "source-port", "runtime-port"]

GH_REPO = re.compile(r"^https://github\.com/([\w.-]+)/([\w.-]+)", re.I)
# GitHub paths that are not owners, so "github.com/<x>/<y>" is not a repo.
NOT_OWNERS = {"orgs", "users", "topics", "sponsors", "settings", "features", "marketplace", "apps"}

KEEP = ("id", "full_name", "url", "description", "language", "topics", "license",
        "stars", "created_at", "pushed_at", "archived")
KEEP_REJECTED = ("id", "full_name", "url", "language", "stars")


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- catalogue

def _files_from_tarball(url=TARBALL):
    req = urllib.request.Request(url, headers={"User-Agent": "portmaster-trending"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = resp.read()
    out = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for m in tar:
            # Paths look like "<repo>-<sha>/src/content/ports/x.ts".
            path = m.name.split("/", 1)[-1]
            if m.isfile() and path.startswith(PORTS_DIR) and path.endswith(".ts"):
                out[path[len(PORTS_DIR):]] = tar.extractfile(m).read().decode("utf-8", "replace")
    return out


def _files_from_dir(src):
    d = os.path.join(src, PORTS_DIR)
    out = {}
    for name in os.listdir(d):
        if name.endswith(".ts"):
            with open(os.path.join(d, name), encoding="utf-8") as f:
                out[name] = f.read()
    return out


_STR = r'"((?:[^"\\]|\\.)*)"'


def _strings(text):
    return [json.loads(f'"{s}"') for s in re.findall(_STR, text)]


def _fields(text):
    """Top-level `key: value` pairs of the exported object (two-space indent),
    as raw source text."""
    body = re.search(r"^export const \w+: Port = \{\n(.*?)^\};", text, re.S | re.M)
    if not body:
        return None
    parts = re.split(r"^  (\w+):", body.group(1), flags=re.M)
    return {parts[i]: parts[i + 1].strip().rstrip(",") for i in range(1, len(parts) - 1, 2)}


def parse_port(text):
    """The fields we use from one port file, or None if it is not a port."""
    f = _fields(text)
    if not f or "id" not in f:
        return None

    def s(k):
        v = _strings(f.get(k, ""))
        return "".join(v) if v else None  # "a" + "b" concatenations

    def nested(k, sub):
        m = re.search(rf"\b{sub}:\s*{_STR}", f.get(k, ""))
        return json.loads(f'"{m.group(1)}"') if m else None

    return {
        "id": s("id"),
        "title": s("title"),
        "game": s("game"),
        "kind": s("kind") or "game",
        "type": s("portType"),
        "status": s("status"),
        "platforms": _strings(f.get("platforms", "")),
        "sources": _strings(f.get("sources", "")),
        "systems": _strings(f.get("originalSystems", "")),
        "added": s("addedAt"),
        "release": nested("release", "date"),
        "wip": f.get("wip") == "true",
        "no_game_data": f.get("noOriginalGameRequired") == "true",
        "notes": (s("notes") or "")[:600],
    }


def _systems_by_id(files):
    """meta.ts maps port ids to original systems for files that omit them."""
    text = files.get("meta.ts", "")
    return {k: _strings(v) for k, v in re.findall(rf'^  {_STR}: \[([^\]]*)\]', text, re.M)}


def repo_of(sources):
    for url in sources:
        m = GH_REPO.match(url)
        if m and m.group(1).lower() not in NOT_OWNERS:
            return f"{m.group(1)}/{m.group(2).removesuffix('.git')}"
    return None


def catalogue(src=None):
    """PC game entries that link a GitHub repo, grouped by repo:
    {"owner/repo": [port, ...]}. `src` is a local checkout (for testing);
    without it the repo tarball is downloaded."""
    files = _files_from_dir(src) if src else _files_from_tarball()
    systems = _systems_by_id(files)
    by_repo = {}
    total = 0
    for name, text in sorted(files.items()):
        p = parse_port(text)
        if not p or p["kind"] != "game" or not PC & set(p["platforms"]):
            continue
        total += 1
        repo = repo_of(p["sources"])
        if not repo:
            continue
        if not p["systems"]:
            p["systems"] = [x for x in systems.get(p["id"], []) if x not in ("Unknown", "Other")]
        del p["kind"], p["sources"], p["platforms"]
        by_repo.setdefault(repo, []).append(p)
    print(f"  {total} PC games on OpenPortsGames, {len(by_repo)} GitHub repos")
    return by_repo


# ---------------------------------------------------------------- data

def load():
    if os.path.exists(DATA):
        with open(DATA, encoding="utf-8") as f:
            return json.load(f)
    return {"settings": {}, "repos": {}}


def save(d):
    """One repo per line, like data/backfill.json."""
    os.makedirs(os.path.dirname(DATA), exist_ok=True)
    tmp = DATA + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("{\n")
        f.write(f'"settings": {json.dumps(d["settings"], sort_keys=True)},\n')
        f.write('"repos": {\n')
        names = sorted(d["repos"], key=str.lower)
        for i, n in enumerate(names):
            sep = "," if i < len(names) - 1 else ""
            f.write(f"{json.dumps(n)}: {json.dumps(d['repos'][n], sort_keys=True, ensure_ascii=False)}{sep}\n")
        f.write("}\n}\n")
    os.replace(tmp, DATA)


def sync(d, by_repo, ts):
    """Merge the downloaded catalogue into `d`. Repos are keyed by lower-case
    name, since OpenPortsGames links don't always match GitHub's casing."""
    s = d["settings"]
    s.setdefault("first_sync", ts)
    s["last_sync"] = ts
    added = 0
    seen = set()
    for repo, ports in by_repo.items():
        key = repo.lower()
        e = d["repos"].get(key)
        if e is None:
            e = d["repos"][key] = {"full_name": repo, "url": f"https://github.com/{repo}",
                                   "first_seen": ts, "classification": None}
            added += 1
        # Links that differ only in case share one entry.
        e["opg"] = (e["opg"] if key in seen else []) + ports
        seen.add(key)
        e.pop("removed", None)
    for key, e in d["repos"].items():
        if key not in seen:
            e["removed"] = True
    return added


def reuse_verdicts(d, *paths):
    """Copy verdicts the weekly crawl or backfill already paid for."""
    known = {}
    for path in paths:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for name, e in json.load(f)["repos"].items():
                    if e.get("classification"):
                        known.setdefault(name.lower(), e)
    n = 0
    for key, e in d["repos"].items():
        w = known.get(key)
        if e.get("classification") is None and w:
            e.update({k: w[k] for k in KEEP if k in w})
            e["classification"] = w["classification"]
            e["reused"] = True
            _trim(e)
            n += 1
    return n


def _trim(e):
    c = e["classification"]
    if not c.get("relevant"):
        for k in KEEP:
            if k not in KEEP_REJECTED:
                e.pop(k, None)
        e["classification"] = {k: c[k] for k in ("relevant", "category", "reason", "version") if k in c}


def context(e):
    """What OpenPortsGames says about the repo, for the classifier."""
    lines = ["Listed on OpenPortsGames (a catalogue of PC ports of console and PC games) as:"]
    for p in e["opg"]:
        bits = [p.get("type") or "port", f"of {p.get('game')}" if p.get("game") else ""]
        if p.get("systems"):
            bits.append(f"(original: {', '.join(p['systems'])})")
        if p.get("status"):
            bits.append(f"status {p['status']}")
        if p.get("wip"):
            bits.append("work in progress, no playable release")
        lines.append(f"- {p.get('title')}: {' '.join(b for b in bits if b)}")
        if p.get("notes"):
            lines.append(f"  Notes: {p['notes']}")
    return "\n".join(lines)


# ---------------------------------------------------------------- classify

def _lookup(fetch, arg):
    """Repo data, or None if it is gone: deleted (404) or taken down (451, e.g. DMCA)."""
    try:
        return fetch(arg)
    except urllib.error.HTTPError as ex:
        if ex.code == 451:
            return None
        raise


def run_classify(gh, d, deadline=float("inf"), workers=4, limit=None):
    pending = [k for k, e in d["repos"].items()
               if e.get("classification") is None and not e.get("gone") and not e.get("removed")]
    # Newest catalogue entries first, so each week's additions are not stuck behind the backlog.
    pending.sort(key=lambda k: max((p.get("added") or "") for p in d["repos"][k]["opg"]), reverse=True)
    if limit is not None:
        pending = pending[:limit]
    print(f"  {len(pending)} to classify")

    def work(key):
        e = d["repos"][key]
        data = _lookup(gh.repo, e["full_name"])
        if data is None:
            return key, None, None
        repo = slim(data)
        return key, repo, classify(repo, gh.readme(repo["full_name"]), extra=context(e))

    done = fails = 0
    with ThreadPoolExecutor(workers) as pool:
        it = iter(pending)
        futures = {pool.submit(work, k) for k in [next(it) for _ in range(min(len(pending), workers * 2))]}
        while futures:
            fut = next(as_completed(futures))
            futures.remove(fut)
            try:
                key, repo, c = fut.result()
                e = d["repos"][key]
                if repo is None:
                    e["gone"] = True
                    print(f"  ? {e['full_name']}: not found on GitHub (deleted or taken down)")
                else:
                    e.update({k: repo[k] for k in KEEP})
                    e["classification"] = c
                    e["classified_at"] = now_iso()
                    e["last_checked"] = e["classified_at"]
                    _trim(e)
                    done += 1
                    print(f"  {'+' if c['relevant'] else '-'} {e['full_name']}: {c['category']}")
            except AuthError:
                save(d)
                raise
            except Exception as ex:
                fails += 1
                print(f"  ! {ex}")
            if done and done % 50 == 0:
                save(d)
            if time.time() < deadline:
                nxt = next(it, None)
                if nxt:
                    futures.add(pool.submit(work, nxt))
    save(d)
    if pending and not done and fails:
        raise RuntimeError("Every Claude classification failed; see errors above.")
    return done, fails


def recheck(gh, d, limit):
    """Refresh stars and pushes for candidates, oldest-checked first."""
    rel = [e for e in d["repos"].values()
           if (e.get("classification") or {}).get("relevant") and not e.get("removed")]
    rel.sort(key=lambda e: e.get("last_checked") or "")
    ts = now_iso()
    for e in rel[:limit]:
        data = _lookup(gh.repo_by_id, e["id"]) if e.get("id") else _lookup(gh.repo, e["full_name"])
        e["last_checked"] = ts
        if data is None:
            e["gone"] = True
            continue
        e.pop("gone", None)
        r = slim(data)
        e.update({k: r[k] for k in KEEP})
    return min(len(rel), limit)


def update(gh, d, max_classify, max_recheck=0, deadline=float("inf"), workers=4, src=None):
    """Sync the catalogue, reuse verdicts, recheck and classify. Used by the weekly run."""
    ts = now_iso()
    by_repo = catalogue(src)
    added = sync(d, by_repo, ts)
    print(f"  {added} repos new to us")
    n = reuse_verdicts(d, os.path.join(ROOT, "data", "watchlist.json"), os.path.join(ROOT, "data", "backfill.json"))
    if n:
        print(f"  reused {n} verdicts from the watchlist and backfill")
    save(d)
    if max_recheck:
        print(f"  {recheck(gh, d, max_recheck)} candidates rechecked")
    done, fails = run_classify(gh, d, deadline, workers, max_classify)
    print(f"  {done} classified, {fails} failed")
    return done


# ---------------------------------------------------------------- render

def esc(s):
    return html.escape(str(s or ""))


def _opg_links(e):
    return " · ".join(
        f'<a href="{SITE}/ports/{esc(p["id"])}/" target="_blank" rel="noopener">{esc(p.get("title"))}</a>'
        for p in e["opg"]
    )


def _types(e):
    return sorted({p.get("type") for p in e["opg"] if p.get("type")})


def _systems(e):
    return sorted({s for p in e["opg"] for s in p.get("systems") or []})


def _added(e):
    return max((p.get("added") or "" for p in e["opg"]), default="")


def card(e, new=False):
    c = e["classification"]
    types, systems = _types(e), _systems(e)
    tags = [f'<span class="tag cat">{esc(t)}</span>' for t in types]
    tags += [f'<span class="tag">{esc(s)}</span>' for s in systems]
    if e.get("language"):
        tags.append(f'<span class="tag">{esc(e["language"])}</span>')
    if c.get("needs_assets"):
        tags.append('<span class="tag warn">needs game data</span>')
    if any(p.get("wip") for p in e["opg"]):
        tags.append('<span class="tag warn">WIP</span>')
    if e.get("archived"):
        tags.append('<span class="tag warn">archived</span>')
    if new:
        tags.append('<span class="tag new">new</span>')
    text = " ".join([e["full_name"], e.get("description") or "", c.get("summary") or "", e.get("language") or "",
                     " ".join(p.get("title") or "" for p in e["opg"]), " ".join(systems)]).lower()
    added = _added(e)
    pushed = (e.get("pushed_at") or "")[:10]
    return f"""<article class="card" data-type="{esc(' '.join(types))}" data-sys="{esc('|'.join(systems))}" data-port="{esc(c.get('portability'))}" data-assets="{1 if c.get('needs_assets') else 0}" data-new="{1 if new else 0}" data-stars="{e.get('stars', 0)}" data-pushed="{esc(pushed)}" data-added="{esc(added or e.get('first_seen', '')[:10])}" data-text="{esc(text)}">
  <header><a href="{esc(e['url'])}" target="_blank" rel="noopener">{esc(e['full_name'])}</a><span class="stars">★ {e.get('stars', 0)}</span></header>
  <p class="opg">{_opg_links(e)}</p>
  <p class="sum">{esc(c.get('summary'))}</p>
  <p class="why">{esc(c.get('reason'))}</p>
  <p class="dates">{'added ' + esc(added) + ' · ' if added else ''}last push {esc(pushed)}</p>
  <footer><span class="port p-{esc(c.get('portability'))}">port: {esc(c.get('portability'))}</span>{''.join(tags)}</footer>
</article>"""


def rejected_section(rows):
    if not rows:
        return ""
    body = "".join(
        f'''<tr class="xrow" data-text="{esc((e['full_name'] + ' ' + ' '.join(p.get('title') or '' for p in e['opg']) + ' ' + e['classification'].get('reason', '')).lower())}">
  <td><a href="{esc(e['url'])}" target="_blank" rel="noopener">{esc(e['full_name'])}</a></td>
  <td>{_opg_links(e)}</td>
  <td>{esc(', '.join(_systems(e)))}</td>
  <td>{esc(e['classification'].get('reason'))}</td>
</tr>'''
        for e in rows
    )
    return f'''<section><details><summary><h2>Rejected by Claude <small>{len(rows)}</small></h2></summary>
<p class="empty">Repos from OpenPortsGames that Claude judged not worth porting to handhelds, with its reason. Use this to spot wrong rejections.</p>
<div class="xwrap"><table class="xtable"><thead><tr><th>Repo</th><th>OpenPortsGames</th><th>Original system</th><th>Reason</th></tr></thead><tbody>{body}</tbody></table></div>
</details></section>'''


def is_new(e, s):
    """Not yet shown on a weekly report, and added after the first catalogue sync."""
    return not e.get("shown_at") and e.get("first_seen", "") > s.get("first_sync", "")


def render(d, path, mark_shown=False):
    s = d.get("settings", {})
    repos = [e for e in d["repos"].values() if not e.get("removed")]
    classified = [e for e in repos if e.get("classification")]
    relevant = [e for e in classified if e["classification"].get("relevant") and not e.get("gone")]
    rejected = sorted((e for e in classified if not e["classification"].get("relevant")), key=lambda e: e["full_name"].lower())
    ports = portmaster.load()
    relevant, ported = portmaster.split(
        relevant, ports, names=lambda e: (e["full_name"], *(p.get("game") for p in e["opg"] if p.get("game"))))
    relevant.sort(key=lambda e: -e.get("stars", 0))
    new = {id(e) for e in relevant if is_new(e, s)}
    left = sum(1 for e in repos if e.get("classification") is None and not e.get("gone"))
    systems = {}
    for e in relevant:
        for x in _systems(e):
            systems[x] = systems.get(x, 0) + 1
    sys_opts = "".join(f'<option value="{esc(x)}">{esc(x)} ({n})</option>' for x, n in sorted(systems.items(), key=lambda kv: -kv[1]))
    type_btns = "".join(f'<button data-f="{esc(t)}">{esc(t)}</button>' for t in PORT_TYPES)
    progress = f" {left} repos are still waiting to be classified; the page fills in as the runs go." if left else ""
    now = datetime.now(timezone.utc).strftime("%d %b %Y")

    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PortMaster: OpenPortsGames candidates</title>
<style>
{STYLE}
.dates {{ margin:0; color:var(--dim); font-size:12px; }}
.opg {{ margin:0; font-size:13px; }}
.opg a {{ color:var(--acc); text-decoration:none; }}
.tag.new {{ color:var(--bg); background:var(--ok); border-color:var(--ok); }}
.tools select, .tools label {{ background:var(--panel); border:1px solid var(--line); color:var(--dim); border-radius:8px; padding:5px 8px; font:13px system-ui,sans-serif; }}
.tools label {{ display:flex; gap:5px; align-items:center; cursor:pointer; white-space:nowrap; }}
.tools label input {{ flex:none; }}
#more {{ display:block; margin:18px auto; background:var(--panel); border:1px solid var(--line); color:var(--fg); border-radius:8px; padding:8px 18px; cursor:pointer; font:inherit; }}
nav a {{ color:var(--acc); margin-right:14px; }}
.meta a {{ color:var(--acc); }}
</style>
</head>
<body>
<div class="wrap">
  <nav><a href="./">← Weekly report</a><a href="curated.html">Hand-picked candidates</a><a href="backfill.html">Backfill</a></nav>
  <h1>PortMaster <span>× OpenPortsGames</span></h1>
  <p class="meta">GitHub-hosted PC ports listed on <a href="https://openportsgames.com/en/pc/">OpenPortsGames</a> (decompilations, recompilations, reimplementations and source ports), checked weekly and sorted by Claude for retro handhelds.{esc(progress)} Updated {now}.</p>
  <div class="stats">
    <div class="stat"><b>{len(repos)}</b><span>GitHub repos listed</span></div>
    <div class="stat"><b>{len(classified)}</b><span>classified</span></div>
    <div class="stat"><b>{len(relevant)}</b><span>candidates</span></div>
    <div class="stat"><b>{len(new)}</b><span>new this week</span></div>
    <div class="stat"><b>{len(ported)}</b><span>already on PortMaster</span></div>
  </div>
  <div class="tools">
    <input id="q" type="search" placeholder="Filter by name, game, system or text…">
    <label><input type="checkbox" id="onlynew"> new only</label>
    <label><input type="checkbox" id="noassets"> no game data needed</label>
    <select id="port"><option value="">any portability</option><option>high</option><option>medium</option><option>low</option><option>unknown</option></select>
    <select id="sys"><option value="">any original system</option>{sys_opts}</select>
    <select id="sort"><option value="stars">most stars</option><option value="added">recently added</option><option value="pushed">recently pushed</option></select>
    <button data-f="" class="on">all</button>{type_btns}
  </div>
  <p class="empty" id="count"></p>
  <div class="grid" id="grid">{''.join(card(e, id(e) in new) for e in relevant)}</div>
  <button id="more">Show more</button>
  {ported_section(repo_pairs(ported))}
  {rejected_section(rejected)}
  <p class="foot">Catalogue data from <a href="https://openportsgames.com/">OpenPortsGames</a> (<a href="https://github.com/{REPO}">{REPO}</a>), CC BY 4.0. Classified by {esc(CLAUDE_MODEL)}; some verdicts are reused from the weekly crawl and backfill. "New" = added to OpenPortsGames since the previous weekly report. Repos that match a port in PortMaster's ports.json are hidden. Data: <a href="https://github.com/monkeyx-net/portmaster-trending/blob/main/data/openports.json">data/openports.json</a>.</p>
</div>
<script>
const PAGE = 120;
const grid = document.getElementById('grid');
const all = [...grid.children];
const q = document.getElementById('q'), onlynew = document.getElementById('onlynew'), noassets = document.getElementById('noassets');
const port = document.getElementById('port'), sys = document.getElementById('sys'), sort = document.getElementById('sort');
const more = document.getElementById('more'), count = document.getElementById('count');
let type = '', shown = PAGE, sorted = all;
function resort() {{
  const k = sort.value;
  sorted = [...all].sort((a, b) => k === 'stars' ? b.dataset.stars - a.dataset.stars : (b.dataset[k] || '').localeCompare(a.dataset[k] || ''));
  sorted.forEach(c => grid.appendChild(c));
}}
function apply() {{
  const t = q.value.trim().toLowerCase();
  let n = 0;
  for (const c of sorted) {{
    const ok = (!type || c.dataset.type.split(' ').includes(type)) && (!t || c.dataset.text.includes(t))
      && (!onlynew.checked || c.dataset.new === '1') && (!noassets.checked || c.dataset.assets === '0')
      && (!port.value || c.dataset.port === port.value) && (!sys.value || c.dataset.sys.split('|').includes(sys.value));
    if (ok) n++;
    c.classList.toggle('hide', !ok || n > shown);
  }}
  count.textContent = n + ' matching candidates';
  more.classList.toggle('hide', n <= shown);
  document.querySelectorAll('.xrow').forEach(r => r.classList.toggle('hide', !!t && !r.dataset.text.includes(t)));
}}
function reset() {{ shown = PAGE; apply(); }}
q.addEventListener('input', reset);
[onlynew, noassets, port, sys].forEach(el => el.addEventListener('change', reset));
sort.addEventListener('change', () => {{ resort(); reset(); }});
more.addEventListener('click', () => {{ shown += PAGE; apply(); }});
document.querySelectorAll('.tools button').forEach(b => b.addEventListener('click', () => {{
  document.querySelectorAll('.tools button').forEach(x => x.classList.remove('on'));
  b.classList.add('on'); type = b.dataset.f; reset();
}}));
apply();
</script>
</body>
</html>"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
    if mark_shown:
        ts = now_iso()
        for e in relevant:
            if id(e) in new:
                e["shown_at"] = ts
    return len(relevant), len(new), left


def render_if_present(path):
    """Used by the other workflows so the page survives each Pages deploy."""
    if os.path.exists(DATA):
        render(load(), path)
        return True
    return False
