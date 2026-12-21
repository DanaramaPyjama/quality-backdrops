# Quality Backdrops

> **This is a personal project, hosted at home. Feel free to use it under the licence, but please do not charge for it. No security has been baked in due to where I use it. No support is given. Use it at your own risk.**

**Running it with Docker, every setting, endpoints and the technical detail are in the [advanced reference](docs/advanced.md).**

<details>
<summary><strong>Changelog</strong></summary>

**21 December 2026**
- **Landscape art address and Debug mode:** a new `/landscape-art/...` address gives the same small picture as
  `/landscape-thumbs/...`, so AIOMetadata's Landscape and Episode Thumbnail fields can have different addresses. A
  Debug mode toggle writes each address's name across its images, to confirm which one an app is using.

**17 December 2026**
- **Backdrop style and image language:** choose textless pictures (as before) or pictures with the title on them, in up to
  three languages with English as the last fallback. Logos switch off automatically in the with-text style.
- **Favorites:** a fourth built-in row, the titles marked as favourites on your server, so a watchlist of favourites gets
  its own list, keys and covers.
- **Choose the logo corner:** one setting for every logo: top-right (default), top-left, bottom-right or bottom-left.
  Changing it rebuilds covers and thumbnails that carry a logo.
- **Logos always top-right:** the logo on the full-size collection cover now sits in the top-right corner too, like thumbnails.
  Covers and thumbnails that have a logo are rebuilt automatically.
- **Continue Watching:** a third built-in row next to Next Up and Upcoming. The three are listed first in the Titles tab's
  list filter. (Continue Watching only appears if your server provides it.)
- **Docs:** added how to clear AIOMetadata's cached image addresses after changing its URL patterns (in the advanced reference).
- **Bigger thumbnail logos, top-right:** on thumbnails the logo is larger and sits in the top-right corner, and the empty
  space around logos is now trimmed so small-looking logos (for example Sword Art Online) show at a proper size.
  Existing thumbnails with a logo are rebuilt automatically.
- **Logos on thumbnails:** an option to put the title's logo on collection thumbnails and title thumbnails (never on title backgrounds).
- **Profiles:** connect more than one AIOMetadata address (its own login, lists and keys). Everything else is shared.
- **JSON import and export:** choose an AIOMetadata collections export and the app fills in every cover and hero address, ready to import back.
- **Collection thumbnails:** every collection cover now has a thumbnail made from the same pick, so the two always change together.
- **Optional title logo** on the full-size collection cover and on thumbnails, in the corner you choose.
- **Keys:** *Reset keys to suggested* (a list keeps its cover when its key changes) and *Remove lists that are no longer in AIOMetadata*.
- **Hero URL / Cover URL buttons** on every list in Settings.
- **New addresses** (the old ones no longer work): `/collection-hero/<key>.jpg`, `/collection-covers/<key>.jpg`, `/background/...`, `/landscape-thumbs/...`. The title patterns now include the IMDb and TVDB ids.
- Tabs renamed to **Titles** and **Collections**.

**Earlier in December 2026**
- Renamed to **Quality Backdrops**. Settings tab: connect to AIOMetadata, tick lists, choose image quality, copyable addresses.
- Collections only use the lists you ticked inside them, and a progress panel shows what the app is doing.
- Remove everything that isn't in a list any more; Stop button for the running fetch.
- Images can be loaded by other web apps (CORS), and the grid retries images that fail to load.
- Sortable image comparison, with a Copy URL button per title.
- The Docker image is rebuilt weekly so security fixes arrive without a code change.
</details>

Built for [AIOMetadata](https://github.com/cedya77/aiometadata) and the Jellyfin server it provides. It does two jobs for the
lists and collections AIOMetadata gives your Jellyfin apps:

1. **The best-quality backdrop for every title in your lists.** Use it as AIOMetadata's artwork override and
   your Jellyfin apps show the highest-quality background available on the home screen and on each title's
   details page. It also makes a small thumbnail for browse rows, so those don't download 4K images.
2. **A rotating cover for each collection.** The image behind a collection's permanent address switches to a
   random title from the lists inside it every 48 hours, and each cover comes with a matching thumbnail.

**In your app.** Here it is in a Jellyfin web app. On the home screen the large background and the Continue watching
and Upcoming thumbnails come from Quality Backdrops (no episode spoilers):

![Home screen of a Jellyfin web app: a full-size backdrop, then Continue watching and Upcoming rows using our thumbnails](docs/app-home.jpg)

And inside a collection, the collection's backdrop and each list's cover (which rotate) sit above the title thumbnails:

![A collection page: the collection backdrop, rotating list covers, and a Watchlist row of title thumbnails](docs/app-collections.jpg)

**The covers are designed only to work for AIOMetadata collections.** Using them anywhere else (Plex, Emby,
Kometa and so on) isn't something I've tested or support.

**Artwork caching:** covers only rotate if nothing caches the image. AIOMetadata's artwork cache needs an exception
for the covers address, and apps that let you switch off their artwork cache should have it off. See
[AIOMetadata and caching](#aiometadata-and-caching).

![The Titles tab: every backdrop with its thumbnail shown as a purple inset](docs/browse.jpg)

## How it works

- **Movies** use TMDB backdrops, with TVDB and fanart.tv artwork compared where available. **TV shows and anime**
  use TVDB backgrounds, compared with TMDB and fanart.tv.
- For each title the app picks the highest-resolution, least-compressed textless image. You can cap the
  resolution, and you can always choose a different image by hand.
- Backdrops are fetched in the background and kept, so your apps get a fast answer. Titles are re-checked
  now and then in case better art has appeared.
- Collection covers pick a random title from the lists inside the collection, cycle through every title before
  repeating, and never repeat back to back. Each list changes on its own schedule.
- Everything is managed from one page in your browser, `/browse`. There's nothing to edit in files.

## Using the page

Open `/browse` and sign in with your `ADMIN_TOKEN`. There are four tabs.

### Settings

Set this up first, working from the top down.

**Profile.** A profile is one AIOMetadata UUID with its own login and its own lists. JF Users under this same UUID will be handled here too. Most people only need the default one. Add another to use a second AIOMetadata configuration, for example one for each person at home. Each profile has its own lists and keys, but they share the backdrop library and the image settings. You can rename a profile or delete it (deleting removes its lists and covers, not the backdrops).

**AIOMetadata (Jellyfin).** In AIOMetadata use the **Jellyfin** button to get the server address, username and
client password, paste them here and press **Connect and save**. The password is stored in plain text and never
shown again.

**Image quality.**
- **Titles: largest backdrop width** and **Collections: largest cover width**. Pick 4K, 1440p, 1080p, 720p or no
  limit. Changes apply to images fetched from now on; the buttons below the settings update what's already stored.
- **Backdrop style:** **Textless** (the default) picks clean pictures with no title on them. **With text** picks
  pictures that have the title on them, in your language, and switches the logo options off (a logo on top of a title
  card would say the title twice). Changing it picks again for every title in the background; pictures you chose by
  hand stay as they are.
- **Image language:** up to three languages, best first, for example French, then German. A title uses the first
  language it has an image in, then English, then a textless picture. The same order decides which logo is used.
  Regions (such as Canadian and European French) can't be told apart, because the image sources only label the
  language.
- **Title thumbnails:** either a different picture from the backdrop (so a title looks different in a row and on
  its page), or the same picture made smaller.
- **Logos:** optionally put the title's logo on the full-size collection cover, and/or on thumbnails (both collection
  thumbnails and title thumbnails). Pick the corner it goes in: top-right (the default, so it doesn't clash with the
  badge some apps draw top-left), top-left, bottom-right or bottom-left. One corner setting applies to every logo.
  Titles without a logo get the plain picture, and title backgrounds never get a logo. Turning the thumbnail option on or off rebuilds the thumbnails you already
  have, keeping the same pictures (and any you picked by hand).

**Lists.** Press **Load lists** to read your collections and lists from AIOMetadata.
- Tick the lists you want. Tick a collection too and its cover is picked from the lists you ticked inside it.
  Four built-in rows are offered as well, at the top of the table: **Continue Watching**, **Next Up**, **Upcoming**
  (the home-screen rows) and **Favorites** (the titles you've marked as favourites, which works as a watchlist). In
  the Titles tab's list filter they are listed first, in that order.
- Each list has a **key**, which is the permanent part of its address. It's suggested for you; change it only if
  you want to keep an address you already use. **Reset key** (or **Reset keys to suggested**) puts keys back to
  the suggested ones.
- **Hero URL** and **Cover URL** on each row copy that list's two addresses.
- **Remove N no longer in AIOMetadata** clears out lists that have gone from AIOMetadata (it asks you to click twice).
- Press **Save lists** to apply your changes. A list whose key you change keeps its current cover, but its old
  address stops working.

![Settings: the Lists table with tick boxes, keys, Reset key and Hero/Cover URL buttons](docs/settings-lists.png)

**Import an AIOMetadata export.** The quickest way to set up your collections. In AIOMetadata, export your
collections, then choose that file here. The app finds each folder on your server and writes its cover and hero
addresses into the file. You see a table of what matched, then:
- **Download updated JSON** gives you the file to import back into AIOMetadata.
- **Tick the matched lists** turns those lists on in this app.
- Choose whether to replace every address or only fill in empty ones.

**URL patterns.** Copyable patterns to paste into AIOMetadata:
- **Title background** goes in AIOMetadata's **Background URL Pattern**, for backdrops.
- **Landscape art** goes in its **Landscape URL Pattern**, and **Episode thumbnail** in its **Episode Thumbnail URL
  Pattern**. Both give the same small picture for browse rows, on two different addresses (`/landscape-art/` and
  `/landscape-thumbs/`), so each AIOMetadata field can have its own and you can tell them apart.
- Tick **Debug mode** (Settings → Troubleshooting) to write each address's name diagonally across its images, so you can
  see for certain which AIOMetadata field uses which address. Nothing is saved, and it's off normally.
- **Collection hero (full size)** is each collection's backdrop, and **Collection cover (thumbnail)** is its cover.

### Titles

Every title in your lists, with its backdrop and thumbnail. Filter by title, type, resolution, source or list.
Click a title to compare every image from TMDB, TVDB and fanart.tv. Sort them by resolution, file size, source or
what's in use. **Use as backdrop** or **Use as thumbnail** pins your choice, so it's never replaced
automatically. **Copy URL** gives that title's exact address.

![Comparing every image for a title: the backdrop in use (green), the thumbnail in use (purple), and the other candidates](docs/titles-candidates.jpg)

### Collections

Every list and collection with its current cover, the title it came from, and when it changes next. Open one to
pick a specific cover by choosing a title and an image, **Keep this cover** so it stops rotating, **Resume
rotation**, or **Pick random now**. When a cover is a title you chose, you can **Use as thumbnail** on a different
image of that same title (it lasts until the cover changes), or go back to **Thumbnail: same as cover**. If you
have more than one profile, each list shows which profile it belongs to.

### Maintenance

Shows what the app is doing now (fetching backdrops, building thumbnails, reading lists), with progress and an
estimate. Everything below happens in the browser:

| To do this | Press |
|---|---|
| New covers for every list now | **Get new covers** |
| Pick up changes to your lists | **Re-read lists** |
| Fetch missing backdrops now, or stop | **Fetch what's waiting now** / **Stop the current run** |
| Look for better backdrops, rebuild thumbnails, or start over | **Re-check** / **Rebuild** / **Purge and re-download** |
| Delete anything not in a list (after unticking lists) | **Remove them** |
| Free cover-cache space | **Purge cache** |

Images you picked by hand are kept by all of these unless you say otherwise.

![Maintenance: cover cache, backdrops and thumbnails, live progress, and the maintenance actions](docs/maintenance.png)

## AIOMetadata and caching

Covers only rotate if nothing caches the image.

1. Use AIOMetadata's **poster proxy** settings.
2. Add your covers address (for example `covers.yourdomain.com`) to AIOMetadata's **image cache** as an exception.
3. Consider a cache time of 12 or 24 hours. AIOMetadata redirects image requests, and browsers may keep that
   redirect for up to 24 hours, so a new cover can take a while to appear.
4. In any Jellyfin app that lets you turn off its artwork cache, turn it off.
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

I built this for myself, running on a private network, so there are no security controls baked in. It's designed for a single user. The cover, backdrop and thumbnail images are public, and anything that changes something needs the `ADMIN_TOKEN`. Your AIOMetadata passwords are stored in plain text in the data volume.
</details>

<details>
<summary><strong>What support is offered?</strong></summary>

None, I built it for personal use. Use it, fork it, do what you like. I won't be accepting PRs. If you fork it and improve it, let me know, as I may start using your version instead. 😄
</details>

## Credits

Data from MDBList, TMDB, TVDB and fanart.tv. This product uses the TMDB API but is not endorsed or certified
by TMDB.
