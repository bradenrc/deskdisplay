"""Home Assistant: the devices chosen on the setup page, as tiles the display can show and tap.

The display never talks to Home Assistant. It asks this server, which holds the access token,
and only the devices placed in a section here can be seen or controlled through it."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path

import requests

log = logging.getLogger("deskpal.house")

# The kinds of device a tile can stand for. Locks, garage doors and alarms are left out on
# purpose: this server has no sign-in, so it should not be able to open the house.
TOGGLES = ("light", "switch", "fan", "input_boolean")
RUNS = ("scene", "script", "button", "input_button")
DOMAINS = (*TOGGLES, "climate", "water_heater", "media_player", *RUNS)
MAX_SECTIONS, MAX_TILES = 8, 12
FRESH_SECONDS = 1.0  # several screens asking at once share one read
TIMEOUT = 6


class HouseError(Exception):
    """Something the person at the setup page can read and act on."""


def _domain(entity_id: str) -> str:
    return entity_id.split(".", 1)[0]


class Link:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._data: dict = {}
        self._states: dict[str, dict] = {}
        self._read_at = 0.0
        if path.exists():
            try:
                self._data = json.loads(path.read_text())
            except (OSError, ValueError):
                self._data = {}

    # ---- what is stored ------------------------------------------------------------

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2))
        os.chmod(tmp, 0o600)
        tmp.replace(self.path)

    def connected(self) -> bool:
        return bool(self._data.get("url") and self._data.get("token"))

    def url(self) -> str:
        return self._data.get("url", "")

    def sections(self) -> list[dict]:
        return [dict(s) for s in self._data.get("sections", [])]

    def chosen(self) -> set[str]:
        return {e for s in self._data.get("sections", []) for e in s["entities"]}

    def connect(self, url: str, token: str) -> None:
        """Checks the address and token against Home Assistant before keeping them."""
        url = url.strip().rstrip("/")
        token = token.strip()
        if not url.startswith(("http://", "https://")):
            raise HouseError("The address should start with http:// or https://")
        if not token:
            raise HouseError("Paste the long-lived access token.")
        try:
            resp = requests.get(
                f"{url}/api/",
                headers={"Authorization": f"Bearer {token}"},
                timeout=TIMEOUT,
            )
        except requests.RequestException:
            raise HouseError(f"Nothing answered at {url}") from None
        if resp.status_code == 401:
            raise HouseError("Home Assistant refused that token.")
        if resp.status_code != 200:
            raise HouseError(f"Home Assistant answered with error {resp.status_code}")
        with self._lock:
            self._data.update(url=url, token=token)
            self._data.setdefault("sections", [])
            self._save()
            self._read_at = 0.0

    def forget(self) -> None:
        with self._lock:
            self._data = {}
            self._states = {}
            self.path.unlink(missing_ok=True)

    def set_sections(self, sections: list[dict]) -> None:
        """[{title, entities}] in the order they are shown."""
        clean, seen = [], set()
        for section in sections[:MAX_SECTIONS]:
            title = str(section.get("title", "")).strip()[:24]
            entities = []
            for entity in section.get("entities", []):
                entity = str(entity).strip()
                if _domain(entity) in DOMAINS and entity not in seen:
                    seen.add(entity)
                    entities.append(entity)
            if title:
                clean.append({"title": title, "entities": entities[:MAX_TILES]})
        with self._lock:
            self._data["sections"] = clean
            self._save()

    # ---- talking to Home Assistant -------------------------------------------------

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._data['token']}"}

    def states(self, fresh: bool = False) -> dict[str, dict]:
        """Every device's state by id. Keeps the last good read if Home Assistant is away."""
        if not self.connected():
            return {}
        with self._lock:
            if not fresh and time.time() - self._read_at < FRESH_SECONDS:
                return self._states
            try:
                resp = requests.get(
                    f"{self._data['url']}/api/states",
                    headers=self._headers(),
                    timeout=TIMEOUT,
                )
                resp.raise_for_status()
                self._states = {s["entity_id"]: s for s in resp.json()}
            except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
                log.warning("could not read Home Assistant: %s", type(exc).__name__)
                if fresh:
                    raise HouseError("Home Assistant did not answer.") from None
            self._read_at = time.time()
            return self._states

    def available(self) -> list[dict]:
        """Devices that can be put on the display, for the setup page."""
        found = [
            {
                "id": entity,
                "name": state.get("attributes", {}).get("friendly_name") or entity,
            }
            for entity, state in self.states(fresh=True).items()
            if _domain(entity) in DOMAINS
        ]
        return sorted(
            found, key=lambda d: (DOMAINS.index(_domain(d["id"])), d["name"].lower())
        )

    def call(self, service: str, entity: str, **data) -> None:
        domain, name = service.split(".")
        try:
            resp = requests.post(
                f"{self._data['url']}/api/services/{domain}/{name}",
                headers=self._headers(),
                json={"entity_id": entity, **data},
                timeout=TIMEOUT,
            )
            if resp.status_code >= 400:
                log.warning("%s on %s: error %s", service, entity, resp.status_code)
        except requests.RequestException as exc:
            log.warning("%s on %s: %s", service, entity, type(exc).__name__)
        with self._lock:
            self._read_at = 0.0  # the next read shows the change

    def act(self, entity: str, action: str, value: float | None = None) -> None:
        """What a tap on the display asks for. Only devices placed in a section can be reached."""
        if entity not in self.chosen():
            raise HouseError("That device is not on the display.")
        service, data = command(entity, action, value)
        # Home Assistant can take a second or more (a speaker, a cloud thermostat); the display
        # should not wait for it, so the call runs on its own.
        threading.Thread(
            target=self.call, args=(service, entity), kwargs=data, daemon=True
        ).start()


def command(entity: str, action: str, value: float | None) -> tuple[str, dict]:
    """The Home Assistant service, and its data, for a tap."""
    domain = _domain(entity)
    if action == "toggle":
        if domain in TOGGLES:
            return f"{domain}.toggle", {}
        if domain == "media_player":
            return "media_player.media_play_pause", {}
        if domain in ("scene", "script"):
            return f"{domain}.turn_on", {}
        if domain in ("button", "input_button"):
            return f"{domain}.press", {}
    if action == "level" and value is not None:
        level = max(0, min(100, int(value)))
        if domain == "light":
            if level == 0:
                return "light.turn_off", {}
            return "light.turn_on", {"brightness_pct": level}
        if domain == "media_player":
            return "media_player.volume_set", {"volume_level": level / 100}
    if (
        action == "target"
        and value is not None
        and domain in ("climate", "water_heater")
    ):
        return f"{domain}.set_temperature", {"temperature": float(value)}
    raise HouseError("That device cannot do that.")


def _number(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _degrees(value) -> str:
    number = _number(value)
    return "" if number is None else f"{number:g}°"


def tile(entity: str, state: dict | None) -> dict:
    """One device as the display shows it."""
    domain = _domain(entity)
    attrs = (state or {}).get("attributes", {})
    raw = (state or {}).get("state", "unavailable")
    out = {
        "id": entity,
        "name": attrs.get("friendly_name") or entity,
        "kind": "toggle",
        "on": False,
        "state": "",
        "ok": raw not in ("unavailable", "unknown") or domain in RUNS,
    }
    if state is None or (not out["ok"]):
        out["state"] = "Not responding"
        if domain in RUNS:
            out["kind"] = "run"
        return out

    if domain in TOGGLES:
        out["on"] = raw == "on"
        out["state"] = "On" if out["on"] else "Off"
        modes = attrs.get("supported_color_modes") or []
        if domain == "light" and any(mode != "onoff" for mode in modes):
            brightness = _number(attrs.get("brightness"))
            level = round(brightness / 255 * 100) if out["on"] and brightness else 0
            out["level"] = max(level, 1) if out["on"] else 0
            if out["on"]:
                out["state"] = f"{out['level']}%"
    elif domain in ("climate", "water_heater"):
        out["kind"] = "climate"
        action = attrs.get("hvac_action") or ""
        out["on"] = action in ("heating", "cooling") or (not action and raw != "off")
        mode = raw.replace("_", " ").capitalize()
        now = _degrees(attrs.get("current_temperature"))
        out["state"] = " · ".join(part for part in (mode, now) if part)
        target = _number(attrs.get("temperature"))
        if target is not None:
            out["target"] = target
            out["step"] = _number(attrs.get("target_temp_step")) or 1
            out["min"] = _number(attrs.get("min_temp")) or 40
            out["max"] = _number(attrs.get("max_temp")) or 104
    elif domain == "media_player":
        out["kind"] = "media"
        out["on"] = raw == "playing"
        out["state"] = raw.replace("_", " ").capitalize()
        title = attrs.get("media_title")
        if title and raw in ("playing", "paused"):
            out["state"] = str(title)[:60]
        volume = _number(attrs.get("volume_level"))
        if volume is not None:
            out["level"] = round(volume * 100)
    else:
        out["kind"] = "run"
    return out


def view(link: Link) -> dict | None:
    """What the display shows; None until Home Assistant is connected."""
    if not link.connected():
        return None
    states = link.states()
    return {
        "sections": [
            {
                "title": section["title"],
                "tiles": [tile(e, states.get(e)) for e in section["entities"]],
            }
            for section in link.sections()
            if section["entities"]
        ]
    }
