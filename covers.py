#!/usr/bin/env python3
"""
cover-rotator: rotating, randomly-picked landscape "covers" for MDBList lists.

Art sources: movies -> TMDB backdrops, TV shows & anime -> TVDB backgrounds.

Every list gets one permanent URL:   http://<host>:<port>/cover/<list-key>.jpg
The image behind that URL changes to a random item from the list every
`rotate_hours` (default 48). Pure standard library - no pip installs needed.

Commands:
  covers.py serve              run web server + background sync/rotation
  covers.py sync [key]         refresh list contents from MDBList
  covers.py rotate [key]       force a new random pick now
  covers.py prefetch [key]     download art for every item (optional, big)
  covers.py urls               print the cover URL for each list
  covers.py probe              show the raw shape of MDBList's Next Up / Upcoming feeds
  covers.py backdrops          one best-quality backdrop pass (prefer POST /backdrops/run while serving)
"""
import json, os, random, re, sys, time, threading, logging, hashlib
import urllib.request, urllib.parse, urllib.error
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG_PATH = Path(os.environ.get("COVERS_CONFIG", BASE / "config.json"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("covers")

# --------------------------------------------------------------------------- config
ENV_MAP = {
    "MDBLIST_API_KEY": "mdblist_api_key", "TMDB_API_KEY": "tmdb_api_key",
    "TVDB_API_KEY": "tvdb_api_key", "TVDB_PIN": "tvdb_pin", "BASE_URL": "base_url",
    "PORT": "port", "ROTATE_HOURS": "rotate_hours", "SYNC_HOURS": "sync_hours",
    "IMAGE_SIZE": "image_size", "ADMIN_TOKEN": "admin_token", "DATA_DIR": "data_dir",
    "MIN_BACKDROP_WIDTH": "min_backdrop_width", "FALLBACK_TO_TMDB": "fallback_to_tmdb",
    "CACHE_SECONDS": "cache_seconds",
    "BACKDROPS_ENABLED": "backdrops_enabled", "BACKDROP_PREFETCH": "backdrop_prefetch",
    "BACKDROP_ON_DEMAND": "backdrop_on_demand", "BACKDROP_REFRESH_DAYS": "backdrop_refresh_days",
    "BACKDROP_CACHE_SECONDS": "backdrop_cache_seconds", "BACKDROP_BEST_OF_BOTH": "backdrop_best_of_both",
    "BACKDROP_PREFER_TEXTLESS": "backdrop_prefer_textless",
    "BACKDROP_TVDB_MOVIES": "backdrop_tvdb_movies",
}

def _num(v):
    f = float(v)
    return int(f) if f.is_integer() else f

def load_config():
    """config.json (optional) overlaid with environment variables (Docker-friendly)."""
    cfg = {}
    try:
        with open(CONFIG_PATH) as f:
            cfg = json.load(f)
    except FileNotFoundError:
        pass
    for env, key in ENV_MAP.items():
        v = os.environ.get(env)
        if v not in (None, ""):
            cfg[key] = v
    for k in ("port", "rotate_hours", "sync_hours", "min_backdrop_width", "cache_seconds",
              "backdrop_refresh_days", "backdrop_cache_seconds"):
        if k in cfg:
            cfg[k] = _num(cfg[k])
    for k in ("fallback_to_tmdb", "backdrops_enabled", "backdrop_prefetch", "backdrop_on_demand",
              "backdrop_best_of_both", "backdrop_prefer_textless", "backdrop_tvdb_movies"):
        if isinstance(cfg.get(k), str):
            cfg[k] = cfg[k].strip().lower() not in ("0", "false", "no", "off", "")
    # LISTS env: "key=username/slug" entries separated by newlines or commas
    raw = os.environ.get("LISTS", "")
    entries = [e.strip() for e in raw.replace(",", "\n").splitlines()
               if e.strip() and not e.strip().startswith("#")]
    if entries:
        cfg["lists"] = []
        for e in entries:
            if "=" not in e:
                sys.exit(f"Bad LISTS entry '{e}' - expected key=username/list-slug")
            k, src = e.split("=", 1)
            cfg["lists"].append({"key": k.strip(), "source": src.strip()})
    cfg.setdefault("port", 8099)
    cfg.setdefault("rotate_hours", 48)
    cfg.setdefault("sync_hours", 0)              # 0 = only sync right before a rotation
    cfg["sync_hours"] = max(0, cfg["sync_hours"])
    cfg.setdefault("image_size", "w1280")        # w780 | w1280 | original
    cfg.setdefault("data_dir", str(BASE / "data"))
    cfg.setdefault("base_url", f"http://localhost:{cfg['port']}")
    cfg.setdefault("admin_token", "")
    cfg.setdefault("backdrops_enabled", False)       # best-quality /backdrop/... feature
    cfg.setdefault("backdrop_prefetch", True)        # background-fetch every title in your lists
    cfg.setdefault("backdrop_on_demand", False)      # also fetch titles NOT in your lists when asked
    cfg.setdefault("backdrop_refresh_days", 30)      # re-check for better art (0 = never)
    cfg.setdefault("backdrop_cache_seconds", 86400)
    cfg.setdefault("backdrop_tvdb_movies", True)     # movies: also look for TVDB artwork (via IMDb id)
    cfg.setdefault("backdrop_best_of_both", True)    # shows: compare TVDB and TMDB, keep the best
    cfg.setdefault("backdrop_prefer_textless", True) # textless 1080p+ beats 4K with a title burned in
    cfg.setdefault("cache_seconds", 900)         # 0 = always revalidate (no-cache)
    cfg.setdefault("min_backdrop_width", 1280)
    cfg.setdefault("tvdb_api_key", "")
    cfg.setdefault("tvdb_pin", "")               # only needed for subscriber-model keys
    cfg.setdefault("fallback_to_tmdb", True)     # shows: use TMDB if TVDB has no background
    missing = [k for k in ("mdblist_api_key", "tmdb_api_key") if not cfg.get(k)]
    if missing or not cfg.get("lists"):
        sys.exit("Missing configuration: need MDBLIST_API_KEY, TMDB_API_KEY and at least one list "
                 "(LISTS env var or config.json). See README.")
    return cfg

CFG = load_config()
DATA = Path(CFG["data_dir"])
ART = DATA / "art"
LISTS = DATA / "lists"
STATE_FILE = DATA / "state.json"
for d in (ART, LISTS):
    d.mkdir(parents=True, exist_ok=True)

LOCK = threading.RLock()
PERIOD = CFG["rotate_hours"] * 3600
MIN_SYNC_GAP = 3600      # in sync-on-rotate mode, don't re-fetch a list synced < 1h ago

# --------------------------------------------------------------------------- state
def _load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"lists": {}, "noart": []}

STATE = _load_state()

def save_state():
    tmp = STATE_FILE.with_suffix(".tmp")
    with open(tmp, "w") as f:
        json.dump(STATE, f, indent=1)
    os.replace(tmp, STATE_FILE)

# --------------------------------------------------------------------------- http
def http_get(url, headers=None, retries=4, data=None, method=None):
    h = {"User-Agent": "cover-rotator/1.0", "Accept": "*/*"}
    h.update(headers or {})
    shown = url.split("?")[0]                    # never log API keys
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h, method=method), timeout=30) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 429 or e.code >= 500:
                try:
                    wait = int(e.headers.get("Retry-After", 2 ** attempt))
                except ValueError:
                    wait = 2 ** attempt
                log.warning("HTTP %s from %s, retrying in %ss", e.code, shown, wait)
                time.sleep(min(wait, 30))
                continue
            raise
        except (urllib.error.URLError, TimeoutError) as e:
            log.warning("network error on %s: %s", shown, e)
            time.sleep(2 ** attempt)
    raise RuntimeError(f"giving up on {shown}")

# --------------------------------------------------------------------------- MDBList
# ---- MDBList account feeds (Next Up / Upcoming): use source "@upnext" or "@upnext/upcoming?days=30"
FEEDS = {"upnext", "upnext/upcoming", "upnext/watchlist"}
_ID_NAMES = {"tmdb": ("tmdb", "tmdb_id", "tmdbid"), "tvdb": ("tvdb", "tvdb_id", "tvdbid"),
             "imdb": ("imdb", "imdb_id", "imdbid")}

def _grab_ids(d, prefix=""):
    ids = {}
    boxes = [d] if prefix else [d, d.get("ids") if isinstance(d.get("ids"), dict) else {}]
    for box in boxes:
        for k, names in _ID_NAMES.items():
            for n in names:
                v = box.get(prefix + n)
                if v and not ids.get(k):
                    ids[k] = v
    return ids

def _is_episode(d):
    return any(k in d for k in ("season", "episode", "season_number", "episode_number", "episode_title"))

def _to_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None

def _feed_title(d):
    """Read one show's identity from a dict (nested `show`, `show_*` keys, or a plain title)."""
    show = d.get("show") if isinstance(d.get("show"), dict) else None
    if show is not None:
        ids, title, year = _grab_ids(show), show.get("title") or show.get("name"), show.get("year")
        if not ids.get("tmdb") and show.get("id"):
            ids["tmdb"] = show["id"]                  # list-style items use `id` for the TMDB id
    else:
        ids, title, year = _grab_ids(d, "show_"), d.get("show_title") or d.get("show_name"), d.get("year")
        if not ids and not _is_episode(d):            # a plain title; an episode's own ids are not the show's
            ids, title = _grab_ids(d), d.get("title") or d.get("name")
    if not ids:
        return None
    return {"type": "show", "tmdb": _to_int(ids.get("tmdb")), "tvdb": _to_int(ids.get("tvdb")),
            "imdb": ids.get("imdb") or None, "title": title or "?", "year": year}

def _walk_feed(node, out):
    if isinstance(node, list):
        for x in node:
            _walk_feed(x, out)
    elif isinstance(node, dict):
        it = _feed_title(node)
        if it:
            out.append(it)
            return
        for k, v in node.items():
            if k in ("ids", "episode", "episode_ids") or not isinstance(v, (list, dict)):
                continue                              # an episode's own ids are never the show's
            _walk_feed(v, out)

def _extract_feed(data):
    raw, out, seen = [], [], set()
    _walk_feed(data, raw)
    for it in raw:
        k = ikey(it)
        if k not in seen and not k.endswith(":None"):
            seen.add(k)
            out.append(it)
    return out

def mdblist_feed_raw(spec):
    path, _, extra = spec.strip("/").partition("?")
    if path not in FEEDS:
        raise RuntimeError(f"unknown MDBList feed '@{path}' - use one of: " + ", ".join("@" + f for f in sorted(FEEDS)))
    qs = dict(urllib.parse.parse_qsl(extra))
    if path == "upnext/upcoming":
        qs.setdefault("days", "30")
    qs["apikey"] = CFG["mdblist_api_key"]
    try:
        return json.loads(http_get(f"https://api.mdblist.com/{path}?{urllib.parse.urlencode(qs)}"))
    except urllib.error.HTTPError as e:
        hint = {401: "check your MDBList API key", 403: "your MDBList plan may not include this feed",
                404: "endpoint not found"}.get(e.code, "")
        raise RuntimeError(f"MDBList /{path} returned HTTP {e.code} {hint}".strip()) from None

def mdblist_feed(spec):
    return _extract_feed(mdblist_feed_raw(spec))

def _shape(node, depth=0):
    if isinstance(node, dict):
        return {k: (_shape(v, depth + 1) if depth < 3 else type(v).__name__) for k, v in list(node.items())[:25]}
    if isinstance(node, list):
        return [f"{len(node)} items"] + ([_shape(node[0], depth + 1)] if node else [])
    r = repr(node)
    return r if len(r) < 40 else r[:37] + "..."

def probe_feeds():
    for path in sorted(FEEDS):
        spec = path + ("?days=30" if path.endswith("upcoming") else "")
        print(f"\n=== /{spec}")
        try:
            data = mdblist_feed_raw(spec)
        except Exception as e:
            print("error:", e)
            continue
        print(json.dumps(_shape(data), indent=1))
        titles = _extract_feed(data)
        print(f"-> {len(titles)} titles extracted:", ", ".join(str(t["title"]) for t in titles[:10]) or "(none)")

def mdblist_items(source):
    """source: 'username/list-slug' or a numeric list id. Returns normalised items."""
    if source.startswith("@"):
        return mdblist_feed(source[1:])
    path = source.strip("/")
    out, seen, offset, limit = [], set(), 0, 1000
    while True:
        qs = urllib.parse.urlencode({"apikey": CFG["mdblist_api_key"], "limit": limit, "offset": offset})
        try:
            data = json.loads(http_get(f"https://api.mdblist.com/lists/{path}/items?{qs}"))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise RuntimeError(f"list '{path}' not found - source must be 'username/list-slug' "
                                   f"(or a numeric list id)") from None
            raise
        if isinstance(data, dict):               # new format: {"movies":[..], "shows":[..]}
            batch = [dict(i, _kind="movie") for i in data.get("movies") or []] + \
                    [dict(i, _kind="show") for i in data.get("shows") or []]
        else:                                    # older format: flat list
            batch = data
        if not batch:
            break
        for i in batch:
            mt = (i.get("mediatype") or i.get("_kind") or "movie").lower()
            kind = "movie" if mt == "movie" else "show"
            tmdb = i.get("id") or i.get("tmdb_id") or None
            it = {
                "type": kind,
                "tmdb": int(tmdb) if tmdb else None,
                "tvdb": i.get("tvdb_id") or None,
                "imdb": i.get("imdb_id") or None,
                "title": i.get("title") or i.get("name") or "?",
                "year": i.get("release_year") or i.get("year"),
            }
            k = ikey(it)
            if k not in seen and not k.endswith(":None"):
                seen.add(k)
                out.append(it)
        if len(batch) < limit:
            break
        offset += limit
    return out

def ikey(it):
    if it["type"] == "show":
        return f"show:{it.get('tvdb') or it.get('tmdb') or it.get('imdb')}"
    return f"movie:{it.get('tmdb') or it.get('imdb')}"

# --------------------------------------------------------------------------- TMDB
def tmdb_get(path, params=None):
    params = dict(params or {})
    headers = {}
    key = CFG["tmdb_api_key"]
    if key.startswith("eyJ"):                    # v4 read-access token
        headers["Authorization"] = f"Bearer {key}"
    else:
        params["api_key"] = key
    url = f"https://api.themoviedb.org/3{path}?{urllib.parse.urlencode(params)}"
    return json.loads(http_get(url, headers))

def resolve_tmdb(it):
    """Use TVDB / IMDb ids to find a TMDB id when MDBList didn't give one."""
    for src, field in (("tvdb_id", "tvdb"), ("imdb_id", "imdb")):
        if it.get(field):
            try:
                r = tmdb_get(f"/find/{it[field]}", {"external_source": src})
            except Exception as e:
                log.warning("find failed for %s: %s", it["title"], e)
                continue
            res = r.get("movie_results" if it["type"] == "movie" else "tv_results") or []
            if res:
                return res[0]["id"]
    return None

def art_path(it):
    return ART / (ikey(it).replace(":", "_") + ".jpg")

class Transient(Exception):
    """Temporary failure (network/API) - don't blacklist the item."""

def _pick_and_download(cands, url_of, lang_of):
    big = [c for c in cands if c.get("width", 0) >= CFG["min_backdrop_width"]] or cands
    # prefer textless (no title/logo burned in), then English, then best score, then widest
    big.sort(key=lambda c: (lang_of(c) is None, lang_of(c) in ("en", "eng"),
                            c.get("vote_average", c.get("score", 0)) or 0, c.get("width", 0)),
             reverse=True)
    try:
        return http_get(url_of(big[0]))
    except Exception as e:
        raise Transient(f"download failed: {e}")

def tmdb_backdrop(it):
    tmdb = it.get("tmdb") or resolve_tmdb(it)
    if not tmdb:
        return None
    try:
        imgs = tmdb_get(f"/{'movie' if it['type'] == 'movie' else 'tv'}/{tmdb}/images",
                        {"include_image_language": "null,en"})
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise Transient(f"TMDB images: {e}")
    except Exception as e:
        raise Transient(f"TMDB images: {e}")
    backs = imgs.get("backdrops") or []
    if not backs:
        return None
    return _pick_and_download(
        backs, lambda b: f"https://image.tmdb.org/t/p/{CFG['image_size']}{b['file_path']}",
        lambda b: b.get("iso_639_1"))

# ---- TVDB v4
TVDB_API = "https://api4.thetvdb.com/v4"
_TVDB = {"token": None, "at": 0}

def tvdb_login():
    body = {"apikey": CFG["tvdb_api_key"]}
    if CFG["tvdb_pin"]:
        body["pin"] = CFG["tvdb_pin"]
    r = json.loads(http_get(f"{TVDB_API}/login", {"Content-Type": "application/json"},
                            data=json.dumps(body).encode(), method="POST"))
    _TVDB["token"], _TVDB["at"] = r["data"]["token"], time.time()

def tvdb_get(path, params=None):
    if not _TVDB["token"] or time.time() - _TVDB["at"] > 20 * 86400:
        tvdb_login()
    url = TVDB_API + path + (("?" + urllib.parse.urlencode(params)) if params else "")
    for attempt in (0, 1):
        try:
            return json.loads(http_get(url, {"Authorization": f"Bearer {_TVDB['token']}"}))
        except urllib.error.HTTPError as e:
            if e.code == 401 and attempt == 0:
                tvdb_login()
                continue
            raise

def resolve_tvdb(it):
    """TVDB series id: from MDBList, else via TMDB external_ids, else TVDB remote-id search (IMDb)."""
    if it.get("tvdb"):
        return int(it["tvdb"])
    if it.get("tmdb"):
        try:
            t = tmdb_get(f"/tv/{it['tmdb']}/external_ids").get("tvdb_id")
            if t:
                return int(t)
        except Exception:
            pass
    if it.get("imdb"):
        try:
            for r in tvdb_get(f"/search/remoteid/{it['imdb']}").get("data") or []:
                if (r.get("series") or {}).get("id"):
                    return int(r["series"]["id"])
        except Exception:
            pass
    return None

def tvdb_backdrop(it):
    tvdb = resolve_tvdb(it)
    if not tvdb:
        return None
    try:
        r = tvdb_get(f"/series/{tvdb}/artworks", {"type": 3})   # type 3 = series background
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise Transient(f"TVDB artworks: {e}")
    except Exception as e:
        raise Transient(f"TVDB artworks: {e}")
    arts = [a for a in ((r.get("data") or {}).get("artworks") or [])
            if a.get("type") == 3 and a.get("image")]
    if not arts:
        return None
    full = lambda a: a["image"] if a["image"].startswith("http") else "https://artworks.thetvdb.com" + a["image"]
    return _pick_and_download(arts, full, lambda a: a.get("language"))

_warned_tvdb = False

def fetch_art(it):
    """Movies -> TMDB. Shows/anime -> TVDB (TMDB fallback). Returns Path or None."""
    global _warned_tvdb
    p = art_path(it)
    if p.exists():
        return p
    k = ikey(it)
    if k in STATE["noart"]:
        return None
    try:
        if it["type"] == "movie":
            data = tmdb_backdrop(it)
        elif CFG["tvdb_api_key"]:
            data = tvdb_backdrop(it)
            if data is None and CFG["fallback_to_tmdb"]:
                data = tmdb_backdrop(it)
        else:
            if not _warned_tvdb:
                log.warning("no tvdb_api_key set - using TMDB for shows")
                _warned_tvdb = True
            data = tmdb_backdrop(it)
    except Transient as e:
        log.warning("%s: %s", it["title"], e)
        return None
    if data is None:
        STATE["noart"].append(k); save_state()
        return None
    tmp = p.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, p)
    log.info("art saved: %s (%s)", it["title"], it["type"])
    return p

# --------------------------------------------------------------------------- lists
def list_defs():
    return {l["key"]: l for l in CFG["lists"]}

def load_items(key):
    try:
        return json.loads((LISTS / f"{key}.json").read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return []

def sync_list(key):
    src = list_defs()[key]["source"]
    log.info("syncing %s (%s)", key, src)
    items = mdblist_items(src)
    if not items:
        log.warning("%s returned 0 items - keeping previous copy", key)
        return
    (LISTS / f"{key}.json").write_text(json.dumps(items))
    with LOCK:
        STATE["lists"].setdefault(key, {})["synced_at"] = time.time()
        save_state()
    log.info("%s: %d items", key, len(items))

def due(key):
    st = STATE["lists"].get(key, {})
    return not st.get("file") or time.time() - st.get("picked_at", 0) >= PERIOD

def rotate(key, force=False, blocking=True):
    """Pick a new random item if due (or forced). Returns True if a pick happened."""
    if not LOCK.acquire(blocking=blocking):
        return False
    try:
        st = STATE["lists"].setdefault(key, {})
        if not force and not due(key):
            return False
        items = load_items(key)
        age = time.time() - st.get("synced_at", 0)
        limit = CFG["sync_hours"] * 3600 if CFG["sync_hours"] > 0 else MIN_SYNC_GAP
        if not items or age >= limit:
            try:
                sync_list(key)
                items = load_items(key)
            except Exception as e:
                log.warning("cannot sync %s (%s) - using cached list", key, e)
        if not items:
            return False

        cur = st.get("item_key")
        ok = [i for i in items if ikey(i) not in STATE["noart"]]
        used = set(st.get("used", []))
        pool = [i for i in ok if ikey(i) not in used and ikey(i) != cur]
        if not pool:                              # everything shown once -> new cycle
            used = set()
            pool = [i for i in ok if ikey(i) != cur] or ok
        random.shuffle(pool)

        for it in pool:
            p = fetch_art(it)
            if p:
                now = time.time()
                prev = st.get("picked_at")
                if prev and not force:            # stay on a fixed 48h grid, no drift
                    now = prev + int((now - prev) // PERIOD) * PERIOD
                used.add(ikey(it))
                st.update(item_key=ikey(it), file=p.name, title=it["title"], year=it.get("year"),
                          picked_at=now, used=sorted(used))
                save_state()
                log.info("[%s] new cover: %s", key, it["title"])
                return True
        log.warning("[%s] no item with usable art found", key)
        return False
    finally:
        LOCK.release()

def cover_url(key):
    return f"{CFG['base_url'].rstrip('/')}/cover/{key}.jpg"

# --------------------------------------------------------------------------- backdrops (best quality)
# The highest-resolution landscape backdrop for each title, served at /backdrop/... so a
# metadata addon (e.g. AIOMetadata) can use it as a background override.
BD_DIR = DATA / "backdrops"
BD_INDEX_FILE = DATA / "backdrops.json"
BD_DIR.mkdir(parents=True, exist_ok=True)
BD_INDEX_LOCK = threading.RLock()
BD_FETCH_LOCK = threading.Lock()
BD_WAKE = threading.Event()
NEG_RETRY_DAYS = 3          # retry titles with no usable art after this long


def _bd_load():
    try:
        with open(BD_INDEX_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}

BD_INDEX = _bd_load()
BD_ALIAS = {}

def _bd_alias_add(key, e):
    t = e.get("type")
    if e.get("tmdb"):
        BD_ALIAS[("tmdb", t, str(e["tmdb"]))] = key
    if t == "show" and e.get("tvdb"):
        BD_ALIAS[("tvdb", str(e["tvdb"]))] = key
    if e.get("imdb"):
        BD_ALIAS[("imdb", str(e["imdb"]).lower())] = key

for _k, _e in BD_INDEX.items():
    _bd_alias_add(_k, _e)

def _bd_store(key, e):
    with BD_INDEX_LOCK:
        BD_INDEX[key] = e
        tmp = BD_INDEX_FILE.with_suffix(".tmp")
        with open(tmp, "w") as f:
            json.dump(BD_INDEX, f)
        os.replace(tmp, BD_INDEX_FILE)
        _bd_alias_add(key, e)

def _bd_fresh(e):
    age = (time.time() - e.get("checked", 0)) / 86400
    if e.get("file"):
        rd = CFG["backdrop_refresh_days"]
        return rd == 0 or age < rd
    return age < NEG_RETRY_DAYS

def _sniff_ext(data):
    if len(data) < 2000:
        return None
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None

def tmdb_candidates(it):
    """All TMDB backdrops for an item, at original resolution."""
    tmdb = it.get("tmdb") or resolve_tmdb(it)
    if not tmdb:
        return [], None
    try:
        imgs = tmdb_get(f"/{'movie' if it['type'] == 'movie' else 'tv'}/{tmdb}/images",
                        {"include_image_language": "null,en"})
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return [], tmdb
        raise Transient(f"TMDB images: {e}")
    except Exception as e:
        raise Transient(f"TMDB images: {e}")
    out = []
    for b in imgs.get("backdrops") or []:
        out.append({"source": "tmdb", "url": "https://image.tmdb.org/t/p/original" + b["file_path"],
                    "width": b.get("width") or 0, "height": b.get("height") or 0,
                    "lang": b.get("iso_639_1"), "score": b.get("vote_average") or 0,
                    "src_id": "tmdb:" + b["file_path"]})
    return out, tmdb

def tvdb_candidates(it):
    """All TVDB series backgrounds (artwork type 3) for a show."""
    if not CFG["tvdb_api_key"]:
        return [], None
    tvdb = resolve_tvdb(it)
    if not tvdb:
        return [], None
    try:
        r = tvdb_get(f"/series/{tvdb}/artworks", {"type": 3})
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return [], tvdb
        raise Transient(f"TVDB artworks: {e}")
    except Exception as e:
        raise Transient(f"TVDB artworks: {e}")
    out = []
    for a in ((r.get("data") or {}).get("artworks") or []):
        if a.get("type") != 3 or not a.get("image"):
            continue
        url = a["image"] if a["image"].startswith("http") else "https://artworks.thetvdb.com" + a["image"]
        out.append({"source": "tvdb", "url": url, "width": a.get("width") or 0, "height": a.get("height") or 0,
                    "lang": a.get("language"), "score": a.get("score") or 0,
                    "src_id": "tvdb:" + str(a.get("id") or a["image"])})
    return out, tvdb

def tvdb_movie_candidates(it):
    """TVDB movie artwork, found through the movie's IMDb id. Aspect filtering happens in bd_choose."""
    if not CFG["tvdb_api_key"] or not it.get("imdb"):
        return [], None
    try:
        r = tvdb_get(f"/search/remoteid/{it['imdb']}")
        mid = next((x["movie"]["id"] for x in (r.get("data") or []) if (x.get("movie") or {}).get("id")), None)
        if not mid:
            return [], None
        arts = ((tvdb_get(f"/movies/{mid}/extended").get("data") or {}).get("artworks")) or []
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return [], None
        raise Transient(f"TVDB movie: {e}")
    except Exception as e:
        raise Transient(f"TVDB movie: {e}")
    out = []
    for a in arts:
        if not a.get("image"):
            continue
        url = a["image"] if a["image"].startswith("http") else "https://artworks.thetvdb.com" + a["image"]
        out.append({"source": "tvdb", "url": url, "width": a.get("width") or 0, "height": a.get("height") or 0,
                    "lang": a.get("language"), "score": a.get("score") or 0,
                    "src_id": "tvdb:" + str(a.get("id") or a["image"])})
    return out, mid

def head_size(url):
    """File size in bytes via HEAD (0 if unknown). A larger file at the same resolution = less compression."""
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "cover-rotator/1.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return int(r.headers.get("Content-Length") or 0)
    except Exception:
        return 0

def bd_gather(it):
    """Candidates from every source. Source order doesn't matter: the best image wins."""
    cands, ids = [], {}
    if it["type"] == "show":
        c, ids["tvdb"] = tvdb_candidates(it)
        cands += c
        if not cands or CFG["backdrop_best_of_both"]:
            c, ids["tmdb"] = tmdb_candidates(it)
            cands += c
    else:
        c, ids["tmdb"] = tmdb_candidates(it)
        cands += c
        if CFG["backdrop_tvdb_movies"]:
            c, tid = tvdb_movie_candidates(it)
            cands += c
    return cands, "any", ids

def _tier(w):
    return 3 if w >= 3800 else 2 if w >= 2500 else 1 if w >= 1900 else 0

def bd_choose(cands, primary=None):
    """Textless first (when any 1280px+ textless exists), then resolution tier, then pixel count,
    then the biggest file at that resolution (= least compressed), then community score."""
    ok = [c for c in cands if c["width"] and c["height"] and 1.6 <= c["width"] / c["height"] <= 1.9]
    if not ok:
        return None
    if CFG["backdrop_prefer_textless"]:
        tl = [c for c in ok if not c["lang"] and c["width"] >= 1280]
        if tl:
            ok = tl
    ok.sort(key=lambda c: (_tier(c["width"]), c["width"] * c["height"], c["score"]), reverse=True)
    top = [c for c in ok if (_tier(c["width"]), c["width"] * c["height"]) ==
           (_tier(ok[0]["width"]), ok[0]["width"] * ok[0]["height"])]
    if len(top) > 1:                                   # same resolution: prefer the least-compressed file
        for c in top[:8]:
            c["bytes"] = head_size(c["url"])
        top.sort(key=lambda c: (c.get("bytes", 0), c["score"]), reverse=True)
    return top[0]

def bd_fetch(it, force=False):
    """Find, download and index the best backdrop for one title. Raises Transient on API errors."""
    key = ikey(it)
    with BD_FETCH_LOCK:
        e = BD_INDEX.get(key)
        if e and not force and _bd_fresh(e):
            return e
        cands, primary, ids = bd_gather(it)
        best = bd_choose(cands, primary)
        base = {"type": it["type"], "title": it.get("title"), "checked": time.time(),
                "tmdb": ids.get("tmdb") or it.get("tmdb"), "tvdb": ids.get("tvdb") or it.get("tvdb"),
                "imdb": it.get("imdb")}
        if not best:                                   # keep any existing good file
            ne = dict(e or {})
            ne.update(base)
            ne.setdefault("file", None)
            _bd_store(key, ne)
            log.info("backdrop: nothing usable for %s", it.get("title"))
            return ne
        if e and e.get("file") and e.get("src_id") == best["src_id"] and (BD_DIR / e["file"]).exists():
            e.update(base)                             # already have the best one
            _bd_store(key, e)
            return e
        try:
            data = http_get(best["url"])
        except Exception as ex:
            raise Transient(f"download failed: {ex}")
        ext = _sniff_ext(data)
        if not ext:
            raise Transient("downloaded file is not a usable image")
        fname = key.replace(":", "_") + ext
        tmp = BD_DIR / (fname + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, BD_DIR / fname)
        if e and e.get("file") and e["file"] != fname:
            try:
                (BD_DIR / e["file"]).unlink()
            except OSError:
                pass
        ne = dict(base, file=fname, bytes=len(data), width=best["width"], height=best["height"],
                  source=best["source"], src_id=best["src_id"], lang=best["lang"])
        _bd_store(key, ne)
        log.info("backdrop: %s -> %dx%d from %s (%.1f MB)", it.get("title"), best["width"],
                 best["height"], best["source"], len(data) / 1e6)
        return ne

def bd_mark_stale():
    """Make every entry due for a re-check; titles only re-download if a better image turns up."""
    with BD_INDEX_LOCK:
        for e in BD_INDEX.values():
            e["checked"] = 0
        tmp = BD_INDEX_FILE.with_suffix(".tmp")
        with open(tmp, "w") as f:
            json.dump(BD_INDEX, f)
        os.replace(tmp, BD_INDEX_FILE)

def bd_catalogue():
    seen, out = set(), []
    for key in list_defs():
        for it in load_items(key):
            k = ikey(it)
            if k not in seen:
                seen.add(k)
                out.append(it)
    return out

def bd_find_item(q):
    t, found = q.get("type"), []
    for it in bd_catalogue():
        if q.get("imdb") and str(it.get("imdb") or "").lower() == q["imdb"]:
            return it
        if q.get("tvdb") and t != "movie" and it["type"] == "show" and str(it.get("tvdb") or "") == q["tvdb"]:
            return it
        if q.get("tmdb") and str(it.get("tmdb") or "") == q["tmdb"] and (not t or it["type"] == t):
            found.append(it)
    return found[0] if len({i["type"] for i in found}) == 1 else None

def bd_build_item(q):
    """On-demand only: build an item for a title that isn't in any list."""
    t = q.get("type")
    if q.get("tmdb") and t:
        return {"type": t, "tmdb": int(q["tmdb"]), "imdb": q.get("imdb"),
                "tvdb": q.get("tvdb") if t == "show" else None, "title": f"{t}:{q['tmdb']}"}
    if q.get("imdb"):
        try:
            r = tmdb_get(f"/find/{q['imdb']}", {"external_source": "imdb_id"})
        except Exception:
            return None
        for ty, k in (("movie", "movie_results"), ("show", "tv_results")):
            if r.get(k):
                x = r[k][0]
                return {"type": ty, "tmdb": x["id"], "imdb": q["imdb"], "tvdb": None,
                        "title": x.get("title") or x.get("name") or q["imdb"]}
    if q.get("tvdb") and t == "show":
        return {"type": "show", "tmdb": None, "imdb": None, "tvdb": int(q["tvdb"]), "title": f"show:tvdb{q['tvdb']}"}
    return None

def bd_lookup(q):
    if q.get("imdb") and ("imdb", q["imdb"]) in BD_ALIAS:
        return BD_INDEX.get(BD_ALIAS[("imdb", q["imdb"])])
    if q.get("tvdb") and q.get("type") != "movie" and ("tvdb", q["tvdb"]) in BD_ALIAS:
        return BD_INDEX.get(BD_ALIAS[("tvdb", q["tvdb"])])
    t = q.get("tmdb")
    if t:
        if q.get("type"):
            k = BD_ALIAS.get(("tmdb", q["type"], t))
            return BD_INDEX.get(k) if k else None
        hits = [BD_ALIAS[("tmdb", ty, t)] for ty in ("movie", "show") if ("tmdb", ty, t) in BD_ALIAS]
        if len(hits) == 1:
            return BD_INDEX.get(hits[0])
        if len(hits) > 1:
            return "ambiguous"
    return None

def bd_resolve(q):
    e = bd_lookup(q)
    if e == "ambiguous":
        return e
    if e and (e.get("file") or _bd_fresh(e)):
        return e
    it = bd_find_item(q)
    if not it and CFG["backdrop_on_demand"]:
        it = bd_build_item(q)
    if not it:
        return e
    try:
        return bd_fetch(it)
    except Transient as ex:
        log.warning("backdrop fetch failed for %s: %s", it.get("title"), ex)
        return e

# ---- request parsing: accepts /backdrop/<id>, /backdrop/<type>/<id>, and ?tmdb_id=&imdb_id=&type=...
def _clean(v):
    if v is None:
        return None
    v = urllib.parse.unquote(str(v)).strip()
    if v.lower() in ("", "undefined", "null", "none") or "{" in v or "}" in v:
        return None
    return v

def _norm_type(t):
    t = (_clean(t) or "").lower()
    if t in ("movie", "film"):
        return "movie"
    if t in ("series", "show", "tv", "anime", "episode"):
        return "show"
    return None

def _classify(v, q):
    v = _clean(v)
    if not v:
        return
    v = re.sub(r"\.(jpe?g|png|webp)$", "", v, flags=re.I).lower()
    m = re.fullmatch(r"(tmdb|tvdb):(\d+)", v)
    if re.fullmatch(r"tt\d+", v):
        q.setdefault("imdb", v)
    elif m:
        q.setdefault(m.group(1), m.group(2))
    elif v.isdigit():
        q.setdefault("tmdb", v)

def parse_backdrop_request(path_parts, qs):
    g = lambda k: (qs.get(k) or [None])[0]
    q, rest, t = {}, list(path_parts), None
    if len(rest) >= 2 and _norm_type(rest[0]):
        t, rest = _norm_type(rest[0]), rest[1:]
    if rest:
        _classify(rest[0], q)
    for key, param in (("imdb", "imdb_id"), ("tmdb", "tmdb_id"), ("tvdb", "tvdb_id")):
        v = _clean(g(param))
        if v and (key == "imdb" or v.isdigit()):
            q.setdefault(key, v.lower())
    _classify(g("stremio_id"), q)
    _classify(g("id"), q)
    q["type"] = t or _norm_type(g("type"))
    return q

def bd_status():
    items = bd_catalogue()
    have = [BD_INDEX.get(ikey(i)) for i in items]
    ok = [e for e in have if e and e.get("file")]
    size = sum(f.stat().st_size for f in BD_DIR.iterdir() if f.is_file()) if BD_DIR.exists() else 0
    return {"enabled": CFG["backdrops_enabled"], "titles_in_lists": len(items), "with_backdrop": len(ok),
            "no_art_found": sum(1 for e in have if e and not e.get("file")),
            "pending": sum(1 for e in have if not e),
            "res_4k": sum(1 for e in ok if e["width"] >= 3800),
            "res_1440p": sum(1 for e in ok if 2500 <= e["width"] < 3800),
            "res_1080p": sum(1 for e in ok if 1900 <= e["width"] < 2500),
            "res_below_1080p": sum(1 for e in ok if e["width"] < 1900),
            "disk_mb": round(size / 1e6, 1)}

def bd_pass():
    """Fetch/refresh the best backdrop for every title in every list. Returns titles seen."""
    items = bd_catalogue()
    todo = [i for i in items if not (ikey(i) in BD_INDEX and _bd_fresh(BD_INDEX[ikey(i)]))]
    if todo:
        log.info("backdrops: %d titles in lists, %d to fetch/refresh", len(items), len(todo))
    for it in todo:
        try:
            bd_fetch(it)
        except Transient as e:
            log.warning("backdrop %s: %s", it.get("title"), e)
        time.sleep(0.3)
    if todo:
        log.info("backdrops: pass complete")
    return len(items)

def bd_worker():
    time.sleep(20)
    while True:
        wait = 6 * 3600
        try:
            if bd_pass() == 0:
                wait = 300                         # lists not synced yet
        except Exception as e:
            log.error("backdrop worker error: %s", e)
            wait = 600
        BD_WAKE.wait(wait)
        BD_WAKE.clear()

# --------------------------------------------------------------------------- background worker
def worker():
    while True:
        for key in list_defs():
            try:
                st = STATE["lists"].get(key, {})
                if CFG["sync_hours"] > 0 and time.time() - st.get("synced_at", 0) >= CFG["sync_hours"] * 3600:
                    sync_list(key)
                rotate(key)
            except Exception as e:
                log.error("worker error on %s: %s", key, e)
        time.sleep(600)

# --------------------------------------------------------------------------- web
class H(BaseHTTPRequestHandler):
    server_version = "cover-rotator"

    def log_message(self, fmt, *a):
        log.debug(fmt, *a)

    def _send(self, code, body=b"", ctype="text/plain", extra=None, head=False):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def _backdrop(self, url, parts, head):
        q = parse_backdrop_request(parts[1:], urllib.parse.parse_qs(url.query))
        e = bd_resolve(q)
        if e == "ambiguous":
            return self._send(404, b"ambiguous numeric id - add ?type=movie or ?type=series", head=head)
        f = BD_DIR / e["file"] if e and e.get("file") else None
        if not f or not f.exists():
            return self._send(404, b"no backdrop", head=head)
        etag = '"' + hashlib.sha1((e["file"] + str(e.get("src_id"))).encode()).hexdigest()[:16] + '"'
        secs = CFG["backdrop_cache_seconds"]
        hdr = {"ETag": etag, "Cache-Control": f"public, max-age={secs}" if secs > 0 else "no-cache",
               "X-Backdrop-Size": f"{e.get('width')}x{e.get('height')}", "X-Backdrop-Source": str(e.get("source"))}
        if self.headers.get("If-None-Match") == etag:
            return self._send(304, b"", extra=hdr, head=head)
        ctype = {".png": "image/png", ".webp": "image/webp"}.get(f.suffix, "image/jpeg")
        return self._send(200, f.read_bytes(), ctype, extra=hdr, head=head)

    def do_HEAD(self):
        self.do_GET(head=True)

    def do_GET(self, head=False):
        url = urllib.parse.urlparse(self.path)
        parts = [p for p in url.path.split("/") if p]

        if parts[:1] == ["backdrop"]:
            if not CFG["backdrops_enabled"]:
                return self._send(404, b"backdrops disabled", head=head)
            return self._backdrop(url, parts, head)

        if parts[:1] == ["backdrops"] and len(parts) == 2 and CFG["backdrops_enabled"]:
            if parts[1] == "status":
                return self._send(200, json.dumps(bd_status(), indent=1).encode(), "application/json", head=head)
            if parts[1] == "run":
                tok = urllib.parse.parse_qs(url.query).get("token", [""])[0]
                if not CFG["admin_token"] or tok != CFG["admin_token"]:
                    return self._send(403, b"forbidden", head=head)
                if "force" in urllib.parse.parse_qs(url.query):
                    bd_mark_stale()
                BD_WAKE.set()
                return self._send(200, b"queued", head=head)

        if parts[:1] == ["cover"] and len(parts) == 2:
            key = parts[1].rsplit(".", 1)[0]
            if key not in list_defs():
                return self._send(404, b"unknown list", head=head)
            # rotate lazily if due; if another thread is mid-rotation, serve the old image
            if due(key):
                rotate(key, blocking=not STATE["lists"].get(key, {}).get("file"))
            st = STATE["lists"].get(key, {})
            f = ART / st["file"] if st.get("file") else None
            if not f or not f.exists():
                return self._send(503, b"no cover available yet", head=head)
            etag = f'"{st["file"]}-{int(st["picked_at"])}"'
            secs = CFG["cache_seconds"]
            cc = f"public, max-age={secs}" if secs > 0 else "no-cache"
            if self.headers.get("If-None-Match") == etag:
                return self._send(304, b"", extra={"ETag": etag, "Cache-Control": cc}, head=head)
            return self._send(200, f.read_bytes(), "image/jpeg", head=head, extra={
                "ETag": etag, "Cache-Control": cc})

        if parts[:1] == ["rotate"] and len(parts) == 2:
            q = urllib.parse.parse_qs(url.query)
            if not CFG["admin_token"] or q.get("token", [""])[0] != CFG["admin_token"]:
                return self._send(403, b"forbidden", head=head)
            if parts[1] not in list_defs():
                return self._send(404, b"unknown list", head=head)
            rotate(parts[1], force=True)
            return self._send(200, b"rotated", head=head)

        if parts[:1] == ["health"]:
            return self._send(200, b"ok", head=head)

        if parts[:1] == ["status"]:
            out = {k: {"url": cover_url(k), "title": STATE["lists"].get(k, {}).get("title"),
                       "next_rotation": (STATE["lists"].get(k, {}).get("picked_at", 0) + PERIOD)}
                   for k in list_defs()}
            return self._send(200, json.dumps(out, indent=1).encode(), "application/json", head=head)

        if not parts:
            rows = "".join(
                f'<div style="margin:12px"><b>{k}</b> &mdash; {STATE["lists"].get(k, {}).get("title", "(pending)")}<br>'
                f'<code>{cover_url(k)}</code><br><img src="/cover/{k}.jpg" width="400"></div>'
                for k in list_defs())
            return self._send(200, f"<html><body style='font-family:sans-serif'>{rows}</body></html>".encode(),
                              "text/html", head=head)
        self._send(404, b"not found", head=head)

# --------------------------------------------------------------------------- CLI
def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "serve"
    only = sys.argv[2] if len(sys.argv) > 2 else None
    keys = [only] if only else list(list_defs())

    if cmd == "serve":
        threading.Thread(target=worker, daemon=True).start()
        if CFG["backdrops_enabled"] and CFG["backdrop_prefetch"]:
            threading.Thread(target=bd_worker, daemon=True).start()
        srv = ThreadingHTTPServer(("0.0.0.0", CFG["port"]), H)
        log.info("listening on :%s", CFG["port"])
        srv.serve_forever()
    elif cmd == "sync":
        for k in keys:
            try: sync_list(k)
            except Exception as e: log.error("[%s] sync failed: %s", k, e)
    elif cmd == "rotate":
        for k in keys:
            try:
                if not load_items(k): sync_list(k)
                rotate(k, force=True)
            except Exception as e: log.error("[%s] rotate failed: %s", k, e)
    elif cmd == "prefetch":
        for k in keys:
            try:
                for it in load_items(k) or (sync_list(k) or load_items(k)):
                    fetch_art(it); time.sleep(0.15)
            except Exception as e: log.error("[%s] prefetch failed: %s", k, e)
    elif cmd == "backdrops":
        print(f"{bd_pass()} titles checked")
    elif cmd == "probe":
        probe_feeds()
    elif cmd == "urls":
        for k in list_defs(): print(f"{k:30} {cover_url(k)}")
    else:
        print(__doc__)

if __name__ == "__main__":
    main()
