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
[AIOMetadata and caching](#aiometadata-and-caching).

- **Movies** use TMDB backdrops, with TVDB and fanart.tv artwork compared where available
- **TV shows and anime series** use TVDB backgrounds, compared with TMDB and fanart.tv
- Prefers textless art, cycles through every item before repeating, never repeats back to back
- Covers are only downloaded when an item is picked, so API usage is tiny
- **Best-quality backdrop service** (switch on with `BACKDROPS_ENABLED`): the highest-resolution,
  least-compressed textless image for every title in your lists, with a cap on resolution if you want one
- A **browser page** to see every backdrop, compare every candidate from every source, and swap in a different one
- Single Python file (Pillow is the only dependency, for thumbnails). Multi-arch image (amd64 and arm64)

![The /browse page: every backdrop with its thumbnail shown as a purple inset](docs/browse.jpg)

## Quick start (Docker)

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
[`docker-compose.yml`](docker-compose.yml). To update: `docker compose pull && docker compose up -d`. Your data lives in
the `cover-data` volume, so updates don't lose anything.

## Environment variables

Only `TMDB_API_KEY` is required. Lists and image quality are normally set in the browser (see below), so
you won't need most of these.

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
| `THUMBS_ENABLED` | true | Make small thumbnails at `/landscape-thumbs/...` |
| `THUMB_DIFFERENT` | true | Backdrop thumbnail is a different picture from the backdrop; `false` = same, smaller (also in Settings) |
| `COVER_LOGO` | false | Put the title's logo in the top-left corner of the full-size cover (also in Settings) |
| `THUMB_WIDTH` / `THUMB_QUALITY` | 780 / 85 | Thumbnail size and JPEG quality |
| `CACHE_SECONDS` | 900 | How long apps may cache a cover. `0` = always check for a new one |
| `BACKDROP_CACHE_SECONDS` | 86400 | How long apps may cache a backdrop |
| `CACHE_MAX_MB` | 0 | Size limit for the cover cache (0 = none) |
| `BACKDROP_MAX_MB` | 0 | Size limit for the backdrop library (0 = none) |
| `BACKDROP_ON_DEMAND` | false | Also fetch titles that aren't in your lists when asked for |
| `BACKDROP_REFRESH_DAYS` | 30 | How often each title is re-checked for better art (0 = never) |
| `BACKDROP_CHECK_HOURS` | 6 | How often the worker looks for new work |
| `BACKDROP_PREFER_TEXTLESS` | true | Textless art always beats art with a title on it |
| `BACKDROP_FANART` / `BACKDROP_TVDB_MOVIES` | true | Use fanart.tv; compare TVDB artwork for movies |
| `MIN_BACKDROP_WIDTH` / `IMAGE_SIZE` / `FALLBACK_TO_TMDB` | 1280 / w1280 / true | Older cover settings; `IMAGE_SIZE` sets the default for `COVER_MAX_WIDTH` |
| `JELLYFIN_URL` / `JELLYFIN_USER` / `JELLYFIN_PASSWORD` | empty | AIOMetadata login, if you'd rather not use the Settings tab |
| `MDBLIST_API_KEY` / `LISTS` | empty | Only for MDBList lists (see the [advanced reference](docs/advanced.md#lists)) |
| `TVDB_PIN` / `FANART_CLIENT_KEY` | empty | Only for subscriber-type TVDB keys / a personal fanart.tv key |
| `PORT` | 8099 | Port the app listens on |

## Setting it up in the browser

1. **Sign in.** Open `/browse` and enter your `ADMIN_TOKEN`.
2. **Connect AIOMetadata.** In AIOMetadata, use the **Jellyfin** button to get the server address, username and
   client password. In **Settings**, paste them and press **Connect and save**. The password is stored in plain
   text in the data volume and never shown again.
3. **Choose your lists.** Press **Load lists**, tick the lists you want, and **Save lists**. Each gets a **key**:
   its permanent cover address is `/collection-hero/<key>.jpg`. You can also tick a **collection**: its cover is a random
   title from the lists you ticked inside it. Next Up and Upcoming are offered too.
   Lists that no longer exist in AIOMetadata can be removed with one button, and any key you've edited can be reset
   to the suggested one.
4. **Choose image quality.** Under **Image quality**, pick the largest backdrop and cover width, whether backdrop
   thumbnails are a different picture or the same one smaller, and whether covers get the title's logo.
5. **Use the addresses in AIOMetadata.** The Settings tab shows copyable patterns:
   - Backdrops, as AIOMetadata's artwork override: `/background/{tmdb_id}?type={type}&imdb_id={imdb_id}&tvdb_id={tvdb_id}`
   - Thumbnails: `/landscape-thumbs/{tmdb_id}?type={type}&imdb_id={imdb_id}&tvdb_id={tvdb_id}`
   - Covers, as each collection's **Cover image URL**: `/collection-hero/<key>.jpg`
   - Cover thumbnails: `/collection-covers/<key>.jpg` (the same pick as the cover, smaller, so the two always change together)
   - Each list in the Settings table also has **Hero URL** and **Cover URL** buttons that copy its exact address.
   - **Shortcut:** if you've already set up your collections in AIOMetadata, export them and choose the file under
     **Import an AIOMetadata export** in Settings. The app fills in every cover and hero address for you and gives
     you back an updated file to import into AIOMetadata. It can also tick the matching lists.
6. **Watch it work.** **Maintenance** shows progress while backdrops are fetched. The first run over a large
   library takes a while.

## Using the page

- **Titles tab:** every title in your lists with its backdrop and thumbnail. Filter by title, type, resolution,
  source or list. Click a title to compare every image from TMDB, TVDB and fanart.tv; sort them by resolution,
  size, source or in use; press **Use as backdrop** or **Use as thumbnail** to choose one (it's then pinned and
  never replaced automatically); or **Copy URL** for that title's exact address.
- **Collections tab:** every list and collection with its current cover and next change. Open one to choose a
  specific cover, **Keep this cover**, **Resume rotation**, or **Pick random now**.
- **Maintenance tab:** progress while the app works, plus these actions (all in the browser, no commands needed):

| To do this | Press |
|---|---|
| New covers for every list now | **Get new covers** |
| Pick up changes to your lists | **Re-read lists** |
| Fetch missing backdrops now, or stop | **Fetch what's waiting now** / **Stop the current run** |
| Look for better backdrops, rebuild thumbnails, or start over | **Re-check** / **Rebuild** / **Purge and re-download** |
| Delete anything not in a list (after unticking lists) | **Remove them** |
| Free cover-cache space | **Purge cache** |

Hand-picked images are kept by all of these unless you say otherwise.

## AIOMetadata and caching

Covers only rotate if nothing caches the image.

1. Use AIOMetadata's **poster proxy** settings.
2. Add your covers address (for example `covers.yourdomain.com`) to AIOMetadata's **image cache** as an exception.
3. Consider a cache time of 12 or 24 hours. AIOMetadata redirects image requests, and browsers may keep that
   redirect for up to 24 hours, so a new cover can take a while to appear.
4. In any Jellyfin app that lets you turn off its artwork cache, turn it off. `CACHE_SECONDS: 0` makes apps
   check for a new image every time.
5. If AIOMetadata is an addon in AIOStreams, you may also want to stop AIOStreams caching catalogues for addons.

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

I built this for myself, running on a private network, so there are no security controls baked in. It's designed for a single user. The cover, backdrop and thumbnail images are public, and anything that changes something needs the `ADMIN_TOKEN`. Your AIOMetadata password is stored in plain text in the data volume.
</details>

<details>
<summary><strong>What support is offered?</strong></summary>

None, I built it for personal use. Use it, fork it, do what you like. I won't be accepting PRs. If you fork it and improve it, let me know, as I may start using your version instead. 😄
</details>

## More detail

The [advanced reference](docs/advanced.md) covers MDBList lists, every setting in full, the endpoints, how the
best image is chosen, thumbnails, forcing a refresh by URL, running behind a reverse proxy, and publishing your own fork.

## Credits

Data from MDBList, TMDB, TVDB and fanart.tv. This product uses the TMDB API but is not endorsed or certified
by TMDB.
