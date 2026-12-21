// The desk display as a web page, for a phone or tablet left on a stand: /display.
// It shows the same screens as the ESP32 (home, tasks, markets, photo) and arranges itself to
// whatever screen opens it; the layout rules are all in display.css, driven by the window's
// size and shape, so turning the phone or resizing the window re-arranges it on the spot.
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { getDash } from "./api";
import type { AgendaEvent, Dash } from "./types";
import "./display.css";

const ICONS: Record<string, string> = {
  clear: "☀️", "clear-night": "🌙", partly: "⛅", "partly-night": "☁️", cloudy: "☁️", fog: "🌫️",
  drizzle: "🌦️", rain: "🌧️", snow: "❄️", storm: "⛈️",
};
const NEWS_EVERY_MS = 9000, NEWS_HOLD_MS = 30000, TOUCH_HOLD_MS = 60000, SNOOZE_MS = 10 * 60000;

type Page = "dashboard" | "tasks" | "markets" | "photo";

function useNow(zone?: string) {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(timer);
  }, []);
  return useMemo(() => {
    const opts = zone ? { timeZone: zone } : {};
    const parts = new Intl.DateTimeFormat("en-US", { ...opts, hour: "numeric", minute: "2-digit" }).formatToParts(now);
    const get = (type: string) => parts.find(p => p.type === type)?.value || "";
    return {
      time: `${get("hour")}:${get("minute")}`,
      ampm: get("dayPeriod").toLowerCase(),
      date: new Intl.DateTimeFormat("en-US", { ...opts, weekday: "long", month: "long", day: "numeric" }).format(now),
    };
    // one new value a minute is enough; the seconds are not shown
  }, [zone, Math.floor(now.getTime() / 1000 / 5)]); // eslint-disable-line react-hooks/exhaustive-deps
}

function Clock({ zone, small }: { zone?: string; small?: boolean }) {
  const now = useNow(zone);
  return (
    <div className={"dd-clock" + (small ? " small" : "")}>
      <span className="time">{now.time}<small>{now.ampm}</small></span>
      {!small && <span className="date">{now.date}</span>}
    </div>
  );
}

// ---- home ----------------------------------------------------------------------------------

function EventRow({ e, plain }: { e: AgendaEvent; plain?: boolean }) {
  let tag = "";
  if (!plain && e.status === "now") tag = e.minutes_left != null ? `${e.minutes_left} min left` : "Now";
  if (!plain && e.status === "soon") tag = `in ${e.minutes_until} min`;
  return (
    <div className={"dd-event " + (plain ? "" : e.status)}>
      <span className="when">{e.start_label}<small>{e.start_ampm}</small></span>
      <span className="what">
        {e.title}
        {e.travel && !plain && (
          <small className={e.travel.urgency}>
            {e.travel.urgency === "now" ? "Leave now" : `Leave by ${e.travel.leave_label} ${e.travel.leave_ampm}`}
            {" · "}{e.travel.drive_minutes} min drive
          </small>
        )}
      </span>
      {tag && <span className="tag">{tag}</span>}
    </div>
  );
}

function Agenda({ dash }: { dash: Dash }) {
  const a = dash.agenda;
  if (!a) return <p className="dd-quiet">No calendar connected yet.</p>;
  // Finished meetings are left out: on a small screen the room goes to what is still to come.
  const ahead = a.events.filter(e => e.status !== "past");
  return (
    <>
      <h2>Today</h2>
      {/* rows that do not fit wrap into a second column, which is clipped: no half-shown row */}
      <div className="dd-rows">
        {a.all_day.map(t => (
          <div className="dd-event" key={t}><span className="when">All day</span><span className="what">{t}</span></div>
        ))}
        {ahead.map((e, i) => <EventRow e={e} key={i} />)}
        {!ahead.length && !a.all_day.length && <p className="dd-quiet">Nothing more today.</p>}
        {a.free_after && ahead.length > 0 && <p className="dd-free">Free after {a.free_after.label} {a.free_after.ampm}</p>}
        {a.tomorrow.length > 0 && <h2 className="next">Tomorrow</h2>}
        {a.tomorrow.map((e, i) => <EventRow e={e} plain key={"t" + i} />)}
      </div>
    </>
  );
}

function Weather({ dash }: { dash: Dash }) {
  const w = dash.weather;
  if (!w) return <p className="dd-quiet">No forecast yet.</p>;
  return (
    <>
      <div className="now">
        <span className="icon">{ICONS[w.icon] || ""}</span>
        <span className="temp">{w.temp}°</span>
        <span className="cond">
          <b>{w.condition}</b>
          <span>H {w.high}° · L {w.low}°</span>
          {w.air && <span>AQI {w.air.value} {w.air.label}</span>}
        </span>
      </div>
      <div className="hours">
        {w.hourly.map(h => (
          <span key={h.label}>
            <small>{h.label}</small><i>{ICONS[h.icon] || ""}</i><b>{h.temp}°</b>
          </span>
        ))}
      </div>
      <div className="sun">
        <span>↑ {w.sunrise_label} am</span><span>↓ {w.sunset_label} pm</span>
        {dash.moon && <span>{dash.moon.name}</span>}
      </div>
    </>
  );
}

// Headlines in random order. The ones shown are remembered, so the back arrow returns to what
// was just on screen and a headline does not come round again too soon.
function News({ items }: { items: Dash["news"] }) {
  const [state, setState] = useState<{ trail: Dash["news"]; at: number }>({ trail: [], at: 0 });
  const hold = useRef(0);
  const latest = useRef(items);
  latest.current = items;

  const step = useCallback((by: number, tapped: boolean) => {
    if (tapped) hold.current = Date.now() + NEWS_HOLD_MS;
    setState(({ trail, at }) => {
      if (by < 0) return { trail, at: Math.max(0, at - 1) };
      if (at + 1 < trail.length) return { trail, at: at + 1 };
      const all = latest.current;
      let kept = trail;
      let fresh = all.filter(n => !trail.some(seen => seen.title === n.title));
      if (!fresh.length) {  // everything has been shown: start over, but not with the same one
        kept = trail.slice(-1);
        fresh = all.filter(n => n.title !== kept[0]?.title);
      }
      if (!fresh.length) return { trail, at };
      const grown = [...kept, fresh[Math.floor(Math.random() * fresh.length)]].slice(-40);
      return { trail: grown, at: grown.length - 1 };
    });
  }, []);

  const { trail, at } = state;
  useEffect(() => {
    if (!trail.length && items.length) step(1, false);
  }, [items.length, trail.length, step]);
  useEffect(() => {
    const timer = setInterval(() => { if (Date.now() > hold.current) step(1, false); }, NEWS_EVERY_MS);
    return () => clearInterval(timer);
  }, [step]);

  const shown = trail[Math.min(at, trail.length - 1)];
  if (!shown) return <p className="dd-quiet">No headlines yet.</p>;
  return (
    <>
      <button className="arrow" aria-label="Previous headline" disabled={at <= 0} onClick={() => step(-1, true)}>‹</button>
      <div className="story" key={shown.title}>
        <small>{shown.source}{shown.age && ` · ${shown.age}`}</small>
        <p>{shown.title}</p>
      </div>
      <button className="arrow" aria-label="Next headline" onClick={() => step(1, true)}>›</button>
    </>
  );
}

function Chips({ dash }: { dash: Dash }) {
  if (!dash.games.length && !dash.snow.some(s => !/^0\D/.test(s.new))) return null;
  return (
    <div className="dd-chips">
      {dash.games.slice(0, 2).map((g, i) => {
        const colors = g.colors.filter(c => /^#[0-9a-f]{6}$/i.test(c));
        return (
          <span className={"chip" + (g.state === "in" ? " live" : "")} key={i}>
            <i style={{ background: colors.length > 1 ? `linear-gradient(${colors[0]} 50%, ${colors[1]} 50%)` : colors[0] }} />
            <span><b>{g.line1}</b><small>{g.line2}</small></span>
          </span>
        );
      })}
      {dash.snow.filter(s => !/^0\D/.test(s.new)).slice(0, 2).map(s => (
        <span className="chip snow" key={s.name}>
          <span><b>{s.new} · {s.name}</b><small>{s.detail}</small></span>
        </span>
      ))}
    </div>
  );
}

function Home({ dash }: { dash: Dash }) {
  return (
    <div className="dd-home">
      <section className="head"><Clock zone={dash.time.timezone} /><Chips dash={dash} /></section>
      <section className="agenda"><Agenda dash={dash} /></section>
      <section className="weather"><Weather dash={dash} /></section>
      <section className="news"><News items={dash.news} /></section>
    </div>
  );
}

// ---- the other screens -----------------------------------------------------------------------

function Screen({ title, note, zone, children }: { title: string; note?: string; zone?: string; children: ReactNode }) {
  return (
    <div className="dd-screen">
      <header><h1>{title}</h1>{note && <span className="note">{note}</span>}<Clock zone={zone} small /></header>
      <div className="body">{children}</div>
    </div>
  );
}

function Tasks({ dash }: { dash: Dash }) {
  const t = dash.tasks!;
  return (
    <Screen title="Tasks" note={t.total ? `${t.total} open` : undefined} zone={dash.time.timezone}>
      {!t.lists.length && <p className="dd-quiet center">No open tasks.</p>}
      <div className="dd-tasks">
        {t.lists.map((list, n) => (
          <div key={n}>
            {t.lists.length > 1 && <h2>{list.title}</h2>}
            {list.items.map((item, i) => (
              <div className={"task" + (item.indent ? " sub" : "")} key={i}>
                <i /><span>{item.title}</span>{item.due && <small className={item.tone}>{item.due}</small>}
              </div>
            ))}
          </div>
        ))}
        {t.more > 0 && <p className="dd-quiet">and {t.more} more</p>}
      </div>
    </Screen>
  );
}

function Markets({ dash }: { dash: Dash }) {
  const s = dash.stocks!;
  const y = (v: number) => 46 - v * 0.42;
  return (
    <Screen title="Markets" note={s.open ? "Open" : "Closed"} zone={dash.time.timezone}>
      <div className="dd-markets">
        {s.items.map(i => (
          <div className="card" key={i.symbol}>
            <small>{i.name || i.symbol}</small>
            <b>{i.price}</b>
            <span className={i.direction}>{i.change}</span>
            <svg viewBox="0 0 100 50" preserveAspectRatio="none" className={i.direction}>
              {i.baseline != null && (
                <line x1="0" x2="100" y1={y(i.baseline)} y2={y(i.baseline)} stroke="currentColor" strokeOpacity=".4"
                  strokeDasharray="2 3" vectorEffect="non-scaling-stroke" />
              )}
              {(i.points || []).length > 1 && (
                <polyline fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinejoin="round" vectorEffect="non-scaling-stroke"
                  points={i.points.map((v, n) => `${((n * 100) / (i.points.length - 1)).toFixed(1)},${y(v).toFixed(1)}`).join(" ")} />
              )}
            </svg>
          </div>
        ))}
      </div>
    </Screen>
  );
}

function Photo({ active, zone }: { active: boolean; zone?: string }) {
  const [shown, setShown] = useState<{ id: string; caption: string } | null>(null);
  useEffect(() => {
    if (!active) return;
    let list: { id: string; caption: string }[] = [];
    let stop = false;
    const next = async () => {
      try {
        if (!list.length) list = (await (await fetch("/api/photos")).json()).photos;
        if (!stop && list.length) setShown(list[Math.floor(Math.random() * list.length)]);
      } catch { /* keep the photo already showing */ }
    };
    next();
    const timer = setInterval(next, 30_000);
    return () => { stop = true; clearInterval(timer); };
  }, [active]);
  if (!shown) return <div className="dd-photo" />;
  // Asked for at this screen's own size, so the server sends no more than it can show.
  const scale = Math.min(window.devicePixelRatio || 1, 2);
  const w = Math.min(4096, Math.round(window.innerWidth * scale)), h = Math.min(4096, Math.round(window.innerHeight * scale));
  return (
    <div className="dd-photo">
      <img alt="" key={shown.id} src={`/api/photo/${encodeURIComponent(shown.id)}?w=${w}&h=${h}`} />
      <Clock zone={zone} small />
      {shown.caption && <span className="caption">{shown.caption}</span>}
    </div>
  );
}

// ---- the whole display -------------------------------------------------------------------------

export default function Display() {
  const [dash, setDash] = useState<Dash | null>(null);
  const [lost, setLost] = useState(false);
  const [page, setPage] = useState(0);
  const [snoozed, setSnoozed] = useState(0);
  const [drift, setDrift] = useState({ x: 0, y: 0 });
  const touched = useRef(0);
  const turned = useRef(Date.now());
  const press = useRef<{ x: number; y: number } | null>(null);

  useEffect(() => {
    document.title = "Desk display";
    const load = () => getDash().then(d => { setDash(d); setLost(false); }, () => setLost(true));
    load();
    const timer = setInterval(load, 30_000);
    return () => clearInterval(timer);
  }, []);

  // Screens with nothing to show are left out, so a swipe never lands on an empty one.
  const pages = useMemo<Page[]>(() => {
    const list: Page[] = ["dashboard"];
    if (dash?.tasks) list.push("tasks");
    if (dash?.stocks?.items.length) list.push("markets");
    if (dash?.photos.count) list.push("photo");
    return list;
  }, [dash?.tasks != null, dash?.stocks?.items.length, dash?.photos.count]); // eslint-disable-line react-hooks/exhaustive-deps
  const at = Math.min(page, pages.length - 1);
  const go = useCallback((to: number) => { turned.current = Date.now(); setPage(to); }, []);

  // Changing screens by itself, as set under "Desk display…" on the start page. A touch holds
  // the current screen for a while.
  const rotation = dash?.display.rotation;
  // ?night=1 on the address shows the night clock at any hour, to see how it looks.
  const forced = new URLSearchParams(window.location.search).get("night") === "1";
  const night = (!!dash?.night || forced) && Date.now() > snoozed;
  useEffect(() => {
    if (!rotation?.seconds || night) return;
    const timer = setInterval(() => {
      const stay = rotation.seconds * 1000;
      if (Date.now() - turned.current < stay) return;
      if (Date.now() - touched.current < Math.max(stay, TOUCH_HOLD_MS)) return;
      const order = pages.map((name, i) => (rotation.screens.includes(name) ? i : -1)).filter(i => i >= 0);
      if (!order.length) return;
      const next = order[(order.indexOf(at) + 1) % order.length];
      if (next !== at) go(next);
    }, 1000);
    return () => clearInterval(timer);
  }, [rotation?.seconds, rotation?.screens.join(), night, pages, at, go]); // eslint-disable-line react-hooks/exhaustive-deps

  // An always-on screen (above all an OLED one) keeps a ghost of anything that never moves, so
  // everything shifts by a few pixels every couple of minutes.
  useEffect(() => {
    const timer = setInterval(() => setDrift({ x: Math.round(Math.random() * 12 - 6), y: Math.round(Math.random() * 12 - 6) }), 120_000);
    return () => clearInterval(timer);
  }, []);

  // Keep the screen awake where the browser allows a page to ask (it needs a secure address;
  // elsewhere the phone's own "stay awake" setting or a kiosk browser does this).
  useEffect(() => {
    let lock: { release: () => Promise<void> } | null = null;
    const ask = async () => {
      try {
        const wake = (navigator as unknown as { wakeLock?: { request: (kind: "screen") => Promise<typeof lock> } }).wakeLock;
        if (wake && document.visibilityState === "visible") lock = await wake.request("screen");
      } catch { /* not allowed here */ }
    };
    ask();
    document.addEventListener("visibilitychange", ask);
    return () => { document.removeEventListener("visibilitychange", ask); lock?.release().catch(() => {}); };
  }, []);

  const down = (e: React.PointerEvent) => { press.current = { x: e.clientX, y: e.clientY }; };
  const up = (e: React.PointerEvent) => {
    touched.current = Date.now();
    // On a phone or tablet the first touch takes the page full screen, with no browser bars.
    if (window.matchMedia("(pointer: coarse)").matches && !document.fullscreenElement) {
      document.documentElement.requestFullscreen?.({ navigationUI: "hide" }).catch(() => {});
    }
    const from = press.current;
    press.current = null;
    if (!from) return;
    const dx = e.clientX - from.x, dy = e.clientY - from.y;
    if (Math.abs(dx) > 60 && Math.abs(dx) > 2 * Math.abs(dy)) {
      const to = at + (dx < 0 ? 1 : -1);
      if (to >= 0 && to < pages.length) go(to);
    }
  };

  if (!dash) {
    return <div className="dd"><p className="dd-quiet center">{lost ? "Can't reach the server" : "Connecting to the server…"}</p></div>;
  }
  return (
    <div className="dd" onPointerDown={down} onPointerUp={up} onPointerCancel={() => (press.current = null)}>
      <div className="dd-drift" style={{ transform: `translate(${drift.x}px, ${drift.y}px)` }}>
        <div className="dd-pages" style={{ transform: `translateX(${-at * 100}%)` }}>
          {pages.map((name, i) => (
            <div className="dd-page" key={name} aria-hidden={i !== at}>
              {name === "dashboard" && <Home dash={dash} />}
              {name === "tasks" && <Tasks dash={dash} />}
              {name === "markets" && <Markets dash={dash} />}
              {name === "photo" && <Photo active={i === at} zone={dash.time.timezone} />}
            </div>
          ))}
        </div>
      </div>
      {pages.length > 1 && (
        <div className="dd-dots">{pages.map((name, i) => <i key={name} className={i === at ? "on" : ""} />)}</div>
      )}
      {lost && <div className="dd-lost">Can't reach the server. Showing what was last received.</div>}
      {night && (
        <div className="dd-night" onPointerUp={e => { e.stopPropagation(); setSnoozed(Date.now() + SNOOZE_MS); }}>
          <div style={{ transform: `translate(${drift.x * 6}px, ${drift.y * 6}px)` }}>
            <Clock zone={dash.time.timezone} />
            <small>Touch to wake</small>
          </div>
        </div>
      )}
    </div>
  );
}
