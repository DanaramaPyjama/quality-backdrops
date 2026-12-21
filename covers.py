#!/usr/bin/env python3
"""
quality-backdrops: the best-quality backdrops for your AIOMetadata (Jellyfin) lists, plus rotating collection covers.

Art sources: movies -> TMDB backdrops, TV shows & anime -> TVDB backgrounds.

Every list gets one permanent URL:   http://<host>:<port>/collection-hero/<list-key>.jpg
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
import io, json, os, shutil, random, re, sys, time, threading, logging, hashlib, hmac
from concurrent.futures import ThreadPoolExecutor
import urllib.request, urllib.parse, urllib.error
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG_PATH = Path(os.environ.get("COVERS_CONFIG", BASE / "config.json"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("covers")

# --------------------------------------------------------------------------- config
# ---- image language and style: textless backdrops, or backdrops with the title text in your language(s)
_L3 = {"eng": "en", "fra": "fr", "fre": "fr", "deu": "de", "ger": "de", "spa": "es", "ita": "it", "por": "pt", "nld": "nl",
       "dut": "nl", "swe": "sv", "dan": "da", "nor": "no", "fin": "fi", "pol": "pl", "ces": "cs", "cze": "cs", "hun": "hu",
       "ell": "el", "gre": "el", "tur": "tr", "rus": "ru", "ukr": "uk", "ara": "ar", "heb": "he", "hin": "hi", "jpn": "ja",
       "kor": "ko", "zho": "zh", "chi": "zh", "tha": "th", "ind": "id", "vie": "vi"}

def norm_langs(v):
    """Up to three two-letter language codes, best first. Three-letter codes (TVDB style) are understood."""
    if isinstance(v, str):
        v = v.replace(";", ",").split(",")
    out = []
    for x in v or []:
        x = str(x).strip().lower()
        x = _L3.get(x, x)
        if len(x) == 2 and x.isalpha() and x not in out:
            out.append(x)
    return out[:3] or ["en"]

def img_langs():
    """The language order used when picking images: yours first, English always last if you did not list it."""
    l = norm_langs(CFG.get("image_languages"))
    return l + ([] if "en" in l else ["en"])

def _lang2(v):
    """An image's language as a two-letter code, or None when it is textless."""
    v = str(v or "").strip().lower()
    if v in ("", "00", "xx", "null", "none"):
        return None
    return _L3.get(v, v)[:2]

def text_mode():
    return CFG.get("backdrop_style") == "text"

def style_sig():
    """What the stored images were chosen for; a change makes them be chosen again."""
    return "text|" + ",".join(img_langs()) if text_mode() else "textless"
DEFAULT_SIG = "textless"                              # images stored before this setting existed

def logo_cover():
    return bool(CFG.get("cover_logo")) and not text_mode()      # a logo on top of a title card would say the title twice
def logo_thumb():
    return bool(CFG.get("thumb_logo")) and not text_mode()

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
    "BACKDROP_TVDB_MOVIES": "backdrop_tvdb_movies", "FANART_API_KEY": "fanart_api_key",
    "FANART_CLIENT_KEY": "fanart_client_key", "BACKDROP_FANART": "backdrop_fanart",
    "CACHE_MAX_MB": "cache_max_mb", "BACKDROP_MAX_MB": "backdrop_max_mb",
    "BACKDROP_CHECK_HOURS": "backdrop_check_hours", "THUMBS_ENABLED": "thumbs_enabled",
    "BACKDROP_MAX_WIDTH": "backdrop_max_width", "COVER_MAX_WIDTH": "cover_max_width", "THUMB_WIDTH": "thumb_width", "THUMB_QUALITY": "thumb_quality", "THUMB_DIFFERENT": "thumb_different", "COVER_LOGO": "cover_logo", "THUMB_LOGO": "thumb_logo", "LOGO_CORNER": "logo_corner", "DEBUG_WATERMARK": "debug_watermark", "BACKDROP_STYLE": "backdrop_style", "BACKDROP_LANGUAGES": "image_languages",
    "JELLYFIN_URL": "jellyfin_url", "JELLYFIN_USER": "jellyfin_user", "JELLYFIN_PASSWORD": "jellyfin_password",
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
              "backdrop_refresh_days", "backdrop_cache_seconds", "cache_max_mb", "backdrop_max_mb",
              "backdrop_check_hours", "thumb_width", "thumb_quality", "backdrop_max_width", "cover_max_width"):
        if k in cfg:
            cfg[k] = _num(cfg[k])
    for k in ("fallback_to_tmdb", "backdrops_enabled", "backdrop_prefetch", "backdrop_on_demand",
              "backdrop_best_of_both", "backdrop_prefer_textless", "backdrop_tvdb_movies", "backdrop_fanart", "thumbs_enabled", "thumb_different", "cover_logo", "thumb_logo"):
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
    cfg.setdefault("backdrops_enabled", False)       # best-quality /background/... feature
    cfg.setdefault("backdrop_prefetch", True)        # background-fetch every title in your lists
    cfg.setdefault("backdrop_on_demand", False)      # also fetch titles NOT in your lists when asked
    cfg.setdefault("backdrop_refresh_days", 30)      # re-check for better art (0 = never)
    cfg.setdefault("backdrop_cache_seconds", 86400)
    cfg.setdefault("fanart_api_key", "")             # fanart.tv project key (optional extra source)
    cfg.setdefault("fanart_client_key", "")          # fanart.tv personal key (optional, faster updates)
    cfg.setdefault("backdrop_fanart", True)
    cfg.setdefault("backdrop_tvdb_movies", True)     # movies: also look for TVDB artwork (via IMDb id)
    cfg.setdefault("backdrop_best_of_both", True)    # shows: compare TVDB and TMDB, keep the best
    cfg.setdefault("backdrop_prefer_textless", True) # textless 1080p+ beats 4K with a title burned in
    cfg.setdefault("cache_max_mb", 0)                # cover art cache size limit (0 = unlimited)
    cfg.setdefault("backdrop_max_mb", 0)             # backdrop library size limit (0 = unlimited)
    cfg.setdefault("backdrop_check_hours", 6)        # how often the backdrop worker looks for work
    cfg["backdrop_check_hours"] = max(0.1, cfg["backdrop_check_hours"])
    cfg.setdefault("thumbs_enabled", True)           # small /landscape-thumbs/... images (needs Pillow)
    cfg.setdefault("thumb_width", 780)               # thumbnail width in pixels
    cfg.setdefault("thumb_quality", 85)              # JPEG quality of thumbnails
    cfg.setdefault("thumb_logo", False)              # put the title's logo on thumbnails (collections and titles)
    cfg.setdefault("debug_watermark", False)         # temporary: write the image type across every served image
    cfg.setdefault("cover_logo", False)              # put the title's logo on the full-size cover
    cfg["logo_corner"] = str(cfg.get("logo_corner") or "top-right").strip().lower().replace("_", "-")
    if cfg["logo_corner"] not in ("top-right", "top-left", "bottom-right", "bottom-left"):
        cfg["logo_corner"] = "top-right"             # where every logo goes
    cfg["backdrop_style"] = "text" if str(cfg.get("backdrop_style") or "").strip().lower() == "text" else "textless"
    cfg["image_languages"] = norm_langs(cfg.get("image_languages"))   # preferred image languages, best first
    cfg.setdefault("thumb_different", True)          # thumbnail = a different picture than the backdrop
    cfg.setdefault("cache_seconds", 900)         # 0 = always revalidate (no-cache)
    cfg.setdefault("min_backdrop_width", 1280)
    cfg.setdefault("backdrop_max_width", 0)          # 0 = no limit: the best backdrop at any resolution
    if "cover_max_width" not in cfg:                 # default follows the older IMAGE_SIZE setting
        cfg["cover_max_width"] = {"w780": 780, "w1280": 1280}.get(str(cfg["image_size"]), 0)
    cfg.setdefault("tvdb_api_key", "")
    cfg.setdefault("tvdb_pin", "")               # only needed for subscriber-model keys
    cfg.setdefault("fallback_to_tmdb", True)     # shows: use TMDB if TVDB has no background
    cfg.setdefault("lists", [])                  # optional: lists can also be added from /browse > Settings
    cfg.setdefault("mdblist_api_key", "")        # only needed for lists whose source is an MDBList list
    if not cfg.get("tmdb_api_key"):
        sys.exit("Missing configuration: need TMDB_API_KEY. Lists are added from /browse > Settings "
                 "(AIOMetadata/Jellyfin) or with the LISTS variable. See README.")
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

# --------------------------------------------------------------------------- settings (edited from /browse)
SETTINGS_FILE = DATA / "settings.json"
SETTINGS_LOCK = threading.RLock()

def _settings_load():
    try:
        return json.loads(SETTINGS_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}

SETTINGS = _settings_load()      # {"jellyfin": {url, user, password}, "jf_lists": [{path, key, enabled}]}

def settings_save():
    with SETTINGS_LOCK:
        tmp = SETTINGS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(SETTINGS, indent=1))
        os.replace(tmp, SETTINGS_FILE)

# ---- profiles: each one is a separate AIOMetadata configuration (its own Jellyfin address, login, lists and keys).
# Titles, backdrops and the image settings are shared. Keys stay unique across profiles, so every address is /<kind>/<key>.jpg.
DEFAULT_PID = "default"
_CTX = threading.local()

def _profiles_migrate():
    if isinstance(SETTINGS.get("profiles"), list) and SETTINGS["profiles"]:
        return False
    SETTINGS["profiles"] = [{"id": DEFAULT_PID, "name": "Default", "jellyfin": SETTINGS.pop("jellyfin", None) or {},
                             "jf_lists": SETTINGS.pop("jf_lists", None) or []}]
    return True
if _profiles_migrate():
    settings_save()

def _cur_pid():
    return getattr(_CTX, "pid", None) or DEFAULT_PID

def get_profile(pid=None):
    pid = pid or _cur_pid()
    for p in SETTINGS["profiles"]:
        if p["id"] == pid:
            p.setdefault("jf_lists", [])
            p.setdefault("jellyfin", {})
            return p
    raise KeyError(f"unknown profile '{pid}'")

class jf_ctx:
    """`with jf_ctx(profile_id):` makes every Jellyfin call below use that profile's connection and lists."""
    def __init__(self, pid):
        self.pid = pid or None
    def __enter__(self):
        if self.pid:
            get_profile(self.pid)
        self.prev = getattr(_CTX, "pid", None)
        _CTX.pid = self.pid or DEFAULT_PID
        return self
    def __exit__(self, *a):
        _CTX.pid = self.prev

LOGO_CORNERS = ("top-right", "top-left", "bottom-right", "bottom-left")
OPT_ENV = {k: CFG.get(k) for k in ("backdrop_max_width", "cover_max_width", "thumb_different", "cover_logo", "thumb_logo", "logo_corner",
                                    "backdrop_style", "image_languages", "debug_watermark")}   # defaults from env / config
WIDTH_CHOICES = (0, 3840, 2560, 1920, 1280)        # 0 = no limit
OPT_CHOICES = {"backdrop_max_width": WIDTH_CHOICES, "cover_max_width": WIDTH_CHOICES}

def apply_options():
    """Settings-tab choices override the environment values."""
    o = SETTINGS.get("options") or {}
    for k in ("backdrop_max_width", "cover_max_width"):      # an earlier build stored "no limit" as 100000
        if isinstance(o.get(k), int) and o[k] >= 100000:
            o[k] = 0
    for k, dflt in OPT_ENV.items():
        CFG[k] = o[k] if k in o else dflt

def options_save(body):
    o = dict(SETTINGS.get("options") or {})
    for k, allowed in OPT_CHOICES.items():
        if k in body:
            try:
                v = int(body[k])
            except (TypeError, ValueError):
                raise ValueError(f"{k} must be a number")
            if v not in allowed:
                raise ValueError(f"{k} must be one of {list(allowed)}")
            o[k] = v
    for k in ("thumb_different", "cover_logo", "thumb_logo", "debug_watermark"):
        if k in body:
            o[k] = bool(body[k])
    if "backdrop_style" in body:
        if body["backdrop_style"] not in ("textless", "text"):
            raise ValueError("backdrop_style must be 'textless' or 'text'")
        o["backdrop_style"] = body["backdrop_style"]
    if "image_languages" in body:
        if not isinstance(body["image_languages"], list) or not body["image_languages"]:
            raise ValueError("image_languages must be a list of language codes")
        items = [str(x).strip().lower() for x in body["image_languages"]]
        bad = [x for x in items if x and not (len(_L3.get(x, x)) == 2 and _L3.get(x, x).isalpha())]
        if bad:
            raise ValueError(f"image_languages: use two-letter codes such as en, fr, de (not {bad[0]!r})")
        o["image_languages"] = norm_langs(items)
    if "logo_corner" in body:
        if body["logo_corner"] not in LOGO_CORNERS:
            raise ValueError(f"logo_corner must be one of {list(LOGO_CORNERS)}")
        o["logo_corner"] = body["logo_corner"]
    changed = {k: v for k, v in o.items() if CFG.get(k) != v}
    SETTINGS["options"] = o
    settings_save()
    apply_options()
    if "image_languages" in changed:                       # logos are cached per title: choose them again in the new order
        for f in list(LOGO_DIR.glob("*")):
            try:
                f.unlink()
            except OSError:
                pass
    if {"backdrop_style", "image_languages"} & set(changed):
        CAND_CACHE.clear()
    if ({"thumb_logo", "logo_corner", "backdrop_style", "image_languages"} & set(changed)) and CFG.get("backdrops_enabled"):
        bd_kick()                                          # title thumbnails are rebuilt with / without the logo
    return {"options": options_view(), "changed": sorted(changed)}

def options_view():
    return {k: CFG.get(k) for k in OPT_ENV}

apply_options()

# --------------------------------------------------------------------------- http
def http_get(url, headers=None, retries=4, data=None, method=None):
    h = {"User-Agent": "quality-backdrops/1.0", "Accept": "*/*"}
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

def _need_mdblist():
    if not CFG.get("mdblist_api_key"):
        raise RuntimeError("MDBLIST_API_KEY is not set (needed for MDBList lists)")

def mdblist_feed_raw(spec):
    _need_mdblist()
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
    _need_mdblist()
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

def _under_max(cands, key, limit):
    """Candidates no wider than the limit; if every one is wider, just the narrowest."""
    if not limit or not cands:
        return cands
    under = [c for c in cands if (key(c) or 0) <= limit]
    return under or [min(cands, key=lambda c: key(c) or 0)]

def tmdb_size(width):
    """TMDB image size to download for a cover, from COVER_MAX_WIDTH (0 = original)."""
    m = CFG.get("cover_max_width") or 0
    if not m or (width and width <= m):
        return "original"
    return "w1280" if m >= 1280 else "w780"

def _pick_and_download(cands, url_of, lang_of, resizable=False):
    if not resizable:        # TMDB can scale an image down for us; other sources can't, so choose one that fits
        cands = _under_max(cands, lambda c: c.get("width", 0), CFG.get("cover_max_width") or 0)
    big = [c for c in cands if c.get("width", 0) >= CFG["min_backdrop_width"]] or cands
    # prefer textless (no title/logo burned in), then English, then best score, then widest
    if text_mode():
        order = img_langs()
        rank = lambda c: order.index(_lang2(lang_of(c))) if _lang2(lang_of(c)) in order else len(order) + (0 if lang_of(c) is None else 1)
        big.sort(key=lambda c: (-rank(c), c.get("vote_average", c.get("score", 0)) or 0, c.get("width", 0)), reverse=True)
    else:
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
                        {"include_image_language": ",".join(img_langs()) + ",null"})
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
        backs, lambda b: f"https://image.tmdb.org/t/p/{tmdb_size(b.get('width'))}{b['file_path']}",
        lambda b: b.get("iso_639_1"), resizable=True)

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
    out = {l["key"]: l for l in CFG["lists"]}                    # LISTS env / config.json win on a clash
    for p in SETTINGS["profiles"]:
        pre = "jellyfin:" if p["id"] == DEFAULT_PID else f"jellyfin@{p['id']}:"
        for l in p.get("jf_lists", []):
            if l.get("enabled") and l["key"] not in out:
                out[l["key"]] = {"key": l["key"], "source": pre + l["path"], "profile": p["id"]}
    return out

def load_items(key):
    try:
        return json.loads((LISTS / f"{key}.json").read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return []

def sync_list(key):
    src = list_defs()[key]["source"]
    log.info("syncing %s (%s)", key, src)
    global LIST_GEN
    PROG["sync"] = {"state": "running", "current": key, "since": time.time(), "last": PROG["sync"].get("last")}
    try:
        m = re.match(r"jellyfin(?:@([a-z0-9_-]+))?:(.*)\Z", src, re.S)
        if m:
            with jf_ctx(m.group(1)):
                items = jf_items(m.group(2))
        else:
            items = mdblist_items(src)
    except Exception:
        PROG["sync"] = {"state": "idle", "last": {"key": key, "at": time.time(), "error": True, "n": 0}}
        raise
    PROG["sync"] = {"state": "idle", "last": {"key": key, "at": time.time(), "n": len(items)}}
    if not items:
        log.warning("%s returned 0 items - keeping previous copy", key)
        return
    (LISTS / f"{key}.json").write_text(json.dumps(items))
    LIST_GEN += 1
    with LOCK:
        STATE["lists"].setdefault(key, {})["synced_at"] = time.time()
        save_state()
    log.info("%s: %d items", key, len(items))

def due(key):
    st = STATE["lists"].get(key, {})
    if not st.get("file"):
        return True
    if st.get("pin"):                      # cover chosen by hand and kept: no rotation
        return False
    return time.time() - st.get("picked_at", 0) >= PERIOD

def _art_keep():
    """Files in the art folder that a list is using right now (its cover, and a hand-picked thumbnail)."""
    return {st.get(k) for st in STATE["lists"].values() for k in ("file", "thumb_custom") if st.get(k)}

def art_trim():
    """Keep the cover-art cache under CACHE_MAX_MB by deleting the oldest files that
    are not any list's current cover. They are simply re-downloaded if needed again."""
    limit = CFG["cache_max_mb"] * 1048576
    if limit <= 0:
        return 0
    keep = _art_keep()
    files = [f for f in ART.iterdir() if f.is_file() and f.suffix != ".tmp"]
    total = sum(f.stat().st_size for f in files)
    removed = 0
    for f in sorted(files, key=lambda f: f.stat().st_mtime):
        if total <= limit:
            break
        if f.name in keep:
            continue
        try:
            n = f.stat().st_size
            f.unlink()
            total -= n
            removed += 1
        except OSError:
            pass
    if removed:
        log.info("art cache: removed %d old files (limit %d MB, now %.1f MB)",
                 removed, CFG["cache_max_mb"], total / 1048576)
    if total > limit:
        log.warning("art cache is %.1f MB, over CACHE_MAX_MB=%d (the rest are current covers)",
                    total / 1048576, CFG["cache_max_mb"])
    return removed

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
                if force:
                    st.pop("pin", None)           # an explicit re-roll resumes normal rotation
                _thumb_custom_clear(st)           # a different-picture thumbnail belongs to the old title
                old = st.pop("custom", None)      # a hand-picked file is no longer needed
                if old and old != p.name:
                    try:
                        (ART / old).unlink()
                    except OSError:
                        pass
                save_state()
                art_trim()
                try:
                    cover_outputs(key)            # build cover + thumbnail now, from the same pick
                except Exception as ex:
                    log.warning("[%s] could not prepare the cover files yet: %s", key, ex)
                log.info("[%s] new cover: %s", key, it["title"])
                return True
        log.warning("[%s] no item with usable art found", key)
        return False
    finally:
        LOCK.release()

def cover_url(key):
    return f"{CFG['base_url'].rstrip('/')}/collection-hero/{key}.jpg"

def cover_thumb_url(key):
    return f"{CFG['base_url'].rstrip('/')}/collection-covers/{key}.jpg"

# --------------------------------------------------------------------------- cover files: full size + thumbnail
# A list's cover is one pick. The full-size cover (optionally with the title's logo in the top-right corner) and
# the thumbnail are both made from that pick, so they always change at the same moment. The thumbnail is just the
# same picture, smaller, unless you chose a different image of the same title by hand.
OUT = DATA / "coverout"
LOGO_DIR = DATA / "logos"
OUT.mkdir(parents=True, exist_ok=True)
LOGO_DIR.mkdir(parents=True, exist_ok=True)
OUT_LOCK = threading.Lock()
_OUT_RETRY = {}            # build name -> time of a temporary logo failure (try again after a few minutes)

def _thumb_custom_clear(st):
    f = st.pop("thumb_custom", None)
    st.pop("thumb_src", None)
    if f:
        try:
            (ART / f).unlink()
        except OSError:
            pass

def fetch_logo(it):
    """Path of the title's logo (a PNG with transparency, from TMDB) or None if it has none.
    Raises Transient when TMDB could not be reached."""
    p = LOGO_DIR / (ikey(it).replace(":", "_") + ".png")
    if p.exists():
        return p
    none = p.with_suffix(".none")
    if none.exists() and time.time() - none.stat().st_mtime < NEG_RETRY_DAYS * 86400:
        return None
    tmdb = it.get("tmdb") or resolve_tmdb(it)
    if not tmdb:
        none.write_bytes(b"")
        return None
    try:
        imgs = tmdb_get(f"/{'movie' if it['type'] == 'movie' else 'tv'}/{tmdb}/images", {"include_image_language": ",".join(img_langs()) + ",null"})
    except urllib.error.HTTPError as e:
        if e.code == 404:
            none.write_bytes(b"")
            return None
        raise Transient(f"TMDB logos: {e}")
    except Exception as e:
        raise Transient(f"TMDB logos: {e}")
    logos = [l for l in imgs.get("logos") or [] if str(l.get("file_path", "")).lower().endswith(".png")]
    if not logos:
        none.write_bytes(b"")
        return None
    order = img_langs()
    rank = lambda l: order.index(_lang2(l.get("iso_639_1"))) if _lang2(l.get("iso_639_1")) in order else len(order)
    logos.sort(key=lambda l: (-rank(l), l.get("vote_average") or 0, l.get("width") or 0), reverse=True)
    try:
        data = http_get("https://image.tmdb.org/t/p/original" + logos[0]["file_path"])
        im = Image.open(io.BytesIO(data)).convert("RGBA")
    except Exception as e:
        raise Transient(f"logo download failed: {e}")
    if im.width > 1200:                                   # plenty for a corner logo, even on a 4K cover
        im = im.resize((1200, max(1, round(im.height * 1200 / im.width))), Image.Resampling.LANCZOS)
    tmp = p.with_suffix(".tmp")
    im.save(tmp, "PNG")
    os.replace(tmp, p)
    return p

def _watermark(data, text):
    """Debug mode: the image with its type written diagonally across it. Made on the fly, never stored."""
    if not HAVE_PIL:
        return data
    im = Image.open(io.BytesIO(data)).convert("RGBA")
    W, H = im.size
    label = text.upper()
    f100 = ImageFont.load_default(size=100)
    l, t, r, b = f100.getbbox(label)
    size = max(14, min(int(100 * (W * 0.78) / max(1, r - l)), int(H * 0.42)))
    font = ImageFont.load_default(size=size)
    stroke = max(2, size // 11)
    l, t, r, b = font.getbbox(label, stroke_width=stroke)
    layer = Image.new("RGBA", (r - l + 2 * stroke + 8, b - t + 2 * stroke + 8), (0, 0, 0, 0))
    ImageDraw.Draw(layer).text((stroke + 4 - l, stroke + 4 - t), label, font=font, fill=(255, 255, 255, 235),
                               stroke_width=stroke, stroke_fill=(220, 0, 0, 235))
    layer = layer.rotate(math.degrees(math.atan2(H, W)), expand=True, resample=Image.Resampling.BICUBIC)
    im.alpha_composite(layer, (max(0, (W - layer.width) // 2), max(0, (H - layer.height) // 2)))
    out = io.BytesIO()
    im.convert("RGB").save(out, "JPEG", quality=88)
    return out.getvalue()

LOGO_V = 3                                           # bump when logo size/position rules change: rebuilds thumbnails that have one

def _with_logo(data, logo_path, quality=92, thumb=False, corner=None):
    """The picture with the title's logo in the chosen corner (default top-right: apps often draw a badge top-left)
    over a soft shadow.
    Full-size covers: up to 26% of the width / 20% of the height. Thumbnails: up to 38% / 30%.
    Transparent padding around the logo is trimmed first, so the size limits apply to the visible logo."""
    im = Image.open(io.BytesIO(data)).convert("RGBA")
    lg = Image.open(logo_path).convert("RGBA")
    box = lg.getchannel("A").point(lambda a: 255 if a > 16 else 0).getbbox()
    if box:
        lg = lg.crop(box)
    W, H = im.size
    fw, fh = (0.38, 0.30) if thumb else (0.26, 0.20)
    scale = min(W * fw / lg.width, H * fh / lg.height, 4.0 if thumb else 1.6)
    lg = lg.resize((max(1, round(lg.width * scale)), max(1, round(lg.height * scale))), Image.Resampling.LANCZOS)
    m = round(W * 0.04)
    pad = max(4, round(W * 0.012))
    corner = corner or CFG.get("logo_corner") or "top-right"
    x = W - m - lg.width if corner.endswith("right") else m
    y = H - m - lg.height if corner.startswith("bottom") else m
    shadow = Image.new("L", (lg.width + 2 * pad, lg.height + 2 * pad), 0)
    shadow.paste(lg.getchannel("A").point(lambda a: int(a * 0.6)), (pad, pad + max(1, pad // 3)))
    shadow = shadow.filter(ImageFilter.GaussianBlur(max(1, pad / 3)))
    dark = Image.new("RGBA", shadow.size, (0, 0, 0, 255))
    dark.putalpha(shadow)
    im.alpha_composite(dark, (x - pad, y - pad))
    im.alpha_composite(lg, (x, y))
    out = io.BytesIO()
    im.convert("RGB").save(out, "JPEG", quality=int(quality), optimize=True, progressive=True)
    return out.getvalue()

def cover_outputs(key):
    """-> (full-size path, thumbnail path, tag) for a list's current cover, building them if needed.
    Raises nothing for a missing cover: returns None."""
    st = STATE["lists"].get(key, {})
    src = ART / st["file"] if st.get("file") else None
    if not src or not src.exists():
        return None
    if not HAVE_PIL:
        return src, src, "x"
    tag = hashlib.sha1("|".join(str(x) for x in (st["file"], int(st.get("picked_at", 0)), logo_cover() and f"{LOGO_V}{CFG['logo_corner']}",
                       CFG["thumb_width"], CFG["thumb_quality"], st.get("thumb_custom"), logo_thumb() and f"{LOGO_V}{CFG['logo_corner']}")).encode()).hexdigest()[:10]
    d = OUT / key
    full, thumb, mark = d / f"{tag}_full.jpg", d / f"{tag}_thumb.jpg", d / f"{tag}.plain"
    key_t = f"{key}/{tag}"

    def ready():
        return thumb.exists() and (full.exists() or mark.exists() or time.time() - _OUT_RETRY.get(key_t, 0) < 300)
    if not ready():
        with OUT_LOCK:
            if not ready():
                d.mkdir(parents=True, exist_ok=True)
                data = src.read_bytes()
                made_full = None
                temporary = False
                lp = None
                if logo_cover() or logo_thumb():
                    it = cover_item(key, st.get("item_key") or "")
                    try:
                        lp = fetch_logo(it) if it else None
                    except Transient as ex:
                        temporary = True
                        log.warning("[%s] logo not available right now: %s", key, ex)
                    except Exception as ex:
                        log.warning("[%s] logo could not be added: %s", key, ex)
                try:
                    if lp and logo_cover():
                        made_full = _with_logo(data, lp)
                except Exception as ex:
                    log.warning("[%s] logo could not be added: %s", key, ex)
                cu = ART / st["thumb_custom"] if st.get("thumb_custom") else None
                tdata = cu.read_bytes() if cu and cu.exists() else _shrink(data)[0]
                try:
                    if lp and logo_thumb():
                        tdata = _with_logo(tdata, lp, CFG["thumb_quality"], thumb=True)
                except Exception as ex:
                    log.warning("[%s] logo could not be added to the thumbnail: %s", key, ex)
                tmp = thumb.with_suffix(".tmp")
                tmp.write_bytes(tdata)
                os.replace(tmp, thumb)
                if made_full:
                    tmp = full.with_suffix(".tmp")
                    tmp.write_bytes(made_full)
                    os.replace(tmp, full)
                elif temporary:
                    _OUT_RETRY[key_t] = time.time()
                else:
                    mark.write_bytes(b"")
                for f in d.iterdir():                          # drop what belongs to earlier picks
                    if not f.name.startswith(tag):
                        try:
                            f.unlink()
                        except OSError:
                            pass
    return (full if full.exists() else src), (thumb if thumb.exists() else src), tag

# --------------------------------------------------------------------------- backdrops (best quality)
# The highest-resolution landscape backdrop for each title, served at /background/... so a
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
    if e.get("style", DEFAULT_SIG) != style_sig():     # style or languages changed since it was chosen
        return False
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
                        {"include_image_language": ",".join(img_langs()) + ",null"})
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
                    "thumb": "https://image.tmdb.org/t/p/w780" + b["file_path"],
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
                    "lang": a.get("language"), "score": a.get("score") or 0, "thumb": a.get("thumbnail"),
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
                    "lang": a.get("language"), "score": a.get("score") or 0, "thumb": a.get("thumbnail"),
                    "src_id": "tvdb:" + str(a.get("id") or a["image"])})
    return out, mid

def head_size(url):
    """File size in bytes via HEAD (0 if unknown). A larger file at the same resolution = less compression."""
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "quality-backdrops/1.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return int(r.headers.get("Content-Length") or 0)
    except Exception:
        return 0

def fanart_candidates(it, ids):
    """fanart.tv backgrounds (and 16:9 thumbs). The API gives no pixel sizes: backgrounds are 1920x1080
    by fanart.tv's rules, so those dimensions are marked 'assumed' and corrected after download."""
    key = CFG["fanart_api_key"]
    if not key:
        return [], None
    if it["type"] == "movie":
        ident = it.get("tmdb") or ids.get("tmdb") or it.get("imdb")
        path, kinds = f"/movies/{ident}", ("moviebackground", "moviethumb")
    else:
        ident = it.get("tvdb") or ids.get("tvdb") or resolve_tvdb(it)
        path, kinds = f"/tv/{ident}", ("showbackground", "tvthumb")
    if not ident:
        return [], None
    qs = {"api_key": key}
    if CFG["fanart_client_key"]:
        qs["client_key"] = CFG["fanart_client_key"]
    try:
        data = json.loads(http_get(f"https://webservice.fanart.tv/v3{path}?{urllib.parse.urlencode(qs)}"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return [], ident
        raise Transient(f"fanart.tv: HTTP {e.code}")
    except Exception as e:
        raise Transient(f"fanart.tv: {e}")
    out = []
    for kind in kinds:
        for a in data.get(kind) or []:
            u = a.get("url")
            if not u:
                continue
            w, h = (1920, 1080) if kind.endswith("background") else (1000, 562)
            lang = a.get("lang")
            likes = _to_int(a.get("likes")) or 0
            out.append({"source": "fanart", "url": u, "thumb": u.replace("/fanart/", "/preview/", 1),
                        "width": w, "height": h, "assumed": True,
                        "lang": None if lang in (None, "", "00") else lang, "score": min(likes, 100) / 10,
                        "src_id": "fanart:" + str(a.get("id") or u)})
    return out, ident

def img_dims(data):
    """(width, height) read from a JPEG or PNG header, or None. No image libraries needed."""
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
        if data[:3] == b"\xff\xd8\xff":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                m = data[i + 1]
                if m == 0xFF:
                    i += 1
                    continue
                if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
                    i += 2
                    continue
                if m == 0xD9:
                    break
                if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
                    w, h = int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
                    return (w, h) if w and h else None
                i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    except Exception:
        pass
    return None

def bd_gather(it, errors=None):
    """Candidates from every source. Source order doesn't matter: the best image wins.
    With `errors` (a list) a failing source is recorded instead of aborting the whole lookup."""
    cands, ids = [], {}

    def run(fn, label):
        try:
            return fn()
        except Transient as ex:
            if errors is None:
                raise
            errors.append(f"{label}: {ex}")
            return [], None

    if it["type"] == "show":
        c, ids["tvdb"] = run(lambda: tvdb_candidates(it), "TVDB")
        cands += c
        if not cands or CFG["backdrop_best_of_both"]:
            c, ids["tmdb"] = run(lambda: tmdb_candidates(it), "TMDB")
            cands += c
    else:
        c, ids["tmdb"] = run(lambda: tmdb_candidates(it), "TMDB")
        cands += c
        if CFG["backdrop_tvdb_movies"]:
            c, _ = run(lambda: tvdb_movie_candidates(it), "TVDB")
            cands += c
    if CFG["fanart_api_key"] and CFG["backdrop_fanart"]:
        c, _ = run(lambda: fanart_candidates(it, ids), "fanart.tv")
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
    ok = _under_max(ok, lambda c: c["width"], CFG.get("backdrop_max_width") or 0)
    if text_mode():                                    # your language(s) first, then English, then textless
        big = [c for c in ok if c["width"] >= 1280]
        for lg in img_langs():
            hit = [c for c in big if _lang2(c["lang"]) == lg]
            if hit:
                ok = hit
                break
        else:
            tl = [c for c in big if not _lang2(c["lang"])]
            if tl:
                ok = tl
    elif CFG["backdrop_prefer_textless"]:
        tl = [c for c in ok if not c["lang"] and c["width"] >= 1280]
        if tl:
            ok = tl
    ok.sort(key=lambda c: (_tier(c["width"]), c["width"] * c["height"], c["score"]), reverse=True)
    top = [c for c in ok if (_tier(c["width"]), c["width"] * c["height"]) ==
           (_tier(ok[0]["width"]), ok[0]["width"] * ok[0]["height"])]
    if len(top) > 1:                                   # same resolution: prefer the least-compressed file
        for c in top[:8]:
            if "bytes" not in c:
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
        if e and e.get("pin") and e.get("file") and (BD_DIR / e["file"]).exists():
            e["checked"] = time.time()                 # manually pinned: never replaced automatically
            e["style"] = style_sig()
            _bd_store(key, e)
            return e
        cands, primary, ids = bd_gather(it)
        best = bd_choose(cands, primary)
        base = {"type": it["type"], "title": it.get("title"), "checked": time.time(),
                "tmdb": ids.get("tmdb") or it.get("tmdb"), "tvdb": ids.get("tvdb") or it.get("tvdb"),
                "imdb": it.get("imdb"), "style": style_sig()}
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
        w, h = img_dims(data) or (best["width"], best["height"])
        fname = key.replace(":", "_") + ext
        tmp = BD_DIR / (fname + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, BD_DIR / fname)
        if e and e.get("file") and e["file"] != fname:
            try:
                (BD_DIR / e["file"]).unlink()
            except OSError:
                pass
        ne = dict(base, file=fname, bytes=len(data), width=w, height=h,
                  source=best["source"], src_id=best["src_id"], lang=best["lang"])
        for k_ in ("th", "th_try"):
            if e and e.get(k_):
                ne[k_] = e[k_]
        _bd_store(key, ne)
        log.info("backdrop: %s -> %dx%d from %s (%.1f MB)", it.get("title"), w, h,
                 best["source"], len(data) / 1e6)
        return ne


# ---- thumbnails: small, and a different picture from the backdrop
try:
    from PIL import Image, ImageFilter, ImageDraw, ImageFont
    import math
    HAVE_PIL = True
except Exception:                                      # Pillow not installed: thumbnails are disabled
    HAVE_PIL = False

def thumbs_ok():
    return CFG["thumbs_enabled"] and HAVE_PIL

def _th_file(key):
    return key.replace(":", "_") + "__th.jpg"

def _dhash(data):
    """64-bit perceptual hash: the same picture from two sources hashes (almost) the same."""
    im = Image.open(io.BytesIO(data))
    if im.format == "JPEG":
        im.draft("L", (64, 64))                        # decode big JPEGs fast
    px = list(im.convert("L").resize((9, 8), Image.Resampling.LANCZOS).getdata())
    bits = 0
    for r in range(8):
        for c in range(8):
            bits = (bits << 1) | (px[r * 9 + c] > px[r * 9 + c + 1])
    return bits

def _hamming(a, b):
    return bin(a ^ b).count("1")

def _shrink(data):
    """-> (jpeg bytes, w, h) at THUMB_WIDTH."""
    im = Image.open(io.BytesIO(data))
    w = CFG["thumb_width"]
    if im.format == "JPEG":
        im.draft("RGB", (w, w))
    im = im.convert("RGB")
    if im.width > w:
        im = im.resize((w, max(1, round(im.height * w / im.width))), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=int(CFG["thumb_quality"]), optimize=True, progressive=True)
    return out.getvalue(), im.width, im.height

def _th_url(c):
    u, w = c["url"], CFG["thumb_width"]
    if "image.tmdb.org/t/p/original/" in u:            # TMDB can send a smaller file directly
        sz = "w780" if w <= 780 else "w1280" if w <= 1280 else "original"
        u = u.replace("/t/p/original/", f"/t/p/{sz}/")
    return u

PV_DIR = DATA / "preview"

def preview_file(src):
    """A small copy of a stored image for the browse grid, so a page doesn't download dozens of 4K files.
    Built on first use and kept in the data volume. Returns None if it can't be made (the original is used)."""
    if not HAVE_PIL:
        return None
    try:
        PV_DIR.mkdir(exist_ok=True)
        dst = PV_DIR / (src.stem + ".jpg")
        if dst.exists() and dst.stat().st_mtime >= src.stat().st_mtime:
            return dst
        im = Image.open(src)
        if im.format == "JPEG":
            im.draft("RGB", (480, 480))
        im = im.convert("RGB")
        if im.width > 480:
            im = im.resize((480, max(1, round(im.height * 480 / im.width))), Image.Resampling.LANCZOS)
        tmp = dst.with_suffix(f".{threading.get_ident()}.tmp")
        im.save(tmp, "JPEG", quality=72, optimize=True)
        os.replace(tmp, dst)
        return dst
    except Exception as ex:
        log.debug("preview failed for %s: %s", src.name, ex)
        return None

def preview_clear():
    if PV_DIR.exists():
        for f in PV_DIR.iterdir():
            try:
                f.unlink()
            except OSError:
                pass

def th_needed(e):
    if not thumbs_ok() or not e or not e.get("file"):
        return False
    th = e.get("th")
    if th and (BD_DIR / th["file"]).exists():
        if th.get("pin") or th.get("bd_src") == e.get("src_id"):
            # up to date unless the logo setting changed since it was built (or the logo could not be fetched then)
            return (bool(th.get("logo_want")) != logo_thumb() or th.get("style", DEFAULT_SIG) != style_sig()
                    or (logo_thumb() and (th.get("logo") == "retry" or th.get("logo_v") != LOGO_V
                                                       or th.get("logo_corner") != CFG["logo_corner"])))
    return time.time() - e.get("th_try", 0) > 86400

def th_build(it, src_id=None, pin=False):
    """Create the thumbnail for a title. Automatic: the best candidate that is a different
    picture from the backdrop in use. With src_id: that exact candidate (a hand pick)."""
    if not thumbs_ok():
        raise ValueError("thumbnails are disabled (THUMBS_ENABLED or Pillow missing)")
    key = ikey(it)
    e = BD_INDEX.get(key)
    if not e or not e.get("file") or not (BD_DIR / e["file"]).exists():
        raise ValueError("no backdrop for this title yet")
    if not src_id:                                     # automatic attempts are throttled after a failure
        with BD_FETCH_LOCK:
            cur = dict(BD_INDEX.get(key) or {})
            cur["th_try"] = time.time()
            _bd_store(key, cur)
    bd_data = (BD_DIR / e["file"]).read_bytes()
    chosen, data, same = None, None, False
    old = e.get("th") or {}
    if (not src_id and old.get("file") and (BD_DIR / old["file"]).exists()
            and (old.get("pin") or (old.get("bd_src") == e.get("src_id") and old.get("style", DEFAULT_SIG) == style_sig()))):
        # only the logo setting changed: keep the same picture (and a hand pick stays a hand pick)
        if old.get("same"):
            data, same = bd_data, True
        elif old.get("src_id"):
            c = next((x for x in bd_cands(it)["cands"] if x["src_id"] == old["src_id"] and x["eligible"]), None)
            if c:
                try:
                    data, chosen, pin = http_get(_th_url(c)), c, bool(old.get("pin"))
                except Exception as ex:                    # the source can't be reached: choose again below
                    log.debug("keeping the thumbnail picture failed: %s", ex)
    if data is not None:
        pass
    elif src_id:
        chosen = next((x for x in bd_cands(it)["cands"] if x["src_id"] == src_id), None)
        if chosen is None:
            chosen = next((x for x in bd_cands(it, refresh=True)["cands"] if x["src_id"] == src_id), None)
        if chosen is None:
            raise KeyError("that image is no longer offered by its source")
        if not chosen["eligible"]:
            raise ValueError("only 16:9 images can be used")
        data = http_get(_th_url(chosen))
    elif CFG["thumb_different"]:
        ref = _dhash(bd_data)
        pool = [c for c in bd_gather(it)[0] if c["src_id"] != e.get("src_id")]
        for _ in range(5):
            c = bd_choose(pool)
            if not c:
                break
            pool.remove(c)
            try:
                d = http_get(_th_url(c))
                if _hamming(_dhash(d), ref) > 8:       # a genuinely different picture
                    chosen, data = c, d
                    break
            except Transient:
                continue
            except Exception as ex:
                log.debug("thumb candidate rejected: %s", ex)
    if data is None:                                   # nothing different available: shrink the backdrop itself
        data, same = bd_data, True
    jpg, w, h = _shrink(data)
    want_logo, logo_state = logo_thumb(), "off"
    if want_logo:
        logo_state = "none"
        try:
            lp = fetch_logo(it)
            if lp:
                jpg, logo_state = _with_logo(jpg, lp, CFG["thumb_quality"], thumb=True), "yes"
        except Transient as ex:
            logo_state = "retry"
            log.warning("thumbnail logo for %s not available right now: %s", it.get("title"), ex)
        except Exception as ex:
            log.warning("thumbnail logo for %s: %s", it.get("title"), ex)
    fname = _th_file(key)
    tmp = BD_DIR / (fname + ".tmp")
    tmp.write_bytes(jpg)
    os.replace(tmp, BD_DIR / fname)
    with BD_FETCH_LOCK:
        cur = dict(BD_INDEX.get(key) or e)
        cur["th_try"] = 0                              # success: th_try only throttles retries after failures
        cur["th"] = {"file": fname, "bytes": len(jpg), "width": w, "height": h, "same": same,
                     "source": (chosen or {}).get("source") or e.get("source"),
                     "src_id": (chosen or {}).get("src_id") or e.get("src_id"),
                     "bd_src": e.get("src_id"), "checked": time.time(), "logo_want": want_logo, "logo": logo_state, "logo_v": LOGO_V, "logo_corner": CFG["logo_corner"], "style": style_sig(),
                     **({"pin": True} if pin else {})}
        _bd_store(key, cur)
    log.info("thumbnail: %s -> %dx%d, %.0f KB (%s)", it.get("title"), w, h, len(jpg) / 1024,
             "same picture as backdrop" if same else "from " + str(cur["th"]["source"]))
    return cur

def _th_bg(it):
    try:
        th_build(it)
    except Exception as ex:
        log.warning("thumbnail %s: %s", it.get("title"), ex)

def th_unpin(it):
    key = ikey(it)
    with BD_FETCH_LOCK:
        e = dict(BD_INDEX.get(key) or {})
        if e.get("th"):
            e["th"] = {k: v for k, v in e["th"].items() if k != "pin"}
            e["th"]["bd_src"] = None                   # force a fresh automatic choice
            e["th_try"] = 0
            _bd_store(key, e)
    return th_build(it)

# ---- backdrop browser: compare every candidate and pin a manual choice
CAND_CACHE = {}
CAND_TTL = 600

def bd_item_by_key(k):
    for it in bd_catalogue():
        if ikey(it) == k:
            return it
    return None

def bd_row(it, e, lists=None):
    e = e or {}
    return {"key": ikey(it), "type": it["type"], "title": it.get("title"), "year": it.get("year"),
            "tmdb": it.get("tmdb") or e.get("tmdb"), "tvdb": it.get("tvdb") or e.get("tvdb"),
            "imdb": it.get("imdb") or e.get("imdb"),
            "lists": lists if lists is not None else [], "width": e.get("width") if e.get("file") else None,
            "height": e.get("height"), "source": e.get("source"), "bytes": e.get("bytes"),
            "pinned": bool(e.get("pin")), "ver": hashlib.sha1(str(e.get("src_id")).encode()).hexdigest()[:8],
            "th": ({"width": e["th"].get("width"), "height": e["th"].get("height"), "source": e["th"].get("source"),
                    "same": bool(e["th"].get("same")), "pinned": bool(e["th"].get("pin")),
                    "ver": hashlib.sha1(f'{e["th"].get("src_id")}{e["th"].get("checked")}'.encode()).hexdigest()[:8]}
                   if e.get("th") else None)}

def bd_titles():
    members, items = {}, {}
    for lk in list_defs():
        for it in load_items(lk):
            k = ikey(it)
            items.setdefault(k, it)
            members.setdefault(k, []).append(lk)
    return {"titles": [bd_row(it, BD_INDEX.get(k), members[k]) for k, it in items.items()], "status": bd_status()}

def bd_cands(it, refresh=False):
    key = ikey(it)
    hit = CAND_CACHE.get(key)
    if hit and not refresh and time.time() - hit[0] < CAND_TTL:
        return hit[1]
    errors = []
    cands, _, _ids = bd_gather(it, errors)
    for c in cands:
        c["eligible"] = bool(c["width"] and c["height"] and 1.6 <= c["width"] / c["height"] <= 1.9)
        c["textless"] = not c["lang"]
    top = sorted((c for c in cands if c["eligible"]), key=lambda c: c["width"] * c["height"], reverse=True)[:16]
    with ThreadPoolExecutor(max_workers=8) as pool:    # file sizes: bigger at equal resolution = less compressed
        for c, n in zip(top, pool.map(lambda c: head_size(c["url"]), top)):
            c["bytes"] = n
    best = bd_choose(cands)
    res = {"cands": cands, "auto": best["src_id"] if best else None, "errors": errors}
    CAND_CACHE[key] = (time.time(), res)
    return res

def bd_candidates_view(it, refresh=False):
    r = bd_cands(it, refresh)
    e = BD_INDEX.get(ikey(it)) or {}
    fields = ("src_id", "source", "url", "thumb", "width", "height", "assumed", "lang", "textless",
              "score", "bytes", "eligible")
    rows = [{k: c.get(k) for k in fields} for c in r["cands"]]
    rows.sort(key=lambda c: (c["eligible"], _tier(c["width"] or 0), (c["width"] or 0) * (c["height"] or 0),
                             c.get("bytes") or 0), reverse=True)
    th = e.get("th") or {}
    return {"title": it.get("title"), "type": it["type"],
            "ids": {"tmdb": it.get("tmdb") or e.get("tmdb"), "tvdb": it.get("tvdb") or e.get("tvdb"),
                    "imdb": it.get("imdb") or e.get("imdb")},
            "current": e.get("src_id"), "pinned": bool(e.get("pin")),
            "auto": r["auto"], "errors": r["errors"], "candidates": rows,
            "thumbs": thumbs_ok(), "thumb_current": th.get("src_id"),
            "thumb_size": f'{th.get("width")}x{th.get("height")}' if th.get("width") else None,
            "thumb_kb": round(th.get("bytes", 0) / 1024) if th.get("bytes") else None, "thumb_pinned": bool(th.get("pin")),
            "thumb_same": bool(th.get("same"))}

def bd_pick(it, src_id):
    """Download one chosen candidate, make it the served backdrop, and pin it (no automatic replacement)."""
    key = ikey(it)
    c = next((x for x in bd_cands(it)["cands"] if x["src_id"] == src_id), None)
    if c is None:
        c = next((x for x in bd_cands(it, refresh=True)["cands"] if x["src_id"] == src_id), None)
    if c is None:
        raise KeyError("that image is no longer offered by its source")
    if not c["eligible"]:
        raise ValueError("only 16:9 images can be used")
    try:
        data = http_get(c["url"])
    except Exception as ex:
        raise Transient(f"download failed: {ex}")
    ext = _sniff_ext(data)
    if not ext:
        raise Transient("downloaded file is not a usable image")
    w, h = img_dims(data) or (c["width"], c["height"])
    with BD_FETCH_LOCK:
        e = dict(BD_INDEX.get(key) or {})
        fname = key.replace(":", "_") + ext
        tmp = BD_DIR / (fname + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, BD_DIR / fname)
        if e.get("file") and e["file"] != fname:
            try:
                (BD_DIR / e["file"]).unlink()
            except OSError:
                pass
        e.update(type=it["type"], title=it.get("title"), checked=time.time(), file=fname, bytes=len(data),
                 width=w, height=h, source=c["source"], src_id=c["src_id"], lang=c["lang"], pin=c["src_id"],
                 tmdb=e.get("tmdb") or it.get("tmdb"), tvdb=e.get("tvdb") or it.get("tvdb"),
                 imdb=e.get("imdb") or it.get("imdb"))
        _bd_store(key, e)
    log.info("backdrop: %s pinned by hand -> %dx%d from %s", it.get("title"), w, h, c["source"])
    return e

def bd_unpin(it):
    key = ikey(it)
    with BD_FETCH_LOCK:
        e = BD_INDEX.get(key)
        if e and e.get("pin"):
            e = dict(e)
            e.pop("pin", None)
            _bd_store(key, e)
    CAND_CACHE.pop(key, None)
    return bd_fetch(it, force=True)

# ---- Jellyfin / AIOMetadata as a list source. Everything is read-only.
KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
JF_STATES = {}

class _JFState:
    """The login state (token, user id...) of the profile the current thread is working for."""
    @staticmethod
    def _d():
        return JF_STATES.setdefault(_cur_pid(), {"token": None, "uid": None, "user": None, "hidden": set(), "sig": None})
    def __getitem__(self, k):
        return self._d()[k]
    def update(self, **kw):
        self._d().update(kw)
JF = _JFState()
JF_LOCK = threading.RLock()
JF_FOLDERS = {"BoxSet", "Folder", "CollectionFolder", "UserView", "Playlist"}
JF_FEEDS = {"@resume": ("/UserItems/Resume", "Continue Watching"),
            "@nextup": ("/Shows/NextUp", "Next Up"), "@upcoming": ("/Shows/Upcoming", "Upcoming"),
            "@favorites": ("/Items", "Favorites")}
JF_OPTIONAL_FEEDS = {"@resume": "Continue Watching", "@favorites": "Favorites"}   # offered only if the server answers

def jf_feed_raw(path, limit=100):
    """The raw items of one of the built-in rows. Continue Watching is Jellyfin's Resume list: newer servers answer
    on /UserItems/Resume, older ones on /Users/<id>/Items/Resume, so the second is tried if the first is refused."""
    uid = jf_uid()
    params = {"userId": uid, "Limit": limit, "Fields": JF_FIELDS}
    if path == "@favorites":                               # the items you marked as favourite (a watchlist)
        params.update({"Recursive": "true", "Filters": "IsFavorite", "IncludeItemTypes": "Movie,Series"})
        if limit > 1:
            params["Limit"] = 500
        return jf_get("/Items", params).get("Items", [])
    if path == "@resume":
        params["MediaTypes"] = "Video"
        try:
            return jf_get("/UserItems/Resume", params).get("Items", [])
        except Transient:
            return jf_get(f"/Users/{uid}/Items/Resume", params).get("Items", [])
    return jf_get(JF_FEEDS[path][0], params).get("Items", [])
JF_FIELDS = "ProviderIds,ProductionYear"
JF_NAMES_FILE = DATA / "jf_names.json"

def _jn(x):
    return str(x or "").replace("-", "").lower()

def jf_conf():
    p = get_profile()
    s = p.get("jellyfin") or {}
    env = p["id"] == DEFAULT_PID                       # the JELLYFIN_* variables belong to the default profile
    return {"url": (s.get("url") or (CFG.get("jellyfin_url") if env else "") or "").strip().rstrip("/"),
            "user": s.get("user") or (CFG.get("jellyfin_user") if env else "") or "",
            "password": s.get("password") or (CFG.get("jellyfin_password") if env else "") or ""}

def _jf_headers(conf, token=None):
    dev = hashlib.sha1((conf["url"] + conf["user"]).encode()).hexdigest()[:16]
    auth = f'MediaBrowser Client="quality-backdrops", Device="quality-backdrops", DeviceId="{dev}", Version="1.0"'
    if token:
        auth += f', Token="{token}"'
    return {"Authorization": auth, "X-Emby-Authorization": auth, "Accept": "application/json"}

def jf_login(conf=None):
    conf = conf or jf_conf()
    if not conf["url"] or not conf["user"]:
        raise Transient("AIOMetadata (Jellyfin) is not configured - open /browse > Settings")
    h = _jf_headers(conf)
    h["Content-Type"] = "application/json"
    with JF_LOCK:
        try:
            r = json.loads(http_get(conf["url"] + "/Users/AuthenticateByName", h, retries=2,
                                    data=json.dumps({"Username": conf["user"], "Pw": conf["password"]}).encode(),
                                    method="POST"))
        except urllib.error.HTTPError as e:
            raise Transient("Jellyfin login failed: " + ("wrong username or password" if e.code == 401
                                                         else f"HTTP {e.code} (is the URL right?)")) from None
        except (RuntimeError, ValueError) as e:
            raise Transient(f"cannot reach {conf['url']}: {e}") from None
        if not r.get("AccessToken") or not (r.get("User") or {}).get("Id"):
            raise Transient("Jellyfin login returned no access token")
        u = r["User"]
        JF.update(token=r["AccessToken"], uid=u["Id"], user=u.get("Name"),
                  hidden={_jn(x) for x in (u.get("Configuration") or {}).get("MyMediaExcludes", [])},
                  sig=(conf["url"], conf["user"], conf["password"]))
    try:
        info = json.loads(http_get(conf["url"] + "/System/Info/Public", retries=1))
    except Exception:
        info = {}
    return {"server": info.get("ServerName"), "user": JF["user"], "version": info.get("Version")}

def jf_get(path, params=None):
    conf = jf_conf()
    if not JF["token"] or JF["sig"] != (conf["url"], conf["user"], conf["password"]):
        jf_login(conf)
    url = conf["url"] + path + (("?" + urllib.parse.urlencode(params)) if params else "")
    for attempt in (0, 1):
        try:
            return json.loads(http_get(url, _jf_headers(conf, JF["token"]), retries=2))
        except urllib.error.HTTPError as e:
            if e.code == 401 and attempt == 0:
                jf_login(conf)
                continue
            raise Transient(f"Jellyfin returned HTTP {e.code} for {path}") from None
        except (RuntimeError, ValueError) as e:
            raise Transient(f"Jellyfin request {path} failed: {e}") from None

def jf_uid():
    conf = jf_conf()
    if not JF["token"] or JF["sig"] != (conf["url"], conf["user"], conf["password"]):
        jf_login(conf)
    return JF["uid"]

def jf_children(parent, fields="", limit=0):
    """Every child of a library or collection. The server's TotalRecordCount is only a hint, so a short page ends it."""
    out = []
    while len(out) < 5000:
        want = 100 if not limit else min(100, limit - len(out))
        if want <= 0:
            break
        r = jf_get("/Items", {"ParentId": parent, "userId": jf_uid(), "Fields": fields, "StartIndex": len(out),
                              "Limit": want, "SortBy": "SortName", "SortOrder": "Ascending"})
        page = r if isinstance(r, list) else r.get("Items", [])
        out += page
        if len(page) < want:
            break
    return out

def jf_views():
    r = jf_get("/UserViews", {"userId": jf_uid(), "includeHidden": "false"})
    return [v for v in r.get("Items", []) if _jn(v.get("Id")) not in JF["hidden"]]

def jf_discover():
    """Every list reachable from the libraries you can see, plus Next Up and Upcoming."""
    out = []
    for p, (_, n) in JF_FEEDS.items():
        if p in JF_OPTIONAL_FEEDS:                         # not every Jellyfin-compatible server has these
            try:
                jf_feed_raw(p, 1)
            except Exception as ex:                         # optional row: never let it break the discovery
                log.info("this server has no %s list (%s); not offering it", n, ex)
                continue
        out.append({"path": p, "name": n, "rel": p, "depth": 0, "feed": True})

    def walk(node, prefix, rel, depth):
        for k in jf_children(node["Id"], limit=300):
            if k.get("Type") in JF_FOLDERS and k.get("Name"):
                r = f"{rel}/{k['Name']}" if rel else k["Name"]
                out.append({"path": f"{prefix}/{k['Name']}", "name": k["Name"], "rel": r, "depth": depth})
                if depth < 3:
                    walk(k, f"{prefix}/{k['Name']}", r, depth + 1)
    for v in jf_views():
        walk(v, v["Name"], "", 1)
    return out

def jf_node(path):
    """Resolve 'Library/Collection/List' (or without the library name) to a Jellyfin item."""
    parts = [x for x in path.split("/") if x]
    for v in jf_views():
        tries = ([parts[1:]] if parts and parts[0].lower() == v["Name"].lower() else []) + [parts]
        for names in tries:
            node = v
            for nm in names:
                node = next((k for k in jf_children(node["Id"], limit=300)
                             if k.get("Type") in JF_FOLDERS and (k.get("Name") or "").lower() == nm.lower()), None)
                if node is None:
                    break
            if node is not None and names:
                return node
    raise RuntimeError(f"list '{path}' was not found in Jellyfin")

def _names_load():
    try:
        return json.loads(JF_NAMES_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
JF_NAMES = _names_load()

def _tvdb_by_name(name, year):
    """Anime often arrive with only MAL/AniList ids: find the TVDB series by title (logged, remembered)."""
    key = f"{name.lower()}|{year or ''}"
    if key in JF_NAMES:
        return JF_NAMES[key]["tvdb"]
    if not CFG.get("tvdb_api_key"):
        return None
    res = []
    for params in ([{"query": name, "type": "series", "year": year}] if year else []) + [{"query": name, "type": "series"}]:
        try:
            res = [r for r in (tvdb_get("/search", params).get("data") or []) if r.get("tvdb_id")]
        except Exception as e:
            log.warning("TVDB name search for '%s' failed: %s", name, e)
            return None
        if res:
            break
    if not res:
        log.warning("jellyfin: '%s' has no TMDB/TVDB id and no TVDB match by name - skipped", name)
        return None
    pick = next((r for r in res if (r.get("name") or "").lower() == name.lower()), res[0])
    JF_NAMES[key] = {"tvdb": int(pick["tvdb_id"]), "name": pick.get("name")}
    tmp = JF_NAMES_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(JF_NAMES, indent=1))
    os.replace(tmp, JF_NAMES_FILE)
    log.info("jellyfin: '%s' (%s) has no TMDB/TVDB id - matched TVDB '%s' (%s) by name", name, year or "?",
             pick.get("name"), pick["tvdb_id"])
    return int(pick["tvdb_id"])

def _jf_item(i, kind):
    lp = {k.lower(): v for k, v in (i.get("ProviderIds") or {}).items()}
    it = {"type": "movie" if kind == "Movie" else "show", "tmdb": _to_int(lp.get("tmdb")), "imdb": lp.get("imdb") or None,
          "title": i.get("Name") or "?", "year": i.get("ProductionYear")}
    if kind == "Series":
        it["tvdb"] = _to_int(lp.get("tvdb"))               # movies: TMDB only (Jellyfin's movie TVDB ids are unreliable)
        if not (it["tvdb"] or it["tmdb"] or it["imdb"]):
            it["tvdb"] = _tvdb_by_name(it["title"], it["year"])
    return it

def _jf_enabled_paths():
    return [str(l.get("path") or "").strip("/").lower() for l in get_profile()["jf_lists"] if l.get("enabled")]

def _jf_is_enabled(path, enabled):
    p = path.strip("/").lower()
    return any(e == p or e.endswith("/" + p) or p.endswith("/" + e) for e in enabled)

def _jf_raw_tree(node_id, path="", depth=0, enabled=None):
    """Children of a list. A collection that holds other lists gives only the items of the lists you enabled
    inside it (never items sitting directly in the collection)."""
    kids = jf_children(node_id, JF_FIELDS)
    folders = [k for k in kids if k.get("Type") in JF_FOLDERS]
    if not folders:
        return kids
    enabled = _jf_enabled_paths() if enabled is None else enabled
    out = [k for k in kids if k.get("Type") not in JF_FOLDERS] if depth > 0 and _jf_is_enabled(path, enabled) else []
    for k in folders:
        cp = (path + "/" + str(k.get("Name") or "")).strip("/")
        if depth < 3 and (_jf_is_enabled(cp, enabled) or any(e.startswith(cp.lower() + "/") or ("/" + cp.lower() + "/") in e for e in enabled)):
            out += _jf_raw_tree(k["Id"], cp, depth + 1, enabled)
    return out

def jf_items(path):
    """Items of a Jellyfin list as the rotator's normalised items. Episodes (Next Up / Upcoming) become their show."""
    if path in JF_FEEDS:
        raw = jf_feed_raw(path)
    else:
        raw = _jf_raw_tree(jf_node(path)["Id"], path.strip("/"))
    sids = sorted({i["SeriesId"] for i in raw if i.get("Type") == "Episode" and i.get("SeriesId")})
    series = {}
    for n in range(0, len(sids), 50):
        for sr in jf_get("/Items", {"userId": jf_uid(), "Ids": ",".join(sids[n:n + 50]), "Fields": JF_FIELDS}).get("Items", []):
            series[_jn(sr.get("Id"))] = sr
    out, seen = [], set()
    for i in raw:
        kind = i.get("Type")
        if kind == "Episode":
            i, kind = series.get(_jn(i.get("SeriesId"))), "Series"
            if not i:
                continue
        if kind not in ("Movie", "Series"):
            continue
        it = _jf_item(i, kind)
        k = ikey(it)
        if k not in seen and not k.endswith(":None"):
            seen.add(k)
            out.append(it)
    return out

def _slug(t):
    return re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-") or "list"

def jf_connect(body):
    cur = get_profile().get("jellyfin") or {}
    conf = {"url": str(body.get("url") or "").strip().rstrip("/"), "user": str(body.get("user") or "").strip(),
            "password": body.get("password") or cur.get("password") or (CFG.get("jellyfin_password") if _cur_pid() == DEFAULT_PID else "") or ""}
    if not conf["url"].startswith(("http://", "https://")):
        raise ValueError("the URL must start with http:// or https://")
    if not conf["user"]:
        raise ValueError("a username is required")
    info = jf_login(conf)
    get_profile()["jellyfin"] = conf
    settings_save()
    return info

def _suggest_key(pid, rel, taken):
    """The key the app would choose for a list: its path as a slug, with the profile name in front for
    every profile except the default one, and a number added if it is already taken."""
    base = (_slug(rel) if pid == DEFAULT_PID else _slug(f"{pid} {rel}"))[:64].strip("-") or "list"
    key, c = base, 2
    while key in taken:
        suf = f"-{c}"
        key, c = base[:64 - len(suf)].rstrip("-") + suf, c + 1
    return key

def _other_keys(pid=None):
    """Keys that belong to the other profiles (a key can only be used once across all of them)."""
    pid = pid or _cur_pid()
    return {l["key"] for p in SETTINGS["profiles"] if p["id"] != pid for l in p.get("jf_lists", [])}

def jf_discover_view():
    pid = _cur_pid()
    nodes = jf_discover()
    saved = {l["path"]: l for l in get_profile()["jf_lists"]}
    others = {l["key"] for l in CFG["lists"]} | _other_keys()
    taken = others | {l["key"] for l in saved.values()}
    sug_taken = set(others)
    out = []
    for n in nodes:
        sug = _suggest_key(pid, n["rel"], sug_taken)               # what the app would choose for this list
        sug_taken.add(sug)
        n = dict(n, suggested=sug)
        sv = saved.get(n["path"])
        if sv:
            key = sv["key"]
        else:
            key = _suggest_key(pid, n["rel"], taken)
            taken.add(key)
        out.append(dict(n, key=key, enabled=bool(sv and sv.get("enabled")), saved=bool(sv)))
    present = {n["path"] for n in nodes}
    out += [{"path": pth, "name": pth, "rel": pth, "depth": 0, "key": sv["key"], "enabled": bool(sv.get("enabled")),
             "saved": True, "missing": True} for pth, sv in saved.items() if pth not in present]
    return {"lists": out}

def _rotate_many(keys):
    for k in keys:
        try:
            sync_list(k)
            rotate(k)
        except Exception as ex:
            log.error("[%s] first sync failed: %s", k, ex)

def _rename_list_keys(renames):
    """A list whose key changed keeps its current cover, rotation time and stored items (nothing is re-rolled).
    The old address stops working."""
    moved = {}
    with LOCK:
        for old, new in renames.items():
            st = STATE["lists"].pop(old, None)
            f = LISTS / f"{old}.json"
            data = f.read_text() if f.exists() else None
            if f.exists():
                f.unlink()
            shutil.rmtree(OUT / old, ignore_errors=True)
            moved[new] = (st, data)
        for new, (st, data) in moved.items():
            if st is not None:
                STATE["lists"][new] = st
            if data is not None:
                (LISTS / f"{new}.json").write_text(data)
        save_state()
    log.info("renamed %d list key(s): %s", len(renames), ", ".join(f"{o} -> {n}" for o, n in renames.items()))

def _forget_list(key):
    """Delete everything stored for one list key: its cover state, list copy, hand-picked files and built images."""
    st = STATE["lists"].pop(key, None) or {}
    for fn in (st.get("custom"), st.get("thumb_custom")):
        if fn:
            try:
                (ART / fn).unlink()
            except OSError:
                pass
    try:
        (LISTS / f"{key}.json").unlink()
    except OSError:
        pass
    shutil.rmtree(OUT / key, ignore_errors=True)

def jf_remove_missing():
    """Forget saved lists that AIOMetadata no longer has, and everything stored for them."""
    nodes = jf_discover()
    if not [n for n in nodes if not n.get("feed")]:
        raise ValueError("AIOMetadata returned no lists, so nothing was removed (is the server reachable?)")
    present = {n["path"] for n in nodes}
    prof = get_profile()
    gone = [l for l in prof["jf_lists"] if l["path"] not in present]
    if not gone:
        return {"removed": 0, "keys": []}
    prof["jf_lists"] = [l for l in prof["jf_lists"] if l["path"] in present]
    settings_save()
    with LOCK:
        for l in gone:
            _forget_list(l["key"])
        save_state()
    global LIST_GEN
    LIST_GEN += 1
    log.info("removed %d list(s) that are no longer in AIOMetadata: %s", len(gone), ", ".join(l["key"] for l in gone))
    return {"removed": len(gone), "keys": [l["key"] for l in gone]}

def profiles_view():
    out = []
    for p in SETTINGS["profiles"]:
        with jf_ctx(p["id"]):
            c = jf_conf()
        out.append({"id": p["id"], "name": p.get("name") or p["id"], "configured": bool(c["url"] and c["user"]),
                    "lists": sum(1 for l in p.get("jf_lists", []) if l.get("enabled")), "default": p["id"] == DEFAULT_PID})
    return out

def _clean_profile_name(name):
    name = re.sub(r"\s+", " ", str(name or "")).strip()
    if not name or len(name) > 40:
        raise ValueError("give the profile a name of 1 to 40 characters")
    return name

def profile_add(name):
    name = _clean_profile_name(name)
    ids = {p["id"] for p in SETTINGS["profiles"]}
    base = _slug(name)[:24].strip("-") or "profile"
    pid, c = base, 2
    while pid in ids or pid == DEFAULT_PID:
        pid, c = f"{base}-{c}", c + 1
    SETTINGS["profiles"].append({"id": pid, "name": name, "jellyfin": {}, "jf_lists": []})
    settings_save()
    log.info("profile added: %s (%s)", name, pid)
    return {"id": pid, "profiles": profiles_view()}

def profile_rename(pid, name):
    get_profile(pid)["name"] = _clean_profile_name(name)
    settings_save()
    return {"profiles": profiles_view()}

def profile_delete(pid):
    if pid == DEFAULT_PID:
        raise ValueError("the default profile can't be deleted")
    prof = get_profile(pid)
    keys = [l["key"] for l in prof.get("jf_lists", [])]
    SETTINGS["profiles"] = [p for p in SETTINGS["profiles"] if p["id"] != pid]
    settings_save()
    with LOCK:
        for k in keys:
            _forget_list(k)
        save_state()
    JF_STATES.pop(pid, None)
    global LIST_GEN
    LIST_GEN += 1
    log.info("profile deleted: %s (%d lists forgotten)", pid, len(keys))
    return {"removed_lists": sum(1 for l in prof.get("jf_lists", []) if l.get("enabled")), "profiles": profiles_view()}

def jf_save_lists(body):
    prof = get_profile()
    env_keys = {l["key"] for l in CFG["lists"]}
    other_keys = _other_keys()
    new, used = [], set()
    for l in body.get("lists") or []:
        path, key, en = str(l.get("path") or "").strip(), str(l.get("key") or "").strip().lower(), bool(l.get("enabled"))
        if not path or (not key and not en):
            continue
        if not KEY_RE.match(key):
            raise ValueError(f"'{key or '(empty)'}' is not a valid key - use lowercase letters, digits, - and _")
        if en:
            if key in env_keys:
                raise ValueError(f"the key '{key}' is already used by the LISTS variable")
            if key in other_keys:
                raise ValueError(f"the key '{key}' is already used by another profile")
            if key in used:
                raise ValueError(f"the key '{key}' is used twice")
            used.add(key)
        new.append({"path": path, "key": key, "enabled": en})
    old_keys = {l["path"]: l["key"] for l in prof["jf_lists"] if l.get("enabled")}
    renames = {old_keys[l["path"]]: l["key"] for l in new if l["enabled"] and l["path"] in old_keys and old_keys[l["path"]] != l["key"]}
    before = {l["key"] for l in prof["jf_lists"] if l.get("enabled")}
    prof["jf_lists"] = new
    settings_save()
    if renames:
        _rename_list_keys(renames)
        before |= set(renames.values())                   # a renamed list keeps its cover, so it is not a new list
    added = sorted(used - before)
    if added:
        threading.Thread(target=_rotate_many, args=(added,), daemon=True).start()
    return {"saved": len(new), "enabled": len(used), "started": added}

# ---- import an AIOMetadata collections export: fill in the cover and hero addresses for every folder
def _norm_name(t):
    return re.sub(r"\s+", " ", str(t or "").strip()).lower()

def aiom_import(text, base, mode="all", discovered=None, other_keys=(), pid=DEFAULT_PID):
    """Read an AIOMetadata 'collections' export and return it with this app's cover (thumbnail) and hero
    (full size) address set on every folder. Nothing is stored. `discovered` are the rows from jf_discover_view().
    mode 'all' replaces every address; 'empty' only fills empty ones and ones that already point at this app."""
    try:
        doc = json.loads(text)
    except (TypeError, ValueError):
        raise ValueError("that file is not valid JSON")
    if not isinstance(doc, dict) or doc.get("exportType") != "aiometadataCollections" or not isinstance(doc.get("entries"), list):
        raise ValueError("this does not look like an AIOMetadata collections export (exportType should be aiometadataCollections)")
    if doc.get("exportVersion") != 1:
        raise ValueError(f"this export is version {doc.get('exportVersion')}, and only version 1 is supported so far")
    base = str(base or "").strip().rstrip("/")
    if not base.startswith(("http://", "https://")):
        raise ValueError("the address of this app must start with http:// or https://")
    if mode not in ("all", "empty"):
        raise ValueError("mode must be 'all' or 'empty'")
    found = {}
    for r in discovered or []:
        if not r.get("feed") and not r.get("missing"):
            found.setdefault(_norm_name(r.get("rel")), r)
    used = {l["key"] for l in CFG["lists"]} | set(other_keys)
    rows, counts = [], {"folders": 0, "matched": 0, "updated": 0, "kept": 0}

    def put(f, field, new):
        old = f.get(field)
        if mode == "empty" and old and not str(old).startswith(base + "/"):
            counts["kept"] += 1
            return "kept"
        if old == new:
            return "same"
        f[field] = new
        counts["updated"] += 1
        return "updated"

    def visit(folders, parent, depth):
        for f in folders:
            if not isinstance(f, dict):
                continue
            title = str(f.get("title") or "").strip()
            rel = f"{parent}/{title}" if parent else title
            row = found.get(_norm_name(rel))
            note = ""
            if row and row["key"] not in used:
                key, matched = row["key"], True
            else:
                if row:
                    note = "another folder has the same name at this level"
                key = _suggest_key(pid, rel, used | {r["key"] for r in found.values()})
                matched = False
            used.add(key)
            counts["folders"] += 1
            counts["matched"] += matched
            cov = put(f, "coverImageUrl", f"{base}/collection-covers/{key}.jpg")
            her = put(f, "heroBackdropUrl", f"{base}/collection-hero/{key}.jpg")
            rows.append({"depth": depth, "title": title or "(no name)", "rel": rel, "key": key, "matched": matched,
                         "ticked": bool(matched and row.get("enabled")), "cover": cov, "hero": her,
                         "has_children": bool(f.get("folders")), "note": note})
            visit(f.get("folders") or [], rel, depth + 1)
    for e in doc["entries"]:
        if isinstance(e, dict):
            visit(e.get("folders") or [], "", 0)
    return {"rows": rows, "counts": counts, "jellyfin": bool(discovered),
            "output": json.dumps(doc, indent=2, ensure_ascii=False)}

def aiom_import_run(body):
    text = body.get("text")
    try:
        disc = jf_discover_view()["lists"] if jf_conf()["url"] else []
    except Exception as ex:
        log.warning("import: could not read your AIOMetadata server: %s", ex)
        disc = []
    res = aiom_import(text, body.get("base") or CFG["base_url"], str(body.get("mode") or "all"), disc,
                      other_keys=_other_keys(), pid=_cur_pid())
    if body.get("tick"):
        want = {r["key"] for r in res["rows"] if r["matched"]}
        lists = [{"path": r["path"], "key": r["key"], "enabled": bool(r.get("enabled")) or r["key"] in want}
                 for r in disc if r.get("path")]
        res["ticked"] = jf_save_lists({"lists": lists})
        res["output"] = None                              # nothing to download from this call
    return res

def settings_view():
    c = jf_conf()
    return {"profile": _cur_pid(), "profiles": profiles_view(), "jellyfin": {"url": c["url"], "user": c["user"], "has_password": bool(c["password"]),
                         "configured": bool(c["url"] and c["user"])},
            "lists": get_profile()["jf_lists"], "env_lists": [l["key"] for l in CFG["lists"]],
            "base_url": CFG["base_url"], "mdblist": bool(CFG.get("mdblist_api_key")),
            "options": options_view(), "choices": OPT_CHOICES, "thumbs_ok": thumbs_ok()}

# ---- covers: pick a list's cover by hand
def cover_item(listkey, itemkey):
    for it in load_items(listkey):
        if ikey(it) == itemkey:
            return it
    return None

def cover_set(listkey, it, src_id, pin=False):
    """Download one chosen candidate and make it the list's current cover."""
    c = next((x for x in bd_cands(it)["cands"] if x["src_id"] == src_id), None)
    if c is None:
        c = next((x for x in bd_cands(it, refresh=True)["cands"] if x["src_id"] == src_id), None)
    if c is None:
        raise KeyError("that image is no longer offered by its source")
    if not c["eligible"]:
        raise ValueError("only 16:9 images can be used")
    url = c["url"]
    size = tmdb_size(c.get("width"))
    if size != "original" and "image.tmdb.org/t/p/original/" in url:
        url = url.replace("/t/p/original/", f"/t/p/{size}/")
    try:
        data = http_get(url)
    except Exception as ex:
        raise Transient(f"download failed: {ex}")
    ext = _sniff_ext(data)
    if not ext:
        raise Transient("downloaded file is not a usable image")
    fname = f"cover_{listkey}_{ikey(it).replace(':', '_')}{ext}"
    with LOCK:
        tmp = ART / (fname + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, ART / fname)
        st = STATE["lists"].setdefault(listkey, {})
        old = st.get("custom")
        if old and old != fname:
            try:
                (ART / old).unlink()
            except OSError:
                pass
        used = set(st.get("used", []))
        used.add(ikey(it))
        _thumb_custom_clear(st)
        st.update(item_key=ikey(it), file=fname, custom=fname, title=it.get("title"), year=it.get("year"),
                  picked_at=time.time(), used=sorted(used))
        if pin:
            st["pin"] = True
        else:
            st.pop("pin", None)
        save_state()
        art_trim()
    log.info("[%s] cover set by hand: %s%s", listkey, it.get("title"), " (kept)" if pin else "")
    try:
        cover_outputs(listkey)
    except Exception as ex:
        log.warning("[%s] could not prepare the cover files yet: %s", listkey, ex)
    return cover_row(listkey)

def cover_thumb_set(listkey, it, src_id):
    """Use a different image of the cover's own title as the thumbnail. Lasts until the cover changes."""
    st = STATE["lists"].get(listkey, {})
    if not HAVE_PIL:
        raise ValueError("thumbnails need Pillow")
    if st.get("item_key") != ikey(it):
        raise ValueError("a different thumbnail can only be chosen for the title that is the current cover")
    c = next((x for x in bd_cands(it)["cands"] if x["src_id"] == src_id), None)
    if c is None:
        c = next((x for x in bd_cands(it, refresh=True)["cands"] if x["src_id"] == src_id), None)
    if c is None:
        raise KeyError("that image is no longer offered by its source")
    if not c["eligible"]:
        raise ValueError("only 16:9 images can be used")
    try:
        data = http_get(_th_url(c))
        jpg = _shrink(data)[0]
    except Exception as ex:
        raise Transient(f"download failed: {ex}")
    fname = f"cthumb_{listkey}.jpg"
    with LOCK:
        (ART / fname).write_bytes(jpg)
        st = STATE["lists"].setdefault(listkey, {})
        st.update(thumb_custom=fname, thumb_src=src_id)
        save_state()
    cover_outputs(listkey)
    log.info("[%s] thumbnail set by hand: a different image of %s", listkey, it.get("title"))
    return cover_row(listkey)

def cover_thumb_clear(listkey):
    with LOCK:
        st = STATE["lists"].setdefault(listkey, {})
        _thumb_custom_clear(st)
        save_state()
    cover_outputs(listkey)
    return cover_row(listkey)

def cover_unpin(listkey):
    with LOCK:
        st = STATE["lists"].setdefault(listkey, {})
        st.pop("pin", None)
        st["picked_at"] = time.time()          # restart the countdown from now
        save_state()
    return cover_row(listkey)

def cover_row(k):
    st = STATE["lists"].get(k, {})
    pid = list_defs()[k].get("profile")
    pname = next((p.get("name") for p in SETTINGS["profiles"] if p["id"] == pid), None) if pid else None
    return {"key": k, "source": list_defs()[k]["source"], "profile": pname, "count": len(load_items(k)),
            "title": st.get("title"), "year": st.get("year"), "item_key": st.get("item_key"),
            "pinned": bool(st.get("pin")), "picked_at": st.get("picked_at"),
            "thumb_custom": bool(st.get("thumb_custom")), "thumbs": HAVE_PIL, "logo": logo_cover(),
            "next": None if st.get("pin") or not st.get("picked_at") else st["picked_at"] + PERIOD,
            "ver": hashlib.sha1(f'{st.get("file")}{st.get("picked_at")}{logo_cover()}{st.get("thumb_custom")}'.encode()).hexdigest()[:8]}

def cover_items(k):
    out = []
    for it in load_items(k):
        e = BD_INDEX.get(ikey(it)) or {}
        out.append({"key": ikey(it), "type": it["type"], "title": it.get("title"), "year": it.get("year"),
                    "has_img": bool(e.get("file")), "ver": hashlib.sha1(str(e.get("src_id")).encode()).hexdigest()[:8],
                    "current": ikey(it) == STATE["lists"].get(k, {}).get("item_key")})
    out.sort(key=lambda x: (x["title"] or "").lower())
    return out


# ---- maintenance (all driven from /browse)
class Busy(Exception):
    pass

MAINT = {"busy": None}
LIST_GEN = 0                 # bumped whenever a list changes, so a running backdrop pass re-checks what is still wanted
BD_CANCEL = threading.Event()
PROG = {"bd": {"state": "idle"}, "th": {"state": "idle"}, "sync": {"state": "idle"}, "next": None}
MAINT_LOCK = threading.Lock()
BD_WORKER_ON = False

def bd_kick():
    """Run a backdrop pass soon (the worker if there is one, otherwise a one-off thread)."""
    if BD_WORKER_ON:
        BD_WAKE.set()
    else:
        threading.Thread(target=lambda: bd_pass(), daemon=True).start()

def art_purge():
    keep = _art_keep()
    shutil.rmtree(OUT, ignore_errors=True)               # finished covers/thumbnails are rebuilt on request
    OUT.mkdir(parents=True, exist_ok=True)
    n = b = 0
    for f in ART.iterdir():
        if f.is_file() and f.name not in keep:
            try:
                b += f.stat().st_size
                f.unlink()
                n += 1
            except OSError:
                pass
    with LOCK:
        STATE["noart"] = []                              # give titles without art another chance
        save_state()
    log.info("art cache purged: %d files, %.1f MB", n, b / 1048576)
    return n, b

def bd_purge():
    """Delete every backdrop/thumbnail except titles you picked by hand, then refetch everything."""
    n = 0
    with BD_FETCH_LOCK:
        for k in list(BD_INDEX):
            e = BD_INDEX[k]
            if e.get("pin") or (e.get("th") or {}).get("pin"):
                continue
            for f in (e.get("file"), (e.get("th") or {}).get("file")):
                if f:
                    try:
                        (BD_DIR / f).unlink()
                    except OSError:
                        pass
            del BD_INDEX[k]
            n += 1
        for f in BD_DIR.iterdir():                       # leftovers not in the index
            if f.suffix == ".tmp":
                f.unlink()
        BD_ALIAS.clear()
        with BD_INDEX_LOCK:
            tmp = BD_INDEX_FILE.with_suffix(".tmp")
            with open(tmp, "w") as fh:
                json.dump(BD_INDEX, fh)
            os.replace(tmp, BD_INDEX_FILE)
            for k, e in BD_INDEX.items():
                _bd_alias_add(k, e)
    CAND_CACHE.clear()
    preview_clear()
    log.info("backdrops purged: %d titles (hand picks kept)", n)
    return n

def _bd_entry_files(e):
    return [f for f in (e.get("file"), (e.get("th") or {}).get("file")) if f]

def bd_orphans(keep_picks=True):
    """Index entries for titles that are in none of the lists you are using, and list files nobody uses."""
    live = {ikey(i) for i in bd_catalogue()}
    keys = [k for k, e in BD_INDEX.items() if k not in live
            and not (keep_picks and (e.get("pin") or (e.get("th") or {}).get("pin")))]
    size = 0
    for k in keys:
        for f in _bd_entry_files(BD_INDEX[k]):
            try:
                size += (BD_DIR / f).stat().st_size
            except OSError:
                pass
    stale = [f for f in LISTS.glob("*.json") if f.stem not in list_defs()]
    return keys, size, stale

def bd_prune(keep_picks=True):
    """Remove everything that belongs to titles that are not in any list you use: their backdrops, thumbnails,
    cached covers and the stored copies of lists you have unticked."""
    with BD_FETCH_LOCK:
        keys, size, stale = bd_orphans(keep_picks)
        for k in keys:
            for f in _bd_entry_files(BD_INDEX[k]):
                try:
                    (BD_DIR / f).unlink()
                except OSError:
                    pass
            del BD_INDEX[k]
        used = {f for e in BD_INDEX.values() for f in _bd_entry_files(e)}
        stray = 0
        for f in BD_DIR.iterdir():                       # files no title points at any more
            if f.is_file() and f.name not in used and f.name != BD_INDEX_FILE.name:
                try:
                    size += f.stat().st_size
                    f.unlink()
                    stray += 1
                except OSError:
                    pass
        BD_ALIAS.clear()
        with BD_INDEX_LOCK:
            tmp = BD_INDEX_FILE.with_suffix(".tmp")
            with open(tmp, "w") as fh:
                json.dump(BD_INDEX, fh)
            os.replace(tmp, BD_INDEX_FILE)
            for k, e in BD_INDEX.items():
                _bd_alias_add(k, e)
    for f in stale:
        try:
            f.unlink()
        except OSError:
            pass
    CAND_CACHE.clear()
    preview_clear()
    n_art, b_art = art_purge()
    log.info("pruned: %d titles, %d stray files, %d stored lists, %d cached covers", len(keys), stray, len(stale), n_art)
    return {"titles": len(keys), "files": stray, "lists": len(stale), "covers": n_art, "bytes": size + b_art}

def th_reset_all():
    n = 0
    with BD_FETCH_LOCK:
        for k, e in list(BD_INDEX.items()):
            th = e.get("th")
            if th and not th.get("pin"):
                try:
                    (BD_DIR / th["file"]).unlink()
                except OSError:
                    pass
                e = dict(e)
                e.pop("th", None)
                e["th_try"] = 0
                _bd_store(k, e)
                n += 1
    return n

def _orphan_stats():
    out = {}
    for keep in (True, False):
        keys, size, stale = bd_orphans(keep)
        out["keep_picks" if keep else "all"] = {"titles": len(keys), "mb": round(size / 1048576, 1), "lists": len(stale)}
    return out

def maint_stats():
    files = [f for f in ART.iterdir() if f.is_file()]
    keep = {st.get("file") for st in STATE["lists"].values() if st.get("file")}
    ths = [e["th"] for e in BD_INDEX.values() if e.get("th")]
    return {"art": {"files": len(files), "mb": round(sum(f.stat().st_size for f in files) / 1048576, 1),
                    "current_covers": len(keep), "limit_mb": CFG["cache_max_mb"] or None},
            "backdrops": bd_status(),
            "thumbs": {"count": len(ths), "mb": round(sum(t.get("bytes", 0) for t in ths) / 1048576, 1),
                       "same_as_backdrop": sum(1 for t in ths if t.get("same")),
                       "enabled": thumbs_ok(), "pillow": HAVE_PIL},
            "orphans": _orphan_stats(),
            "lists": len(list_defs()), "busy": MAINT["busy"]}

def progress_view():
    now = time.time()

    def one(p):
        o = {k: p.get(k) for k in ("state", "total", "done", "current", "errors", "stopped", "prev")}
        if p.get("state") == "running" and p.get("done"):
            rate = p["done"] / max(1e-6, now - p["started"])
            o["per_min"] = round(rate * 60, 1)
            o["eta_s"] = int((p["total"] - p["done"]) / rate) if rate else None
        return o
    return {"bd": one(PROG["bd"]), "th": one(PROG["th"]), "sync": PROG["sync"], "next": PROG["next"],
            "busy": MAINT["busy"], "enabled": CFG["backdrops_enabled"], "now": now}

def _bg(name, fn):
    if not MAINT_LOCK.acquire(blocking=False):
        raise Busy(f"'{MAINT['busy']}' is still running - try again when it has finished")
    MAINT["busy"] = name

    def run():
        try:
            fn()
        except Exception as ex:
            log.error("maintenance %s failed: %s", name, ex)
        finally:
            MAINT["busy"] = None
            MAINT_LOCK.release()
    threading.Thread(target=run, daemon=True).start()

def maint_run(action, opts=None):
    opts = opts or {}
    if action == "run_pass":
        if not CFG["backdrops_enabled"]:
            raise ValueError("backdrops are switched off (BACKDROPS_ENABLED)")
        if PROG["bd"].get("state") == "running" or PROG["th"].get("state") == "running":
            return "A backdrop run is already in progress - see the progress panel."
        BD_CANCEL.clear()
        bd_kick()
        return "Started a backdrop run: it fetches everything that is still waiting, then builds thumbnails."
    if action == "stop_pass":
        if PROG["bd"].get("state") != "running" and PROG["th"].get("state") != "running":
            return "Nothing is running."
        BD_CANCEL.set()
        return "Stopping after the current title. Press 'Fetch what's waiting now' to start again."
    if action == "purge_art":
        n, b = art_purge()
        return f"Removed {n} cached cover images ({b / 1048576:.1f} MB). Current covers were kept."
    if action == "rotate_all":
        def go():
            if opts.get("purge"):
                art_purge()
            for k in list_defs():
                if STATE["lists"].get(k, {}).get("pin") and not opts.get("include_kept"):
                    continue
                try:
                    rotate(k, force=True)
                except Exception as ex:
                    log.error("[%s] rotate failed: %s", k, ex)
        _bg("new covers", go)
        return "Picking new covers for every list now. This takes a minute or two; refresh the Covers tab."
    if action == "sync_lists":
        def go():
            for k in list_defs():
                try:
                    sync_list(k)
                except Exception as ex:
                    log.error("[%s] sync failed: %s", k, ex)
        _bg("list sync", go)
        return "Re-reading every list. Watch the progress panel; a running backdrop run drops titles that are no longer in a list."
    if action == "recheck_backdrops":
        if not CFG["backdrops_enabled"]:
            raise ValueError("backdrops are disabled (BACKDROPS_ENABLED)")
        bd_mark_stale()
        bd_kick()
        return "Re-checking every title for a better backdrop (hand picks are kept)."
    if action == "purge_backdrops":
        if not CFG["backdrops_enabled"]:
            raise ValueError("backdrops are disabled (BACKDROPS_ENABLED)")
        n = bd_purge()
        bd_kick()
        return f"Deleted {n} backdrops and thumbnails (hand picks kept). Downloading everything again now."
    if action == "prune":
        r = bd_prune(keep_picks=opts.get("keep_picks", True) is not False)
        return (f"Removed {r['titles']} titles that are in no list ({r['bytes'] / 1048576:.1f} MB freed, "
                f"{r['covers']} cached covers, {r['lists']} stored copies of unticked lists).")
    if action == "rebuild_thumbs":
        if not thumbs_ok():
            raise ValueError("thumbnails are disabled (THUMBS_ENABLED or Pillow missing)")
        n = th_reset_all()
        bd_kick()
        return f"Rebuilding {n} thumbnails (hand-picked ones are kept)."
    raise ValueError("unknown action")

BROWSE_HTML = r'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Quality Backdrops</title>
<style>
:root{--bg:#101216;--panel:#181b21;--line:#2a2f38;--text:#e8eaee;--dim:#8d95a3;--accent:#6ea8fe;--ok:#3ecf8e;--warn:#f5b84b;--bad:#ef6b6b}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.4 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
header{position:sticky;top:0;z-index:5;background:var(--panel);border-bottom:1px solid var(--line);padding:10px 16px;display:flex;flex-wrap:wrap;gap:10px;align-items:center}
header h1{font-size:16px;margin:0 8px 0 0}
input,select,button{background:#0e1014;color:var(--text);border:1px solid var(--line);border-radius:6px;padding:6px 9px;font:inherit}
button{cursor:pointer}button:hover:not(:disabled){border-color:var(--accent)}button:disabled{opacity:.45;cursor:default}
button.primary{background:var(--accent);color:#08111f;border-color:var(--accent);font-weight:600}
label.chk{display:flex;gap:5px;align-items:center;color:var(--dim)}
#count{color:var(--dim);margin-left:auto}
#grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:14px;padding:16px}
.tile{background:var(--panel);border:1px solid var(--line);border-radius:10px;overflow:hidden;cursor:pointer}
.tile:hover{border-color:var(--accent)}
.tile .img{aspect-ratio:16/9;background:#0a0b0e;position:relative}
.tile img{width:100%;height:100%;object-fit:cover;display:block}
.tile .none{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;color:var(--dim)}
.tile .meta{padding:8px 10px}
.tile .t{font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tile .s{color:var(--dim);font-size:12px;margin-top:2px}
.badges{display:flex;flex-wrap:wrap;gap:4px;margin-top:6px}
.b{font-size:11px;padding:1px 6px;border-radius:999px;border:1px solid var(--line);color:var(--dim);white-space:nowrap}
.b.k4{color:var(--ok);border-color:var(--ok)}.b.k14{color:var(--accent);border-color:var(--accent)}
.b.k10{color:var(--warn);border-color:var(--warn)}.b.klow,.b.knone{color:var(--bad);border-color:var(--bad)}
.b.pin{color:#08111f;background:var(--warn);border-color:var(--warn)}
.b.cur{color:#08111f;background:var(--ok);border-color:var(--ok)}.b.auto{color:#08111f;background:var(--accent);border-color:var(--accent)}
#pager{display:flex;gap:10px;justify-content:center;align-items:center;padding:0 16px 24px;color:var(--dim)}
#overlay{position:fixed;inset:0;background:rgba(0,0,0,.72);display:none;z-index:20;overflow:auto}
#modal{background:var(--bg);border:1px solid var(--line);border-radius:12px;max-width:1200px;margin:24px auto;padding:16px}
#modal h2{margin:0 0 4px;font-size:18px}
.top{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:12px}
.cands{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:12px}
.c{background:var(--panel);border:2px solid var(--line);border-radius:10px;overflow:hidden}
.c.current{border-color:var(--ok)}.c.dim{opacity:.55}
.c .ph{aspect-ratio:16/9;background:#0a0b0e}.c img{width:100%;height:100%;object-fit:cover;display:block}
.c .body{padding:8px 10px}.c .row{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-bottom:6px}
.c .actions{display:flex;gap:8px;align-items:center}
a{color:var(--accent)}
#login{max-width:420px;margin:12vh auto;background:var(--panel);border:1px solid var(--line);padding:20px;border-radius:12px;display:none}
#login p{color:var(--dim)}#login input{width:100%;margin:8px 0}
#toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);background:var(--panel);border:1px solid var(--line);padding:9px 14px;border-radius:8px;display:none;z-index:40}
.err{color:var(--bad)}
.tabs{display:flex;gap:4px}.tabs button{border-radius:6px 6px 0 0}.tabs button.on{background:var(--accent);color:#08111f;border-color:var(--accent);font-weight:600}
.notice{margin:16px;padding:12px 14px;background:var(--panel);border:1px solid var(--line);border-radius:8px;color:var(--dim)}
#lgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:14px;padding:16px}
.items{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:10px}
.items .tile .meta{padding:6px 8px}
.hide{display:none!important}
.tile .inset{position:absolute;right:8px;bottom:8px;width:34%;aspect-ratio:16/9;border:2px solid #b48cf5;border-radius:6px;overflow:hidden;box-shadow:0 2px 8px rgba(0,0,0,.6);background:#0a0b0e}
.tile .inset img{width:100%;height:100%;object-fit:cover}
.tile .inset span{position:absolute;left:0;top:0;background:#b48cf5;color:#13091f;font-size:9px;font-weight:700;padding:0 4px;border-bottom-right-radius:4px}
.b.th{color:#13091f;background:#b48cf5;border-color:#b48cf5}
.c.thcur{border-color:#b48cf5}.c.current.thcur{border-color:var(--ok);box-shadow:0 0 0 2px #b48cf5 inset}
button.th2{border-color:#b48cf5;color:#d5bcff}
#mwrap{padding:16px;max-width:980px}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:12px;margin-bottom:18px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.card h3{margin:0 0 6px;font-size:13px;color:var(--dim);font-weight:600;text-transform:uppercase;letter-spacing:.04em}
.card .big{font-size:22px;font-weight:600}.card .sub{color:var(--dim);font-size:12px;margin-top:2px}
.act{display:flex;gap:14px;align-items:center;background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin-bottom:10px;flex-wrap:wrap}
.act .txt{flex:1;min-width:240px}.act b{display:block}.act small{color:var(--dim)}
.act.danger{border-color:#5a2f2f}button.danger{border-color:var(--bad);color:var(--bad)}
#swrap{padding:16px;max-width:1000px}
.form label{display:block;margin:0 0 10px;color:var(--dim);font-size:12px}
.form input[type=text],.form input[type=password],.form input[type=url]{display:block;width:100%;margin-top:4px;padding:8px 10px;background:#0f1117;color:var(--fg);border:1px solid var(--line);border-radius:6px;font:inherit}
.card.wide{margin-bottom:16px}.card p{color:var(--dim);margin:0 0 10px}
table.lt{width:100%;border-collapse:collapse}table.lt td{padding:5px 8px;border-top:1px solid var(--line);vertical-align:middle}
table.lt input[type=text]{width:100%;padding:5px 8px;background:#0f1117;color:var(--fg);border:1px solid var(--line);border-radius:6px;font:inherit}
table.lt tr.miss td{opacity:.55}
.pat{display:flex;gap:8px;align-items:center;margin-bottom:8px}.pat b{width:90px;color:var(--dim);font-weight:600}
.pat code{flex:1;background:#0f1117;border:1px solid var(--line);border-radius:6px;padding:7px 10px;overflow-x:auto;white-space:nowrap;font-size:12px}
.sortbar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:0 0 12px;color:var(--dim)}
.sortbar select{background:#0f1117;color:var(--fg);border:1px solid var(--line);border-radius:6px;padding:5px 8px;font:inherit}
.prog{margin-bottom:16px}.prog .pr{padding:10px 0;border-top:1px solid var(--line)}.prog .pr:first-of-type{border-top:0}
.prog .top{display:flex;justify-content:space-between;gap:10px;margin-bottom:6px}.prog .top b{font-weight:600}.prog .top span{color:var(--dim)}
.bar{height:8px;border-radius:5px;background:#0f1117;border:1px solid var(--line);overflow:hidden}.bar i{display:block;height:100%;background:var(--accent,#6ea8fe);transition:width .6s}
.bar.idle i{background:#3a7d5c}.prog .sub{color:var(--dim);font-size:12px;margin-top:5px;min-height:15px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.copybtn{padding:2px 8px;font-size:11px}
</style>
</head>
<body>
<div id="login">
  <h2 style="margin-top:0">Quality Backdrops</h2>
  <p>Enter your <code>ADMIN_TOKEN</code> to manage backdrops, thumbnails and covers. It stays in this browser tab only.</p>
  <input id="tok" type="password" placeholder="ADMIN_TOKEN" autocomplete="off">
  <div id="loginerr" class="err"></div>
  <button class="primary" id="go">Open</button>
</div>

<header id="bar" style="display:none">
  <h1>Quality Backdrops</h1>
  <div class="tabs"><button id="tabB" class="on">Titles</button><button id="tabC">Collections</button><button id="tabS">Settings</button><button id="tabM">Maintenance</button></div>
  <span id="bfilters" style="display:contents">
  <input id="q" type="search" placeholder="Search title" size="18">
  <select id="ftype"><option value="">Movies and shows</option><option value="movie">Movies</option><option value="show">Shows</option></select>
  <select id="fres"><option value="">Any resolution</option><option value="4k">4K</option><option value="1440">1440p</option><option value="1080">1080p</option><option value="low">Below 1080p</option><option value="none">No backdrop</option></select>
  <select id="fsrc"><option value="">Any source</option><option value="tmdb">TMDB</option><option value="tvdb">TVDB</option><option value="fanart">fanart.tv</option></select>
  <select id="flist"><option value="">All lists</option></select>
  <label class="chk"><input type="checkbox" id="fpin"> Pinned only</label>
  </span>
  <span id="count"></span>
</header>

<div id="grid"></div>
<div id="pager"></div>
<div id="lgrid" class="hide"></div>
<div id="mwrap" class="hide"></div>
<div id="swrap" class="hide"></div>

<div id="overlay"><div id="modal"></div></div>
<div id="toast"></div>

<script>
const S = {token: sessionStorage.getItem("cr_token") || "", all: [], page: 0, per: 24, cur: null, tab: "b", lists: [], hours: 0, bdOn: true, mode: null, base: location.origin, sort: JSON.parse(sessionStorage.getItem("cr_sort") || '{"by":"best","dir":"desc"}'), jf: [], profile: sessionStorage.getItem("qb_profile") || "default"};
const PQ = () => "?profile=" + encodeURIComponent(S.profile || "default");
const $ = s => document.querySelector(s);
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const tier = w => !w ? "none" : w >= 3800 ? "4k" : w >= 2500 ? "1440" : w >= 1900 ? "1080" : "low";
const tierLabel = {"4k": "4K", "1440": "1440p", "1080": "1080p", "low": "Below 1080p", "none": "No backdrop"};
const srcLabel = {tmdb: "TMDB", tvdb: "TVDB", fanart: "fanart.tv"};
const mb = n => n ? (n / 1048576).toFixed(2) + " MB" : "";

(function () {
  const p = new URLSearchParams(location.search);
  if (p.get("token")) { S.token = p.get("token"); sessionStorage.setItem("cr_token", S.token); history.replaceState(null, "", location.pathname); }
})();

function toast(msg, bad) {
  const t = $("#toast"); t.textContent = msg; t.className = bad ? "err" : ""; t.style.display = "block";
  clearTimeout(toast.t); toast.t = setTimeout(() => t.style.display = "none", 3500);
}

async function api(path, body) {
  const r = await fetch(path, {
    method: body ? "POST" : "GET",
    headers: Object.assign({"X-Admin-Token": S.token}, body ? {"Content-Type": "application/json"} : {}),
    body: body ? JSON.stringify(body) : undefined
  });
  const j = await r.json().catch(() => ({error: "Bad response from server"}));
  if (r.status === 403) { showLogin(j.error); throw new Error(j.error); }
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}

// Images that fail to load (a busy server, a dropped connection) are retried a few times before giving up.
document.addEventListener("error", e => {
  const im = e.target;
  if (!im || im.tagName !== "IMG" || !(im.getAttribute("src") || "").startsWith("/bdimg/")) return;
  const n = +(im.dataset.retry || 0);
  if (n >= 4) return;
  im.dataset.retry = n + 1;
  const base = im.getAttribute("src").replace(/&r=\d+$/, "");
  setTimeout(() => { im.src = base + "&r=" + (n + 1); }, 300 * (n + 1) + Math.random() * 300);
}, true);

function copyText(t) {
  const done = () => toast("Copied");
  if (navigator.clipboard && window.isSecureContext) { navigator.clipboard.writeText(t).then(done, () => fallbackCopy(t)); }
  else fallbackCopy(t);
}
function fallbackCopy(t) {
  const a = document.createElement("textarea"); a.value = t; a.style.cssText = "position:fixed;opacity:0";
  document.body.appendChild(a); a.select();
  try { document.execCommand("copy"); toast("Copied"); } catch (e) { toast("Copy failed - select the text and copy it", true); }
  a.remove();
}
function idUrl(kind, d) {
  const t = d.type === "movie" ? "movie" : "series", ids = d.ids || {};
  const id = ids.tmdb || (d.type !== "movie" && ids.tvdb) || ids.imdb;
  if (!id) return null;
  return `${S.base}/${kind}/${id}` + (/^\d+$/.test(String(id)) ? `?type=${t}` : "");
}

function showLogin(msg) {
  $("#login").style.display = "block"; $("#bar").style.display = "none";
  $("#grid").innerHTML = ""; $("#pager").innerHTML = "";
  $("#loginerr").textContent = msg || "";
}
$("#go").onclick = () => { S.token = $("#tok").value.trim(); sessionStorage.setItem("cr_token", S.token); $("#login").style.display = "none"; load(); };
$("#tok").onkeydown = e => { if (e.key === "Enter") $("#go").click(); };

async function load() {
  try {
    const L = await api("/api/lists");
    S.lists = L.lists; S.hours = L.rotate_hours; S.bdOn = L.backdrops;
    S.settings = await api("/api/settings");
    const bu = S.settings.base_url || "";
    S.base = bu && !/localhost|example\.com/.test(bu) ? bu.replace(/\/+$/, "") : location.origin;
    $("#bar").style.display = "flex"; $("#login").style.display = "none";
    if (S.bdOn) {
      const d = await api("/api/titles");
      S.all = d.titles;
      const feedRank = k => { const m = /:@(resume|nextup|upcoming|favorites)$/.exec((S.lists.find(l => l.key === k) || {}).source || ""); return m ? ["resume", "nextup", "upcoming", "favorites"].indexOf(m[1]) : 9; };
      const lists = [...new Set(S.all.flatMap(t => t.lists))].sort((a, b) => feedRank(a) - feedRank(b) || a.localeCompare(b));
      $("#flist").innerHTML = '<option value="">All lists</option>' + lists.map(l => `<option>${esc(l)}</option>`).join("");
    } else { S.all = []; S.tab = "c"; }
    setTab(S.lists.length ? S.tab : "s");
  } catch (e) { if ($("#login").style.display !== "block") showLogin(e.message); }
}

function setTab(t) {
  S.tab = t; if (t !== "m") stopProg();
  $("#tabB").className = t === "b" ? "on" : ""; $("#tabC").className = t === "c" ? "on" : ""; $("#tabM").className = t === "m" ? "on" : ""; $("#tabS").className = t === "s" ? "on" : "";
  $("#swrap").classList.toggle("hide", t !== "s");
  $("#bfilters").classList.toggle("hide", t !== "b");
  $("#grid").classList.toggle("hide", t !== "b"); $("#pager").classList.toggle("hide", t !== "b");
  $("#lgrid").classList.toggle("hide", t !== "c"); $("#mwrap").classList.toggle("hide", t !== "m");
  if (t === "b") render(); else if (t === "c") renderLists(); else if (t === "s") renderSettings(); else renderMaint();
}
$("#tabB").onclick = () => setTab("b"); $("#tabC").onclick = () => setTab("c"); $("#tabM").onclick = () => setTab("m"); $("#tabS").onclick = () => setTab("s");

const WIDTHS = [[0, "No limit (best available)"], [3840, "Up to 4K (3840 px)"], [2560, "Up to 1440p (2560 px)"], [1920, "Up to 1080p (1920 px)"], [1280, "Up to 720p (1280 px)"]];
function wopts(cur) {
  const list = WIDTHS.some(w => w[0] === cur) ? WIDTHS : WIDTHS.concat([[cur, `Custom (${cur} px)`]]);
  return list.map(o => `<option value="${o[0]}" ${cur === o[0] ? "selected" : ""}>${o[1]}</option>`).join("");
}
async function renderSettings() {
  $("#count").textContent = "";
  let st;
  try { st = await api("/api/settings" + PQ()); S.settings = st; }
  catch (e) {
    if (/unknown profile/.test(e.message) && S.profile !== "default") { S.profile = "default"; sessionStorage.setItem("qb_profile", "default"); return renderSettings(); }
    $("#swrap").innerHTML = `<p class="err">${esc(e.message)}</p>`; return;
  }
  const j = st.jellyfin, b = S.base, many = st.profiles.length > 1, pname = (st.profiles.find(p => p.id === st.profile) || {}).name || "";
  $("#swrap").innerHTML = `
    <div class="card wide form"><h3>Profile</h3>
      <p>A profile is a separate AIOMetadata address with its own login and its own lists. Use one per person or per AIOMetadata configuration. Backdrops, thumbnails and the image settings are shared, and a list key can only be used once across all profiles (other profiles' keys start with the profile name).</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        <select id="p_sel">${st.profiles.map(p => `<option value="${esc(p.id)}" ${p.id === st.profile ? "selected" : ""}>${esc(p.name)}${p.configured ? "" : " (not connected)"} &middot; ${p.lists} list${p.lists === 1 ? "" : "s"}</option>`).join("")}</select>
        <button id="p_add">Add profile</button><button id="p_ren">Rename</button>${st.profile === "default" ? "" : '<button id="p_del">Delete profile</button>'}
      </div>
      <div id="p_edit" class="hide" style="margin-top:10px"><label>Profile name<input type="text" id="p_name" maxlength="40" autocomplete="off"></label>
        <button class="primary" id="p_ok">Create</button> <button id="p_cancel">Cancel</button></div>
    </div>
    <div class="card wide form"><h3>AIOMetadata (Jellyfin)${many ? " &middot; " + esc(pname) : ""}</h3>
      <p>Paste the Jellyfin server address from AIOMetadata (the <b>Jellyfin</b> button next to Install), plus the username and client password from that dialog. Your lists are read from there, so you don't need a <code>LISTS</code> variable.</p>
      <label>Server address<input type="url" id="s_url" placeholder="https://aiometadata.example.com/jellyfin/your-configuration-id" value="${esc(j.url)}"></label>
      <label>Username<input type="text" id="s_user" value="${esc(j.user)}" autocomplete="off"></label>
      <label>Password<input type="password" id="s_pass" placeholder="${j.has_password ? "saved - leave empty to keep it" : ""}" autocomplete="new-password"></label>
      <button class="primary" id="s_connect">Connect and save</button> <span id="s_status" style="margin-left:10px;color:var(--dim)">${j.configured ? "Saved." : ""}</span>
    </div>
    <div class="card wide form"><h3>Image quality</h3>
      <p>Choose how big the images may be. Changes apply to images downloaded from now on; use the buttons below to apply them to what is already stored.</p>
      <label>Titles: largest backdrop width
        <select id="o_bd">${wopts(st.options.backdrop_max_width)}</select></label>
      <label>Collections: largest cover width
        <select id="o_cv">${wopts(st.options.cover_max_width)}</select></label>
      <label style="margin-bottom:4px">Backdrop style</label>
      <label class="chk" style="display:block"><input type="radio" name="o_style" value="textless" ${st.options.backdrop_style === "text" ? "" : "checked"}> Textless: clean pictures with no title on them (logos can be added below)</label>
      <label class="chk" style="display:block"><input type="radio" name="o_style" value="text" ${st.options.backdrop_style === "text" ? "checked" : ""}> With text: pictures that have the title on them, in your language (logos are switched off)</label>
      <div id="o_langs" style="margin:6px 0 10px">
        <label style="display:block">Image language, best first. Used for the title text in the "With text" style and for the logo overlay. Titles without an image in your first language use the next, then English, then a textless picture.</label>
        ${[0, 1, 2].map(i => `<select class="o_lang" ${i ? "" : 'title="First choice"'}>${i ? '<option value="">(none)</option>' : ""}${[["en", "English"], ["fr", "French"], ["de", "German"], ["es", "Spanish"], ["it", "Italian"], ["pt", "Portuguese"], ["nl", "Dutch"], ["sv", "Swedish"], ["da", "Danish"], ["no", "Norwegian"], ["fi", "Finnish"], ["pl", "Polish"], ["cs", "Czech"], ["hu", "Hungarian"], ["el", "Greek"], ["tr", "Turkish"], ["ru", "Russian"], ["uk", "Ukrainian"], ["ar", "Arabic"], ["he", "Hebrew"], ["hi", "Hindi"], ["ja", "Japanese"], ["ko", "Korean"], ["zh", "Chinese"], ["th", "Thai"], ["id", "Indonesian"], ["vi", "Vietnamese"]].map(([v, t]) => `<option value="${v}" ${((st.options.image_languages || ["en"])[i] || "") === v ? "selected" : ""}>${t}</option>`).join("")}</select>`).join(" ")}
      </div>
      <label style="margin-bottom:4px">Title thumbnails</label>
      <label class="chk" style="display:block"><input type="radio" name="o_th" value="1" ${st.options.thumb_different ? "checked" : ""}> A different picture from the backdrop, so the two look distinct</label>
      <label class="chk" style="display:block"><input type="radio" name="o_th" value="0" ${st.options.thumb_different ? "" : "checked"}> The same picture as the backdrop, just smaller</label>
      <label style="margin:12px 0 4px">Logos</label>
      <label class="chk" style="display:block"><input type="checkbox" id="o_logo" ${st.options.cover_logo ? "checked" : ""}> On the full-size collection cover</label>
      <label class="chk" style="display:block"><input type="checkbox" id="o_thlogo" ${st.options.thumb_logo ? "checked" : ""}> On thumbnails, for both collections and titles</label>
      <label style="margin-top:8px">Corner for every logo <select id="o_corner">${[["top-right", "Top right"], ["top-left", "Top left"], ["bottom-right", "Bottom right"], ["bottom-left", "Bottom left"]].map(([v, t]) => `<option value="${v}" ${st.options.logo_corner === v ? "selected" : ""}>${t}</option>`).join("")}</select></label>
      <p style="margin:4px 0 0">Every collection cover also has a thumbnail, made from the same pick so the two always change together. It is the same picture, smaller. To use a different image of that title as the thumbnail, open the list on the Collections tab and choose one. The logo comes from TMDB; titles without one just get the plain picture. Title backgrounds never get a logo.</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px"><button id="o_recheck" ${S.bdOn ? "" : "disabled"}>Apply to stored backdrops (re-check)</button>
        <button id="o_rebuild" ${S.bdOn && st.thumbs_ok ? "" : "disabled"}>Apply to thumbnails (rebuild)</button></div>
      <p style="margin:8px 0 0">Hand-picked backdrops and thumbnails are never changed. A backdrop limit uses the best image at or under that width; if every image is wider, the narrowest one is used.</p>
    </div>
    <div class="card wide"><h3>Lists</h3>
      <p>Tick the lists you want covers for. The <b>cover key</b> is the permanent address <code>${esc(b)}/collection-hero/&lt;key&gt;.jpg</code>. To keep an address you already use, type the same key here.
      ${st.env_lists.length ? `<br>${st.env_lists.length} list(s) come from the <code>LISTS</code> variable and aren't shown here.` : ""}</p>
      <div style="display:flex;gap:8px;margin-bottom:10px;flex-wrap:wrap"><button id="s_load" ${j.configured ? "" : "disabled"}>${S.jf.length ? "Reload lists" : "Load lists from AIOMetadata"}</button>
        <button id="s_all" class="hide">Select all</button><button id="s_none" class="hide">Select none</button>
        <button id="s_reset" class="hide" title="Put every key back to the one the app would choose">Reset keys to suggested</button>
        <button id="s_gone" class="hide"></button>
        <button class="primary hide" id="s_save">Save lists</button></div>
      <p id="s_hint" class="hide" style="margin:0 0 10px;color:var(--dim)"></p>
      <div id="s_lists"></div>
    </div>
    <div class="card wide"><h3>Import an AIOMetadata export</h3>
      <p>In AIOMetadata, export your collections, then choose that file here. The app finds each folder on your server and fills in its <b>cover</b> (thumbnail) and <b>hero</b> (full-size) address, ready to import back into AIOMetadata. Nothing is saved from the file itself.</p>
      <input type="file" id="imp_file" accept=".json,.txt,application/json,text/plain">
      <label class="chk" style="display:block;margin-top:8px"><input type="radio" name="imp_mode" value="all" checked> Replace every cover and hero address</label>
      <label class="chk" style="display:block"><input type="radio" name="imp_mode" value="empty"> Only fill empty ones, and ones that already point at this app (leave any other address alone)</label>
      <div id="imp_out"></div>
    </div>
    <div class="card wide form"><h3>Troubleshooting</h3>
      <label class="chk" style="display:block"><input type="checkbox" id="o_debug" ${st.options.debug_watermark ? "checked" : ""}> Debug mode: write the image type diagonally across every image</label>
      <p>Each address then shows its own name over the picture (<code>landscape-thumbs</code>, <code>landscape-art</code>, <code>background</code>, <code>collection-hero</code>, <code>collection-covers</code>), so you can see for certain which AIOMetadata field uses which address. Nothing is saved: the marks are added as each image is sent, and they go as soon as you turn this off. Apps may keep the marked images for a while, so hard-reload them afterwards. Leave it off normally.</p>
    </div>
    <div class="card wide"><h3>URL patterns</h3>
      <p>Use these in other apps. Landscape art and Episode thumbnail show the same small picture on two addresses, so each AIOMetadata field can have its own and Debug mode can tell them apart. <code>{type}</code> is <code>movie</code> or <code>series</code>. ${b === location.origin ? "Set <code>BASE_URL</code> so these use your public address." : ""}</p>
      ${[["Title background (AIOMetadata: Background URL Pattern)", `${b}/background/{tmdb_id}?type={type}&imdb_id={imdb_id}&tvdb_id={tvdb_id}`], ["Landscape art (AIOMetadata: Landscape URL Pattern)", `${b}/landscape-art/{tmdb_id}?type={type}&imdb_id={imdb_id}&tvdb_id={tvdb_id}`], ["Episode thumbnail (AIOMetadata: Episode Thumbnail URL Pattern)", `${b}/landscape-thumbs/{tmdb_id}?type={type}&imdb_id={imdb_id}&tvdb_id={tvdb_id}`], ["Collection hero (full size)", `${b}/collection-hero/<key>.jpg`], ["Collection cover (thumbnail)", `${b}/collection-covers/<key>.jpg`]].map(r => `<div class="pat"><b>${r[0]}</b><code>${esc(r[1])}</code><button class="copybtn" data-copy="${esc(r[1])}">Copy</button></div>`).join("")}
      <p style="margin-top:8px">For one title, open it on the Titles tab: its window has the exact backdrop and thumbnail URLs to copy.</p>
    </div>`;
  document.querySelectorAll("#swrap [data-copy]").forEach(x => x.onclick = () => copyText(x.dataset.copy));
  $("#s_reset").onclick = () => { S.jf.forEach(l => { if (l.suggested && !l.missing) l.key = l.suggested; }); drawJf(); toast("Keys reset in the table. Press Save lists to apply them."); };
  $("#s_gone").onclick = async () => {
    const bt = $("#s_gone");
    if (!bt.dataset.armed) { bt.dataset.armed = "1"; bt.textContent = "Click again to remove them for good"; setTimeout(() => { if (bt.dataset.armed) drawJf(); }, 5000); return; }
    bt.disabled = true;
    try { const r = await api("/api/jf_remove_missing" + PQ(), {}); toast(`Removed ${r.removed} list(s) and their stored covers.`); await loadJf(); setTimeout(refreshData, 500); }
    catch (e) { toast(e.message, true); }
    bt.disabled = false;
  };
  $("#s_connect").onclick = async () => {
    const bt = $("#s_connect"); bt.disabled = true; $("#s_status").textContent = "Connecting...";
    try {
      const r = await api("/api/jf_connect" + PQ(), {url: $("#s_url").value, user: $("#s_user").value, password: $("#s_pass").value});
      $("#s_status").textContent = `Connected to ${r.server || "server"} as ${r.user}. Saved.`; $("#s_pass").value = ""; $("#s_load").disabled = false; loadJf();
    } catch (e) { $("#s_status").textContent = ""; toast(e.message, true); }
    bt.disabled = false;
  };
  const pSel = $("#p_sel"), pEdit = $("#p_edit"); let pMode = "add";
  pSel.onchange = () => { S.profile = pSel.value; sessionStorage.setItem("qb_profile", S.profile); S.jf = []; renderSettings(); };
  $("#p_add").onclick = () => { pMode = "add"; $("#p_name").value = ""; $("#p_ok").textContent = "Create"; pEdit.classList.remove("hide"); $("#p_name").focus(); };
  $("#p_ren").onclick = () => { pMode = "rename"; $("#p_name").value = pname; $("#p_ok").textContent = "Rename"; pEdit.classList.remove("hide"); $("#p_name").focus(); };
  $("#p_cancel").onclick = () => pEdit.classList.add("hide");
  $("#p_ok").onclick = async () => {
    try {
      if (pMode === "add") { const r = await api("/api/profile_add", {name: $("#p_name").value}); S.profile = r.id; sessionStorage.setItem("qb_profile", S.profile); S.jf = []; toast("Profile created. Connect it to its AIOMetadata address below."); }
      else { await api("/api/profile_rename", {id: S.profile, name: $("#p_name").value}); toast("Renamed."); }
      renderSettings(); refreshLists();
    } catch (e) { toast(e.message, true); }
  };
  if ($("#p_del")) $("#p_del").onclick = async () => {
    const bt = $("#p_del");
    if (!bt.dataset.armed) { bt.dataset.armed = "1"; bt.textContent = "Click again to delete this profile and its lists"; setTimeout(() => { bt.dataset.armed = ""; bt.textContent = "Delete profile"; }, 5000); return; }
    try { const r = await api("/api/profile_delete", {id: S.profile}); toast(`Profile deleted, ${r.removed_lists} list(s) and their covers removed.`); S.profile = "default"; sessionStorage.setItem("qb_profile", "default"); S.jf = []; renderSettings(); refreshLists(); setTimeout(refreshData, 500); }
    catch (e) { toast(e.message, true); }
  };
  const impState = {text: "", name: "", res: null};
  const impRun = async (tick) => {
    const mode = document.querySelector("input[name=imp_mode]:checked").value;
    return api("/api/aiom_import" + PQ(), {text: impState.text, base: S.base, mode, tick: !!tick});
  };
  const impDraw = () => {
    const r = impState.res, c = r.counts, box = $("#imp_out");
    const un = r.rows.filter(x => !x.matched).length, untick = r.rows.filter(x => x.matched && !x.ticked).length;
    box.innerHTML = `
      <p style="margin:12px 0 6px"><b>${c.folders}</b> folders found &middot; <b>${c.matched}</b> matched on your AIOMetadata server &middot; <b>${c.updated}</b> addresses changed${c.kept ? ` &middot; ${c.kept} left alone` : ""}</p>
      ${!r.jellyfin ? '<p class="err">Connect to AIOMetadata above first, so the folders can be matched to your server. The keys below are only suggestions.</p>' : un ? `<p style="color:var(--dim)">${un} folder(s) were not found on your server (shown dimmed). They still get an address using the key shown, but only work once the list exists there and is ticked.</p>` : ""}
      ${untick ? `<p class="err" style="margin:6px 0">${untick} matched list(s) are not ticked in this app yet. Their addresses will say "unknown list" until you press <b>Tick the matched lists</b> below.</p>` : ""}
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin:8px 0"><button class="primary" id="imp_dl">Download updated JSON</button>
        <button id="imp_tick" ${untick ? "" : "disabled"}>${untick ? `Tick the ${untick} matched lists in this app` : "All matched lists are ticked"}</button></div>
      <table class="lt">${r.rows.map(x => `<tr class="${x.matched ? "" : "miss"}"><td style="padding-left:${8 + x.depth * 18}px">${esc(x.title)}${x.has_children ? ' <span class="b">collection</span>' : ""}${x.note ? ` <span class="b">${esc(x.note)}</span>` : ""}</td>
        <td><code>${esc(x.key)}</code></td><td style="width:90px">${x.matched ? (x.ticked ? "ticked" : "found") : "not found"}</td>
        <td style="width:170px;color:var(--dim)">cover ${esc(x.cover)} &middot; hero ${esc(x.hero)}</td></tr>`).join("")}</table>`;
    $("#imp_dl").onclick = () => {
      const a = document.createElement("a"), nm = impState.name.replace(/\.(json|txt)$/i, "") + "-updated.json";
      a.href = URL.createObjectURL(new Blob([r.output], {type: "application/json"})); a.download = nm; document.body.appendChild(a); a.click();
      setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
    };
    $("#imp_tick").onclick = async () => {
      $("#imp_tick").disabled = true;
      try {
        const t = await impRun(true);
        toast(`Ticked and saved. ${t.ticked.enabled} list(s) enabled${t.ticked.started.length ? "; picking their first covers now" : ""}.`);
        setTimeout(refreshData, 3000); setTimeout(refreshData, 15000);
        impState.res = await impRun(false); impDraw(); loadJf && S.jf.length && loadJf();
      } catch (e) { toast(e.message, true); $("#imp_tick").disabled = false; }
    };
  };
  const impLoad = async () => {
    if (!impState.text) return;
    $("#imp_out").innerHTML = '<p style="color:var(--dim)">Reading...</p>';
    try { impState.res = await impRun(false); impDraw(); }
    catch (e) { $("#imp_out").innerHTML = `<p class="err">${esc(e.message)}</p>`; }
  };
  $("#imp_file").onchange = async () => {
    const f = $("#imp_file").files[0]; if (!f) return;
    impState.name = f.name; impState.text = await f.text(); impLoad();
  };
  document.querySelectorAll("input[name=imp_mode]").forEach(x => x.onchange = impLoad);
  const saveOpts = async () => {
    try {
      const r = await api("/api/options", {backdrop_max_width: +$("#o_bd").value, cover_max_width: +$("#o_cv").value,
        thumb_different: document.querySelector("input[name=o_th]:checked").value === "1", cover_logo: $("#o_logo").checked, thumb_logo: $("#o_thlogo").checked, logo_corner: $("#o_corner").value,
        backdrop_style: document.querySelector("input[name=o_style]:checked").value, debug_watermark: $("#o_debug").checked,
        image_languages: [...document.querySelectorAll(".o_lang")].map(x => x.value)});
      const restyle = r.changed.includes("backdrop_style") || r.changed.includes("image_languages");
      if (r.changed.includes("debug_watermark")) { toast($("#o_debug").checked ? "Debug mode on: images now show their type. Hard-reload your apps. Turn it off when you are done." : "Debug mode off."); return; }
      toast(restyle ? "Saved. Stored backdrops and thumbnails are being chosen again in the background (see Maintenance)."
            : r.changed.length ? "Saved. Applies to new downloads; use the buttons to update stored images." : "Saved.");
      syncStyle();
    } catch (e) { toast(e.message, true); }
  };
  const syncStyle = () => {                          // text pictures carry the title already, so the logo choices are off
    const text = document.querySelector("input[name=o_style]:checked").value === "text";
    ["#o_logo", "#o_thlogo", "#o_corner"].forEach(q => $(q).disabled = text);
  };
  syncStyle();
  document.querySelectorAll("input[name=o_style]").forEach(x => x.onchange = saveOpts);
  document.querySelectorAll(".o_lang").forEach(x => x.onchange = saveOpts);
  $("#o_bd").onchange = $("#o_cv").onchange = saveOpts;
  document.querySelectorAll("input[name=o_th]").forEach(x => x.onchange = saveOpts);
  $("#o_logo").onchange = $("#o_thlogo").onchange = $("#o_corner").onchange = $("#o_debug").onchange = saveOpts;
  $("#o_recheck").onclick = async () => { try { toast((await api("/api/maint", {action: "recheck_backdrops"})).message); } catch (e) { toast(e.message, true); } };
  $("#o_rebuild").onclick = async () => { try { toast((await api("/api/maint", {action: "rebuild_thumbs"})).message); } catch (e) { toast(e.message, true); } };
  $("#s_load").onclick = loadJf;
  $("#s_all").onclick = () => { S.jf.forEach(l => { if (!l.missing) l.enabled = true; }); drawJf(); };
  $("#s_none").onclick = () => { S.jf.forEach(l => l.enabled = false); drawJf(); };
  $("#s_save").onclick = saveJf;
  if (S.jf.length) drawJf(); else if (j.configured) loadJf();
}
async function refreshData() {
  try {
    const L = await api("/api/lists"); S.lists = L.lists; S.bdOn = L.backdrops;
    if (S.bdOn) { S.all = (await api("/api/titles")).titles;
      const ls = [...new Set(S.all.flatMap(t => t.lists))].sort();
      $("#flist").innerHTML = '<option value="">All lists</option>' + ls.map(l => `<option>${esc(l)}</option>`).join(""); }
  } catch (e) {}
}
async function loadJf() {
  $("#s_lists").innerHTML = '<p style="color:var(--dim)">Reading your lists from AIOMetadata...</p>';
  try { S.jf = (await api("/api/jf_discover" + PQ())).lists; drawJf(); }
  catch (e) { $("#s_lists").innerHTML = `<p class="err">${esc(e.message)}</p>`; }
}
function drawJf() {
  ["#s_all", "#s_none", "#s_save", "#s_reset"].forEach(i => $(i).classList.remove("hide"));
  const gone = S.jf.filter(l => l.missing).length;
  $("#s_gone").classList.toggle("hide", !gone); $("#s_gone").textContent = `Remove ${gone} no longer in AIOMetadata`; $("#s_gone").dataset.armed = "";
  $("#s_lists").innerHTML = `<table class="lt">${S.jf.map((l, n) => `<tr class="${l.missing ? "miss" : ""}">
    <td style="width:28px"><input type="checkbox" data-jf="${n}" ${l.enabled ? "checked" : ""}></td>
    <td style="padding-left:${8 + (l.depth || 0) * 18}px">${esc(l.feed ? l.name + " (feed)" : l.name)}${l.missing ? ' <span class="b">no longer in AIOMetadata</span>' : ""}</td>
    <td style="width:260px"><input type="text" data-jfkey="${n}" value="${esc(l.key)}" spellcheck="false"></td>
    <td style="width:250px;white-space:nowrap">${l.suggested && l.key !== l.suggested ? `<button class="copybtn" data-jfreset="${n}" title="Use ${esc(l.suggested)}">Reset key</button> ` : ""}<button class="copybtn" data-jfurl="hero:${n}" title="Full-size cover for this list">Hero URL</button> <button class="copybtn" data-jfurl="covers:${n}" title="Thumbnail for this list">Cover URL</button></td></tr>`).join("")}</table>`;
  document.querySelectorAll("[data-jf]").forEach(x => x.onchange = () => S.jf[+x.dataset.jf].enabled = x.checked);
  document.querySelectorAll("[data-jfkey]").forEach(x => x.oninput = () => S.jf[+x.dataset.jfkey].key = x.value);
  const changed = S.jf.filter(l => l.enabled && l.saved && l.suggested && l.key !== l.suggested && !l.missing).length;
  const hint = $("#s_hint"); hint.classList.toggle("hide", !changed);
  hint.textContent = changed ? `${changed} ticked list(s) use a key that is not the suggested one (shown with a Reset key button). Changing a key moves that list's cover to the new address and the old address stops working.` : "";
  document.querySelectorAll("[data-jfreset]").forEach(x => x.onclick = () => { const l = S.jf[+x.dataset.jfreset]; l.key = l.suggested; drawJf(); });
  document.querySelectorAll("[data-jfurl]").forEach(x => x.onclick = () => {
    const [kind, n] = x.dataset.jfurl.split(":"), l = S.jf[+n], key = (l.key || "").trim();
    if (!key) { toast("Give this list a key first", true); return; }
    copyText(`${S.base}/${kind === "hero" ? "collection-hero" : "collection-covers"}/${key}.jpg`);
    if (!l.enabled || !l.saved) toast("Copied. It only works once this list is ticked and saved.");
  });
}
async function saveJf() {
  const bt = $("#s_save"); bt.disabled = true;
  try {
    const r = await api("/api/jf_lists" + PQ(), {lists: S.jf.map(l => ({path: l.path, key: l.key, enabled: !!l.enabled}))});
    toast(`Saved. ${r.enabled} list(s) enabled${r.started.length ? "; picking their first covers now" : ""}.`);
    setTimeout(refreshData, 3000); setTimeout(refreshData, 15000);
  } catch (e) { toast(e.message, true); }
  bt.disabled = false;
}

async function renderMaint() {
  $("#count").textContent = "";
  $("#mwrap").innerHTML = '<p style="color:var(--dim)">Loading...</p>';
  let st;
  try { st = await api("/api/stats"); } catch (e) { $("#mwrap").innerHTML = `<p class="err">${esc(e.message)}</p>`; return; }
  const bd = st.backdrops, a = st.art, th = st.thumbs;
  const lim = v => v ? ` of ${v} MB limit` : " (no limit)";
  const orph = st.orphans[$("#m_keeppicks") && !$("#m_keeppicks").checked ? "all" : "keep_picks"];
  $("#mwrap").innerHTML = `
    <div class="cards">
      <div class="card"><h3>Collection cover cache</h3><div class="big">${a.mb} MB</div><div class="sub">${a.files} files, ${a.current_covers} in use${lim(a.limit_mb)}</div></div>
      <div class="card"><h3>Backdrops</h3><div class="big">${bd.with_backdrop} / ${bd.titles_in_lists}</div><div class="sub">${bd.disk_mb} MB${lim(bd.limit_mb)}${bd.over_limit ? " &middot; <span class='err'>limit reached</span>" : ""}<br>${bd.pending} waiting, ${bd.no_art_found} with no art found</div></div>
      <div class="card"><h3>Thumbnails</h3><div class="big">${th.enabled ? th.count : "off"}</div><div class="sub">${th.enabled ? th.mb + " MB &middot; " + th.same_as_backdrop + " reuse the backdrop (no other picture exists)" : (th.pillow ? "disabled (THUMBS_ENABLED)" : "Pillow is not installed")}</div></div>
    </div>
    <div class="card prog" id="prog"><h3>Background work</h3><div id="progbody" style="color:var(--dim)">Loading...</div>
      <div style="margin-top:10px;display:flex;gap:8px"><button id="runpass" ${S.bdOn ? "" : "disabled"}>Fetch what's waiting now</button><button id="stoppass" ${S.bdOn ? "" : "disabled"}>Stop the current run</button></div></div>
    ${st.busy ? `<p class="notice">Running: ${esc(st.busy)}...</p>` : ""}
    <div class="act"><div class="txt"><b>Get new covers for every list</b><small>Picks a new random title for each list right now. Lists you chose to keep are skipped unless you tick the box.</small>
      <div style="margin-top:6px;display:flex;gap:14px;flex-wrap:wrap"><label class="chk"><input type="checkbox" id="m_purge"> Purge the cover cache first (re-download the images)</label><label class="chk"><input type="checkbox" id="m_kept"> Include kept covers</label></div></div>
      <button class="primary" data-act="rotate_all">Get new covers</button></div>
    <div class="act"><div class="txt"><b>Purge cover cache</b><small>Deletes cached cover images that no list is currently showing. Nothing visible changes; images are downloaded again when needed.</small></div>
      <button data-act="purge_art">Purge cache</button></div>
    <div class="act"><div class="txt"><b>Re-read all lists</b><small>Fetches every list again from AIOMetadata (or MDBList) so new additions and removals show up. Run this after changing which lists are ticked in Settings.</small></div>
      <button data-act="sync_lists">Re-read lists</button></div>
    <div class="act"><div class="txt"><b>Remove items not in a list</b><small>${orph.titles ? `${orph.titles} titles (${orph.mb} MB) are stored but belong to no list you use now` : "Nothing to remove right now"}${orph.lists ? `, plus ${orph.lists} saved copies of unticked lists` : ""}. This deletes their backdrops, thumbnails and cached covers. Use it after unticking lists.</small>
      <div style="margin-top:6px"><label class="chk"><input type="checkbox" id="m_keeppicks" checked> Keep titles where I picked an image by hand</label></div></div>
      <button class="danger" id="prune" ${S.bdOn && (orph.titles || orph.lists) ? "" : "disabled"}>Remove them</button></div>
    <div class="act"><div class="txt"><b>Re-check all backdrops</b><small>Looks again for a better image for every title. Only downloads when something better turns up. Your hand picks are kept.</small></div>
      <button data-act="recheck_backdrops" ${S.bdOn ? "" : "disabled"}>Re-check</button></div>
    <div class="act"><div class="txt"><b>Rebuild thumbnails</b><small>Chooses and downloads every thumbnail again. Hand-picked thumbnails are kept.</small></div>
      <button data-act="rebuild_thumbs" ${S.bdOn && th.enabled ? "" : "disabled"}>Rebuild</button></div>
    <div class="act danger"><div class="txt"><b>Purge and re-download all backdrops</b><small>Deletes every backdrop and thumbnail, then downloads everything from scratch (this can take a while and uses a lot of bandwidth). Titles where you picked an image by hand are kept.</small></div>
      <button class="danger" data-act="purge_backdrops" ${S.bdOn ? "" : "disabled"}>Purge and re-download</button></div>`;
  $("#m_keeppicks").onchange = () => { const o = st.orphans[$("#m_keeppicks").checked ? "keep_picks" : "all"]; $("#prune").disabled = !(S.bdOn && (o.titles || o.lists)); $("#prune").title = o.titles + " titles"; };
  $("#prune").onclick = async () => {
    const keep = $("#m_keeppicks").checked, o = st.orphans[keep ? "keep_picks" : "all"];
    if (!confirm(`Delete ${o.titles} titles that are in no list (${o.mb} MB), their cached covers and ${o.lists} saved copies of unticked lists?`)) return;
    $("#prune").disabled = true;
    try { const r = await api("/api/maint", {action: "prune", keep_picks: keep}); toast(r.message); await refreshData(); renderMaint(); }
    catch (e) { toast(e.message, true); $("#prune").disabled = false; }
  };
  $("#runpass").onclick = async () => {
    try { const r = await api("/api/maint", {action: "run_pass"}); toast(r.message); setTimeout(pollProg, 800); } catch (e) { toast(e.message, true); }
  };
  $("#stoppass").onclick = async () => {
    try { const r = await api("/api/maint", {action: "stop_pass"}); toast(r.message); setTimeout(pollProg, 1500); } catch (e) { toast(e.message, true); }
  };
  startProg();
  document.querySelectorAll("[data-act]").forEach(b => b.onclick = async () => {
    const act = b.dataset.act;
    if (act === "purge_backdrops" && !confirm("Delete ALL backdrops and thumbnails (except hand picks) and download them again?")) return;
    if (act === "rotate_all" && $("#m_purge").checked && !confirm("Purge the cover cache and download new images for every list?")) return;
    b.disabled = true;
    try {
      const r = await api("/api/maint", {action: act, purge: act === "rotate_all" && $("#m_purge").checked, include_kept: act === "rotate_all" && $("#m_kept").checked});
      toast(r.message);
      setTimeout(async () => { try { const l = await api("/api/lists"); S.lists = l.lists; } catch (e) {} if (S.tab === "m") renderMaint(); }, 1500);
    } catch (e) { toast(e.message, true); b.disabled = false; }
  });
}

function fmtEta(sec) {
  if (sec == null) return "";
  if (sec < 90) return "about " + Math.max(1, Math.round(sec)) + " s left";
  if (sec < 5400) return "about " + Math.round(sec / 60) + " min left";
  return "about " + (sec / 3600).toFixed(1) + " h left";
}
function progRow(name, p, idleText) {
  const run = p.state === "running", pct = p.total ? Math.min(100, Math.round(100 * p.done / p.total)) : 0;
  const prev = p.prev ? `Last run: ${p.prev.done} of ${p.prev.total} done ${ago(p.prev.ended)}${p.prev.errors ? `, ${p.prev.errors} errors` : ""}.` : "";
  const sub = run ? `${p.per_min ? p.per_min + " per min \u00b7 " : ""}${fmtEta(p.eta_s)}${p.current ? " \u00b7 now: " + esc(p.current) : ""}${p.errors ? ` \u00b7 ${p.errors} errors` : ""}`
    : `${esc(idleText)} ${p.stopped ? "Stopped: " + esc(p.stopped) + ". " : ""}${esc(prev)}`;
  return `<div class="pr"><div class="top"><b>${name}</b><span>${run ? `${p.done} of ${p.total} (${pct}%)` : "idle"}</span></div>
    <div class="bar ${run ? "" : "idle"}"><i style="width:${run ? pct : 100}%"></i></div><div class="sub">${sub}</div></div>`;
}
async function pollProg() {
  if (S.tab !== "m" || !$("#progbody")) { stopProg(); return; }
  try {
    const p = await api("/api/progress");
    const sy = p.sync, l = sy.last;
    const syncRow = `<div class="pr"><div class="top"><b>Lists</b><span>${sy.state === "running" ? "reading " + esc(sy.current) : "idle"}</span></div>
      <div class="bar ${sy.state === "running" ? "" : "idle"}"><i style="width:${sy.state === "running" ? 40 : 100}%"></i></div>
      <div class="sub">${l ? `Last read: ${esc(l.key)}${l.error ? " failed" : " (" + l.n + " titles)"} ${ago(l.at)}.` : "Lists are read when their cover rotates, or when you press Re-read lists."}</div></div>`;
    const nxt = p.next ? `Next automatic check ${inH(p.next)}.` : "";
    $("#progbody").innerHTML = syncRow + (p.enabled ? progRow("Backdrops", p.bd, "Nothing waiting. " + nxt) + progRow("Thumbnails", p.th, "Nothing waiting.") : "")
      + (p.busy ? `<div class="sub" style="margin-top:6px">Maintenance task running: ${esc(p.busy)}</div>` : "");
  } catch (e) { $("#progbody").textContent = e.message; }
}
function startProg() { stopProg(); pollProg(); S.pt = setInterval(pollProg, 2000); }
function stopProg() { if (S.pt) { clearInterval(S.pt); S.pt = null; } }

function ago(ts) {
  if (!ts) return "-"; const m = Math.round((Date.now() / 1000 - ts) / 60);
  return m < 90 ? m + " min ago" : m < 2880 ? Math.round(m / 60) + " h ago" : Math.round(m / 1440) + " days ago";
}
function inH(ts) {
  const m = Math.round((ts - Date.now() / 1000) / 60);
  return m <= 0 ? "due now" : m < 120 ? "in " + m + " min" : m < 2880 ? "in " + Math.round(m / 60) + " h" : "in " + Math.round(m / 1440) + " days";
}

function renderLists() {
  const showP = new Set(S.lists.map(l => l.profile).filter(Boolean)).size > 1;
  $("#count").textContent = `${S.lists.length} lists \u00b7 rotates every ${S.hours} h`;
  $("#lgrid").innerHTML = S.lists.map(l => `
    <div class="tile" data-list="${esc(l.key)}">
      <div class="img"><img loading="lazy" src="/collection-hero/${esc(l.key)}.jpg?v=${esc(l.ver)}" alt="" onerror="this.style.display='none'"></div>
      <div class="meta"><div class="t">${esc(l.key)}</div>
        <div class="s">${l.title ? esc(l.title) + (l.year ? " (" + esc(l.year) + ")" : "") : "(pending)"} &middot; ${l.count} items${showP && l.profile ? " &middot; " + esc(l.profile) : ""}</div>
        <div class="badges">${l.pinned ? '<span class="b pin">kept</span>' : l.next ? `<span class="b">next ${inH(l.next)}</span>` : ""}<button class="copybtn" data-copy="${esc(S.base)}/collection-hero/${esc(l.key)}.jpg">Copy URL</button>${l.thumbs ? `<button class="copybtn" data-copy="${esc(S.base)}/collection-covers/${esc(l.key)}.jpg">Copy thumb URL</button>` : ""}</div></div></div>`).join("");
}
$("#lgrid").onclick = e => {
  const cp = e.target.closest("[data-copy]"); if (cp) { copyText(cp.dataset.copy); return; }
  const t = e.target.closest(".tile"); if (t) openList(t.dataset.list);
};

async function openList(key) {
  $("#overlay").style.display = "block";
  $("#modal").innerHTML = '<p style="color:var(--dim)">Loading...</p>';
  try {
    const d = await api("/api/list?key=" + encodeURIComponent(key));
    S.list = {key, row: d.row, items: d.items, q: S.list && S.list.key === key ? S.list.q : ""};
    renderList();
  } catch (e) { $("#modal").innerHTML = `<p class="err">${esc(e.message)}</p><button onclick="closeModal()">Close</button>`; }
}

function renderList() {
  const L = S.list, r = L.row, q = (L.q || "").toLowerCase();
  const items = L.items.filter(i => !q || (i.title || "").toLowerCase().includes(q));
  $("#modal").innerHTML = `
    <div class="top"><div><h2>${esc(L.key)}</h2>
      <div style="color:var(--dim)">Current cover: ${esc(r.title || "none yet")} &middot; picked ${ago(r.picked_at)} &middot; ${r.pinned ? "kept (rotation paused)" : r.next ? "rotates " + inH(r.next) : ""} &middot; thumbnail: ${r.thumb_custom ? "a different image (until the cover changes)" : "same picture, smaller"}</div></div>
      <span style="flex:1"></span>
      <input id="iq" type="search" placeholder="Search this list" value="${esc(L.q || "")}">
      <button id="rnd">Pick random now</button>
      ${r.pinned ? '<button id="resume">Resume rotation</button>' : ""}
      ${r.thumb_custom ? '<button id="uncth">Thumbnail: same as cover</button>' : ""}
      <button id="close">Close</button></div>
    <p style="color:var(--dim);margin:0 0 10px">Click a title to compare its images and choose one as this list's cover.</p>
    <div class="items">${items.map(i => `
      <div class="tile" data-item="${esc(i.key)}" style="${i.current ? "border-color:var(--ok)" : ""}">
        <div class="img">${i.has_img ? `<img loading="lazy" src="/bdimg/${esc(i.key.replace(":", "_"))}?pv=1&v=${esc(i.ver)}" alt="">` : '<div class="none">no preview</div>'}</div>
        <div class="meta"><div class="t">${esc(i.title)}</div>
          <div class="s">${i.type === "movie" ? "Movie" : "Show"}${i.year ? " &middot; " + esc(i.year) : ""}${i.current ? " &middot; current" : ""}</div></div></div>`).join("") || '<p style="color:var(--dim)">No matches.</p>'}</div>`;
  $("#close").onclick = closeModal;
  const iq = $("#iq"); iq.oninput = () => { L.q = iq.value; const p = iq.selectionStart; renderList(); const n = $("#iq"); n.focus(); n.setSelectionRange(p, p); };
  $("#rnd").onclick = async () => {
    $("#rnd").disabled = true; $("#rnd").textContent = "Picking...";
    try { await api("/api/cover_rotate", {list: L.key}); await refreshLists(); toast("New random cover picked"); openList(L.key); }
    catch (e) { toast(e.message, true); $("#rnd").disabled = false; $("#rnd").textContent = "Pick random now"; }
  };
  if ($("#uncth")) $("#uncth").onclick = async () => {
    try { await api("/api/cover_thumb_clear", {list: L.key}); await refreshLists(); toast("Thumbnail is the same picture again"); openList(L.key); }
    catch (e) { toast(e.message, true); }
  };
  if ($("#resume")) $("#resume").onclick = async () => {
    try { await api("/api/cover_unpin", {list: L.key}); await refreshLists(); toast("Rotation resumed"); openList(L.key); }
    catch (e) { toast(e.message, true); }
  };
  document.querySelectorAll("[data-item]").forEach(t => t.onclick = () => openCompare(t.dataset.item, false, L.key));
}

async function refreshLists() { const l = await api("/api/lists"); S.lists = l.lists; if (S.tab === "c") renderLists(); }

function filtered() {
  const q = $("#q").value.trim().toLowerCase(), ty = $("#ftype").value, rs = $("#fres").value,
        sr = $("#fsrc").value, li = $("#flist").value, pin = $("#fpin").checked;
  return S.all.filter(t => (!q || (t.title || "").toLowerCase().includes(q)) && (!ty || t.type === ty) &&
    (!rs || tier(t.width) === rs) && (!sr || t.source === sr) && (!li || t.lists.includes(li)) && (!pin || t.pinned))
    .sort((a, b) => (a.title || "").localeCompare(b.title || ""));
}

function badge(t) {
  const tr = tier(t.width), res = t.width ? `${t.width}x${t.height}` : "";
  return `<span class="b k${tr === "4k" ? "4" : tr === "1440" ? "14" : tr === "1080" ? "10" : tr}">${tierLabel[tr]}</span>` +
    (t.source ? `<span class="b">${esc(srcLabel[t.source] || t.source)}</span>` : "") +
    (res ? `<span class="b">${res}</span>` : "") + (t.pinned ? '<span class="b pin">pinned</span>' : "") +
    (t.th && t.th.pinned ? '<span class="b th">thumb pinned</span>' : "");
}

function render() {
  const list = filtered(), pages = Math.max(1, Math.ceil(list.length / S.per));
  if (S.page >= pages) S.page = pages - 1;
  const slice = list.slice(S.page * S.per, S.page * S.per + S.per);
  $("#count").textContent = `${list.length} of ${S.all.length} titles`;
  $("#grid").innerHTML = slice.map(t => `
    <div class="tile" data-key="${esc(t.key)}">
      <div class="img">${t.width ? `<img loading="lazy" src="/bdimg/${esc(t.key.replace(":", "_"))}?pv=1&v=${esc(t.ver)}" alt="">` : '<div class="none">No backdrop</div>'}${t.th ? `<div class="inset" title="Thumbnail (${t.th.same ? "same picture as the backdrop" : "a different picture"})"><img loading="lazy" src="/bdimg/${esc(t.key.replace(":", "_"))}?th=1&pv=1&v=${esc(t.th.ver)}" alt=""><span>thumb</span></div>` : ""}</div>
      <div class="meta"><div class="t">${esc(t.title)}</div>
        <div class="s">${t.type === "movie" ? "Movie" : "Show"}${t.year ? " &middot; " + esc(t.year) : ""} &middot; ${esc(t.lists.slice(0, 2).join(", "))}${t.lists.length > 2 ? " +" + (t.lists.length - 2) : ""}</div>
        <div class="badges">${badge(t)}</div></div></div>`).join("");
  $("#pager").innerHTML = `<button id="pp" ${S.page ? "" : "disabled"}>Prev</button><span>Page ${S.page + 1} of ${pages}</span><button id="pn" ${S.page + 1 < pages ? "" : "disabled"}>Next</button>`;
  $("#pp").onclick = () => { S.page--; render(); scrollTo(0, 0); };
  $("#pn").onclick = () => { S.page++; render(); scrollTo(0, 0); };
}
["q", "ftype", "fres", "fsrc", "flist", "fpin"].forEach(id => $("#" + id).addEventListener("input", () => { S.page = 0; render(); }));
$("#grid").onclick = e => { const t = e.target.closest(".tile"); if (t) openCompare(t.dataset.key); };

function closeModal() { $("#overlay").style.display = "none"; $("#modal").innerHTML = ""; S.cur = null; S.mode = null; }
$("#overlay").onclick = e => { if (e.target.id === "overlay") closeModal(); };
document.addEventListener("keydown", e => { if (e.key === "Escape") closeModal(); });

async function openCompare(key, refresh, listKey) {
  S.mode = listKey || null;
  $("#overlay").style.display = "block";
  $("#modal").innerHTML = '<p style="color:var(--dim)">Loading every candidate from TMDB, TVDB and fanart.tv...</p>';
  try {
    S.cur = await api("/api/candidates?key=" + encodeURIComponent(key) + (S.mode ? "&list=" + encodeURIComponent(S.mode) : "") + (refresh ? "&refresh=1" : ""));
    S.cur.key = key; renderCompare();
  } catch (e) { $("#modal").innerHTML = `<p class="err">${esc(e.message)}</p><button onclick="closeModal()">Close</button>`; }
}

function card(c, d) {
  const cm = !!S.mode, cur = !cm && c.src_id === d.current, auto = c.src_id === d.auto, tcur = (cm ? d.cover_thumbs : d.thumbs) && c.src_id === d.thumb_current;
  const dims = c.width ? `${c.assumed ? "~" : ""}${c.width}x${c.height}` : "unknown size";
  return `<div class="c ${cur ? "current" : ""} ${tcur ? "thcur" : ""} ${c.eligible ? "" : "dim"}">
    <div class="ph"><img loading="lazy" src="${esc(c.thumb || c.url)}" data-full="${esc(c.url)}" onerror="this.onerror=null;this.src=this.dataset.full" alt=""></div>
    <div class="body"><div class="row">
      ${cur ? '<span class="b cur">backdrop in use</span>' : ""}${tcur ? `<span class="b th">${cm ? "thumbnail for this cover" : "thumbnail in use (source image, saved smaller)"}</span>` : ""}${auto ? '<span class="b auto">auto pick</span>' : ""}
      <span class="b">${esc(srcLabel[c.source] || c.source)}</span><span class="b k${tier(c.width) === "4k" ? "4" : tier(c.width) === "1440" ? "14" : tier(c.width) === "1080" ? "10" : "low"}">${esc(dims)}</span>
      <span class="b">${c.textless ? "textless" : "lang: " + esc(c.lang)}</span>${c.bytes ? `<span class="b">${mb(c.bytes)}</span>` : ""}
    </div><div class="actions">
      <button class="primary" data-pick="${esc(c.src_id)}" ${cur || !c.eligible ? "disabled" : ""}>${cur ? "In use" : c.eligible ? (cm ? "Use as cover" : "Use as backdrop") : "Not 16:9"}</button>
      ${!cm && d.thumbs ? `<button class="th2" data-th="${esc(c.src_id)}" ${tcur || !c.eligible ? "disabled" : ""}>${tcur ? "Thumbnail" : "Use as thumbnail"}</button>` : ""}
      ${cm && d.cover_thumbs ? `<button class="th2" data-cth="${esc(c.src_id)}" ${tcur || !c.eligible ? "disabled" : ""}>${tcur ? "Thumbnail" : "Use as thumbnail"}</button>` : ""}
      <a href="${esc(c.url)}" target="_blank" rel="noopener">full size</a></div></div></div>`;
}

function sortC(arr, d) {
  const by = S.sort.by; if (by === "best") return arr;
  const val = c => by === "res" ? (c.width || 0) * (c.height || 0) : by === "size" ? (c.bytes || 0)
    : by === "source" ? (srcLabel[c.source] || c.source || "")
    : ((!S.mode && c.src_id === d.current ? 2 : 0) + (!S.mode && d.thumbs && c.src_id === d.thumb_current ? 1 : 0));
  const sgn = S.sort.dir === "asc" ? 1 : -1;
  return arr.slice().sort((a, b) => {
    const x = val(a), y = val(b), r = typeof x === "string" ? x.localeCompare(y) : x - y;
    return r ? r * sgn : (b.width || 0) * (b.height || 0) - (a.width || 0) * (a.height || 0);
  });
}
function renderCompare() {
  const d = S.cur, ok = sortC(d.candidates.filter(c => c.eligible), d), bad = sortC(d.candidates.filter(c => !c.eligible), d);
  $("#modal").innerHTML = `
    <div class="top"><div><h2>${esc(d.title)}</h2>
      <div style="color:var(--dim)">${S.mode ? `Choosing the cover for <b>${esc(S.mode)}</b>${d.cover_current ? " &middot; this title is the current cover" : ""} &middot; ` : ""}${ok.length} usable candidates${bad.length ? `, ${bad.length} not 16:9` : ""}${S.mode ? "" : d.pinned ? " &middot; backdrop pinned" : " &middot; backdrop chosen automatically"}${!S.mode && d.thumbs ? ` &middot; thumbnail ${d.thumb_pinned ? "pinned" : "automatic"}${d.thumb_same ? " (same picture as backdrop)" : ""}${d.thumb_size ? ` &middot; saved file ${d.thumb_size}, ${d.thumb_kb} KB` : ""}` : ""}</div></div>
      <span style="flex:1"></span>
      ${S.mode ? '<label class="chk"><input type="checkbox" id="keepc"> Keep this cover (stop rotating)</label><button id="back">Back to list</button>' : ""}
      ${!S.mode && d.thumb_pinned ? '<button id="unth" class="th2">Thumbnail: automatic</button>' : ""}
      ${!S.mode && d.pinned ? '<button id="unpin">Backdrop: automatic</button>' : ""}
      <button id="rescan">Refresh candidates</button><button id="close">Close</button></div>
    ${d.errors.length ? `<p class="err">Some sources failed: ${esc(d.errors.join("; "))}</p>` : ""}
    <div class="sortbar"><span>Sort by</span>
      <select id="csort">${[["best", "Best first"], ["res", "Resolution"], ["size", "File size"], ["source", "Source"]].concat(S.mode ? [] : [["inuse", "In use / not in use"]]).map(o => `<option value="${o[0]}" ${S.sort.by === o[0] ? "selected" : ""}>${o[1]}</option>`).join("")}</select>
      <button id="cdir" ${S.sort.by === "best" ? "disabled" : ""}>${S.sort.dir === "asc" ? "\u2191 Ascending" : "\u2193 Descending"}</button>
      <span style="flex:1"></span>
      ${idUrl("background", d) ? `<span>Copy URL:</span><button class="copybtn" data-copy="${esc(idUrl("background", d))}">Backdrop</button>${d.thumbs ? `<button class="copybtn" data-copy="${esc(idUrl("landscape-art", d))}">Landscape art</button><button class="copybtn" data-copy="${esc(idUrl("landscape-thumbs", d))}">Thumbnail</button>` : ""}` : ""}</div>
    <div class="cands">${ok.map(c => card(c, d)).join("") || '<p style="color:var(--dim)">No usable 16:9 backdrops found for this title.</p>'}</div>
    ${bad.length ? `<details style="margin-top:14px"><summary style="cursor:pointer;color:var(--dim)">Not 16:9 (cannot be used)</summary><div class="cands" style="margin-top:10px">${bad.map(c => card(c, d)).join("")}</div></details>` : ""}`;
  $("#close").onclick = closeModal;
  $("#csort").onchange = () => { S.sort.by = $("#csort").value; S.sort.dir = S.sort.by === "source" ? "asc" : "desc"; sessionStorage.setItem("cr_sort", JSON.stringify(S.sort)); renderCompare(); };
  $("#cdir").onclick = () => { S.sort.dir = S.sort.dir === "asc" ? "desc" : "asc"; sessionStorage.setItem("cr_sort", JSON.stringify(S.sort)); renderCompare(); };
  document.querySelectorAll("#modal [data-copy]").forEach(b => b.onclick = () => copyText(b.dataset.copy));
  if ($("#back")) $("#back").onclick = () => openList(S.mode);
  $("#rescan").onclick = () => openCompare(d.key, true, S.mode);
  if ($("#unpin")) $("#unpin").onclick = async () => {
    $("#unpin").disabled = true;
    try { const row = await api("/api/unpin", {key: d.key}); updateRow(row); toast("Reverted to automatic choice"); openCompare(d.key); }
    catch (e) { toast(e.message, true); $("#unpin").disabled = false; }
  };
  if ($("#unth")) $("#unth").onclick = async () => {
    $("#unth").disabled = true;
    try { const row = await api("/api/thumb_unpin", {key: d.key}); updateRow(row); toast("Thumbnail back to automatic"); openCompare(d.key); }
    catch (e) { toast(e.message, true); $("#unth").disabled = false; }
  };
  document.querySelectorAll("[data-th]").forEach(b => b.onclick = async () => {
    b.disabled = true; b.textContent = "Working...";
    try { const row = await api("/api/thumb", {key: d.key, src_id: b.dataset.th}); updateRow(row); toast("Thumbnail set"); openCompare(d.key); }
    catch (e) { toast(e.message, true); b.disabled = false; b.textContent = "Use as thumbnail"; }
  });
  document.querySelectorAll("[data-cth]").forEach(b => b.onclick = async () => {
    b.disabled = true; b.textContent = "Working...";
    try { await api("/api/cover_thumb", {list: S.mode, key: d.key, src_id: b.dataset.cth}); await refreshLists(); toast("Thumbnail set"); openList(S.mode); }
    catch (e) { toast(e.message, true); b.disabled = false; b.textContent = "Use as thumbnail"; }
  });
  document.querySelectorAll("[data-pick]").forEach(b => b.onclick = async () => {
    b.disabled = true; b.textContent = "Downloading...";
    try {
      if (S.mode) {
        const lk = S.mode;
        await api("/api/cover", {list: lk, key: d.key, src_id: b.dataset.pick, pin: $("#keepc").checked});
        await refreshLists(); toast("Cover updated"); openList(lk);
      } else {
        const row = await api("/api/pick", {key: d.key, src_id: b.dataset.pick}); updateRow(row); toast("Backdrop swapped"); openCompare(d.key);
      }
    } catch (e) { toast(e.message, true); b.disabled = false; b.textContent = S.mode ? "Use as cover" : "Use as backdrop"; }
  });
}

function updateRow(row) {
  const i = S.all.findIndex(t => t.key === row.key);
  if (i >= 0) S.all[i] = row;
  render();
}

if (S.token) load(); else showLogin("");
</script>
</body>
</html>
'''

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
    if not it and CFG["backdrop_on_demand"] and not bd_over_limit():
        it = bd_build_item(q)
    if not it:
        return e
    try:
        return bd_fetch(it)
    except Transient as ex:
        log.warning("backdrop fetch failed for %s: %s", it.get("title"), ex)
        return e

# ---- request parsing: accepts /background/<id>, /background/<type>/<id>, and ?tmdb_id=&imdb_id=&type=...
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

def bd_disk_bytes():
    return sum(f.stat().st_size for f in BD_DIR.iterdir() if f.is_file()) if BD_DIR.exists() else 0

def bd_over_limit():
    lim = CFG["backdrop_max_mb"] * 1048576
    return lim > 0 and bd_disk_bytes() >= lim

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
            "with_thumbnail": sum(1 for i in items if (BD_INDEX.get(ikey(i)) or {}).get("th")),
            "thumbnails_enabled": thumbs_ok(),
            "disk_mb": round(size / 1e6, 1), "limit_mb": CFG["backdrop_max_mb"] or None,
            "over_limit": bd_over_limit()}

def bd_pass():
    """Fetch/refresh the best backdrop for every title in every list. Returns titles seen."""
    BD_CANCEL.clear()
    items = bd_catalogue()
    todo = [i for i in items if not (ikey(i) in BD_INDEX and _bd_fresh(BD_INDEX[ikey(i)]))]
    if todo:
        log.info("backdrops: %d titles in lists, %d to fetch/refresh", len(items), len(todo))
    bp = PROG["bd"] = {"state": "running" if todo else "idle", "total": len(todo), "done": 0, "current": "", "errors": 0,
                       "started": time.time(), "ended": None, "stopped": "", "prev": PROG["bd"].get("prev")}
    gen, live = LIST_GEN, None
    for n, it in enumerate(todo):
        if BD_CANCEL.is_set():
            bp["stopped"] = "stopped by you"
            break
        if gen != LIST_GEN:                              # lists changed while running: skip titles no longer wanted
            gen, live = LIST_GEN, {ikey(i) for i in bd_catalogue()}
        if live is not None and ikey(it) not in live:
            bp["total"] -= 1
            continue
        if n % 5 == 0 and bd_over_limit():
            log.warning("backdrops: BACKDROP_MAX_MB=%d reached (%.0f MB used) - stopping; "
                        "raise the limit to fetch the remaining titles", CFG["backdrop_max_mb"],
                        bd_disk_bytes() / 1048576)
            bp["stopped"] = "size limit reached"
            break
        bp["current"] = str(it.get("title") or "")
        try:
            bd_fetch(it)
        except Transient as e:
            bp["errors"] += 1
            log.warning("backdrop %s: %s", it.get("title"), e)
        bp["done"] += 1
        time.sleep(0.3)
    bp.update(state="idle", current="", ended=time.time())
    if todo:
        bp["prev"] = {"total": bp["total"], "done": bp["done"], "ended": bp["ended"], "errors": bp["errors"]}
        log.info("backdrops: pass complete")
    if thumbs_ok():
        ths = [i for i in items if th_needed(BD_INDEX.get(ikey(i)))]
        if ths:
            log.info("thumbnails: %d to build", len(ths))
        tp = PROG["th"] = {"state": "running" if ths else "idle", "total": len(ths), "done": 0, "current": "", "errors": 0,
                           "started": time.time(), "ended": None, "stopped": "", "prev": PROG["th"].get("prev")}
        for n, it in enumerate(ths):
            if BD_CANCEL.is_set():
                tp["stopped"] = "stopped by you"
                break
            if gen != LIST_GEN:
                gen, live = LIST_GEN, {ikey(i) for i in bd_catalogue()}
            if live is not None and ikey(it) not in live:
                tp["total"] -= 1
                continue
            if n % 5 == 0 and bd_over_limit():
                log.warning("thumbnails: BACKDROP_MAX_MB reached - stopping")
                tp["stopped"] = "size limit reached"
                break
            tp["current"] = str(it.get("title") or "")
            try:
                th_build(it)
            except Exception as ex:
                tp["errors"] += 1
                log.warning("thumbnail %s: %s", it.get("title"), ex)
            tp["done"] += 1
            time.sleep(0.3)
        tp.update(state="idle", current="", ended=time.time())
        if ths:
            tp["prev"] = {"total": tp["total"], "done": tp["done"], "ended": tp["ended"], "errors": tp["errors"]}
    return len(items)

def bd_worker():
    time.sleep(20)
    while True:
        wait = CFG["backdrop_check_hours"] * 3600
        try:
            if bd_pass() == 0:
                wait = 300                         # lists not synced yet
        except Exception as e:
            log.error("backdrop worker error: %s", e)
            wait = 600
        PROG["next"] = time.time() + wait
        BD_WAKE.wait(wait)
        PROG["next"] = None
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
        try:
            art_trim()
        except Exception as e:
            log.error("art trim error: %s", e)
        time.sleep(600)

# --------------------------------------------------------------------------- web
class BigQueueServer(ThreadingHTTPServer):
    request_queue_size = 256          # the default of 5 drops connections when a page asks for dozens of images at once
    daemon_threads = True

PUBLIC_IMG_PREFIXES = ("/collection-hero/", "/collection-covers/", "/background/", "/landscape-thumbs/", "/landscape-art/")

class H(BaseHTTPRequestHandler):
    server_version = "quality-backdrops"

    def log_message(self, fmt, *a):
        log.debug(fmt, *a)

    def _send(self, code, body=b"", ctype="text/plain", extra=None, head=False):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        if self.path.split("?")[0].startswith(PUBLIC_IMG_PREFIXES):      # images are public: let other web apps use them
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Expose-Headers", "X-Backdrop-Size, X-Backdrop-Source, ETag")
            self.send_header("Cross-Origin-Resource-Policy", "cross-origin")
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def do_OPTIONS(self):
        if not self.path.split("?")[0].startswith(PUBLIC_IMG_PREFIXES):
            return self._send(404, b"")
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", self.headers.get("Access-Control-Request-Headers") or "*")
        self.send_header("Access-Control-Max-Age", "86400")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _authed(self, url):
        tok = CFG["admin_token"]
        if not tok:
            return False
        got = self.headers.get("X-Admin-Token") or urllib.parse.parse_qs(url.query).get("token", [""])[0]
        return hmac.compare_digest(got.encode(), tok.encode())

    def _json(self, code, obj):
        self._send(code, json.dumps(obj).encode(), "application/json", extra={"Cache-Control": "no-store"})

    def _api(self, method, url, parts):
        pid = urllib.parse.parse_qs(url.query).get("profile", [None])[0]
        try:
            ctx = jf_ctx(pid)
            ctx.__enter__()
        except KeyError:
            return self._json(400, {"error": "unknown profile"})
        try:
            return self._api_run(method, url, parts)
        finally:
            ctx.__exit__()

    def _api_run(self, method, url, parts):
        if not CFG["admin_token"]:
            return self._json(403, {"error": "Set ADMIN_TOKEN to use the browser"})
        if not self._authed(url):
            return self._json(403, {"error": "Wrong token"})
        q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        name = parts[1] if len(parts) > 1 else ""
        if name in ("titles", "pick", "unpin", "thumb", "thumb_unpin") and not CFG["backdrops_enabled"]:
            return self._json(404, {"error": "backdrops are disabled (BACKDROPS_ENABLED)"})
        try:
            body = {}
            if method == "POST":
                n = int(self.headers.get("Content-Length") or 0)
                limit = 8 * 1048576 if name == "aiom_import" else 65536      # an export can be a few hundred KB
                if n > limit:
                    raise ValueError("that file is too large")
                body = json.loads(self.rfile.read(n) or b"{}")
            if method == "GET" and name == "settings":
                return self._json(200, settings_view())
            if method == "POST" and name == "options":
                return self._json(200, options_save(body))
            if method == "POST" and name == "profile_add":
                return self._json(200, profile_add(body.get("name")))
            if method == "POST" and name == "profile_rename":
                return self._json(200, profile_rename(str(body.get("id", "")), body.get("name")))
            if method == "POST" and name == "profile_delete":
                return self._json(200, profile_delete(str(body.get("id", ""))))
            if method == "POST" and name == "jf_connect":
                return self._json(200, jf_connect(body))
            if method == "GET" and name == "jf_discover":
                return self._json(200, jf_discover_view())
            if method == "POST" and name == "aiom_import":
                return self._json(200, aiom_import_run(body))
            if method == "POST" and name == "jf_remove_missing":
                return self._json(200, jf_remove_missing())
            if method == "POST" and name == "jf_lists":
                return self._json(200, jf_save_lists(body))
            if method == "GET" and name == "progress":
                return self._json(200, progress_view())
            if method == "GET" and name == "stats":
                return self._json(200, maint_stats())
            if method == "POST" and name == "maint":
                return self._json(200, {"message": maint_run(str(body.get("action", "")), body)})
            if method == "POST" and name in ("thumb", "thumb_unpin"):
                it = bd_item_by_key(str(body.get("key", "")))
                if not it:
                    return self._json(404, {"error": "unknown title"})
                e = th_build(it, str(body.get("src_id", "")), pin=True) if name == "thumb" else th_unpin(it)
                lists = [lk for lk in list_defs() if any(ikey(x) == ikey(it) for x in load_items(lk))]
                return self._json(200, bd_row(it, e, lists))
            if method == "GET" and name == "lists":
                return self._json(200, {"lists": [cover_row(k) for k in list_defs()],
                                        "rotate_hours": CFG["rotate_hours"],
                                        "backdrops": CFG["backdrops_enabled"]})
            if method == "GET" and name == "list":
                k = q.get("key", "")
                if k not in list_defs():
                    return self._json(404, {"error": "unknown list"})
                return self._json(200, {"row": cover_row(k), "items": cover_items(k)})
            if method == "GET" and name == "candidates":
                lk = q.get("list")
                it = cover_item(lk, q.get("key", "")) if lk in list_defs() else bd_item_by_key(q.get("key", ""))
                if not it:
                    return self._json(404, {"error": "unknown title"})
                if lk in list_defs():
                    v = bd_candidates_view(it, refresh="refresh" in q)
                    v["current"] = None
                    v["pinned"] = False
                    v["cover_current"] = STATE["lists"].get(lk, {}).get("item_key") == q.get("key")
                    v["thumbs"] = False
                    v["cover_thumbs"] = bool(v["cover_current"] and HAVE_PIL)
                    v["thumb_current"] = STATE["lists"].get(lk, {}).get("thumb_src") if v["cover_current"] else None
                    return self._json(200, v)
                return self._json(200, bd_candidates_view(it, refresh="refresh" in q))
            if method == "POST" and name in ("cover_thumb", "cover_thumb_clear"):
                lk = str(body.get("list", ""))
                if lk not in list_defs():
                    return self._json(404, {"error": "unknown list"})
                if name == "cover_thumb_clear":
                    return self._json(200, cover_thumb_clear(lk))
                it = cover_item(lk, str(body.get("key", "")))
                if not it:
                    return self._json(404, {"error": "that title is not in this list"})
                return self._json(200, cover_thumb_set(lk, it, str(body.get("src_id", ""))))
            if method == "POST" and name in ("cover", "cover_rotate", "cover_unpin"):
                lk = str(body.get("list", ""))
                if lk not in list_defs():
                    return self._json(404, {"error": "unknown list"})
                if name == "cover_unpin":
                    return self._json(200, cover_unpin(lk))
                if name == "cover_rotate":
                    if not rotate(lk, force=True):
                        return self._json(502, {"error": "could not pick a new cover (see logs)"})
                    return self._json(200, cover_row(lk))
                it = cover_item(lk, str(body.get("key", "")))
                if not it:
                    return self._json(404, {"error": "that title is not in this list"})
                return self._json(200, cover_set(lk, it, str(body.get("src_id", "")), bool(body.get("pin"))))
            if method == "GET" and name == "titles":
                return self._json(200, bd_titles())
            if method == "POST" and name in ("pick", "unpin"):
                it = bd_item_by_key(str(body.get("key", "")))
                if not it:
                    return self._json(404, {"error": "unknown title"})
                e = bd_pick(it, str(body.get("src_id", ""))) if name == "pick" else bd_unpin(it)
                if th_needed(e):
                    threading.Thread(target=_th_bg, args=(it,), daemon=True).start()
                lists = [lk for lk in list_defs() if any(ikey(x) == ikey(it) for x in load_items(lk))]
                return self._json(200, bd_row(it, e, lists))
        except Busy as ex:
            return self._json(409, {"error": str(ex)})
        except (KeyError, ValueError) as ex:
            return self._json(400, {"error": str(ex).strip("'\"")})
        except Transient as ex:
            return self._json(502, {"error": str(ex)})
        except Exception as ex:
            log.error("api error: %s", ex)
            return self._json(500, {"error": "internal error"})
        return self._json(404, {"error": "not found"})

    def do_POST(self):
        url = urllib.parse.urlparse(self.path)
        parts = [p for p in url.path.split("/") if p]
        if parts[:1] == ["api"]:
            return self._api("POST", url, parts)
        self._send(404, b"not found")

    def _backdrop(self, url, parts, head, thumb=False, label="background"):
        q = parse_backdrop_request(parts[1:], urllib.parse.parse_qs(url.query))
        e = bd_resolve(q)
        if e == "ambiguous":
            return self._send(404, b"ambiguous numeric id - add ?type=movie or ?type=series", head=head)
        f = BD_DIR / e["file"] if e and e.get("file") else None
        th = (e or {}).get("th") if thumb else None
        fallback = False
        if th and (BD_DIR / th["file"]).exists():
            f = BD_DIR / th["file"]
        elif thumb:
            fallback = True                              # thumbnail not built yet: serve the backdrop meanwhile
        if not f or not f.exists():
            return self._send(404, b"no backdrop", head=head)
        if CFG.get("debug_watermark"):                   # temporary: label the image with the address that served it
            size = (th if (thumb and th and not fallback) else e)
            return self._send(200, _watermark(f.read_bytes(), label), "image/jpeg", head=head, extra={
                "Cache-Control": "no-store", "X-Debug-Watermark": label,
                "X-Backdrop-Size": f"{size.get('width')}x{size.get('height')}", "X-Backdrop-Source": str(size.get("source"))})
        etag = '"' + hashlib.sha1((f.name + str(e.get("src_id")) + str((th or {}).get("src_id")) +
                                   str((th or {}).get("checked"))).encode()).hexdigest()[:16] + '"'
        secs = 300 if fallback else CFG["backdrop_cache_seconds"]
        hdr = {"ETag": etag, "Cache-Control": f"public, max-age={secs}" if secs > 0 else "no-cache",
               "X-Backdrop-Size": f"{e.get('width')}x{e.get('height')}", "X-Backdrop-Source": str(e.get("source"))}
        if thumb:
            hdr["X-Thumb-Fallback"] = "1" if fallback else "0"
            if not fallback:                              # report the thumbnail's own size, not the backdrop's
                hdr["X-Backdrop-Size"] = f"{th.get('width')}x{th.get('height')}"
                hdr["X-Backdrop-Source"] = str(th.get("source"))
        if self.headers.get("If-None-Match") == etag:
            return self._send(304, b"", extra=hdr, head=head)
        ctype = {".png": "image/png", ".webp": "image/webp"}.get(f.suffix, "image/jpeg")
        return self._send(200, f.read_bytes(), ctype, extra=hdr, head=head)

    def do_HEAD(self):
        self.do_GET(head=True)

    def do_GET(self, head=False):
        url = urllib.parse.urlparse(self.path)
        parts = [p for p in url.path.split("/") if p]

        if parts[:1] == ["background"]:
            if not CFG["backdrops_enabled"]:
                return self._send(404, b"backdrops disabled", head=head)
            return self._backdrop(url, parts, head)

        if parts[:1] in (["landscape-thumbs"], ["landscape-art"]):      # the same small picture on two addresses, so
            if not CFG["backdrops_enabled"]:                               # each AIOMetadata field can have its own
                return self._send(404, b"backdrops disabled", head=head)
            return self._backdrop(url, parts, head, thumb=True, label=parts[0])

        if parts[:1] == ["browse"]:
            return self._send(200, BROWSE_HTML.encode(), "text/html; charset=utf-8", head=head,
                              extra={"Cache-Control": "no-store"})

        if parts[:1] == ["api"]:
            return self._api("GET", url, parts)

        if parts[:1] == ["bdimg"] and len(parts) == 2 and CFG["backdrops_enabled"]:
            e = BD_INDEX.get(parts[1].rsplit(".", 1)[0].replace("_", ":", 1))
            th = (e or {}).get("th") if "th" in urllib.parse.parse_qs(url.query) else None
            f = BD_DIR / (th["file"] if th else e["file"]) if e and e.get("file") else None
            if not f or not f.exists():
                return self._send(404, b"no backdrop", head=head)
            pv = "pv" in urllib.parse.parse_qs(url.query)
            if pv:
                f = preview_file(f) or f
            etag = '"' + hashlib.sha1((f.name + str(e.get("src_id")) + str((th or {}).get("checked"))).encode()).hexdigest()[:16] + '"'
            hdr = {"ETag": etag, "Cache-Control": "no-cache"}
            if self.headers.get("If-None-Match") == etag:
                return self._send(304, b"", extra=hdr, head=head)
            ctype = {".png": "image/png", ".webp": "image/webp"}.get(f.suffix, "image/jpeg")
            return self._send(200, f.read_bytes(), ctype, extra=hdr, head=head)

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

        if parts[:1] in (["collection-hero"], ["collection-covers"]) and len(parts) == 2:
            thumb = parts[0] == "collection-covers"
            key = parts[1].rsplit(".", 1)[0]
            if key not in list_defs():
                return self._send(404, b"unknown list: tick and save it in Settings first (under the right profile)", head=head)
            # rotate lazily if due; if another thread is mid-rotation, serve the old image
            if due(key):
                rotate(key, blocking=not STATE["lists"].get(key, {}).get("file"))
            st = STATE["lists"].get(key, {})
            try:
                out = cover_outputs(key)
            except Exception as ex:
                log.warning("[%s] cover files: %s", key, ex)
                out = None
            if not out:
                f = ART / st["file"] if st.get("file") else None
                out = (f, f, "x") if f and f.exists() else None
            if not out:
                return self._send(503, b"no cover available yet", head=head)
            f = out[1] if thumb else out[0]
            if CFG.get("debug_watermark"):
                return self._send(200, _watermark(f.read_bytes(), parts[0]), "image/jpeg", head=head,
                                  extra={"Cache-Control": "no-store", "X-Debug-Watermark": parts[0]})
            etag = f'"{f.name}-{int(st.get("picked_at", 0))}-{"t" if thumb else "f"}"'
            secs = CFG["cache_seconds"]
            cc = f"public, max-age={secs}" if secs > 0 else "no-cache"
            if self.headers.get("If-None-Match") == etag:
                return self._send(304, b"", extra={"ETag": etag, "Cache-Control": cc}, head=head)
            ctype = {".png": "image/png", ".webp": "image/webp"}.get(f.suffix, "image/jpeg")
            return self._send(200, f.read_bytes(), ctype, head=head, extra={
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
            out = {k: {"url": cover_url(k), "thumb_url": cover_thumb_url(k), "title": STATE["lists"].get(k, {}).get("title"),
                       "next_rotation": (STATE["lists"].get(k, {}).get("picked_at", 0) + PERIOD)}
                   for k in list_defs()}
            return self._send(200, json.dumps(out, indent=1).encode(), "application/json", head=head)

        if not parts:                                    # everything is managed from /browse
            return self._send(302, b"", extra={"Location": "/browse"}, head=head)
        self._send(404, b"not found", head=head)

# --------------------------------------------------------------------------- CLI
def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "serve"
    only = sys.argv[2] if len(sys.argv) > 2 else None
    keys = [only] if only else list(list_defs())

    if cmd == "serve":
        global BD_WORKER_ON
        threading.Thread(target=worker, daemon=True).start()
        if CFG["backdrops_enabled"] and CFG["backdrop_prefetch"]:
            BD_WORKER_ON = True
            threading.Thread(target=bd_worker, daemon=True).start()
        if CFG["thumbs_enabled"] and not HAVE_PIL:
            log.warning("Pillow is not installed - thumbnails are disabled")
        srv = BigQueueServer(("0.0.0.0", CFG["port"]), H)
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
        for k in list_defs(): print(f"{k:30} {cover_url(k)}  {cover_thumb_url(k)}")
    else:
        print(__doc__)

if __name__ == "__main__":
    main()
