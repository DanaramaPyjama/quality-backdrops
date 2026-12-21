# Quality Backdrops: advanced reference

The [README](../README.md) explains what the app is and how to use it in the browser. This page covers running it
(Docker), every setting, and the technical detail.

Contents: [Docker](#running-it-with-docker) · [Basic variables](#environment-variables-quick-reference) · [Lists and profiles](#lists) · [All variables](#configuration) · [Endpoints](#endpoints) · [Forcing a refresh by URL](#forcing-a-refresh) · [Best-quality backdrops](#best-quality-backdrops) · [Covers](#covers-thumbnails-and-logos) · [Importing an export](#importing-an-aiometadata-export) · [Reverse proxy, CORS and AIOMetadata's cache](#behind-a-reverse-proxy) · [Notes](#notes)

## Running it with Docker

You need a [TMDB API key](https://www.themoviedb.org/settings/api) (v3 key or v4 read token). A
[TVDB v4 key](https://thetvdb.com/api-information) and a [fanart.tv key](https://fanart.tv/get-an-api-key/) are optional but
give more backdrops to choose from. Everything is configured in the compose file; there is no separate env file.

```yaml
services:
  quality-backdrops:
    image: ghcr.io/danaramapyjama/quality-backdrops:latest
    container_name: quality-backdrops
    restart: unless-stopped
    ports:
      - "8099:8099"
    environment:
      TMDB_API_KEY: your-tmdb-key
      TVDB_API_KEY: your-tvdb-key          # optional
      FANART_API_KEY: your-fanart-key      # optional
      ADMIN_TOKEN: choose-a-long-random-token
      BASE_URL: https://covers.example.com
      BACKDROPS_ENABLED: "true"
    volumes:
      - cover-data:/data

volumes:
  cover-data:
```

```bash
docker compose up -d
```

Open `http://<host>:8099/browse` and sign in with your `ADMIN_TOKEN`. A fuller example with every option is in
[`docker-compose.yml`](../docker-compose.yml). To update: `docker compose pull && docker compose up -d`. Your data lives in
the `cover-data` volume, so updates don't lose anything.

## Environment variables (quick reference)

Only `TMDB_API_KEY` is required. Lists and image quality are normally set in the browser (see below), so
you won't need most of these. Every setting is listed in full under [All variables](#configuration).

| Variable | Default | What it does |
|---|---|---|
| `TMDB_API_KEY` | required | TMDB key: movie and show images |
| `TVDB_API_KEY` | empty | TVDB key: TV and anime backgrounds, and extra movie backdrops |
| `FANART_API_KEY` | empty | fanart.tv key: adds fanart.tv images to the comparison |
| `ADMIN_TOKEN` | empty | Password for `/browse` and everything that changes something. Empty disables it |
| `BASE_URL` | `http://localhost:8099` | Your public address, used for the links the page shows and copies |
| `BACKDROPS_ENABLED` | false | Turns on the best-quality backdrop service |
| `ROTATE_HOURS` | 48 | How often each cover changes |
| `SYNC_HOURS` | 0 | `0` re-reads a list only when its cover rotates; otherwise also every N hours |
| `BACKDROP_MAX_WIDTH` | 0 | Largest backdrop width: 3840, 2560, 1920, 1280, or `0` for no limit (also in Settings) |
| `COVER_MAX_WIDTH` | 1280 | Largest cover width, same choices; `0` = original (also in Settings) |
| `THUMBS_ENABLED` | true | Make small thumbnails at `/landscape-thumbs/...` and `/landscape-art/...` |
| `DEBUG_WATERMARK` | false | Write the image type diagonally across every image served, to check which address an app uses. Also in Settings → Troubleshooting |
| `THUMB_DIFFERENT` | true | Backdrop thumbnail is a different picture from the backdrop; `false` = same, smaller (also in Settings) |
| `COVER_LOGO` | false | Put the title's logo on the full-size cover (also in Settings) |
| `THUMB_LOGO` | false | Put the title's logo on collection and title thumbnails (also in Settings) |
| `LOGO_CORNER` | top-right | Corner for every logo: `top-right`, `top-left`, `bottom-right`, `bottom-left` (also in Settings) |
| `THUMB_WIDTH` / `THUMB_QUALITY` | 780 / 85 | Thumbnail size and JPEG quality |
| `CACHE_SECONDS` | 900 | How long apps may cache a cover. `0` = always check for a new one |
| `BACKDROP_CACHE_SECONDS` | 86400 | How long apps may cache a backdrop |
| `CACHE_MAX_MB` | 0 | Size limit for the cover cache (0 = none) |
| `BACKDROP_MAX_MB` | 0 | Size limit for the backdrop library (0 = none) |
| `BACKDROP_ON_DEMAND` | false | Also fetch titles that aren't in your lists when asked for |
| `BACKDROP_REFRESH_DAYS` | 30 | How often each title is re-checked for better art (0 = never) |
| `BACKDROP_CHECK_HOURS` | 6 | How often the worker looks for new work |
| `BACKDROP_PREFER_TEXTLESS` | true | Textless art always beats art with a title on it |
| `BACKDROP_STYLE` | textless | `textless`, or `text` to prefer art with the title on it in your language(s) (logos are then off). Also in Settings |
| `BACKDROP_LANGUAGES` | en | Up to three languages, best first, for example `fr,de,en`. English is added last if you leave it out. Also in Settings |
| `BACKDROP_FANART` / `BACKDROP_TVDB_MOVIES` | true | Use fanart.tv; compare TVDB artwork for movies |
| `MIN_BACKDROP_WIDTH` / `IMAGE_SIZE` / `FALLBACK_TO_TMDB` | 1280 / w1280 / true | Older cover settings; `IMAGE_SIZE` sets the default for `COVER_MAX_WIDTH` |
| `JELLYFIN_URL` / `JELLYFIN_USER` / `JELLYFIN_PASSWORD` | empty | AIOMetadata login, if you'd rather not use the Settings tab |
| `MDBLIST_API_KEY` / `LISTS` | empty | Only for MDBList lists (see [Lists](#lists)) |
| `TVDB_PIN` / `FANART_CLIENT_KEY` | empty | Only for subscriber-type TVDB keys / a personal fanart.tv key |
| `PORT` | 8099 | Port the app listens on |

## Lists

### From AIOMetadata (recommended)

In AIOMetadata, open your configuration and use the **Jellyfin** button to get the server address
(`https://aiometadata.example.com/jellyfin/<configuration-id>`), the username and the client password.
Then in `/browse` > **Settings**:

1. Paste the address, username and password and press **Connect and save**.
2. Press **Load lists**, tick the lists you want and press **Save lists**.

Every list is shown with a **cover key**, which is its permanent address `/collection-hero/<key>.jpg`. Keys are
suggested from the list path (`film-watchlist`); to keep an address you already use, type the same key.
You can also tick a whole collection (for example `Film`): its cover is then a random item from the lists you have ticked inside it (lists you did not tick are not included), so you get one URL for the collection as well as one per list. Next Up and Upcoming (the home-screen rows that aren't visible in AIOMetadata's own UI) are offered too.

**Keeping the list tidy**
- **Reset keys to suggested** (or **Reset key** on one row) puts keys back to the one the app would choose from
  the list's path. Nothing changes until you press **Save lists**. A list whose key changes keeps its current
  cover, rotation time and stored items, but its old address stops working, so use the import below (or the
  Hero URL / Cover URL buttons) to update AIOMetadata afterwards.
- **Remove N no longer in AIOMetadata** forgets saved lists whose folder has gone from your server, along with
  their stored cover and list copy. It asks you to click twice, and refuses to do anything if the server
  returns no lists at all (so an unreachable server can't wipe your setup).
Only libraries visible to the user are listed.

Notes:
- Movies are identified by their TMDB id and shows by TVDB, falling back to TMDB. Movie TVDB ids from
  AIOMetadata are unreliable, so they're ignored.
- Anime with only MyAnimeList/AniList/Kitsu ids are matched on TVDB by name (and year). Each match is
  logged and remembered in `/data/jf_names.json`.
- Passwords are stored **in plain text** in `/data/settings.json` inside the data volume (one per profile), and are never
  shown again by the UI or API.
- `JELLYFIN_URL`, `JELLYFIN_USER` and `JELLYFIN_PASSWORD` can be set as variables instead; the Settings
  tab wins when both exist.
- If you set a `LISTS` variable too, those lists still work and win on key clashes. You can delete `LISTS`
  once you've re-enabled the same keys in Settings; the history for a key is kept.

### Profiles

A profile is one AIOMetadata configuration: its own Jellyfin address, username, password, lists and keys. Use
one per person, or per AIOMetadata configuration ID. They share everything else: the TMDB/TVDB/fanart.tv keys,
the backdrop library (a title is fetched once however many profiles list it) and the image settings.

- **Default profile:** always exists, can be renamed but not deleted. The `JELLYFIN_*` variables and any
  existing setup belong to it, and its keys and sources are unchanged from before profiles existed.
- **Keys are unique across all profiles** (and the `LISTS` variable), because every address is
  `/collection-hero/<key>.jpg`. For any profile except the default, the suggested key starts with the profile's
  id (`kids-film-watchlist`). Saving a key another profile already uses is refused.
- **Storage:** `/data/settings.json` holds a `profiles` list. Each entry has `id`, `name`, `jellyfin`
  (`url`, `user`, `password`) and `jf_lists`. An older single-profile file is converted into the default
  profile the first time this version starts.
- **Sources:** the default profile's lists are read as `jellyfin:<path>`. Other profiles use `jellyfin@<id>:<path>`,
  each with that profile's own login.
- **Deleting a profile** forgets its lists, covers, stored list copies and built images. Backdrops are kept,
  because they belong to titles, not profiles (use **Remove items not in a list** on the Maintenance tab to clear
  titles nobody lists any more).
- Everything in the Settings tab (connection, lists, import, key reset, remove missing) works on the profile
  chosen at the top. The API takes the profile as `?profile=<id>` on those calls.

### From MDBList

Needs `MDBLIST_API_KEY`. One per line in the `LISTS` variable, `key=username/list-slug`. The slug comes from the list's mdblist.com address
(`mdblist.com/lists/<username>/<slug>`). A slug without the username returns a 404. Lines starting
with `#` are ignored.

The key becomes the cover URL: `http://<host>:8099/collection-hero/<key>.jpg`

### Continue Watching, Next Up, Upcoming and Favorites

With an AIOMetadata (Jellyfin) connection, four built-in rows are offered at the top of the Lists table in
Settings: **Continue Watching** (Jellyfin's Resume list, `/UserItems/Resume`, or `/Users/<id>/Items/Resume` on
older servers), **Next Up** (`/Shows/NextUp`), **Upcoming** (`/Shows/Upcoming`) and **Favorites** (the movies and series marked
as favourites: `/Items?Filters=IsFavorite`, up to 500). Continue Watching and Favorites are only offered when the
server answers. Episodes become their show, so each row is a list of shows and movies. Their suggested keys are
`resume`, `nextup`, `upcoming` and `favorites`. In the Titles tab's list filter these four are always listed first,
in that order. Jellyfin has no separate "watchlist" endpoint, and favourites are its closest equivalent.

A `LISTS` entry can also point at your MDBList account feeds. These use your API key, so they
contain *your* shows:

```
nextup=@upnext                      # shows you're partway through
upcoming=@upnext/upcoming?days=30   # shows with episodes airing soon
```

They behave like any other list, so each gets a rotating cover at `/collection-hero/nextup.jpg`. Items are
shows, identified by the show's own TVDB and TMDB ids. To see the raw feed and what was extracted:

```bash
docker compose exec quality-backdrops python covers.py probe
```

Prefer a file? Mount a `config.json` (see `config.example.json`) at `/config/config.json`.
Environment variables override the file.

## Configuration

| Variable | Default | Notes |
|---|---|---|
| `MDBLIST_API_KEY` | empty | Only needed for MDBList lists (`LISTS`) |
| `JELLYFIN_URL` / `JELLYFIN_USER` / `JELLYFIN_PASSWORD` | empty | AIOMetadata's Jellyfin address and login. Normally entered in the Settings tab instead |
| `TMDB_API_KEY` | required | v3 key or v4 read token |
| `TVDB_API_KEY` | empty | Without it, shows use TMDB and TVDB backdrops are skipped |
| `TVDB_PIN` | empty | Only for subscriber-type TVDB keys |
| `FANART_API_KEY` | empty | [fanart.tv](https://fanart.tv/get-an-api-key/) project key. Adds fanart.tv images to the backdrop comparison |
| `FANART_CLIENT_KEY` | empty | Optional personal fanart.tv key (newer uploads appear sooner) |
| `LISTS` | empty | MDBList lists, `key=username/slug`, one per line. Optional |
| `BASE_URL` | `http://localhost:8099` | Public address, used only to display links |
| `ROTATE_HOURS` | 48 | How often each cover changes |
| `SYNC_HOURS` | 0 | `0` re-reads a list from its source only when its cover is about to rotate (one API call per list per rotation). Set e.g. `24` to also sync on a fixed schedule |
| `IMAGE_SIZE` | `w1280` | Cover size from TMDB: `w780`, `w1280` or `original` |
| `MIN_BACKDROP_WIDTH` | 1280 | Prefer cover art at least this wide |
| `CACHE_MAX_MB` | 0 | Size limit for the cover image cache. When exceeded, the oldest images that are not a list's current cover are deleted (they're simply downloaded again if needed). `0` = unlimited |
| `BACKDROP_MAX_WIDTH` | 0 | Largest backdrop to download, in pixels wide: `3840`, `2560`, `1920` or `1280`. `0` = the best available at any size. The best image at or under the limit is used; if every image is wider, the narrowest one is. Also in the Settings tab |
| `COVER_MAX_WIDTH` | from `IMAGE_SIZE` (1280) | Largest cover image, in pixels wide: `3840`, `2560`, `1920` or `1280`. `0` = original size. Also in the Settings tab |
| `FALLBACK_TO_TMDB` | true | Shows: use TMDB if TVDB has no background |
| `CACHE_SECONDS` | 900 | How long browsers and apps may cache a cover. `0` makes them always check with the server first; the image is only re-sent when the pick has changed |
| `ADMIN_TOKEN` | empty | Enables `/browse` management, `/rotate` and `/backdrops/run`. Empty means disabled |
| `BACKDROPS_ENABLED` | false | Turns on the best-quality backdrop service (see [Best-quality backdrops](#best-quality-backdrops)) |
| `BACKDROP_ON_DEMAND` | false | Also fetch titles that aren't in your lists when they are requested |
| `BACKDROP_REFRESH_DAYS` | 30 | How often to re-check each title for better art. `0` means never |
| `BACKDROP_CHECK_HOURS` | 6 | How often the backdrop worker wakes up to look for new or stale titles |
| `BACKDROP_MAX_MB` | 0 | Size limit for the backdrop library. Once reached, no new titles are fetched (logged as a warning, shown as `over_limit` in `/backdrops/status`). Backdrops you pick by hand ignore the limit. `0` = unlimited |
| `THUMBS_ENABLED` | true | Make small thumbnails served at `/landscape-thumbs/...` and `/landscape-art/...` (see [Best-quality backdrops](#best-quality-backdrops)) |
| `DEBUG_WATERMARK` | false | Write the image type diagonally across every image served, to check which address an app uses (nothing is stored). Also in Settings → Troubleshooting |
| `THUMB_WIDTH` | 780 | Thumbnail width in pixels |
| `THUMB_QUALITY` | 85 | Thumbnail JPEG quality |
| `THUMB_DIFFERENT` | true | Backdrop thumbnail is a different picture from the backdrop. `false` just shrinks the backdrop. Also in the Settings tab. (Cover thumbnails are always the same picture; see [Covers](#covers-thumbnails-and-logos)) |
| `COVER_LOGO` | false | Put the title's logo on the full-size collection cover. Also in the Settings tab |
| `LOGO_CORNER` | top-right | Which corner every logo goes in: `top-right`, `top-left`, `bottom-right` or `bottom-left`. Also in the Settings tab |
| `THUMB_LOGO` | false | Put the title's logo on thumbnails, for both collections (`/collection-covers/`) and titles (`/landscape-thumbs/` and `/landscape-art/`). Never on `/background/`. Also in the Settings tab |
| `BACKDROP_FANART` | true | Use fanart.tv when `FANART_API_KEY` is set |
| `BACKDROP_TVDB_MOVIES` | true | Movies: also compare TVDB artwork (found through the IMDb id) |
| `BACKDROP_PREFER_TEXTLESS` | true | Textless art always beats art with a title on it |
| `BACKDROP_STYLE` | textless | `textless`, or `text` to prefer art with the title on it in your language(s) (logos are then off). Also in Settings |
| `BACKDROP_LANGUAGES` | en | Up to three languages, best first, for example `fr,de,en`. English is added last if you leave it out. Also in Settings |
| `BACKDROP_CACHE_SECONDS` | 86400 | Cache lifetime sent with backdrops |
| `PORT` | 8099 | |

State and downloaded art live in the `/data` volume.

## Endpoints

| URL | Purpose |
|---|---|
| `/collection-hero/<key>.jpg` | The rotating cover, full size |
| `/collection-covers/<key>.jpg` | Thumbnail of the same cover (same pick, same moment) |
| `/` | Redirects to `/browse` |
| `/status` | JSON: current title and next rotation per list |
| `/health` | Liveness check |
| `/rotate/<key>?token=<ADMIN_TOKEN>` | Force a re-roll now |
| `/background/...` | Best-quality backdrop for a title (see [Best-quality backdrops](#best-quality-backdrops)) |
| `/landscape-thumbs/...` | Small thumbnail for a title, a different picture from its backdrop (same URL patterns as `/background`) |
| `/landscape-art/...` | Exactly the same image as `/landscape-thumbs/...`, on its own address |
| `/backdrops/status` | JSON: backdrop progress, resolution breakdown, disk use |
| `/backdrops/run?token=<ADMIN_TOKEN>` | Start a backdrop pass now. Add `&force=1` to re-check every title (manual picks are kept) |
| `/browse` | Browser page for backdrops and covers (needs `ADMIN_TOKEN` to load data) |

## Forcing a refresh

Everything here can also be done from the `/browse` page (see the README). These commands are for scripts and scheduled tasks. Call `/rotate/<key>` with your
`ADMIN_TOKEN`. The key is the one shown for the list in **Settings** (or the name before the `=` in a `LISTS`
entry, e.g. `watchlisttv=username/to-watch` is `watchlisttv`).

```bash
curl "https://covers.example.com/rotate/watchlisttv?token=YOUR_TOKEN"
```

It returns `rotated`, and that list's timer restarts from that moment. Reload the cover URL with
Ctrl+F5, since browsers may cache covers. To see every list's current pick and when it next changes:

```bash
curl https://covers.example.com/status
```

`next_rotation` is a Unix timestamp. Keep the token private: it appears in the URL, so it ends up in
reverse-proxy access logs. You may want to restrict `/rotate` to your LAN.

## Best-quality backdrops

Many metadata addons limit the quality of background art. With `BACKDROPS_ENABLED: "true"`, the app
walks every title in your lists, gathers all the landscape backdrops from TMDB, TVDB and (with a key)
fanart.tv, keeps the
best one for each title, and serves it at a stable URL you can use as an override.

**How the best image is chosen**
1. **Textless first.** If a title has any textless backdrop 1280px or wider, only those are considered.
2. **Highest resolution** next (4K, then 1440p, then 1080p), by exact pixel count.
3. **At the same resolution, the largest file wins.** A bigger file at identical pixels means less compression.
4. Community rating is the final tie-break. The source doesn't matter.

Only 16:9-ish images are considered, so posters and banners are ignored. fanart.tv doesn't report pixel
sizes, so its backgrounds are assumed to be 1920x1080 (shown as `~1920x1080`) until downloaded, when the
real size is read from the file. Titles are re-checked every
`BACKDROP_REFRESH_DAYS`, and an image is only downloaded again if a better one turns up.

**URL patterns**
```
/background/<tmdb_id>?type=movie|series
/background/<imdb_id>
/background/movie/<tmdb_id>
/background?tmdb_id=<id>&imdb_id=<id>&type=<type>
```

`type` matters because TMDB numbers movies and shows separately, so the same number can be a movie
and a different show. Without `type`, an ambiguous id returns a 404 rather than guessing. IMDb ids are
unique, so they never need a type. `type` accepts `movie`, `series`, `tv`, `show` or `anime`.
Placeholders that arrive unfilled (a literal `{...}`, `undefined` and so on) are ignored.
That is why the example pattern below passes `imdb_id` and `tvdb_id` as well as `tmdb_id`: whichever ids
the client has are used, and any it can't fill in are ignored. Shows are matched on TVDB first, so
`tvdb_id` helps for anime and for shows TMDB doesn't know. `stremio_id` and `id` are accepted too.

For example, in AIOMetadata's artwork override:
```
https://covers.example.com/background/{tmdb_id}?type={type}&imdb_id={imdb_id}&tvdb_id={tvdb_id}
```

Titles that aren't in your lists return a 404 unless `BACKDROP_ON_DEMAND` is on, so the client
falls back to its own art. Each response includes `X-Backdrop-Size` and `X-Backdrop-Source` headers.

**Progress and disk use:** `/backdrops/status`. Expect roughly 1 to 1.5 MB per 4K title, so around 1 GB
for 800 titles.

### Thumbnails

Every title also gets a **thumbnail**: a small (780px wide by default, roughly 10 to 100 KB) image at a
parallel URL.

| Image | URL | Typical size |
|---|---|---|
| Backdrop | `/background/{tmdb_id}?type={type}&imdb_id={imdb_id}&tvdb_id={tvdb_id}` | up to 4K |
| Thumbnail (AIOMetadata's Episode Thumbnail URL Pattern) | `/landscape-thumbs/{tmdb_id}?type={type}&imdb_id={imdb_id}&tvdb_id={tvdb_id}` | 780px wide |
| Landscape art (AIOMetadata's Landscape URL Pattern) | `/landscape-art/{tmdb_id}?type={type}&imdb_id={imdb_id}&tvdb_id={tvdb_id}` | the same image as the thumbnail |

The URLs accept the same forms as `/background`. Use them wherever an app asks for a small landscape image.
`/landscape-art/` returns exactly the same picture (and the same `ETag`) as `/landscape-thumbs/`. It exists so the
AIOMetadata Landscape and Episode Thumbnail fields can have different addresses, which makes it possible to tell
which one an app is really using (see Debug mode below).

**Debug mode.** Turn on `DEBUG_WATERMARK` (Settings → Troubleshooting) and every image is sent with its address name
written diagonally across it: `landscape-thumbs`, `landscape-art`, `background`, `collection-hero` or
`collection-covers`. The marks are added as each image is sent, never stored, and responses are `Cache-Control:
no-store` with an `X-Debug-Watermark` header. Turn it off and the real images return at once. Apps and browsers may keep
marked (or unmarked) images they fetched earlier, so hard-reload after switching, and remember AIOMetadata caches
Jellyfin image addresses (see [After changing the image address patterns](#after-changing-the-image-address-patterns-in-aiometadata)).

By default the thumbnail is **a different picture from the backdrop**, so a title looks different on a
list card than on its detail page. The app picks the next-best textless image and rejects anything that
is the same picture as the backdrop (even when it comes from another source at another resolution). If a
title only has one usable image, the thumbnail is that image made smaller. Set `THUMB_DIFFERENT: "false"`
to always shrink the backdrop instead.

If a thumbnail hasn't been built yet, `/landscape-thumbs/...` serves the backdrop in the meantime (response header
`X-Thumb-Fallback: 1`). Thumbnails need Pillow, which the Docker image includes. Without it, thumbnails
are switched off.

### Backdrop style and image language

By default the best backdrop is a **textless** one: no title burned into the picture. Set `BACKDROP_STYLE=text` (or
choose **With text** in Settings) to prefer pictures that have the title on them, in your language.

- **`BACKDROP_LANGUAGES`** is an ordered list of up to three two-letter language codes, such as `fr,de,en`. For each
  title the first language that has a 1280px+ picture wins. If none does, English is tried, then a textless picture, so
  a title never ends up with nothing. English is added at the end if you leave it out.
- The same order applies to the "different picture" thumbnails, to pictures chosen for collection covers, and to the
  **logo** (the logo in your first language is used, otherwise the next, then English). Titles with no match use the
  best one available.
- In the with-text style the logo options are switched off, because a logo on a title card would say the title twice.
- Regions can't be told apart: TMDB, TVDB and fanart.tv label an image with the language only, so Canadian and
  European French are both `fr`. Three-letter codes from TVDB (`fra`, `deu`) are understood.
- Changing the style or the languages makes every stored backdrop and thumbnail be chosen again in the background (a
  run you can follow in Maintenance). Images you picked by hand are never replaced. Changing the languages also
  discards the cached logos so they are chosen again in the new order.
- Not every title has a picture in every language. Popular titles usually do; newer or obscure ones often only have
  English or textless pictures, which is what the fallbacks are for.

### What the refresh and size settings control

| I want to change... | Setting |
|---|---|
| How often each list's cover changes | `ROTATE_HOURS` |
| How often a list's contents are re-read from its source | `SYNC_HOURS` (`0` = only when it rotates) |
| How often backdrops are re-checked for better art | `BACKDROP_REFRESH_DAYS` (and `BACKDROP_CHECK_HOURS` for how often the worker looks) |
| Disk used by cover images | `CACHE_MAX_MB` |
| Disk used by backdrops and thumbnails | `BACKDROP_MAX_MB` |

## Updating

```bash
docker compose pull && docker compose up -d
```

Your covers, backdrops and rotation schedule are kept in the `/data` volume, so updates and restarts
don't re-roll anything.

## Covers: thumbnails and logos

Each list's cover is one pick. Both the full-size cover and its thumbnail are made from that pick at the
moment it is chosen, so they always change together. Lists rotate independently of each other (each on its
own 48-hour clock), but never a list's cover and thumbnail apart.

- **Thumbnail:** by default the same picture as the cover, resized to `THUMB_WIDTH` (780px) at `THUMB_QUALITY`.
  To use a different image of that title instead, open the list on the Collections tab, click the title that is the
  current cover and press **Use as thumbnail** on another image. It lasts until the cover changes to another
  title (or you press **Thumbnail: same as cover**), so the two never show different titles.
  There is no global "different thumbnail" setting for covers, on purpose.
- **Logo (`COVER_LOGO`):** the full-size cover gets the title's logo in the corner set by `LOGO_CORNER` (default top-right, because apps often draw a badge top-left), over a soft
  shadow so it stays readable on bright pictures. The logo is taken from TMDB (English first, then textless,
  PNG only) and kept in `/data/logos/`. The logo is at most 26% of the width and 20% of the height (its transparent
  padding is trimmed first). Titles with
  no logo get the plain picture, and the next look for one happens after 3 days.
- **Logo on thumbnails (`THUMB_LOGO`):** the same logo on collection thumbnails and on title thumbnails, in the
  same corner (`LOGO_CORNER`) and larger than on the full-size cover: at most 38% of the
  width and 30% of the height. The transparent padding many TMDB logos have is trimmed before sizing, so a logo that
  looks small no longer stays small. Thumbnails built with an earlier layout are rebuilt automatically. Title backgrounds (`/background/`) never get one. Switching it rebuilds title thumbnails in the
  background using the same picture each already has (hand-picked thumbnails stay hand-picked). If TMDB can't be
  reached when a title thumbnail is built, it is built plain and retried on the next pass.
  If TMDB can't be reached when the cover is first built, the plain picture is served and the logo is tried
  again within a few minutes. Switching the setting rebuilds covers the next time they are requested.
- The finished files live in `/data/coverout/`; they are rebuilt on demand if deleted.

## Importing an AIOMetadata export

In Settings, **Import an AIOMetadata export** reads a collections export from AIOMetadata (the JSON file with
`exportType: aiometadataCollections`, version 1) and returns the same file with every folder's
`coverImageUrl` set to `/collection-covers/<key>.jpg` and `heroBackdropUrl` set to `/collection-hero/<key>.jpg`.

- **Matching:** each folder is matched to a list or collection on your AIOMetadata server by its name path
  (for example `Film/Watchlist`; the library name is not part of the path). A key you have already saved is
  kept. A new one is made from the path (`film-watchlist`), so two lists called "Watchlist" in different
  collections never share a key. Folders not found on your server still get an address using the key shown.
- **Modes:** *Replace every address* overwrites all of them. *Only fill empty ones* also updates addresses that
  already point at this app (for example the old `/cover/...` paths) but leaves any other address alone.
- **Tick the matched lists** saves them in the lists table, with those keys, and starts picking their covers.
- The file is processed in the request and never stored. It is sent to the app (up to 8 MB), so keep the app
  on a trusted network. The top-level entry's own `backdropImageUrl` is not touched. Running the import again
  on its own output changes nothing.

## Behind a reverse proxy

Point your proxy (Traefik, Caddy, nginx) at port 8099 and set `BASE_URL` to the public HTTPS
address. Covers and backdrops are safe to expose. `/rotate` and `/backdrops/run` stay off unless
`ADMIN_TOKEN` is set.

### Using the images from other web apps

`/collection-hero/...`, `/collection-covers/...`, `/background/...`, `/landscape-thumbs/...` and `/landscape-art/...` send CORS headers (`Access-Control-Allow-Origin: *`), so a web
app on another address, such as AIOStreams' web client, can load them with `fetch` or a `crossorigin` image
without a browser error. Nothing under `/api` or `/browse` does, so the management page can't be read from
another site. If a reverse proxy adds its own CORS headers, make sure it doesn't duplicate them.

### After changing the image address patterns in AIOMetadata

If you change the URL patterns in AIOMetadata (for example when this app's addresses were renamed), AIOMetadata can
keep handing out the **old** address for up to 7 days. Its Jellyfin side doesn't fetch the image addresses directly: it
goes through image tags that it caches in Redis. Until they expire, apps show the fallback art (for example a TVDB
episode screenshot) because the old address no longer exists here. The Dashboard's cache clear does not remove them.

Delete just those keys on the Docker host (no restart needed), then hard-reload the app:

```
docker exec aiometadata_redis sh -c "redis-cli --scan --pattern 'jf:img:tag:all:*' | xargs -r redis-cli DEL"
```

(`aiometadata_redis` is the Redis container's name in AIOMetadata's compose file; use yours if it differs.) Changing
this app's thumbnail-logo, quality or size settings does not need this, because the addresses stay the same. Only a
change to the patterns themselves does.

## Notes

- Media apps may cache cover images. If a collection doesn't pick up a new cover, refresh its image
  in the app. The server is serving the new one.
- Anime **movies** use TMDB for covers (MDBList gives no TVDB id for movies).
- Needs outbound access to `api.mdblist.com`, `api.themoviedb.org`, `image.tmdb.org`,
  `api4.thetvdb.com`, `artworks.thetvdb.com`, and for fanart.tv `webservice.fanart.tv` and `assets.fanart.tv`.
- The data volume is written as UID 1000. For a bind mount, `chown 1000:1000` the folder.

## Publishing your own fork

Push to GitHub; the included workflow builds and publishes `ghcr.io/<you>/quality-backdrops` on every
push to `main` and on `v*` tags. After the first run, set the package to **Public** (GitHub profile,
Packages, quality-backdrops, Package settings) so others can pull it without logging in. Image names
must be lowercase.

## The browse page's small previews

To keep `/browse` fast, the grid shows small preview copies (480 px wide, about 10 to 30 KB) of each stored
image, not the 4K files. They are made the first time a title is shown and kept in `/data/preview/`. They are
safe to delete and are rebuilt when needed. The compare window and the `/background/...` URLs still use the
full-size images.
