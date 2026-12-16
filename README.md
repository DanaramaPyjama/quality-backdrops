# Quality Backdrops

> **This is a personal project, hosted at home. Feel free to use it under the licence, but please do not charge for it. No security has been baked in due to where I use it. No support is given. Use it at your own risk.**

Built for [AIOMetadata](https://github.com/cedya77/aiometadata) and the Jellyfin server it provides. It does two jobs for the
lists and collections AIOMetadata gives your Jellyfin apps:

1. **The best-quality backdrop for every title in your lists.** Use it as AIOMetadata's artwork override and
   your Jellyfin apps show the highest-quality background available on the home screen and on each title's
   details page. It also makes a small thumbnail for browse rows, so those don't download 4K images.
2. **A rotating cover for each collection.** The image behind a collection's permanent URL switches to a
   random title from the lists inside it every 48 hours (configurable).

**The covers are designed only to work for AIOMetadata collections.** Using them anywhere else (Plex, Emby,
Kometa and so on) isn't something I've tested or support. MDBList lists work as a source too.

**Artwork caching:** covers only rotate if nothing caches the image. AIOMetadata's artwork cache needs an exception
for the covers address, and apps that let you switch off their artwork cache should have it off. See
[AIOMetadata / AIOStreams](#aiometadata--aiostreams).

- **Movies** use TMDB backdrops, with TVDB and fanart.tv artwork compared where available
- **TV shows and anime series** use TVDB backgrounds, compared with TMDB and fanart.tv
- Prefers textless art, cycles through every item before repeating, never repeats back to back
- Covers are only downloaded when an item is picked, so API usage is tiny
- **Best-quality backdrop service** (switch on with `BACKDROPS_ENABLED`): the highest-resolution,
  least-compressed textless image for every title in your lists, with a cap on resolution if you want one
- A **browser page** to see every backdrop, compare every candidate from every source, and swap in a different one
- Single Python file (Pillow is the only dependency, for thumbnails). Multi-arch image (amd64 and arm64)

![The /browse page: every backdrop with its thumbnail shown as a purple inset](docs/browse.jpg)

## Quick start

You need a
[TMDB API key](https://www.themoviedb.org/settings/api) (v3 key or v4 read token), and optionally a
[TVDB v4 key](https://thetvdb.com/api-information). Lists come either from your AIOMetadata
instance (entered in the **Settings** tab, no variables needed) or from MDBList (needs an
[MDBList API key](https://mdblist.com/preferences/)).

Download [`docker-compose.yml`](docker-compose.yml), put your keys in it, edit the `LISTS` block,
then start it. Everything is configured inside the compose file; there is no separate env file.

**Linux / macOS**
```bash
curl -O https://raw.githubusercontent.com/DanaramaPyjama/quality-backdrops/main/docker-compose.yml
nano docker-compose.yml    # add your keys (and an ADMIN_TOKEN)
docker compose up -d
docker compose logs -f
```

**Windows (PowerShell, Docker Desktop)**
```powershell
Invoke-WebRequest https://raw.githubusercontent.com/DanaramaPyjama/quality-backdrops/main/docker-compose.yml -OutFile docker-compose.yml
notepad docker-compose.yml    # add your keys (and an ADMIN_TOKEN)
docker compose up -d
docker compose logs -f
```

Open `http://<host>:8099/browse`, enter your `ADMIN_TOKEN`, and go to the **Settings** tab to add your lists.

## Lists

### From AIOMetadata (recommended)

In AIOMetadata, open your configuration and use the **Jellyfin** button to get the server address
(`https://aiometadata.example.com/jellyfin/<configuration-id>`), the username and the client password.
Then in `/browse` > **Settings**:

1. Paste the address, username and password and press **Connect and save**.
2. Press **Load lists**, tick the lists you want and press **Save lists**.

Every list is shown with a **cover key**, which is its permanent address `/cover/<key>.jpg`. Keys are
suggested from the list path (`film-watchlist`); to keep an address you already use, type the same key.
You can also tick a whole collection (for example `Film`): its cover is then a random item from the lists you have ticked inside it (lists you did not tick are not included), so you get one URL for the collection as well as one per list. Next Up and Upcoming (the home-screen rows that aren't visible in AIOMetadata's own UI) are offered too.
Only libraries visible to the user are listed.

Notes:
- Movies are identified by their TMDB id and shows by TVDB, falling back to TMDB. Movie TVDB ids from
  AIOMetadata are unreliable, so they're ignored.
- Anime with only MyAnimeList/AniList/Kitsu ids are matched on TVDB by name (and year). Each match is
  logged and remembered in `/data/jf_names.json`.
- The password is stored **in plain text** in `/data/settings.json` inside the data volume, and is never
  shown again by the UI or API.
- `JELLYFIN_URL`, `JELLYFIN_USER` and `JELLYFIN_PASSWORD` can be set as variables instead; the Settings
  tab wins when both exist.
- If you set a `LISTS` variable too, those lists still work and win on key clashes. You can delete `LISTS`
  once you've re-enabled the same keys in Settings; the history for a key is kept.

### From MDBList

Needs `MDBLIST_API_KEY`. One per line in the `LISTS` variable, `key=username/list-slug`. The slug comes from the list's mdblist.com address
(`mdblist.com/lists/<username>/<slug>`). A slug without the username returns a 404. Lines starting
with `#` are ignored.

The key becomes the cover URL: `http://<host>:8099/cover/<key>.jpg`

### Next Up and Upcoming

A `LISTS` entry can also point at your MDBList account feeds. These use your API key, so they
contain *your* shows:

```
nextup=@upnext                      # shows you're partway through
upcoming=@upnext/upcoming?days=30   # shows with episodes airing soon
```

They behave like any other list, so each gets a rotating cover at `/cover/nextup.jpg`. Items are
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
| `BACKDROPS_ENABLED` | false | Turns on the best-quality backdrop service (see below) |
| `BACKDROP_ON_DEMAND` | false | Also fetch titles that aren't in your lists when they are requested |
| `BACKDROP_REFRESH_DAYS` | 30 | How often to re-check each title for better art. `0` means never |
| `BACKDROP_CHECK_HOURS` | 6 | How often the backdrop worker wakes up to look for new or stale titles |
| `BACKDROP_MAX_MB` | 0 | Size limit for the backdrop library. Once reached, no new titles are fetched (logged as a warning, shown as `over_limit` in `/backdrops/status`). Backdrops you pick by hand ignore the limit. `0` = unlimited |
| `THUMBS_ENABLED` | true | Make small thumbnails served at `/thumb/...` (see below) |
| `THUMB_WIDTH` | 780 | Thumbnail width in pixels |
| `THUMB_QUALITY` | 85 | Thumbnail JPEG quality |
| `THUMB_DIFFERENT` | true | Thumbnail is a different picture from the backdrop. `false` just shrinks the backdrop. Also in the Settings tab |
| `BACKDROP_FANART` | true | Use fanart.tv when `FANART_API_KEY` is set |
| `BACKDROP_TVDB_MOVIES` | true | Movies: also compare TVDB artwork (found through the IMDb id) |
| `BACKDROP_PREFER_TEXTLESS` | true | Textless art always beats art with a title on it |
| `BACKDROP_CACHE_SECONDS` | 86400 | Cache lifetime sent with backdrops |
| `PORT` | 8099 | |

State and downloaded art live in the `/data` volume.

## Endpoints

| URL | Purpose |
|---|---|
| `/cover/<key>.jpg` | The rotating cover |
| `/` | Redirects to `/browse` |
| `/status` | JSON: current title and next rotation per list |
| `/health` | Liveness check |
| `/rotate/<key>?token=<ADMIN_TOKEN>` | Force a re-roll now |
| `/backdrop/...` | Best-quality backdrop for a title (see below) |
| `/thumb/...` | Small thumbnail for a title, a different picture from its backdrop (same URL patterns as `/backdrop`) |
| `/backdrops/status` | JSON: backdrop progress, resolution breakdown, disk use |
| `/backdrops/run?token=<ADMIN_TOKEN>` | Start a backdrop pass now. Add `&force=1` to re-check every title (manual picks are kept) |
| `/browse` | Browser page for backdrops and covers (needs `ADMIN_TOKEN` to load data) |

## Forcing a refresh

Set `ADMIN_TOKEN` in the compose file and recreate the container, then call `/rotate/<key>`. The key
is the name before the `=` in your `LISTS` entry (e.g. `watchlisttv=username/to-watch` is
`watchlisttv`).

**Linux / macOS**
```bash
curl "https://covers.example.com/rotate/watchlisttv?token=YOUR_TOKEN"
```

**Windows (PowerShell)**
```powershell
Invoke-RestMethod "https://covers.example.com/rotate/watchlisttv?token=YOUR_TOKEN"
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
/backdrop/<tmdb_id>?type=movie|series
/backdrop/<imdb_id>
/backdrop/movie/<tmdb_id>
/backdrop?tmdb_id=<id>&imdb_id=<id>&type=<type>
```

`type` matters because TMDB numbers movies and shows separately, so the same number can be a movie
and a different show. Without `type`, an ambiguous id returns a 404 rather than guessing. IMDb ids are
unique, so they never need a type. `type` accepts `movie`, `series`, `tv`, `show` or `anime`.
Placeholders that arrive unfilled (a literal `{...}`, `undefined` and so on) are ignored.

For example, in AIOMetadata's artwork override:
```
https://covers.example.com/backdrop/{tmdb_id}?type={type}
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
| Backdrop | `/backdrop/{tmdb_id}?type={type}` | up to 4K |
| Thumbnail | `/thumb/{tmdb_id}?type={type}` | 780px wide |

The URL accepts the same forms as `/backdrop`. Use it wherever an app asks for a small landscape image.

By default the thumbnail is **a different picture from the backdrop**, so a title looks different on a
list card than on its detail page. The app picks the next-best textless image and rejects anything that
is the same picture as the backdrop (even when it comes from another source at another resolution). If a
title only has one usable image, the thumbnail is that image made smaller. Set `THUMB_DIFFERENT: "false"`
to always shrink the backdrop instead.

If a thumbnail hasn't been built yet, `/thumb/...` serves the backdrop in the meantime (response header
`X-Thumb-Fallback: 1`). Thumbnails need Pillow, which the Docker image includes. Without it, thumbnails
are switched off.

### Browsing, swapping backdrops and choosing covers

Open `https://covers.example.com/browse` and enter your `ADMIN_TOKEN` (it's kept in that browser tab
only, and the page itself contains no data until you sign in).

- **Every backdrop** in your lists as a grid, with resolution and source badges. Filter by title, movie or
  show, resolution, source, list, or manually pinned only. Tiles load the full-size image, so pages are
  24 titles at a time.
- **Click a tile** to compare every candidate found across TMDB, TVDB and fanart.tv: resolution, source,
  textless or language, file size, which one is **in use** and which the automatic rules would pick.
- **Use this image** downloads that candidate, serves it from the same `/backdrop/...` URL straight
  away, and **pins** it. Pinned titles are never replaced by automatic passes or forced re-checks.
- **Use as thumbnail** does the same for the thumbnail. Backdrop and thumbnail show different badges
  (green and purple), and each grid tile shows the thumbnail as a small purple-bordered inset.
- **Backdrop: automatic** and **Thumbnail: automatic** remove the pin and re-run the normal selection.
- Images that aren't 16:9 are listed but can't be selected.

The browser fetches the candidate previews directly from the TMDB, TVDB and fanart.tv image servers.
Changes need `ADMIN_TOKEN`; without it the page shows a message and nothing can be changed.

#### Choosing a list's cover

The **Covers** tab shows every list with its current cover and when it next rotates.

- **Click a list** to see its items. Click any title to compare its images (the same comparison as above)
  and press **Use as cover**. The cover URL serves it immediately.
- Tick **Keep this cover** to stop that list rotating until you say otherwise. Without it, your pick is
  simply the new current cover and the normal `ROTATE_HOURS` countdown starts from now.
- **Resume rotation** ends a kept cover and restarts the countdown. **Pick random now** re-rolls
  immediately (and also ends a kept cover).
- The Covers tab works even when `BACKDROPS_ENABLED` is false (the Backdrops tab needs it).

#### Comparing and sorting

Opening a title shows every candidate image. Sort them by **resolution, file size, source or in use / not in
use**, ascending or descending; the choice is remembered for the session. The **Copy URL** buttons give the
exact backdrop or thumbnail address for that title.

#### Settings tab

AIOMetadata connection, **image quality**, list selection, and copyable **URL patterns**:
`/backdrop/{tmdb_id}?type={type}`, `/thumb/{tmdb_id}?type={type}` and `/cover/<key>.jpg` (`type` is `movie`
or `series`). Each list tile on the Covers tab also has a Copy URL button. Set `BASE_URL` so copied links
use your public address.

#### Progress panel

The top of the Maintenance tab shows what the background worker is doing right now: lists being read, backdrops
being fetched and thumbnails being built, each with a progress bar, speed, estimated time left and the title
currently being processed. It also shows the result of the last run and when the next automatic check is due.
**Fetch what's waiting now** starts a run immediately instead of waiting for the next check, and **Stop the current run** ends one early. If you change lists while a run is going (untick, or Re-read lists), it drops titles that are no longer in a list instead of finishing the old queue.

#### Image quality

In **Settings > Image quality** you can choose the largest backdrop width (no limit, 4K, 1440p, 1080p or 720p),
the largest cover width (the same choices), and whether a thumbnail is a *different* picture from the backdrop or the *same*
picture made smaller. Choices are saved in the data volume and override the environment variables. They apply
to images downloaded from then on; the buttons on that card re-check stored backdrops or rebuild thumbnails to
apply them to what you already have. Hand-picked images are never changed.

#### Removing items that are in no list

When you untick a list, its titles stay stored on disk. **Remove items not in a list** (Maintenance) shows how
many there are and deletes their backdrops, thumbnails, cached covers and the saved copies of unticked lists.
Titles where you picked an image by hand are kept unless you untick the box. Titles fetched on demand
(`BACKDROP_ON_DEMAND`) are not in any list either, so they are removed too.

#### Maintenance tab

Everything you'd otherwise do with URLs or the terminal:

- **Get new covers** for every list now, optionally purging the cover cache first so images are
  downloaded again, and optionally including covers you chose to keep.
- **Purge cover cache** deletes cached images that no list is showing right now.
- **Re-read lists** from AIOMetadata or MDBList.
- **Re-check all backdrops** for better images (hand picks are kept).
- **Rebuild thumbnails** (hand-picked ones are kept).
- **Purge and re-download all backdrops** starts from scratch. It asks you to confirm first, and titles
  where you picked an image by hand are kept.

The tab also shows disk use for the cover cache, backdrops and thumbnails, against any limits you set.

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

## Using the images from other web apps

`/cover/...`, `/backdrop/...` and `/thumb/...` send CORS headers (`Access-Control-Allow-Origin: *`), so a web
app on another address, such as AIOStreams' web client, can load them with `fetch` or a `crossorigin` image
without a browser error. Nothing under `/api` or `/browse` does, so the management page can't be read from
another site. If a reverse proxy adds its own CORS headers, make sure it doesn't duplicate them.

## Behind a reverse proxy

Point your proxy (Traefik, Caddy, nginx) at port 8099 and set `BASE_URL` to the public HTTPS
address. Covers and backdrops are safe to expose. `/rotate` and `/backdrops/run` stay off unless
`ADMIN_TOKEN` is set.

## FAQ

<details>
<summary><strong>Is this AI slop?</strong></summary>

Pretty much. I can, and do, write code, but this would have taken me days on my own. Since it's for personal use, I used AI to save time and had it written and tested in a couple of hours.
</details>

<details>
<summary><strong>Can I use it?</strong></summary>

Yes, feel free to use the code under the terms of the licence. It's provided free, so please don't charge for it.
</details>

<details>
<summary><strong>Is it secure?</strong></summary>

I built this for myself, running on a private network, so there are no security controls baked in. It's designed for a single user who configures it with environment variables. The web front end shows your lists, the cover images and the media names, and that's about it. The only protected actions are `/rotate` and `/backdrops/run`, which need the `ADMIN_TOKEN`.
</details>

<details>
<summary><strong>What support is offered?</strong></summary>

None, I built it for personal use. Use it, fork it, do what you like. I won't be accepting PRs. If you fork it and improve it, let me know, as I may start using your version instead. 😄
</details>

<details>
<summary><strong>Why are the environment variables in the compose file?</strong></summary>

That's just how I prefer to do things. Organise it however you like. The compose file works on its own as it is, with no separate config or env file needed.
</details>

### AIOMetadata / AIOStreams

<details>
<summary><strong>Should I change anything in AIOMetadata?</strong></summary>

Yes:

1. Make sure you're using AIOM's **poster proxy** settings.
2. Add your subdomain (for example `covers.yourdomain.com`) to AIOM's **image cache** as an exception.
3. Consider reducing the cache time to 12 or 24 hours.
4. AIOMetadata answers image requests with a redirect that browsers may cache for up to 24 hours. A cover
   only changes in your apps once that cache has expired, so a new cover can take a while to appear.
5. In any Jellyfin app that lets you turn off its artwork or image cache, turn it off for the covers to rotate.
   Set `CACHE_SECONDS: 0` here if you want clients to check for a new image every time.
</details>

<details>
<summary><strong>What about AIOStreams?</strong></summary>

If AIOMetadata is an addon in AIOStreams, you may also want to stop AIOStreams caching catalogues for addons.
</details>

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

## Credits

Data from MDBList, TMDB, TVDB and fanart.tv. This product uses the TMDB API but is not endorsed or certified
by TMDB.
