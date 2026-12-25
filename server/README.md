# Desk companion server

A small Docker service that gathers everything the desk screen shows and hands it over in
one request: today's calendar agenda, photos from a Google Drive folder, news headlines,
weather, sunrise and sunset, and the moon phase.

The screen (ESP32 or a browser) stays simple: it fetches `/api/dashboard` once a minute and
`/api/photo/next` whenever it wants a new picture.

## Run it

```bash
cp config/config.example.yaml config/config.yaml   # then set your timezone and location
docker compose up -d --build
```

Open <http://localhost:8080/setup>. Weather and news work immediately. The setup page has
three steps for the rest. No Google Cloud project is needed.

The container runs as user id 1000 and writes to `./data`. On Linux, if `./data` is owned
by a different user, run `sudo chown -R 1000:1000 data`.

## Running it on the Home Assistant box

The server lives on the Home Assistant machine (192.168.1.5), as a plain Docker container
named `desk-companion` beside Home Assistant's own, so it is up whenever that box is. Its
config and data are in `/share/desk-companion` there. It is not a Home Assistant add-on, so it
does not appear in the Add-ons list; it restarts by itself after a reboot.

```bash
./deploy.sh
```

builds the current code on this machine for the box's processor, sends the image over ssh
and swaps the container. The box's data and config are never copied over or touched, and the
image that was running is kept: `./deploy.sh braden@192.168.1.5 rollback` goes back to it.
It needs key-based ssh to the box (the SSH add-on's login, with `sudo`).

Do not also run a copy against the same data elsewhere. `docker compose up` on a laptop is for
development with its own `data/` folder.

## 1. Calendar: a private iCal link

In Google Calendar open **Settings**, choose the calendar under **Settings for my
calendars**, go to **Integrate calendar** and copy the **Secret address in iCal format**.
Paste it into step 1 of the setup page. You can add several calendars.

There is no sign-in and nothing expires. Anyone who has the link can read that calendar,
so the server stores it in `data/settings.json`, never logs it, and shows only a masked
form on the setup page. Google lets you reset the link in the same settings screen.

## 2. Google Drive: sign in once

Click **Sign in with Google** in step 2. A Google tab opens; sign in there (including
two-step verification) and approve. Google names the app **rclone**: that is the
open-source tool this server uses to read Drive, and it comes with its own registered
Google app. Access is **read-only Drive**, stored in `data/rclone/rclone.conf`, and you can
revoke it at <https://myaccount.google.com/permissions>.

Google finishes by sending the browser to `http://127.0.0.1:53682/`. What happens next
depends on where your browser is:

- **Browser on the same machine as Docker:** it completes by itself, because
  `docker-compose.yml` publishes that port on the local machine.
- **Server is another machine:** the Google tab ends on "This site can't be reached".
  That is expected. Copy the whole address from the address bar and paste it into the box
  on the setup page.
- **Or use an SSH tunnel** to make the remote case automatic:
  `ssh -L 8080:localhost:8080 -L 53682:localhost:53682 you@server`, then open
  <http://localhost:8080/setup>.

## 3. Photos: a folder of any size

Paste a Drive folder link in step 3 (or the My Drive link for everything). Subfolders are
included, and each subfolder's name becomes the photo caption.

The folder is **not mirrored**. The server reads only the list of file names, then keeps a
small rotating pool on disk:

- `photos.pool_size` (default 300) photos are downloaded, shrunk to screen size, and the
  originals are discarded. That is roughly 100 MB however large the Drive folder is.
- `photos.daily_swap` (default 30) of them are replaced with new random picks each day.
- The list of names is re-read every `photos.index_hours` (default 12).

A local folder can be used as well or instead: mount it in `docker-compose.yml` and set
`photos.local_dir`. Local folders are shown in full.

## 4. Google Tasks: your own small Google app

Open tasks get their own screen on the display (swipe once from the dashboard; it scrolls
when the list is long) and a Tasks
widget on the start page. Google offers no secret link for tasks, so this is a sign-in, and
Google requires app credentials of your own for it. Step 4 on the setup page walks through
it: create a project at console.cloud.google.com, enable the **Google Tasks API**, set up the
consent screen as **External** and **publish** it (left on "Testing", Google ends the sign-in
every seven days), then create a **Desktop app** client and paste its ID and secret.

- More than one Google account can be connected (say Home and Work), each under a short
  name. With several, the name is shown above that account's tasks. Each account must be a
  test user of your Google app unless the app is published, and a work account also needs its
  administrator to allow outside apps.
- Tasks are listed soonest due date first; tasks with no date follow in Google's own order.
- Access is **read-only**: the server cannot change or complete a task.
- The client ID, secret and token are kept in `data/google_tasks.json`, readable only by the
  server's user. Keep that file out of backups you share.
- As with Drive, the sign-in finishes by itself when the browser is on the server's own
  machine. From another machine the Google tab ends on "This site can't be reached" at
  `http://127.0.0.1:8080/google/callback?...`; paste that address into the box on the setup page.
- `tasks.refresh_minutes` (default 5) and `tasks.display_max` (default 40) are in `config.yaml`.

## A board for the whole family

The board can show less than the start page and the `/display` page do, which always show
everything:

- **Its own calendars.** With more than one calendar linked, the setup page lists them by name
  with a tick each; only ticked calendars appear on the board (kept as `board_calendars` in
  `data/settings.json`).
- **Fewer screens.** Under **Desk display…**, "Screens on the board" switches Tasks, Markets,
  Photo or Aquarium off for the board.

## 5. Home Assistant: a House screen

The display can show a **House** screen: lights, switches, thermostats and speakers from Home
Assistant as large touch tiles, a section at a time.

1. In Home Assistant, select your name at the bottom left, then **Security**, and under
   **Long-lived access tokens** choose **Create token**.
2. On the setup page, under **5. Home Assistant**, enter the address you open Home Assistant at
   (for example `http://192.168.1.5:8123`) and paste the token.
3. Name the sections in the order you want them ("Outside Lights, Lamps, Heating, Pool,
   Sonos"), save, then choose a section for each device you want shown.
4. On the start page, under Customize, **Desk display…** sets what the display is: **Desk**,
   **House** (only the House screen), **Desk and house** (swipe between them), or **Desk, with
   house controls on a triple tap**: three quick taps anywhere open the controls, and three
   quick taps on an empty part of them go back to the screen you were on.

What a tile does: a switch or light turns on and off with a tap; a dimmable light also has a
brightness bar; a thermostat has − and + for its target; a speaker has play/pause and a volume
bar; a scene, script or button runs with a tap.

- The display never talks to Home Assistant. It asks this server (`/api/house`, and
  `/api/house/act` for a tap), and the token stays in `data/home_assistant.json` here.
- Only devices placed in a section can be seen or controlled through this server.
- Locks, garage doors, covers and alarms cannot be added. This server has no sign-in, so it
  is not given a way to open the house.
- The House screen is on the board only for now, not on the `/display` web page.

## Extras

All of these are configured in `config/config.yaml`; the example file documents each one.

- **Air quality.** The US air quality index for your location appears beside the weather,
  coloured by category. No setup.
- **Night mode.** Between `night.start` and `night.end` the screen shows a dim, plain
  clock. Touching it brings the dashboard back for 10 minutes.
- **Ski areas.** When any mountain under `ski.resorts` has had `ski.min_new` or more of new
  snow in the last 48 hours, a small snow report appears beside the news: the 48-hour
  total, what is expected by tomorrow, and the temperature. With no fresh snow it is not
  shown at all. The figures are a weather-model estimate at the coordinates and elevation
  you give, not the resort's own report, and there is no lift status.
- **Sports.** In a week a team under `sports.teams` plays, a small card beside the clock
  shows the next game ("IU @ WASH", "Sat 1:30 pm"), then the live score and game clock,
  then the final. Up to three show at once; more than that rotate. A live score is
  refreshed every minute. Scores come from ESPN's public feeds, which are unofficial and
  could change without notice.
- **Markets.** Symbols under `stocks.symbols` appear on a markets page: price, change on the
  day, and the day's shape against yesterday's close. Up to six are shown. Quotes come from
  Yahoo Finance's public feed, which is unofficial and can be delayed, so treat it as a
  glance and not as something to trade on.
- **Clock colour.** `display.clock_color` is `sun` by default, which shifts the clock from
  peach at sunrise through amber at sunset to blue-white at night. Set it to `white` for a
  plain clock, or to any `"#rrggbb"`.
- **Leave-by times.** With `travel.enabled: true`, a meeting whose location is a street
  address gets a line such as "Leave by 12:06 pm · 19 min drive", worked out from your
  `location`. It turns amber when it is nearly time and red when you should already have
  left. Read the privacy note below before enabling it.

**Travel time and privacy.** Enabling it sends the location text of those meetings to
OpenStreetMap's public address lookup and routing services. Only locations that look like
street addresses are sent (never meeting links or room names), each is looked up once and
cached in `data/travel_cache.json`, and places more than `travel.max_miles` away are
ignored. Those services have no live traffic, so `travel.padding_percent` is added to
every drive and `travel.buffer_minutes` on top.

## What the screen reads

| Address | Returns |
|---|---|
| `GET /api/dashboard` | Time, agenda, weather, moon, news as one JSON document |
| `GET /api/photo/next?w=1024&h=600` | The next photo as a baseline JPEG at exactly that size |
| `GET /api/photo/{id}?w=&h=` | A specific photo |
| `GET /api/photos` | Photo ids and captions |
| `GET /api/status` | Whether each source is healthy and when it last updated |
| `GET /` | The start page (see below) |
| `GET /setup` | The setup page |

Agenda events carry a `status` the screen can style directly: `past`, `now` (in
progress), `soon` (starts within `agenda.soon_minutes`) or `upcoming`. Photo responses
include the caption in the `X-Photo-Caption` header (the subfolder name and, when the
photo records it, the month it was taken).

## Notes

- **If a source fails**, the last good data keeps being served and `/api/status` says why.
- **The setup page has no login.** Anyone on your network can open it, so do not expose
  port 8080 to the internet.
- **Secrets** live in `data/` and `config/`, both ignored by git.
- **HEIC** photos from iPhones are converted automatically.

## Develop

```bash
uv venv .venv && uv pip install --python .venv/bin/python -r requirements.txt pytest httpx
```

```bash
.venv/bin/python -m pytest -q
```

## The start page

`http://<server>:8080/` is a personal start page for a browser: a search box, the desk
screen's panels (agenda, tasks, weather, games, snow, markets, photo), and two kinds of widget of
your own:

- **News feeds**: tabs of RSS feeds. Paste a site or feed address and the server finds the feed.
- **Links**: bookmarks shown with each site's icon.

**Customize** (top right) turns on editing: drag widgets by their handle, pick one, two
(even, or one third and two thirds either way) or three columns, add and remove widgets, and
edit the feeds and links inside them. The page is saved on the server in `data/start.json`,
so every browser on the network sees the same one. Delete that file to go back to the
starting layout.

**What the desk display shows** is set from the same widgets. Editing a widget offers "Show
on the desk display" where the display has a matching tile:

- A **news feeds** widget with it ticked supplies the display's news tile. Headlines are taken
  from its feeds in turn, so one busy feed does not crowd out the rest.
- **Agenda**, **Games** and **Snow** can be unticked to keep them on the start page only.

**Changing screens by itself.** Under Customize, **Desk display…** sets which of the display's
screens (Home, Tasks, Markets, Photo, Aquarium, and House when it is on) it moves through and how long each stays up,
from 15 seconds to 30 minutes, or not at all. A touch holds the display on the current screen
for at least a minute. Unticked screens can still be reached by swiping, and with a single
screen ticked the display returns to it. The choice is kept in `data/settings.json`.

## The display as a web page

`http://<server>:8080/display` is the desk display itself in a browser, for a phone or tablet
left on a stand: the Home, Tasks, Markets and Photo screens, swipes to change screen, the
night clock, and the same "Desk display…" setting for changing screens by itself.

- **It fits itself to the screen.** The layout is worked out from the window's size and shape
  and re-arranges on the spot: three columns on a phone on its side, two on a tablet or
  monitor, one when held upright. Nothing is set per device.
- **Full screen.** On a touch device the first touch takes the page full screen. A kiosk
  browser (Fully Kiosk Browser, say) does the same and also starts the page at power-on.
- **Staying awake.** A page can only ask the browser to keep the screen on from a secure
  (https) address, which this server does not have. Use the kiosk browser's setting, or
  Android's "Stay awake" while charging (Developer options).
- **Burn-in.** Everything shifts by a few pixels every couple of minutes, and the night clock
  drifts further, so an always-on OLED screen is not left with a ghost image.
- Screens with nothing to show (no tasks connected, no symbols, no photos) are left out.
  The aquarium exists only on the ESP32. `?night=1` on the address shows the night clock at
  any hour.

Site icons are fetched once by the server and kept in `data/icons`. Feeds are read by the
server, only for feeds saved on the page, and only from public web addresses.

It is a React app in `web/`, built when the Docker image is built; the running image has no
Node in it. To work on it with live reload: `cd web && npm install && npm run dev`, with the
server running on port 8080.
