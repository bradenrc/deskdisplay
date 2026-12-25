// House page: Home Assistant devices as large touch tiles, a section at a time.
// The sections down the left are the ones named on the server's setup page.
#include <ArduinoJson.h>

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include "app.h"
#include "desk_platform.h"
#include "theme.h"

namespace {

struct Device {
    std::string id, kind, name, state;  // kind: toggle | climate | media | run
    bool on = false, ok = true;
    int level = -1;  // brightness or volume, 0 to 100; -1 when the device has none
    bool has_target = false;
    float target = 0, step = 1, low = 40, high = 104;
};

struct Section {
    std::string title;
    std::vector<Device> devices;
};

constexpr int RAIL_W = 236, PAD = 16, GAP = 14, COLS = 3;
constexpr int PANE_X = RAIL_W + 4, PANE_Y = 18, PANE_W = SCREEN_W - PANE_X - 8, PANE_H = SCREEN_H - 2 * PANE_Y;
constexpr int TILE_W = (PANE_W - 12 - (COLS - 1) * GAP) / COLS, TILE_H = 172, CTRL_H = 56;
constexpr uint32_t POLL_MS = 2000, RETRY_MS = 10000;
constexpr uint32_t SETTLE_MS = 3000;  // after a tap, how long before the server's word is taken again

#define C_TILE_ON 0x3A2E14     // a light that is on
#define C_TILE_HEAT 0x3B2217   // a thermostat that is heating or cooling
#define C_TILE_PLAY 0x14303C   // a speaker that is playing
#define C_CTRL 0x2A2A28        // the control strip along the bottom of a tile
#define C_CTRL_DOWN 0x3D3D3A

lv_obj_t *page, *rail, *pane, *clock_lbl, *hint;
std::vector<Section> sections;
std::string shown;  // the server's last answer, so an unchanged house is left alone
size_t selected = 0;
bool dirty = true, connected = false, reached = false;
uint32_t fetched_at = 0, settle_until = 0, wait_ms = 0;

Device* device_at(lv_event_t* e) {
    size_t index = (size_t)(uintptr_t)lv_event_get_user_data(e);
    if (selected >= sections.size() || index >= sections[selected].devices.size()) return nullptr;
    return &sections[selected].devices[index];
}

// Tells the server, and shows the change straight away without waiting for it to come back.
void send(const Device& d, const char* action, float value, bool with_value) {
    char body[200];
    if (with_value) {
        snprintf(body, sizeof body, "{\"id\":\"%s\",\"action\":\"%s\",\"value\":%g}", d.id.c_str(), action, value);
    } else {
        snprintf(body, sizeof body, "{\"id\":\"%s\",\"action\":\"%s\"}", d.id.c_str(), action);
    }
    plat::http_post("/api/house/act", body);
    settle_until = plat::millis() + SETTLE_MS;
    dirty = true;
}

void percent(Device& d) {
    char text[8];
    snprintf(text, sizeof text, "%d%%", d.level);
    d.state = text;
}

void on_tile(lv_event_t* e) {  // a tap anywhere on a tile outside its controls
    Device* d = device_at(e);
    if (!d || !d->ok || d->kind == "climate") return;
    if (d->kind == "toggle") {
        d->on = !d->on;
        if (d->level >= 0) {
            d->level = d->on ? LV_MAX(d->level, 100) : 0;
            percent(*d);
        }
        if (!d->on) d->state = "Off";
        else if (d->level < 0) d->state = "On";
    } else if (d->kind == "media") {
        d->on = !d->on;
    }
    send(*d, "toggle", 0, false);
}

void on_slide(lv_event_t* e) {
    Device* d = device_at(e);
    if (!d) return;
    if (lv_event_get_code(e) == LV_EVENT_PRESSED) {
        app::hold_swipe();  // dragging a slider sideways is not a change of page
        return;
    }
    d->level = lv_slider_get_value((lv_obj_t*)lv_event_get_target(e));
    if (d->kind == "toggle") {
        d->on = d->level > 0;
        if (d->on) percent(*d);
        else d->state = "Off";
    }
    send(*d, "level", (float)d->level, true);
}

void on_step(lv_event_t* e, int direction) {
    Device* d = device_at(e);
    if (!d || !d->has_target) return;
    float next = d->target + direction * d->step;
    if (next < d->low || next > d->high) return;
    d->target = next;
    send(*d, "target", next, true);
}

lv_obj_t* strip(lv_obj_t* parent, int x, int y, int w, uint32_t hex) {
    lv_obj_t* box = make_box(parent);
    lv_obj_set_pos(box, x, y);
    lv_obj_set_size(box, w, CTRL_H);
    lv_obj_set_style_radius(box, 14, 0);
    tint(box, hex);
    return box;
}

lv_obj_t* button(lv_obj_t* parent, int x, int y, int w, const char* text, const lv_font_t* font, size_t index,
                 lv_event_cb_t pressed) {
    lv_obj_t* box = strip(parent, x, y, w, C_CTRL);
    lv_obj_set_style_bg_color(box, col(C_CTRL_DOWN), LV_STATE_PRESSED);
    lv_obj_add_flag(box, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_set_ext_click_area(box, 6);
    lv_obj_add_event_cb(box, pressed, LV_EVENT_CLICKED, (void*)(uintptr_t)index);
    lv_obj_center(make_label(box, font, C_TEXT, text));
    return box;
}

// A wide bar that fills from the left, like the ones in Home Assistant: easy to hit with a thumb.
lv_obj_t* slider(lv_obj_t* parent, int x, int y, int w, const Device& d, size_t index, uint32_t fill) {
    lv_obj_t* bar = lv_slider_create(parent);
    lv_obj_set_pos(bar, x, y);
    lv_obj_set_size(bar, w, CTRL_H);
    lv_slider_set_range(bar, 0, 100);
    lv_slider_set_value(bar, d.level, LV_ANIM_OFF);
    lv_obj_set_style_radius(bar, 14, 0);
    lv_obj_set_style_radius(bar, 14, LV_PART_INDICATOR);
    lv_obj_set_style_bg_color(bar, col(C_CTRL), 0);
    lv_obj_set_style_bg_opa(bar, LV_OPA_COVER, 0);
    lv_obj_set_style_bg_color(bar, col(fill), LV_PART_INDICATOR);
    lv_obj_set_style_bg_opa(bar, LV_OPA_COVER, LV_PART_INDICATOR);
    lv_obj_set_style_bg_opa(bar, LV_OPA_TRANSP, LV_PART_KNOB);
    lv_obj_set_style_pad_all(bar, 0, LV_PART_KNOB);
    lv_obj_add_event_cb(bar, on_slide, LV_EVENT_PRESSED, (void*)(uintptr_t)index);
    lv_obj_add_event_cb(bar, on_slide, LV_EVENT_RELEASED, (void*)(uintptr_t)index);
    return bar;
}

void add_tile(const Device& d, size_t index) {
    int inner = TILE_W - 2 * PAD, bottom = TILE_H - PAD - CTRL_H;
    lv_obj_t* box = make_box(pane);
    lv_obj_set_pos(box, (int)(index % COLS) * (TILE_W + GAP), (int)(index / COLS) * (TILE_H + GAP));
    lv_obj_set_size(box, TILE_W, TILE_H);
    lv_obj_set_style_radius(box, 18, 0);
    uint32_t lit = d.kind == "climate" ? C_TILE_HEAT : d.kind == "media" ? C_TILE_PLAY : C_TILE_ON;
    tint(box, d.on && d.ok ? lit : C_PANEL);
    lv_obj_add_flag(box, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_event_cb(box, on_tile, LV_EVENT_CLICKED, (void*)(uintptr_t)index);

    lv_obj_t* name = make_label(box, &font_text_20, d.ok ? C_TEXT : C_DIM, d.name.c_str());
    lv_obj_set_pos(name, PAD, 14);
    lv_obj_set_width(name, inner);
    lv_label_set_long_mode(name, LV_LABEL_LONG_DOT);
    lv_obj_set_height(name, lv_font_get_line_height(&font_text_20));
    uint32_t tone = !d.ok ? C_RED_TEXT : d.on && d.kind == "toggle" ? C_AMBER_TEXT : C_MUTED;
    lv_obj_t* state = make_label(box, &font_text_18, tone, d.state.c_str());
    lv_obj_set_pos(state, PAD, 44);
    lv_obj_set_width(state, inner);
    lv_label_set_long_mode(state, LV_LABEL_LONG_DOT);
    lv_obj_set_height(state, lv_font_get_line_height(&font_text_18));
    if (!d.ok) return;

    if (d.kind == "climate") {
        if (!d.has_target) return;
        button(box, PAD, bottom, 70, "–", &font_text_28, index, [](lv_event_t* e) { on_step(e, -1); });
        button(box, TILE_W - PAD - 70, bottom, 70, "+", &font_text_28, index, [](lv_event_t* e) { on_step(e, 1); });
        char text[16];
        snprintf(text, sizeof text, "%g°", d.target);
        lv_obj_t* target = make_label(box, &font_text_28, C_TEXT, text);
        lv_obj_align(target, LV_ALIGN_TOP_MID, 0, bottom + (CTRL_H - lv_font_get_line_height(&font_text_28)) / 2);
    } else if (d.kind == "media") {
        button(box, PAD, bottom, 84, d.on ? "Pause" : "Play", &font_text_18, index, on_tile);
        if (d.level >= 0) slider(box, PAD + 84 + 10, bottom, inner - 84 - 10, d, index, 0x2E9BD6);
    } else if (d.kind == "toggle" && d.level >= 0) {
        slider(box, PAD, bottom, inner, d, index, C_AMBER);
    } else {  // a plain switch, or something to run: the strip is only a picture of the state
        const char* text = d.kind == "run" ? "Run" : d.on ? "On" : "Off";
        lv_obj_t* pill = strip(box, PAD, bottom, inner, d.on ? C_AMBER : C_CTRL);
        lv_obj_center(make_label(pill, &font_text_20, d.on ? 0x2B1D05 : C_MUTED, text));
    }
}

void on_section(lv_event_t* e) {
    selected = (size_t)(uintptr_t)lv_event_get_user_data(e);
    lv_obj_scroll_to_y(pane, 0, LV_ANIM_OFF);
    dirty = true;
}

void draw() {
    dirty = false;
    lv_obj_clean(rail);
    lv_obj_clean(pane);
    if (sections.empty()) {
        lv_label_set_text(hint, !reached      ? "Can't reach the server."
                                : !connected ? "Connect Home Assistant on the server's setup page."
                                             : "Choose devices for this screen on the server's setup page.");
        lv_obj_remove_flag(hint, LV_OBJ_FLAG_HIDDEN);
        return;
    }
    lv_obj_add_flag(hint, LV_OBJ_FLAG_HIDDEN);
    if (selected >= sections.size()) selected = 0;

    int count = (int)sections.size();
    int room = SCREEN_H - 96 - 12, each = LV_MIN(66, room / count - 8);
    for (int i = 0; i < count; i++) {
        bool here = (size_t)i == selected;
        lv_obj_t* tab = make_box(rail);
        lv_obj_set_pos(tab, 12, i * (each + 8));
        lv_obj_set_size(tab, RAIL_W - 24, each);
        lv_obj_set_style_radius(tab, 14, 0);
        tint(tab, here ? C_NEWS_BTN : C_BG);
        lv_obj_add_flag(tab, LV_OBJ_FLAG_CLICKABLE);
        lv_obj_add_event_cb(tab, on_section, LV_EVENT_CLICKED, (void*)(uintptr_t)i);
        lv_obj_t* name = make_label(tab, &font_text_20, here ? C_TEXT : C_MUTED, sections[i].title.c_str());
        lv_obj_set_width(name, RAIL_W - 24 - 28);
        lv_label_set_long_mode(name, LV_LABEL_LONG_DOT);
        lv_obj_set_height(name, lv_font_get_line_height(&font_text_20));
        lv_obj_align(name, LV_ALIGN_LEFT_MID, 14, 0);
        int lit = 0;  // how many things in the section are on, as a small count at the right
        for (const Device& d : sections[i].devices) lit += d.on && d.ok;
        if (lit) {
            lv_obj_set_width(name, RAIL_W - 24 - 28 - 26);
            char text[8];
            snprintf(text, sizeof text, "%d", lit);
            lv_obj_align(make_label(tab, &font_text_18, C_AMBER_TEXT, text), LV_ALIGN_RIGHT_MID, -14, 0);
        }
    }
    const std::vector<Device>& devices = sections[selected].devices;
    for (size_t i = 0; i < devices.size(); i++) add_tile(devices[i], i);
}

bool parse(const std::vector<uint8_t>& body) {
    JsonDocument doc;
    if (deserializeJson(doc, (const char*)body.data(), body.size())) return false;
    connected = doc["connected"] | false;
    std::vector<Section> fresh;
    for (JsonObjectConst s : doc["sections"].as<JsonArrayConst>()) {
        Section section;
        section.title = s["title"] | "";
        for (JsonObjectConst t : s["tiles"].as<JsonArrayConst>()) {
            Device d;
            d.id = t["id"] | "";
            d.kind = t["kind"] | "toggle";
            d.name = t["name"] | "";
            d.state = t["state"] | "";
            d.on = t["on"] | false;
            d.ok = t["ok"] | true;
            d.level = t["level"] | -1;
            d.has_target = !t["target"].isNull();
            d.target = t["target"] | 0.0f;
            d.step = t["step"] | 1.0f;
            d.low = t["min"] | 40.0f;
            d.high = t["max"] | 104.0f;
            section.devices.push_back(d);
        }
        fresh.push_back(section);
    }
    sections = fresh;
    return true;
}

void fetch() {
    std::vector<uint8_t> body;
    fetched_at = plat::millis();
    if (!plat::http_get("/api/house", body)) {
        wait_ms = RETRY_MS;  // the server is away: ask less often, the screen stalls while it waits
        if (!reached) dirty = true;
        return;
    }
    wait_ms = POLL_MS;
    reached = true;
    std::string now((const char*)body.data(), body.size());
    if (now == shown) return;
    if (parse(body)) {
        shown = now;
        dirty = true;
    }
}

bool finger_down() {
    lv_indev_t* finger = lv_indev_get_next(nullptr);
    return finger && lv_indev_get_state(finger) == LV_INDEV_STATE_PRESSED;
}

}  // namespace

namespace house {

void build(lv_obj_t* t) {
    page = t;
    clock_lbl = make_label(t, &font_text_40, C_MUTED);
    lv_obj_set_pos(clock_lbl, 24, 24);
    rail = make_box(t);
    lv_obj_set_pos(rail, 0, 96);
    lv_obj_set_size(rail, RAIL_W, SCREEN_H - 96);

    pane = make_box(t);
    lv_obj_set_pos(pane, PANE_X, PANE_Y);
    lv_obj_set_size(pane, PANE_W, PANE_H);
    lv_obj_add_flag(pane, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scroll_dir(pane, LV_DIR_VER);
    lv_obj_set_scrollbar_mode(pane, LV_SCROLLBAR_MODE_AUTO);
    lv_obj_set_style_bg_color(pane, col(C_FAINT), LV_PART_SCROLLBAR);
    lv_obj_set_style_bg_opa(pane, LV_OPA_COVER, LV_PART_SCROLLBAR);
    lv_obj_set_style_width(pane, 5, LV_PART_SCROLLBAR);
    lv_obj_set_style_radius(pane, 3, LV_PART_SCROLLBAR);

    hint = make_label(t, &font_text_20, C_MUTED);
    lv_obj_align(hint, LV_ALIGN_CENTER, 0, 0);
#ifdef DESK_SIM  // DESK_HOUSE_SECTION=2 opens on the third section, for screenshots
    if (const char* at = getenv("DESK_HOUSE_SECTION")) selected = (size_t)atoi(at);
#endif
    lv_obj_add_flag(hint, LV_OBJ_FLAG_HIDDEN);
}

bool blank(lv_obj_t* touched) { return !touched || touched == pane || touched == rail || touched == page; }

void tick(bool active) {
    if (!active) return;
    char text[16];
    app::clock_text(text, sizeof text);
    if (strcmp(lv_label_get_text(clock_lbl), text) != 0) lv_label_set_text(clock_lbl, text);

    // Nothing is fetched or redrawn under a finger: a tile must not move or change mid-touch.
    if (finger_down()) return;
    uint32_t now = plat::millis();
    bool settling = (int32_t)(settle_until - now) > 0;
    if (!settling && (fetched_at == 0 || now - fetched_at >= wait_ms)) fetch();
    if (dirty) draw();
}

}  // namespace house
