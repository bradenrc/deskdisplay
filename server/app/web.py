"""Setup page: add a calendar link, connect Google Drive, Google Tasks and Home Assistant,
pick a photo folder."""

from __future__ import annotations

from html import escape
from urllib.parse import quote, urlparse

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from . import gtasks, hass, ical
from .photos import parse_folder_id
from .rclone import AUTH_PORT, RcloneError

STYLE = """
:root{--bg:#f6f5f1;--card:#fff;--text:#1f1e1c;--muted:#6b6a65;--line:#dddbd3;--accent:#185fa5;
--ok:#0f6e56;--okbg:#e1f5ee;--bad:#a32d2d;--badbg:#fcebeb;--warn:#854f0b;--warnbg:#faeeda}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--card:#222220;--text:#f1efe8;--muted:#a3a199;
--line:#3a3936;--accent:#85b7eb;--ok:#5dcaa5;--okbg:#04342c;--bad:#f09595;--badbg:#501313;
--warn:#fac775;--warnbg:#412402}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);
font:16px/1.55 system-ui,-apple-system,Segoe UI,sans-serif}
main{max-width:720px;margin:0 auto;padding:24px 16px 64px}
h1{font-size:24px;margin:8px 0 4px}h2{font-size:17px;margin:0 0 8px}
p{margin:8px 0}.muted{color:var(--muted);font-size:14px}
section{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px;margin:16px 0}
.pill{display:inline-block;font-size:13px;padding:2px 10px;border-radius:999px;margin-left:8px;vertical-align:2px}
.ok{background:var(--okbg);color:var(--ok)}.bad{background:var(--badbg);color:var(--bad)}
.warn{background:var(--warnbg);color:var(--warn)}
.note{border-radius:8px;padding:10px 12px;margin:12px 0;font-size:14px}
input[type=text],textarea{width:100%;padding:9px 10px;border:1px solid var(--line);border-radius:8px;
background:var(--bg);color:var(--text);font:14px ui-monospace,Menlo,monospace}
textarea{min-height:80px}form{margin:0}form.inline{display:inline}
button{display:inline-block;margin:10px 8px 0 0;padding:9px 16px;border-radius:8px;border:1px solid var(--line);
background:var(--card);color:var(--text);font:inherit;cursor:pointer}
button.primary{background:var(--accent);border-color:var(--accent);color:var(--card)}
code{font:13px ui-monospace,Menlo,monospace;background:var(--bg);padding:1px 5px;border-radius:4px;word-break:break-all}
table{width:100%;border-collapse:collapse;font-size:14px}
td{padding:6px 4px;border-top:1px solid var(--line);vertical-align:top}ol{padding-left:20px;margin:8px 0}
details{margin-top:10px}summary{cursor:pointer;color:var(--accent)}
"""

# While a sign-in is in progress, reload once Drive reports connected.
POLL = (
    "<script>setInterval(async()=>{try{const r=await fetch('/api/status');"
    "if((await r.json()).drive_connected)location.replace('/setup?msg='+"
    "encodeURIComponent('Google Drive connected.'))}catch(e){}},3000)</script>"
)


def _tasks_section(core) -> str:
    account = core.tasks
    names = account.accounts()
    signing_in = account.signing_in()
    pill = f"{len(names)} accounts connected" if len(names) > 1 else "Connected"
    parts = [
        f"<section><h2>4. Google Tasks {_pill(bool(names), pill, 'Not connected')}</h2>"
    ]
    if not account.configured():
        parts.append(
            "<p>Google has no secret link for tasks the way it does for a calendar, so this "
            "needs a sign-in, and Google requires a small free &ldquo;app&rdquo; of your own for "
            "that. It takes about five minutes, once:</p><ol>"
            "<li>Open <a href='https://console.cloud.google.com/projectcreate' target=_blank "
            "rel=noopener>console.cloud.google.com</a> and create a project (any name).</li>"
            "<li>Under <b>APIs &amp; Services &rarr; Library</b>, find <b>Google Tasks API</b> and "
            "choose <b>Enable</b>.</li>"
            "<li>Under <b>Google Auth Platform</b>, choose <b>Get started</b>: any app name, your "
            "own email, audience <b>External</b>.</li>"
            "<li>Under <b>Audience</b>, add each Google account you will sign in with as a "
            "<b>test user</b>. While the app is on &ldquo;Testing&rdquo; Google ends each sign-in "
            "after seven days; <b>Publish app</b> lifts that, once the Branding page is filled in.</li>"
            "<li>Under <b>Clients</b>, choose <b>Create client</b>, type <b>Desktop app</b>, and "
            "copy the client ID and client secret into the boxes below.</li></ol>"
            "<form method=post action='/tasks/client' autocomplete=off>"
            "<input type=text name=client_id required placeholder='Client ID (ends with "
            ".apps.googleusercontent.com)'>"
            "<p style='margin:8px 0 0'><input type=password name=client_secret required "
            "placeholder='Client secret' style='width:100%;padding:9px 10px;border:1px solid "
            "var(--line);border-radius:8px;background:var(--bg);color:var(--text)'></p>"
            "<button class=primary>Save</button></form></section>"
        )
        return "".join(parts)

    if names:
        parts.append(
            "<p>Read-only access to your task lists, shown on the display's Tasks screen and in "
            "the Tasks widget on the start page. This server cannot change or complete a task. "
            "You can revoke it any time at <a href='https://myaccount.google.com/permissions' "
            "target=_blank rel=noopener>myaccount.google.com/permissions</a>.</p><table>"
        )
        for name in names:
            parts.append(
                f"<tr><td><b>{escape(name)}</b></td><td style='text-align:right'>"
                "<form class=inline method=post action='/tasks/disconnect'>"
                f"<input type=hidden name=name value='{escape(name, quote=True)}'>"
                "<button style='margin:0'>Disconnect</button></form></td></tr>"
            )
        parts.append("</table>")
    if signing_in:
        poll = (
            "<script>setInterval(async()=>{try{const r=await fetch('/api/status');"
            f"if((await r.json()).tasks_accounts!=={len(names)})location.replace('/setup?msg='+"
            "encodeURIComponent('Google Tasks connected.'))}catch(e){}},3000)</script>"
        )
        parts.append(
            "<div class='note warn'>Waiting for you to finish signing in on the Google tab. "
            "This page updates by itself when it is done.</div>"
            "<p><b>If the Google tab ended on &ldquo;This site can&rsquo;t be reached&rdquo;</b> "
            "at an address starting with <code>http://127.0.0.1</code>, that is expected when "
            "this server is another machine. Copy that whole address from the address bar and "
            "paste it here:</p>"
            "<form method=post action='/tasks/paste'><input type=text name=url required "
            "placeholder='http://127.0.0.1:8080/google/callback?state=...&code=...'>"
            "<button class=primary>Finish sign-in</button></form>" + poll
        )
    if names:
        parts.append(
            "<p><b>Add another account</b>, for example a work one. Give it a short name; with "
            "more than one account, the name is shown above that account's tasks. Signing in "
            "under a name already listed replaces that account.</p>"
        )
    else:
        parts.append(
            "<p>Sign-in opens in a new tab on Google's own page. The access is read-only. "
            "Google will warn that it &ldquo;hasn&rsquo;t verified this app&rdquo; because the "
            "app is your own: choose <b>Advanced</b>, then <b>Go to</b> your app's name.</p>"
        )
    if len(names) < gtasks.MAX_ACCOUNTS:
        parts.append(
            "<form method=post action='/tasks/connect' target=_blank "
            "onsubmit=\"setTimeout(()=>location.replace('/setup'),1500)\">"
            "<input type=text name=name maxlength=24 required style='max-width:260px' "
            f"value='{'' if names else 'Home'}' placeholder='Name, e.g. Work'> "
            f"<button class='{'' if signing_in or names else 'primary'}'>"
            "Sign in with Google</button></form>"
        )
    parts.append(
        "<p class=muted>A work account only connects if it is added as a test user of your "
        "Google app (or the app is published), and if its administrator allows outside apps.</p>"
        "<form class=inline method=post action='/tasks/forget'>"
        "<button>Remove everything, including the app credentials</button></form>"
        f"<p class=muted>Using client ID <code>{escape(account.client_id()[:16])}&hellip;</code></p>"
        "</section>"
    )
    return "".join(parts)


HOUSE_KINDS = (
    ("Lights and switches", hass.TOGGLES),
    ("Heating and cooling", ("climate", "water_heater")),
    ("Speakers and players", ("media_player",)),
    ("Scenes, scripts and buttons", hass.RUNS),
)


def _house_section(core) -> str:
    link = core.house
    parts = [
        f"<section id=house><h2>5. Home Assistant {_pill(link.connected(), 'Connected', 'Not connected')}</h2>"
    ]
    if not link.connected():
        parts.append(
            "<p>Lets the display show a <b>House</b> screen with lights, thermostats and speakers "
            "you choose, and control them by touch.</p><ol>"
            "<li>In Home Assistant, select your name at the bottom left, then <b>Security</b>.</li>"
            "<li>Under <b>Long-lived access tokens</b>, choose <b>Create token</b> (any name) and "
            "copy it.</li><li>Paste it here with the address you open Home Assistant at.</li></ol>"
            "<form method=post action='/house/connect'>"
            "<input type=text name=url id=house_url required placeholder='http://homeassistant.local:8123'>"
            "<p></p><input type=password name=token required autocomplete=off placeholder='Access token' "
            "style='width:100%;padding:9px 10px;border:1px solid var(--line);border-radius:8px;"
            "background:var(--bg);color:var(--text)'>"
            "<button class=primary>Connect</button></form>"
            "<script>house_url.value='http://'+location.hostname+':8123'</script>"
            "<p class=muted>The token is kept on this server only and is never sent to the display. "
            "Locks, garage doors and alarms cannot be added: this server has no sign-in, so it "
            "is not given a way to open the house.</p></section>"
        )
        return "".join(parts)

    parts.append(f"<p>Connected to <code>{escape(link.url())}</code>.</p>")
    try:
        devices = link.available()
    except hass.HouseError as exc:
        devices = []
        parts.append(f"<div class='note bad'>{escape(str(exc))}</div>")
    sections = link.sections()
    where = {e: n for n, s in enumerate(sections) for e in s["entities"]}
    titles = ", ".join(s["title"] for s in sections)
    parts.append(
        "<form method=post action='/house/sections'>"
        "<p><b>Sections</b>, in the order they appear on the display, separated by commas "
        f"(up to {hass.MAX_SECTIONS}):</p><input type=text name=titles value='{escape(titles, quote=True)}' "
        "placeholder='Outside Lights, Lamps, Heating, Pool, Sonos'>"
    )
    if not sections:
        parts.append(
            "<p class=muted>Save the section names first; then choose a section for each device.</p>"
        )
    elif devices:
        parts.append(
            f"<p>Choose a section for each device you want on the display (up to {hass.MAX_TILES} "
            "in a section). A section with no devices is not shown.</p>"
        )
        options = [(-1, "Not shown")] + [
            (n, s["title"]) for n, s in enumerate(sections)
        ]
        for heading, domains in HOUSE_KINDS:
            rows = [d for d in devices if d["id"].split(".")[0] in domains]
            if not rows:
                continue
            used = sum(1 for d in rows if d["id"] in where)
            parts.append(
                f"<details {'open' if used or len(rows) < 12 else ''}><summary>{heading} "
                f"({used} of {len(rows)} shown)</summary><table>"
            )
            for device in rows:
                at = where.get(device["id"], -1)
                picks = "".join(
                    f"<option value={n}{' selected' if n == at else ''}>{escape(title)}</option>"
                    for n, title in options
                )
                parts.append(
                    f"<tr><td>{escape(device['name'])}<br><span class=muted>{escape(device['id'])}"
                    f"</span></td><td style='width:40%'><select name='at:{escape(device['id'], quote=True)}'>"
                    f"{picks}</select></td></tr>"
                )
            parts.append("</table></details>")
    # devices that are chosen but could not be listed keep their place
    listed = {d["id"] for d in devices}
    for entity, at in where.items():
        if entity not in listed:
            parts.append(
                f"<input type=hidden name='at:{escape(entity, quote=True)}' value={at}>"
            )
    parts.append(
        "<button class=primary>Save</button></form>"
        "<p class=muted>To see the House screen, choose <b>Desk display&hellip;</b> on the start "
        "page and set the display to <b>House</b> or <b>Desk and house</b>.</p>"
        "<form method=post action='/house/disconnect'><button>Disconnect</button></form></section>"
    )
    return "".join(parts)


def _pill(ok: bool, yes: str, no: str) -> str:
    return f'<span class="pill {"ok" if ok else "warn"}">{escape(yes if ok else no)}</span>'


def _age(seconds: int | None) -> str:
    if seconds is None:
        return "never"
    if seconds < 90:
        return "just now"
    if seconds < 5400:
        return f"{seconds // 60} min ago"
    return f"{seconds // 3600} hr ago"


def render(core, msg: str = "", err: str = "") -> str:
    status = core.status()
    parts = [
        "<!doctype html><html lang=en><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>Desk companion setup</title><style>{STYLE}</style><main>"
        "<p class=muted><a href=/>&larr; Dashboard</a></p><h1>Desk companion setup</h1>"
        "<p class=muted>This server feeds the desk screen its calendar, photos, news and weather.</p>"
    ]
    if msg:
        parts.append(f'<div class="note ok">{escape(msg)}</div>')
    if err:
        parts.append(f'<div class="note bad">{escape(err)}</div>')

    # 1. Calendar
    links = core.ical_urls()
    parts.append(
        f"<section><h2>1. Calendar {_pill(bool(links), f'{len(links)} linked', 'Not linked')}</h2>"
    )
    if links:
        parts.append(
            "<p>Linked calendars (the secret part of each link is hidden):</p><p>"
        )
        names = core.calendar_names()
        chosen = core.board_calendars()
        if len(links) > 1:
            parts.append("</p><form method=post action='/setup/calendar/board'><table>")
            for u in links:
                lid = ical.link_id(u)
                ticked = "checked" if not chosen or lid in chosen else ""
                parts.append(
                    f"<tr><td><label><input type=checkbox name=cal value={lid} {ticked}> "
                    f"{escape(names.get(lid) or 'Calendar')}</label><br>"
                    f"<code>{escape(ical.mask(u))}</code></td></tr>"
                )
            parts.append(
                "</table><p class=muted>Ticked calendars appear on the desk board. The start page "
                "and the <code>/display</code> page always show all of them.</p>"
                "<button>Save the board's calendars</button></form><p>"
            )
        else:
            parts.append(
                "<br>".join(f"<code>{escape(ical.mask(u))}</code>" for u in links)
            )
        parts.append("</p>")
    parts.append(
        "<p>In Google Calendar open <b>Settings</b>, choose the calendar under "
        "<b>Settings for my calendars</b>, go to <b>Integrate calendar</b> and copy the "
        "<b>Secret address in iCal format</b>. No sign-in is needed here; treat the link "
        "like a password.</p>"
        "<form method=post action='/setup/calendar'><textarea name=links required "
        "placeholder='https://calendar.google.com/calendar/ical/.../basic.ics (one per line)'>"
        f"</textarea><button class=primary>{'Add link' if links else 'Save link'}</button></form>"
    )
    if links:
        parts.append(
            "<form method=post action='/setup/calendar/clear'>"
            "<button>Remove all calendar links</button></form>"
        )
    parts.append("</section>")

    # 2. Google Drive
    connected = status["drive_connected"]
    signing_in = core.drive.signing_in() and not connected
    parts.append(
        f"<section><h2>2. Google Drive {_pill(connected, 'Connected', 'Not connected')}</h2>"
    )
    if connected:
        parts.append(
            "<p>Read-only access to Google Drive, used only to fetch photos. You can revoke it "
            "any time at <a href='https://myaccount.google.com/permissions' target=_blank "
            "rel=noopener>myaccount.google.com/permissions</a> (it is listed as rclone).</p>"
            "<form method=post action='/drive/disconnect'><button>Disconnect</button></form>"
        )
    else:
        if signing_in:
            parts.append(
                "<div class='note warn'>Waiting for you to finish signing in on the Google tab. "
                "This page updates by itself when it is done.</div>"
                "<p><b>If the Google tab ended on &ldquo;This site can&rsquo;t be reached&rdquo;</b> "
                f"at an address starting with <code>http://127.0.0.1:{AUTH_PORT}/</code>, that is "
                "expected when this server is another machine. Copy that whole address from the "
                "address bar and paste it here:</p>"
                "<form method=post action='/drive/paste'><input type=text name=url required "
                f"placeholder='http://127.0.0.1:{AUTH_PORT}/?state=...&code=...'>"
                "<button class=primary>Finish sign-in</button></form>" + POLL
            )
        else:
            parts.append(
                "<p>Sign-in opens in a new tab on Google's own page, including two-step "
                "verification. This server never sees your password, and the access is "
                "read-only. Google will name the app <b>rclone</b>, the open-source tool this "
                "server uses to read Drive.</p>"
            )
        parts.append(
            "<form method=post action='/drive/connect' target=_blank "
            "onsubmit=\"setTimeout(()=>location.replace('/setup'),1500)\">"
            f"<button class='{'' if signing_in else 'primary'}'>"
            f"{'Start sign-in again' if signing_in else 'Sign in with Google'}</button></form>"
        )
    parts.append("</section>")

    # 3. Photos
    folder = core.drive_folder_id()
    in_folder = status["photos_in_drive_folder"]
    found = f" The folder holds {in_folder:,} photos." if in_folder else ""
    pool = core.cfg["photos"]["pool_size"]
    swap = core.cfg["photos"]["daily_swap"]
    shown = "My Drive (everything)" if folder == "root" else folder
    parts.append(
        f"<section><h2>3. Photos {_pill(status['photos'] > 0, str(status['photos']) + ' ready', 'None yet')}</h2>"
        f"<p>Paste the link to a Google Drive folder. Subfolders are included.{found}</p>"
        f"<p class=muted>Only {pool} photos are kept on this server at a time, shrunk to screen "
        f"size, and {swap} are swapped for new random picks each day. The folder can be as "
        "large as you like.</p>"
        "<form method=post action='/setup/photos'><input type=text name=folder "
        f"value='{escape(shown, quote=True)}' "
        "placeholder='https://drive.google.com/drive/folders/...'>"
        "<button class=primary>Save folder</button></form></section>"
    )

    parts.append(_tasks_section(core))
    parts.append(_house_section(core))

    # Status
    parts.append("<section><h2>Status</h2><table>")
    labels = {
        "agenda": "Calendar",
        "photos": "Photos",
        "weather": "Weather",
        "news": "News",
    }
    for name, title in (
        ("air", "Air quality"),
        ("ski", "Ski areas"),
        ("sports", "Sports"),
        ("stocks", "Markets"),
        ("tasks", "Tasks"),
    ):
        if name in status["sources"]:
            labels[name] = title
    for name, title in labels.items():
        meta = status["sources"].get(name)
        if not meta:
            parts.append(f"<tr><td>{title}</td><td class=muted>Starting…</td></tr>")
            continue
        css = {"ok": "ok", "error": "bad"}.get(meta["state"], "warn")
        label = {
            "ok": "OK",
            "error": "Problem",
            "idle": "Waiting",
            "working": "Working",
        }.get(meta["state"], meta["state"])
        detail = f" · {escape(meta['detail'])}" if meta["detail"] else ""
        parts.append(
            f"<tr><td>{title}</td><td><span class='pill {css}' style='margin:0'>{label}</span>"
            f" <span class=muted>updated {_age(meta['age_seconds'])}{detail}</span></td></tr>"
        )
    parts.append(
        "</table><p class=muted>What the screen reads: <a href='/api/dashboard'>/api/dashboard</a>"
        " · <a href='/api/photo/next?w=1024&h=600'>/api/photo/next</a></p></section></main></html>"
    )
    return "".join(parts)


def _back(msg: str = "", err: str = "") -> RedirectResponse:
    query = f"?msg={quote(msg)}" if msg else f"?err={quote(err)}" if err else ""
    return RedirectResponse(f"/setup{query}", status_code=303)


def _same_site(request: Request) -> None:
    """Refuse form posts that another website tries to send on the user's behalf."""
    origin = request.headers.get("origin")
    if origin and urlparse(origin).netloc != request.url.netloc:
        raise HTTPException(403, "Cross-site request refused")


def register(app: FastAPI, core) -> None:
    @app.get("/setup", response_class=HTMLResponse, include_in_schema=False)
    def setup(msg: str = "", err: str = "") -> str:
        return render(core, msg[:300], err[:300])

    @app.post("/setup/calendar", include_in_schema=False)
    def add_calendar(request: Request, links: str = Form(...)) -> RedirectResponse:
        _same_site(request)
        wanted = [line.strip() for line in links.splitlines() if line.strip()]
        cleaned = [ical.normalize_url(line) for line in wanted]
        if not cleaned or not all(cleaned):
            return _back(
                err="That does not look like a calendar link. It should start with https://"
            )
        merged = list(dict.fromkeys([*core.ical_urls(), *cleaned]))[:20]
        core.settings.set("ical_urls", merged)
        core.runner.trigger("agenda")
        return _back(msg="Calendar link saved. Events appear within a few seconds.")

    @app.post("/setup/calendar/board", include_in_schema=False)
    def board_calendars(
        request: Request, cal: list[str] = Form(default=[])
    ) -> RedirectResponse:
        _same_site(request)
        linked = [ical.link_id(url) for url in core.ical_urls()]
        chosen = [lid for lid in linked if lid in cal]
        if not chosen:
            return _back(err="Tick at least one calendar for the board.")
        # all of them ticked is the same as no choice made
        core.settings.set("board_calendars", [] if chosen == linked else chosen)
        return _back(msg="The board's calendars are saved.")

    @app.post("/setup/calendar/clear", include_in_schema=False)
    def clear_calendar(request: Request) -> RedirectResponse:
        _same_site(request)
        core.settings.set("ical_urls", [])
        core.runner.trigger("agenda")
        return _back(msg="Calendar links removed.")

    @app.post("/drive/connect", include_in_schema=False)
    def drive_connect(request: Request) -> RedirectResponse:
        _same_site(request)
        try:
            return RedirectResponse(core.drive.start_auth(), status_code=303)
        except RcloneError as exc:
            return _back(err=str(exc))

    @app.post("/drive/paste", include_in_schema=False)
    def drive_paste(request: Request, url: str = Form(...)) -> RedirectResponse:
        _same_site(request)
        try:
            core.drive.complete_from_pasted(url)
        except RcloneError as exc:
            return _back(err=str(exc))
        return _back(msg="Google Drive connected.")

    @app.post("/drive/disconnect", include_in_schema=False)
    def drive_disconnect(request: Request) -> RedirectResponse:
        _same_site(request)
        core.drive.disconnect()
        core.runner.trigger("photos")
        return _back(
            msg="Disconnected. Photos already downloaded stay until you clear the folder."
        )

    @app.post("/setup/photos", include_in_schema=False)
    def save_photos(
        request: Request, folder: str = Form(default="")
    ) -> RedirectResponse:
        _same_site(request)
        folder = folder.strip()
        if folder.lower().startswith("my drive"):
            folder = "root"
        folder_id = parse_folder_id(folder)
        if folder and not folder_id:
            return _back(err="That does not look like a Drive folder link.")
        core.settings.set("drive_folder_id", folder_id)
        core.runner.trigger("photos")
        if not folder_id:
            return _back(msg="Photo folder cleared.")
        return _back(
            msg="Photo folder saved. The first photos appear within a few minutes."
        )

    def _tasks_done(action) -> RedirectResponse:
        try:
            action()
        except gtasks.TasksError as exc:
            return _back(err=str(exc))
        core.runner.trigger("tasks")
        return _back(msg="Google Tasks connected. Tasks appear within a few seconds.")

    @app.post("/tasks/client", include_in_schema=False)
    def tasks_client(
        request: Request, client_id: str = Form(...), client_secret: str = Form(...)
    ) -> RedirectResponse:
        _same_site(request)
        try:
            core.tasks.save_client(client_id, client_secret)
        except gtasks.TasksError as exc:
            return _back(err=str(exc))
        return _back(msg="Saved. Now sign in with Google.")

    @app.post("/tasks/connect", include_in_schema=False)
    def tasks_connect(
        request: Request, name: str = Form(default="")
    ) -> RedirectResponse:
        _same_site(request)
        # Google only allows a plain-http return address on the loopback address. That reaches
        # this server when the browser is on the same machine; otherwise the address is pasted.
        port = request.url.port
        redirect = f"http://127.0.0.1{f':{port}' if port else ''}{gtasks.CALLBACK_PATH}"
        try:
            return RedirectResponse(core.tasks.start(redirect, name), status_code=303)
        except gtasks.TasksError as exc:
            return _back(err=str(exc))

    @app.get(gtasks.CALLBACK_PATH, include_in_schema=False)
    def tasks_callback(state: str = "", code: str = "") -> RedirectResponse:
        return _tasks_done(lambda: core.tasks.finish(state, code))

    @app.post("/tasks/paste", include_in_schema=False)
    def tasks_paste(request: Request, url: str = Form(...)) -> RedirectResponse:
        _same_site(request)
        return _tasks_done(lambda: core.tasks.finish_from_pasted(url))

    @app.post("/tasks/disconnect", include_in_schema=False)
    def tasks_disconnect(
        request: Request, name: str = Form(default="")
    ) -> RedirectResponse:
        _same_site(request)
        core.tasks.disconnect(name or None)
        core.runner.trigger("tasks")
        return _back(msg=f"{name or 'Google Tasks'} disconnected.")

    @app.post("/tasks/forget", include_in_schema=False)
    def tasks_forget(request: Request) -> RedirectResponse:
        _same_site(request)
        core.tasks.forget()
        core.runner.trigger("tasks")
        return _back(msg="Google Tasks disconnected and the app credentials removed.")

    @app.post("/house/connect", include_in_schema=False)
    def house_connect(
        request: Request, url: str = Form(...), token: str = Form(...)
    ) -> RedirectResponse:
        _same_site(request)
        try:
            core.house.connect(url, token)
        except hass.HouseError as exc:
            return _back(err=str(exc))
        return _back(msg="Home Assistant connected. Now name the sections.")

    @app.post("/house/sections", include_in_schema=False)
    async def house_sections(request: Request) -> RedirectResponse:
        _same_site(request)
        form = await request.form()
        titles = [
            t.strip() for t in str(form.get("titles", "")).split(",") if t.strip()
        ]
        titles = titles[: hass.MAX_SECTIONS]
        sections = [{"title": title, "entities": []} for title in titles]
        for key, value in form.items():
            if not key.startswith("at:"):
                continue
            try:
                at = int(str(value))
            except ValueError:
                continue
            if 0 <= at < len(sections):
                sections[at]["entities"].append(key[3:])
        core.house.set_sections(sections)
        if not any(s["entities"] for s in sections):
            return _back(msg="Sections saved. Now choose a section for each device.")
        return _back(msg="House screen saved.")

    @app.post("/house/disconnect", include_in_schema=False)
    def house_disconnect(request: Request) -> RedirectResponse:
        _same_site(request)
        core.house.forget()
        return _back(msg="Home Assistant disconnected.")
