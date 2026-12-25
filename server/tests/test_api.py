import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.main import create_app
from app.photos import Library

SECRET_LINK = "https://calendar.google.com/calendar/ical/me%40example.com/private-abcdef123456/basic.ics"
FOLDER = "1AbCdEfGhIjKlMnOpQrStUvWxYz012345"


@pytest.fixture
def setup(tmp_path):
    photos = tmp_path / "pics" / "Lake trip"
    photos.mkdir(parents=True)
    Image.new("RGB", (3000, 2000), (200, 120, 40)).save(photos / "a.jpg")
    Image.new("RGB", (1000, 1500), (40, 120, 200)).save(photos / "b.png")
    (photos / "notes.txt").write_text("not a photo")
    config = tmp_path / "config.yaml"
    config.write_text(f"photos:\n  local_dir: {tmp_path / 'pics'}\n")
    app = create_app(data_dir=tmp_path / "data", config_path=config, start_jobs=False)
    return app, TestClient(app, follow_redirects=False), tmp_path


class FakeDrive:
    """Stands in for rclone: a 'Drive folder' that is really a local directory."""

    def __init__(self, root: Path, count: int):
        self.root = root
        self.lists = 0
        self.copied: list[str] = []
        (root / "Trip").mkdir(parents=True)
        for n in range(count):
            Image.new("RGB", (400, 300), (n * 7 % 255, 90, 160)).save(
                root / "Trip" / f"p{n:03d}.jpg"
            )
        (root / "Trip" / "broken.jpg").write_text("not really a jpeg")
        (root / "Trip" / "._p000.jpg").write_text("macOS companion file")

    def list_images(self, folder_id):
        self.lists += 1
        return [
            {"id": f"id-{p.name}", "path": str(p.relative_to(self.root))}
            for p in sorted(self.root.rglob("*.jpg"))
        ]

    def copy(self, folder_id, paths, dest):
        for rel in paths:
            self.copied.append(rel)
            target = Path(dest) / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(self.root / rel, target)


def test_dashboard_before_any_data(setup):
    _, client, _ = setup
    body = client.get("/api/dashboard").json()
    assert body["agenda"] is None and body["weather"] is None and body["news"] == []
    assert body["moon"]["name"] and body["time"]["epoch"] > 0
    assert client.get("/healthz").json() == {"ok": True}
    status = client.get("/api/status").json()
    assert status["drive_connected"] is False and status["calendar_links"] == 0


def test_dashboard_with_cached_data(setup):
    app, client, _ = setup
    core = app.state.core
    core.store.set("agenda", [])
    core.store.set(
        "news", [{"title": "T", "source": "S", "published": None, "summary": ""}]
    )
    body = client.get("/api/dashboard").json()
    assert body["agenda"]["events"] == [] and body["news"][0]["age"] == ""


def test_local_photos_render_baseline_jpeg(setup):
    app, client, _ = setup
    core = app.state.core
    assert client.get("/api/photo/next").status_code == 404
    core.runner.run_once("photos", core.job_photos)
    assert client.get("/api/photos").json()["count"] == 2
    seen = set()
    for _ in range(2):
        resp = client.get("/api/photo/next?w=1024&h=600")
        assert resp.status_code == 200 and resp.headers["content-type"] == "image/jpeg"
        assert resp.headers["x-photo-caption"] == "Lake trip"
        seen.add(resp.headers["x-photo-id"])
        path = core.library.render(resp.headers["x-photo-id"], 1024, 600)
        with Image.open(path) as image:
            assert image.size == (1024, 600)
            assert not image.info.get("progressive")
    assert len(seen) == 2  # no repeats until every photo has been shown
    assert client.get("/api/photo/nope").status_code == 404
    assert client.get("/api/photo/next?w=10&h=10").status_code == 422


def test_photos_removed_when_file_deleted(setup):
    app, _, tmp_path = setup
    core = app.state.core
    core.runner.run_once("photos", core.job_photos)
    (tmp_path / "pics" / "Lake trip" / "a.jpg").unlink()
    core.runner.run_once("photos", core.job_photos)
    assert core.library.count() == 1


def test_pool_keeps_a_fixed_sample_and_rotates_daily(tmp_path):
    drive = FakeDrive(tmp_path / "drive", count=60)
    library = Library(tmp_path / "lib")
    day = 86400.0

    assert (
        library.sync_pool(
            drive, FOLDER, pool_size=25, daily_swap=5, today="d1", now=day
        )
        == 25
    )
    assert library.catalog_size == 61 and drive.lists == 1
    assert "Trip/._p000.jpg" not in drive.copied  # hidden companion files are ignored
    first = {e["id"] for e in library.entries()}
    assert len(list(library.masters.glob("*.jpg"))) == 25
    assert not library.incoming.exists()  # originals are not kept
    entry = library.get(next(iter(first)))
    assert entry["caption"] == "Trip"
    with Image.open(library._file(entry)) as image:
        assert max(image.size) <= 1920

    # same day: nothing changes, and the folder is not listed again
    copied = len(drive.copied)
    assert (
        library.sync_pool(
            drive, FOLDER, pool_size=25, daily_swap=5, today="d1", now=day + 60
        )
        == 25
    )
    assert {e["id"] for e in library.entries()} == first
    assert len(drive.copied) == copied and drive.lists == 1

    # next day: five of the oldest are swapped for new picks
    assert (
        library.sync_pool(
            drive, FOLDER, pool_size=25, daily_swap=5, today="d2", now=2 * day
        )
        == 25
    )
    second = {e["id"] for e in library.entries()}
    assert len(first - second) == 5 and len(second - first) == 5
    assert len(list(library.masters.glob("*.jpg"))) == 25
    assert drive.lists == 2  # the list is older than index_hours by now

    # a photo deleted from Drive leaves the pool once the folder is listed again
    victim = library.get(next(iter(second)))["name"]
    (drive.root / "Trip" / victim).unlink()
    library.sync_pool(
        drive, FOLDER, pool_size=25, daily_swap=5, today="d2", now=3 * day
    )
    assert victim not in {library.get(e["id"])["name"] for e in library.entries()}
    assert library.count() == 25  # and the gap is refilled

    # a different folder starts the pool over; clearing empties it
    library.sync_pool(drive, "another-folder-id", pool_size=10, today="d2", now=3 * day)
    assert library.count() == 10
    library.clear_pool()
    assert library.count() == 0 and not list(library.masters.glob("*.jpg"))


def test_pool_skips_unreadable_files_and_small_folders(tmp_path):
    drive = FakeDrive(tmp_path / "drive", count=4)
    library = Library(tmp_path / "lib")
    notes = []
    big = FakeDrive(tmp_path / "big", count=45)
    Library(tmp_path / "lib2").sync_pool(
        big, FOLDER, pool_size=45, now=1.0, progress=notes.append
    )
    assert notes[0].startswith("Reading the list") and len(notes) >= 3
    assert all(
        n.startswith("Downloading photos: ") and n.endswith(" of 45 ready")
        for n in notes[1:]
    )
    assert library.sync_pool(drive, FOLDER, pool_size=25, today="d1", now=1.0) == 4
    tries = drive.copied.count("Trip/broken.jpg")
    library.sync_pool(drive, FOLDER, pool_size=25, today="d2", now=2.0)
    assert library.count() == 4  # too few to rotate, so nothing is evicted
    assert drive.copied.count("Trip/broken.jpg") == tries  # the bad file is not retried


def test_start_page_layout_is_saved_and_checked(setup):
    _, client, tmp_path = setup
    assert client.get("/").status_code == 200
    board = client.get("/api/start").json()
    assert board["layout"] == "3" and board["widgets"]["news"]["type"] == "feeds"

    board["layout"] = "2-left"
    board["columns"] = [["links", "nope"], ["news"], []]
    board["widgets"]["links"]["links"] = [
        {"name": " Router ", "url": "http://192.168.1.1/"}
    ]
    saved = client.put("/api/start", json=board).json()
    assert saved["columns"][0][:1] == ["links"] and "nope" not in saved["columns"][0]
    assert "agenda" in saved["columns"][0]  # widgets left out of the columns are kept
    assert saved["widgets"]["links"]["links"] == [
        {"name": "Router", "url": "http://192.168.1.1/"}
    ]
    assert client.get("/api/start").json() == saved
    assert (tmp_path / "data" / "start.json").exists()

    board["widgets"]["links"]["links"] = [{"name": "Bad", "url": "javascript:alert(1)"}]
    assert client.put("/api/start", json=board).status_code == 400
    board["layout"] = "9"
    assert client.put("/api/start", json=board).status_code == 400
    cross = client.put(
        "/api/start", json=saved, headers={"origin": "https://evil.example"}
    )
    assert cross.status_code == 403


def test_feeds_and_icons_refuse_what_is_not_on_the_page(setup):
    _, client, _ = setup
    assert (
        client.get("/api/feed", params={"url": "http://169.254.169.254/"}).status_code
        == 403
    )
    assert client.get("/api/favicon", params={"domain": "localhost"}).status_code == 404
    assert (
        client.get("/api/favicon", params={"domain": "../etc/passwd"}).status_code
        == 404
    )
    local = client.post("/api/feed/find", json={"address": "http://127.0.0.1:8080/"})
    assert local.status_code == 400


def test_setup_page_and_forms(setup):
    app, client, _ = setup
    core = app.state.core
    page = client.get("/setup")
    assert page.status_code == 200
    assert (
        "Secret address in iCal format" in page.text
        and "Sign in with Google" in page.text
    )

    bad = client.post("/setup/calendar", data={"links": "not a link"})
    assert bad.status_code == 303 and "err=" in bad.headers["location"]
    ok = client.post(
        "/setup/calendar", data={"links": f"{SECRET_LINK}\nwebcal://example.com/b.ics"}
    )
    assert "msg=" in ok.headers["location"]
    assert core.ical_urls() == [SECRET_LINK, "https://example.com/b.ics"]
    client.post(
        "/setup/calendar", data={"links": SECRET_LINK}
    )  # duplicates are ignored
    assert len(core.ical_urls()) == 2
    page = client.get("/setup").text
    assert (
        "2 linked" in page and "private-abcdef" not in page
    )  # the secret is never shown
    client.post("/setup/calendar/clear")
    assert core.ical_urls() == []

    client.post(
        "/setup/photos",
        data={"folder": f"https://drive.google.com/drive/folders/{FOLDER}"},
    )
    assert core.drive_folder_id() == FOLDER
    assert (
        "err="
        in client.post("/setup/photos", data={"folder": "nonsense"}).headers["location"]
    )
    client.post(
        "/setup/photos", data={"folder": "https://drive.google.com/drive/my-drive"}
    )
    assert core.drive_folder_id() == "root"
    assert "My Drive (everything)" in client.get("/setup").text
    client.post("/setup/photos", data={"folder": ""})
    assert core.drive_folder_id() == ""

    expired = client.post(
        "/drive/paste", data={"url": "http://127.0.0.1:53682/?state=x&code=y"}
    )
    assert "expired" in expired.headers["location"]
    blocked = client.post(
        "/drive/disconnect", headers={"origin": "https://evil.example"}
    )
    assert blocked.status_code == 403


def test_jobs_wait_until_configured(setup):
    app, client, _ = setup
    core = app.state.core
    core.runner.run_once("agenda", core.job_agenda)
    assert core.status()["sources"]["agenda"]["state"] == "idle"
    client.post("/setup/photos", data={"folder": FOLDER})
    core.runner.run_once("photos", core.job_photos)
    photos = core.status()["sources"]["photos"]
    assert photos["state"] == "idle" and "not connected" in photos["detail"]
    assert core.library.count() == 2  # local photos still work


def test_widget_settings_drive_the_desk_display(setup):
    app, client, _ = setup
    core = app.state.core
    core.store.set("agenda", [])
    board = client.get("/api/start").json()
    assert board["widgets"]["news"]["desk"] and not board["widgets"]["misc"]["desk"]
    assert [f["name"] for f in core.board.desk_feeds()][:2] == ["Top stories", "FOX"]
    shown = client.get("/api/dashboard").json()
    assert shown["agenda"] is not None and shown["desk"]["agenda"]

    board["widgets"]["agenda"]["desk"] = False
    board["widgets"]["news"]["desk"] = False
    board["widgets"]["misc"]["desk"] = True
    client.put("/api/start", json=board)
    assert [f["name"] for f in core.board.desk_feeds()][:2] == ["TC", "GC"]
    device = client.get("/api/dashboard").json()
    assert device["agenda"] is None and device["desk"]["agenda"] is False
    web = client.get("/api/dashboard", params={"view": "web"}).json()
    assert web["agenda"] is not None  # the start page still gets everything

    # A page saved before this setting existed: panels stay on, and the first feeds widget
    # supplies the display's headlines.
    for widget in board["widgets"].values():
        widget.pop("desk", None)
    saved = client.put("/api/start", json=board).json()
    assert saved["widgets"]["agenda"]["desk"] and saved["widgets"]["news"]["desk"]
    assert not saved["widgets"]["misc"]["desk"]
    assert "desk" not in saved["widgets"]["links"]


# ---- Google Tasks ---------------------------------------------------------------------


class FakeReply:
    def __init__(self, body, status=200):
        self.status_code, self._body = status, body

    def json(self):
        return self._body

    def raise_for_status(self):
        assert self.status_code == 200


CLIENT = {
    "client_id": "123-abc.apps.googleusercontent.com",
    "client_secret": "GOCSPX-not-a-real-secret",
}


def test_tasks_sign_in_and_dashboard(setup, monkeypatch):
    from urllib.parse import parse_qs, urlparse

    from app import gtasks

    app, client, tmp = setup
    core = app.state.core
    assert client.get("/api/dashboard").json()["tasks"] is None
    assert "Google Tasks" in client.get("/setup").text

    bad = client.post("/tasks/client", data={"client_id": "nope", "client_secret": "x"})
    assert "err=" in bad.headers["location"]
    client.post("/tasks/client", data=CLIENT)
    page = client.get("/setup").text
    assert CLIENT["client_secret"] not in page  # the secret is never shown again

    sent = {}

    def post(url, data=None, timeout=None):
        sent[url] = data
        if data.get("grant_type") == "authorization_code":
            return FakeReply(
                {"refresh_token": "r-1", "access_token": "a-1", "expires_in": 3600}
            )
        return FakeReply({"access_token": "a-2", "expires_in": 3600})

    def get(url, params=None, headers=None, timeout=None):
        assert headers["Authorization"] == "Bearer a-1"
        if url.endswith("/users/@me/lists"):
            return FakeReply(
                {
                    "items": [
                        {"id": "L1", "title": "My Tasks"},
                        {"id": "L2", "title": "Empty"},
                    ]
                }
            )
        if "/lists/L1/" in url:
            assert params["showCompleted"] == "false"
            return FakeReply(
                {
                    "items": [
                        {
                            "id": "b",
                            "title": "Second",
                            "position": "0002",
                            "due": "2026-11-21T00:00:00.000Z",
                        },
                        {
                            "id": "a",
                            "title": "First",
                            "position": "0001",
                            "webViewLink": "https://tasks.google.com/task/a",
                        },
                        {
                            "id": "c",
                            "title": "Child",
                            "position": "0001",
                            "parent": "b",
                        },
                        {"id": "d", "title": "  ", "position": "0003"},
                    ]
                }
            )
        return FakeReply({})

    monkeypatch.setattr(gtasks.requests, "post", post)
    monkeypatch.setattr(gtasks.requests, "get", get)

    go = client.post("/tasks/connect", data={"name": "Home"}).headers["location"]
    query = parse_qs(urlparse(go).query)
    assert query["scope"] == [gtasks.SCOPE] and "readonly" in gtasks.SCOPE
    assert query["redirect_uri"] == ["http://127.0.0.1/google/callback"]

    wrong = client.get("/google/callback?state=forged&code=x")
    assert "err=" in wrong.headers["location"] and not core.tasks.connected()
    done = client.get(f"/google/callback?state={query['state'][0]}&code=the-code")
    assert "msg=" in done.headers["location"] and core.tasks.connected()
    assert sent[gtasks.TOKEN_URL]["code_verifier"]
    assert (tmp / "data" / "google_tasks.json").stat().st_mode & 0o077 == 0

    core.runner.run_once("tasks", core.job_tasks)
    device = client.get("/api/dashboard").json()["tasks"]
    assert device["total"] == 3 and device["more"] == 0
    assert [(i["title"], i["indent"]) for i in device["lists"][0]["items"]] == [
        ("Second", 0),  # the one with a due date comes first
        ("Child", 1),
        ("First", 0),
    ]
    assert len(device["lists"]) == 1 and "link" not in device["lists"][0]["items"][0]
    web = client.get("/api/dashboard?view=web").json()["tasks"]
    assert web["lists"][0]["items"][2]["link"] == "https://tasks.google.com/task/a"

    client.post("/tasks/disconnect")
    assert not core.tasks.connected() and core.tasks.configured()
    core.runner.run_once("tasks", core.job_tasks)
    assert client.get("/api/dashboard").json()["tasks"] is None
    client.post("/tasks/forget")
    assert not (tmp / "data" / "google_tasks.json").exists()


def test_tasks_sign_in_ended_by_google(setup, monkeypatch):
    from app import gtasks

    app, _, _ = setup
    core = app.state.core
    core.tasks.save_client(**CLIENT)
    core.tasks._data["accounts"] = [{"name": "Home", "refresh_token": "old"}]
    core.store.set("tasks", [])
    monkeypatch.setattr(
        gtasks.requests,
        "post",
        lambda *a, **k: FakeReply({"error": "invalid_grant"}, 400),
    )
    core.runner.run_once("tasks", core.job_tasks)
    assert not core.tasks.connected()
    assert core.store.meta()["tasks"]["state"] == "error"
    assert "Sign in again" in core.store.meta()["tasks"]["detail"]
    assert core.dashboard()["tasks"] is None


def test_tasks_pasted_address(setup, monkeypatch):
    from urllib.parse import parse_qs, urlparse

    from app import gtasks

    app, client, _ = setup
    core = app.state.core
    core.tasks.save_client(**CLIENT)
    monkeypatch.setattr(
        gtasks.requests,
        "post",
        lambda *a, **k: FakeReply({"refresh_token": "r", "access_token": "a"}),
    )
    monkeypatch.setattr(gtasks.requests, "get", lambda *a, **k: FakeReply({}))
    state = parse_qs(urlparse(client.post("/tasks/connect").headers["location"]).query)[
        "state"
    ][0]
    assert (
        "err="
        in client.post("/tasks/paste", data={"url": "http://127.0.0.1/"}).headers[
            "location"
        ]
    )
    pasted = f"http://127.0.0.1:8080/google/callback?state={state}&code=abc&scope=x"
    assert (
        "msg=" in client.post("/tasks/paste", data={"url": pasted}).headers["location"]
    )
    assert core.tasks.connected()


def test_tasks_two_accounts(setup, monkeypatch):
    from urllib.parse import parse_qs, urlparse

    from app import gtasks

    app, client, tmp = setup
    core = app.state.core
    # a file from before there could be more than one account is carried over
    (tmp / "data" / "google_tasks.json").write_text(
        '{"client_id": "1.apps.googleusercontent.com", "client_secret": "s" , "refresh_token": "r-home"}'
    )
    core.tasks = gtasks.Account(tmp / "data" / "google_tasks.json")
    assert core.tasks.accounts() == ["Home"]

    def post(url, data=None, timeout=None):
        if data.get("grant_type") == "authorization_code":
            return FakeReply({"refresh_token": "r-work", "access_token": "a-work"})
        if data.get("refresh_token") == "r-work":
            return (
                FakeReply({"error": "invalid_grant"}, 400)
                if broken
                else FakeReply({"access_token": "a-work"})
            )
        return FakeReply({"access_token": "a-home"})

    def get(url, params=None, headers=None, timeout=None):
        who = headers["Authorization"][-4:]
        if url.endswith("/users/@me/lists"):
            return FakeReply({"items": [{"id": "L", "title": "My Tasks"}]})
        return FakeReply(
            {"items": [{"id": "1", "title": f"A {who} task", "position": "1"}]}
        )

    broken = False
    monkeypatch.setattr(gtasks.requests, "post", post)
    monkeypatch.setattr(gtasks.requests, "get", get)
    go = client.post("/tasks/connect", data={"name": " Work "}).headers["location"]
    query = parse_qs(urlparse(go).query)
    assert "select_account" in query["prompt"][0]
    client.get(f"/google/callback?state={query['state'][0]}&code=c")
    assert core.tasks.accounts() == ["Home", "Work"]
    assert client.get("/api/status").json()["tasks_accounts"] == 2
    assert "2 accounts connected" in client.get("/setup").text

    core.runner.run_once("tasks", core.job_tasks)
    lists = client.get("/api/dashboard").json()["tasks"]["lists"]
    assert [(entry["title"], entry["items"][0]["title"]) for entry in lists] == [
        ("Home", "A home task"),
        ("Work", "A work task"),
    ]

    # Google ends the work sign-in: home carries on, and the problem is reported
    broken = True
    core.tasks._access.clear()
    core.runner.run_once("tasks", core.job_tasks)
    assert core.tasks.accounts() == ["Home"]
    assert "Work" in core.store.meta()["tasks"]["detail"]
    lists = client.get("/api/dashboard").json()["tasks"]["lists"]
    assert [entry["title"] for entry in lists] == ["My Tasks"]

    client.post("/tasks/disconnect", data={"name": "Home"})
    assert core.tasks.accounts() == [] and core.tasks.configured()


def test_display_rotation_setting(setup):
    _, client, _ = setup
    assert client.get("/api/display").json() == {
        "seconds": 0,
        "screens": ["dashboard"],
        "mode": "desk",
        "hidden": [],
    }
    saved = client.put(
        "/api/display",
        json={"seconds": 45, "screens": ["photo", "nonsense", "dashboard"]},
    ).json()
    assert saved == {
        "seconds": 45,
        "screens": ["dashboard", "photo"],
        "mode": "desk",
        "hidden": [],
    }  # in screen order
    assert client.get("/api/dashboard").json()["display"]["rotation"] == {
        "seconds": 45,
        "screens": ["dashboard", "photo"],
    }
    assert client.put("/api/display", json={"seconds": 3, "screens": []}).json() == {
        "seconds": 10,
        "screens": ["dashboard"],
        "mode": "desk",
        "hidden": [],
    }
    assert client.put("/api/display", json={"seconds": "x"}).json()["seconds"] == 0
    refused = client.put(
        "/api/display",
        json={"seconds": 30},
        headers={"origin": "http://elsewhere.example"},
    )
    assert refused.status_code == 403


def test_pool_survives_the_data_folder_moving(tmp_path):
    """The pool must not be thrown away when the same data folder is opened from another
    path, as happens between Docker (/data) and running the server directly."""
    import json

    drive = FakeDrive(tmp_path / "drive", 12)
    first = tmp_path / "first"
    library = Library(first / "photos")
    assert library.sync_pool(drive, FOLDER, pool_size=8, today="2026-01-01") == 8
    kept = {entry["id"] for entry in library.entries()}

    second = tmp_path / "second"
    first.rename(second)
    moved = Library(second / "photos")
    copies_before = len(drive.copied)
    assert moved.sync_pool(drive, FOLDER, pool_size=8, today="2026-01-01") == 8
    assert {entry["id"] for entry in moved.entries()} == kept
    assert len(drive.copied) == copies_before  # nothing was downloaded again
    assert moved.render(next(iter(kept)), 320, 200) is not None

    # a record written before paths were relative: a full path that no longer exists
    index = second / "photos" / "index.json"
    data = json.loads(index.read_text())
    for pid, entry in data.items():
        entry["path"] = f"/data/photos/masters/{pid}.jpg"
    index.write_text(json.dumps(data))
    old = Library(second / "photos")
    assert old.sync_pool(drive, FOLDER, pool_size=8, today="2026-01-01") == 8
    assert {entry["id"] for entry in old.entries()} == kept
    assert len(drive.copied) == copies_before


def test_house_screen(setup, monkeypatch):
    """Home Assistant: connect with a token, choose devices, read tiles, tap one."""
    from app import hass

    app, client, tmp = setup
    core = app.state.core
    assert client.get("/api/house").json() == {"connected": False, "sections": []}

    states = [
        {
            "entity_id": "switch.front_porch",
            "state": "off",
            "attributes": {"friendly_name": "Front Porch"},
        },
        {
            "entity_id": "light.kitchen",
            "state": "on",
            "attributes": {
                "friendly_name": "Kitchen Lights",
                "brightness": 255,
                "supported_color_modes": ["brightness"],
            },
        },
        {
            "entity_id": "climate.downstairs",
            "state": "heat",
            "attributes": {
                "friendly_name": "Downstairs",
                "current_temperature": 71,
                "temperature": 71,
                "hvac_action": "heating",
                "min_temp": 45,
                "max_temp": 90,
            },
        },
        {
            "entity_id": "media_player.loft",
            "state": "playing",
            "attributes": {
                "friendly_name": "Loft",
                "volume_level": 0.2,
                "media_title": "Song",
            },
        },
        {
            "entity_id": "lock.front_door",
            "state": "locked",
            "attributes": {"friendly_name": "Front Door"},
        },
    ]
    calls = []

    class Reply:
        def __init__(self, code=200, body=None):
            self.status_code, self._body = code, body

        def json(self):
            return self._body

        def raise_for_status(self):
            pass

    def get(url, headers=None, timeout=None):
        if headers["Authorization"] != "Bearer good-token":
            return Reply(401)
        return Reply(
            200, states if url.endswith("/api/states") else {"message": "API running."}
        )

    def post(url, headers=None, json=None, timeout=None):
        calls.append((url.split("/api/services/")[1], json))
        return Reply(200, [])

    monkeypatch.setattr(hass.requests, "get", get)
    monkeypatch.setattr(hass.requests, "post", post)
    monkeypatch.setattr(
        hass.threading,
        "Thread",
        lambda target, args, kwargs, daemon: type(
            "T", (), {"start": lambda self: target(*args, **kwargs)}
        )(),
    )

    bad = client.post(
        "/house/connect", data={"url": "http://ha.test:8123", "token": "wrong"}
    )
    assert "err=" in bad.headers["location"] and not core.house.connected()
    client.post(
        "/house/connect", data={"url": "http://ha.test:8123/", "token": "good-token"}
    )
    assert core.house.connected() and core.house.url() == "http://ha.test:8123"
    assert (tmp / "data" / "home_assistant.json").stat().st_mode & 0o077 == 0

    page = client.get("/setup").text
    assert "good-token" not in page and "Front Porch" not in page  # no sections yet
    client.post("/house/sections", data={"titles": "Lights, Heating, Sonos"})
    page = client.get("/setup").text
    assert "Front Porch" in page and "lock.front_door" not in page
    client.post(
        "/house/sections",
        data={
            "titles": "Lights, Heating, Sonos",
            "at:switch.front_porch": "0",
            "at:light.kitchen": "0",
            "at:climate.downstairs": "1",
            "at:media_player.loft": "2",
            "at:lock.front_door": "0",  # not a kind that can be added
        },
    )
    house = client.get("/api/house").json()
    assert [s["title"] for s in house["sections"]] == ["Lights", "Heating", "Sonos"]
    porch, kitchen = house["sections"][0]["tiles"]
    assert porch == {
        "id": "switch.front_porch",
        "name": "Front Porch",
        "kind": "toggle",
        "on": False,
        "state": "Off",
        "ok": True,
    }
    assert kitchen["on"] and kitchen["level"] == 100 and kitchen["state"] == "100%"
    heat = house["sections"][1]["tiles"][0]
    assert (
        heat["kind"] == "climate"
        and heat["state"] == "Heat · 71°"
        and heat["target"] == 71
        and heat["on"]
    )
    loft = house["sections"][2]["tiles"][0]
    assert loft["kind"] == "media" and loft["level"] == 20 and loft["state"] == "Song"

    def act(**body):
        return client.post("/api/house/act", json=body).status_code

    assert act(id="switch.front_porch", action="toggle") == 200
    assert act(id="light.kitchen", action="level", value=40) == 200
    assert act(id="climate.downstairs", action="target", value=72) == 200
    assert act(id="media_player.loft", action="toggle") == 200
    assert (
        act(id="lock.front_door", action="toggle") == 400
    )  # never placed on the display
    assert act(id="switch.other", action="toggle") == 400
    assert act(id="switch.front_porch", action="target", value=3) == 400
    assert calls == [
        ("switch/toggle", {"entity_id": "switch.front_porch"}),
        ("light/turn_on", {"entity_id": "light.kitchen", "brightness_pct": 40}),
        (
            "climate/set_temperature",
            {"entity_id": "climate.downstairs", "temperature": 72.0},
        ),
        ("media_player/media_play_pause", {"entity_id": "media_player.loft"}),
    ]

    assert client.get("/api/display").json()["mode"] == "desk"
    saved = client.put(
        "/api/display", json={"seconds": 0, "screens": ["house"], "mode": "both"}
    ).json()
    assert saved["mode"] == "both" and saved["screens"] == ["house"]
    assert client.get("/api/dashboard").json()["display"]["mode"] == "both"

    client.post("/house/disconnect")
    assert (
        not core.house.connected()
        and not (tmp / "data" / "home_assistant.json").exists()
    )


def test_board_shows_its_own_calendars_and_screens(setup, monkeypatch):
    """The board can be given one of the linked calendars and fewer screens; the start page
    and the web display still get everything."""
    from datetime import datetime, timedelta

    from app import ical

    app, client, _ = setup
    core = app.state.core
    family, work = "https://example.com/family.ics", "https://example.com/work.ics"
    client.post("/setup/calendar", data={"links": f"{family}\n{work}"})
    noon = datetime.now(core.tz).replace(hour=12, minute=0, second=0, microsecond=0)

    def ics(name, title, hour):
        at = (noon + timedelta(hours=hour)).strftime("%Y%m%dT%H%M%S")
        end = (noon + timedelta(hours=hour + 1)).strftime("%Y%m%dT%H%M%S")
        return (
            "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//t//EN\r\n"
            f"X-WR-CALNAME:{name}\r\nBEGIN:VEVENT\r\nUID:{title}@t\r\nSUMMARY:{title}\r\n"
            f"DTSTART:{at}\r\nDTEND:{end}\r\nEND:VEVENT\r\n"
            "BEGIN:VEVENT\r\nUID:both@t\r\nSUMMARY:Dinner\r\n"
            f"DTSTART:{at[:9]}180000\r\nDTEND:{at[:9]}190000\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
        ).encode()

    class Reply:
        def __init__(self, content):
            self.content = content

        def raise_for_status(self):
            pass

    pages = {family: ics("Family", "Recital", 1), work: ics("Work", "Standup", 2)}
    monkeypatch.setattr(
        ical.requests, "get", lambda url, headers=None, timeout=None: Reply(pages[url])
    )
    core.runner.run_once("agenda", core.job_agenda)

    def titles(view=""):
        return [
            e["title"]
            for e in client.get(f"/api/dashboard{view}").json()["agenda"]["events"]
        ]

    assert titles() == ["Recital", "Standup", "Dinner"]
    page = client.get("/setup").text
    assert "Family" in page and "Work" in page and "family.ics" not in page
    none = client.post("/setup/calendar/board", data={})
    assert "err=" in none.headers["location"]
    client.post("/setup/calendar/board", data={"cal": ical.link_id(family)})
    assert titles() == ["Recital", "Dinner"]  # Dinner is on both calendars
    assert titles("?view=web") == ["Recital", "Standup", "Dinner"]
    client.post(
        "/setup/calendar/board",
        data={"cal": [ical.link_id(family), ical.link_id(work)]},
    )
    assert titles() == ["Recital", "Standup", "Dinner"]

    saved = client.put(
        "/api/display",
        json={
            "seconds": 0,
            "screens": [],
            "mode": "tap",
            "hidden": ["tasks", "dashboard", "x"],
        },
    ).json()
    assert saved["mode"] == "tap" and saved["hidden"] == ["tasks"]
    assert client.get("/api/dashboard").json()["display"]["hidden"] == ["tasks"]
