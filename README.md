# PortMaster Trending

Weekly crawler that scouts GitHub for new [PortMaster](https://portmaster.games) porting candidates: open-source games, SDL1/SDL2 games and source ports, engine reimplementations, decompilations and emulators. Candidates are classified by **Claude (Haiku 5.5)** and published as a report on GitHub Pages.

**Report:** https://monkeyx-net.github.io/portmaster-trending/

A Claude-based take on [Cebion/gh_trending_reports](https://github.com/Cebion/gh_trending_reports), which uses Gemini.

## Hand-picked candidates

Alongside the weekly crawl, [`data/curated.json`](data/curated.json) holds a hand-checked list of open-source ports and remakes, scored for ArkOS/dArkOS, muOS/Knulli and AmberELEC/JELOS/uOS against PortMaster's limits (GLES only, OpenGL 2.1 via gl4es, no Vulkan, often 1 GB RAM), plus notes on Westonpack, gl4es and the [SDL3-over-SDL2 shim](https://github.com/bmdhacks/SDL/tree/sdl2-backend) (an *SDL3 shim* column marks the SDL3 projects it can serve on SDL2-only firmwares) and a list of projects already on PortMaster. It is rendered to `build/curated.html` on every run and published at https://monkeyx-net.github.io/portmaster-trending/curated.html.

Each run also refreshes every curated project's star count and last commit date (default branch) from the GitHub API and commits them back to the JSON. Both tables show a screenshot where one is available: a hand-set `screenshot` URL wins; otherwise each run picks `screenshot_auto` from the PortMaster port folder named in `pm_port` (`PortMaster-New/<dir>` or `PortMaster-MV-New/<dir>`), or failing that the first non-badge, non-logo image in the project's README, then the image on the matching PortMaster suggestion. Images are hotlinked, not stored here.

Every run also downloads PortMaster's suggestion list ([`suggestions_new.json`](https://github.com/PortsMaster/PortMaster-Wiki-New/blob/main/docs/assets/json/suggestions_new.json) in PortMaster-Wiki-New) and matches each candidate to a suggestion by its GitHub repo or exact title, storing the status, feasibility and votes as `pm_suggestion`. Where the names differ, pin the match with `suggestion_id`. Edit the JSON to change the list; preview with `python -m crawler.curated`.

## Backfill: older and smaller projects

The weekly crawl only sees repos created in the last 14 days with 5+ stars, which misses most SDL games: they are older, rarely tagged, and slow to collect stars. `backfill.py` is a one-off pass over every repo created in the last **6 years** with **3+ stars** that matches SDL and game searches: `sdl`/`sdl2` topics and keywords in names, descriptions and READMEs, plus `topic:game` in C, C++ and Rust, LÖVE, Godot games and source ports. The weekly emulator, decompilation and reimplementation searches are left out to keep it small. Each repo is classified by Claude like the weekly ones (verdicts already in the watchlist are reused) and the candidates are published at https://monkeyx-net.github.io/portmaster-trending/backfill.html, with filters for SDL, portability, game data and category.

GitHub search returns at most 1,000 results per query, so each query is split into date ranges until every range fits. The run is resumable: progress goes to [`data/backfill.json`](data/backfill.json) (rejected repos keep only a short reason), and `--max-minutes` stops it cleanly. Run the **Backfill** workflow from the Actions tab, and run it again until its log says `0 left to classify`. Expect roughly 8,000 repos, a couple of hours of GitHub API time (use a `GH_TOKEN` personal token: the built-in token's 1,000 requests an hour would take days) and about $3–4 of Haiku calls. The weekly run re-renders the page from the JSON so it stays on the site.

```sh
python backfill.py --max-minutes 60     # resume, stop after an hour
python backfill.py --render-only        # rebuild build/backfill.html
```

## OpenPortsGames

[OpenPortsGames](https://openportsgames.com/en/pc/) catalogues PC ports of console and PC games: decompilations, static recompilations, reimplementations and source ports. Its catalogue is open data (CC BY 4.0) in [Kymie131/openportsgames](https://github.com/Kymie131/openportsgames), one file per port, so `crawler/openports.py` reads that instead of scraping the site. Each weekly run downloads the repo, keeps the entries the site lists under PC (games with a Windows, Linux or macOS build) that link a GitHub repo, and classifies repos it has not seen with Claude. What OpenPortsGames says about each port (port type, original system, status and notes such as GPU requirements) is passed to the classifier along with the README. Results are published at https://monkeyx-net.github.io/portmaster-trending/openports.html, with filters for port type, original system, portability and game data, a **new** tag for entries added since the previous weekly report, and a collapsed table of the repos Claude rejected.

Progress is kept in [`data/openports.json`](data/openports.json). Verdicts the weekly crawl or the backfill already made are reused. The weekly run classifies at most `OPG_MAX_CLASSIFY` (200) new repos and refreshes the stars of `OPG_MAX_RECHECK` (150) candidates. For the first pass over the ~3,200-repo catalogue (about 2,300 left after reuse, roughly $1 of Haiku calls), run the **OpenPortsGames** workflow from the Actions tab until its log says `0 left to classify`.

```sh
python openports.py --max-minutes 60    # resume, stop after an hour
python openports.py --render-only       # rebuild build/openports.html
```

## Ports already on PortMaster

Every page hides projects that PortMaster already ships. Each run downloads PortMaster's [`ports.json`](https://github.com/PortsMaster/PortMaster-Info/blob/main/ports.json) (`crawler/portmaster.py`) and matches a repo to a port when the port's description, store entry or URL links to that GitHub repo (install instructions are skipped, since they often link tools), or when the repo name equals the port's title, its title without a trailing `(...)`, or its zip name, ignoring case and punctuation. Hidden repos are listed in a collapsed **Already on PortMaster** table on each page, showing the port they matched, so wrong matches are easy to spot. If the download fails, nothing is hidden.

## How it works

`run.py` runs these steps in order:

1. **Discover**: search the GitHub API for recently created repos matching game/SDL/emulator/decomp topics and keywords (`crawler/config.py`), paging up to `PER_QUERY` results per query.
2. **Recheck**: refresh star counts for repos already tracked as candidates. Repos are looked up by their numeric GitHub id, so renames and transfers are followed instead of creating a duplicate entry.
3. **Classify**: send each new repo's metadata and README excerpt to Claude, which decides whether it's relevant, its category, how portable it looks, and whether it needs original game data. Tutorials, unrelated tools and trivial clones are filtered out. Earlier failures, and repos left over from the `MAX_CLASSIFY` cap, are retried. Bumping `CLASSIFIER_VERSION` after a prompt change redoes older verdicts.
4. **Promote**: any candidate that has never been shown appears as **New**, even if it was discovered on an earlier run. Shown candidates that gained at least 10 stars and either grew 50% or gained 50 stars since they last appeared show up as **Rising**.
5. **Render**: write `build/index.html`, including a collapsed **Excluded this run** table of rejected repos and Claude's reason, for spotting wrong rejections.
6. **Save**: commit `data/watchlist.json`, which records every repo seen, its star history and its classification, so slow-burn projects can resurface later.

Only the Python standard library is used; there are no dependencies.

## Setup

1. **Secrets** (Settings → Secrets and variables → Actions):
   - `ANTHROPIC_API_KEY`: your Claude API key from console.anthropic.com.
   - `GH_TOKEN` (optional): a personal access token. Without it, the workflow's built-in token is used, which works but has a lower search rate limit.
2. **Pages** (Settings → Pages): set *Source* to **GitHub Actions**.
3. Run the **Weekly report** workflow once from the Actions tab. After that it runs every Monday at 06:17 UTC.

## Run locally

```sh
export GH_TOKEN=...
export ANTHROPIC_API_KEY=...
python run.py            # or: python run.py --no-classify
open build/index.html
```

## Cost

Each new repo is one Haiku call with a ~4 KB README excerpt, roughly a fraction of a cent. `MAX_CLASSIFY` in `crawler/config.py` caps calls per run (default 120).
