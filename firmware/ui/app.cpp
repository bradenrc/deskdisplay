#include "app.h"

#include <cstdio>
#include <cstring>

#include "desk_platform.h"
#include "theme.h"

namespace {

constexpr uint32_t POLL_MS = 30 * 1000;

lv_obj_t* tileview;
lv_obj_t* tiles[app::PAGE_COUNT];
Model model;
long long sync_epoch = 0;
uint32_t sync_ms = 0;
bool synced = false;

// Night clock: a black layer over everything, with the time in dark grey.
constexpr uint32_t SNOOZE_MS = 10 * 60 * 1000;
constexpr int NIGHT_BACKLIGHT = 12;  // percent
lv_obj_t *night_box, *night_time, *night_date;
uint32_t snoozed_at = 0;
bool snoozed = false, night_forced = false;

void night_refresh() {
    if (snoozed && plat::millis() - snoozed_at > SNOOZE_MS) snoozed = false;
    if (!(model.night || night_forced)) snoozed = false;  // a new night starts un-snoozed
    bool show = (model.night || night_forced) && !snoozed;
    if (!show) {
        lv_obj_add_flag(night_box, LV_OBJ_FLAG_HIDDEN);
        return;
    }
    lv_obj_remove_flag(night_box, LV_OBJ_FLAG_HIDDEN);
    char text[16];
    app::clock_text(text, sizeof text);
    if (strcmp(lv_label_get_text(night_time), text) != 0) lv_label_set_text(night_time, text);
}

void night_build() {
    night_box = make_box(lv_layer_top());
    lv_obj_set_size(night_box, SCREEN_W, SCREEN_H);
    lv_obj_set_style_bg_color(night_box, col(0x000000), 0);
    lv_obj_set_style_bg_opa(night_box, LV_OPA_COVER, 0);
    lv_obj_add_flag(night_box, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_flag(night_box, LV_OBJ_FLAG_HIDDEN);
    lv_obj_add_event_cb(
        night_box,
        [](lv_event_t*) {  // any touch: back to the dashboard for a while
            snoozed = true;
            snoozed_at = plat::millis();
            lv_obj_add_flag(night_box, LV_OBJ_FLAG_HIDDEN);
        },
        LV_EVENT_PRESSED, nullptr);
    // With the backlight turned right down the digits can be drawn brighter and stay gentle.
    night_time = make_label(night_box, &font_clock_140, 0x8A8780);
    lv_obj_align(night_time, LV_ALIGN_CENTER, 0, -10);
    night_date = make_label(night_box, &font_text_20, 0x5F5E5A, "Touch to wake");
    lv_obj_align(night_date, LV_ALIGN_CENTER, 0, 90);
}

// Moves through the screens chosen on the start page, each staying up for the set time.
// A touch holds the screen where it is for a while, so it never changes under a finger.
const char* const PAGE_NAMES[app::PAGE_COUNT] = {"dashboard", "tasks", "markets", "photo", "aquarium", "house"};
constexpr uint32_t TOUCH_HOLD_MS = 60 * 1000;
uint32_t page_since = 0;
int page_seen = 0;

// Which screens a swipe reaches depends on the mode set on the start page: the desk screens,
// only the House screen, or all of them. Screens switched off for this board are left out.
bool offered(int page) {
    for (const std::string& name : model.hidden_screens) {
        if (name == PAGE_NAMES[page]) return false;
    }
    if (model.mode == "house") return page == app::PAGE_HOUSE;
    if (model.mode == "both") return true;
    return page != app::PAGE_HOUSE;
}

// In "tap" mode the House screen is not among the swiped screens: three quick taps anywhere
// open it, and three quick taps on an empty part of it go back to where you were.
bool tap_mode() { return model.mode == "tap"; }
int return_page = app::PAGE_DASHBOARD;

void triple_tap(lv_obj_t* touched) {
    if (!tap_mode() || !lv_obj_has_flag(night_box, LV_OBJ_FLAG_HIDDEN)) return;
    if (app::active_page() != app::PAGE_HOUSE) {
        return_page = app::active_page();
        app::show_page(app::PAGE_HOUSE);
    } else if (house::blank(touched)) {
        app::show_page(offered(return_page) ? return_page : app::PAGE_DASHBOARD);
    }
}

bool swipe_held = false;

void rotate() {
    int current = app::active_page();
    if (current != page_seen) {  // a swipe, or our own change: the time starts again
        page_seen = current;
        page_since = plat::millis();
    }
    if (model.rotate_seconds <= 0 || !lv_obj_has_flag(night_box, LV_OBJ_FLAG_HIDDEN)) return;
    uint32_t stay = (uint32_t)model.rotate_seconds * 1000;
    if (plat::millis() - page_since < stay) return;
    if (lv_display_get_inactive_time(nullptr) < LV_MAX(stay, TOUCH_HOLD_MS)) return;

    int order[app::PAGE_COUNT], count = 0, at = -1;
    for (const std::string& name : model.rotate_screens) {
        for (int i = 0; i < app::PAGE_COUNT && count < app::PAGE_COUNT; i++) {
            if (name == PAGE_NAMES[i] && offered(i)) {
                if (i == current) at = count;
                order[count++] = i;
            }
        }
    }
    if (count == 0) return;
    int next = order[(at + 1) % count];  // from a screen outside the list: back to the first
    if (next == current) return;
#ifdef DESK_SIM
    printf("screen: %s -> %s\n", PAGE_NAMES[current], PAGE_NAMES[next]);
    fflush(stdout);
#endif
    lv_tileview_set_tile_by_index(tileview, next, 0, LV_ANIM_OFF);
    page_seen = next;
    page_since = plat::millis();
}

// A swipe is judged from where the finger went down and where it lifted: far enough sideways,
// and clearly more sideways than up or down (so scrolling the task list does not change page).
void watch_swipe(lv_timer_t*) {
    static bool down = false;
    static lv_point_t from, last;
    static uint32_t down_at = 0;
    lv_indev_t* finger = lv_indev_get_next(nullptr);
    if (!finger) return;
    bool pressed = lv_indev_get_state(finger) == LV_INDEV_STATE_PRESSED;
    if (pressed) {
        lv_indev_get_point(finger, &last);
        if (!down) {
            from = last;
            down_at = plat::millis();
        }
    } else if (down) {
        int dx = last.x - from.x, dy = last.y - from.y;
        // Past the last screen comes the first again; screens the mode leaves out are skipped.
        if (!swipe_held && LV_ABS(dx) > 90 && LV_ABS(dx) > 2 * LV_ABS(dy)) {
            int page = app::active_page();
            for (int tries = 0; tries < app::PAGE_COUNT; tries++) {
                page = (page + (dx < 0 ? 1 : app::PAGE_COUNT - 1)) % app::PAGE_COUNT;
                if (offered(page)) break;
            }
            if (offered(page)) app::show_page(page);
        }
        swipe_held = false;
        // Taps: short, still touches. Three in quick succession make a triple tap.
        static int taps = 0;
        static uint32_t last_tap = 0;
        uint32_t now = plat::millis();
        if (LV_ABS(dx) < 24 && LV_ABS(dy) < 24 && now - down_at < 400) {
            taps = now - last_tap < 500 ? taps + 1 : 1;
            last_tap = now;
            if (taps == 3) {
                taps = 0;
                triple_tap(lv_indev_search_obj(lv_screen_active(), &last));
            }
        } else {
            taps = 0;
        }
    }
    down = pressed;
}

void poll(lv_timer_t*) {
    std::vector<uint8_t> body;
    Model fresh;
    if (plat::http_get("/api/dashboard", body) &&
        parse_model((const char*)body.data(), body.size(), fresh)) {
        model = fresh;
        sync_epoch = model.epoch;
        sync_ms = plat::millis();
        synced = true;
        dashboard::update(model);
        tasks::update(model);
        markets::update(model);
        aquarium::update(model);
        night_refresh();
        bool tapped_open = tap_mode() && app::active_page() == app::PAGE_HOUSE;
        if (!offered(app::active_page()) && !tapped_open) {  // settings changed: go to a screen it has
            app::show_page(model.mode == "house" ? app::PAGE_HOUSE : app::PAGE_DASHBOARD);
        }
    } else if (!synced) {
        dashboard::set_status("Can't reach the server");
    }
}

void every_second(lv_timer_t*) {
    dashboard::tick();
    tasks::tick(app::active_page() == app::PAGE_TASKS);
    markets::tick(app::active_page() == app::PAGE_MARKETS);
    photo::tick(app::active_page() == app::PAGE_PHOTO);
    night_refresh();
    rotate();
}

// The aquarium yields to the night clock, which covers every page.
void every_tenth(lv_timer_t*) {
    bool night_showing = !lv_obj_has_flag(night_box, LV_OBJ_FLAG_HIDDEN);
    aquarium::tick(app::active_page() == app::PAGE_AQUARIUM && !night_showing);
    house::tick(app::active_page() == app::PAGE_HOUSE && !night_showing);
    // Outside the aquarium the backlight is full by day and low behind the night clock.
    static int applied = -1;
    if (aquarium::running_now()) {
        applied = -1;  // the tank sets its own level; reapply ours when it stops
    } else {
        int level = night_showing ? NIGHT_BACKLIGHT : 100;
        if (level != applied) {
            plat::backlight(level);
            applied = level;
        }
    }
}

void headline(lv_timer_t*) { dashboard::next_headline(); }

}  // namespace

namespace app {

void init() {
    lv_obj_t* screen = lv_screen_active();
    lv_obj_set_style_bg_color(screen, col(C_BG), 0);

    tileview = lv_tileview_create(screen);
    lv_obj_set_size(tileview, SCREEN_W, SCREEN_H);
    lv_obj_set_style_bg_color(tileview, col(C_BG), 0);
    lv_obj_set_scrollbar_mode(tileview, LV_SCROLLBAR_MODE_OFF);
    for (int i = 0; i < PAGE_COUNT; i++) {
        // LV_DIR_NONE: pages do not slide under the finger. Redrawing a whole screen many times a
        // second is too slow on the board, so a swipe changes page in one step instead (below).
        tiles[i] = lv_tileview_add_tile(tileview, i, 0, LV_DIR_NONE);
        lv_obj_remove_flag(tiles[i], LV_OBJ_FLAG_SCROLLABLE);
        lv_obj_set_style_bg_color(tiles[i], col(C_BG), 0);
        lv_obj_set_style_bg_opa(tiles[i], LV_OPA_COVER, 0);
    }
    lv_timer_create(watch_swipe, 20, nullptr);
    dashboard::build(tiles[PAGE_DASHBOARD]);
    tasks::build(tiles[PAGE_TASKS]);
    markets::build(tiles[PAGE_MARKETS]);
    photo::build(tiles[PAGE_PHOTO]);
    aquarium::build(tiles[PAGE_AQUARIUM]);
    house::build(tiles[PAGE_HOUSE]);
    night_build();

    lv_timer_ready(lv_timer_create(poll, POLL_MS, nullptr));
    lv_timer_create(every_second, 1000, nullptr);
    lv_timer_create(every_tenth, 100, nullptr);
    lv_timer_create(headline, 8000, nullptr);
}

void show_page(int index) {
    if (index < 0 || index >= PAGE_COUNT) return;
    lv_tileview_set_tile_by_index(tileview, index, 0, LV_ANIM_OFF);
    page_seen = index;
    page_since = plat::millis();
}

void hold_swipe() { swipe_held = true; }

int active_page() {
    lv_obj_t* active = lv_tileview_get_tile_active(tileview);
    for (int i = 0; i < PAGE_COUNT; i++) {
        if (tiles[i] == active) return i;
    }
    return 0;
}

bool local_time(struct tm& out) {
    if (!synced) return false;
    time_t t = (time_t)(sync_epoch + (plat::millis() - sync_ms) / 1000 + model.utc_offset);
    gmtime_r(&t, &out);  // the offset is already applied, so "UTC" here is local time
    return true;
}

void force_night(bool on) {
    night_forced = on;
    night_refresh();
}

void clock_text(char* out, size_t n, const char** ampm) {
    struct tm now;
    if (!local_time(now)) {
        out[0] = 0;
        if (ampm) *ampm = "";
        return;
    }
    snprintf(out, n, "%d:%02d", now.tm_hour % 12 ? now.tm_hour % 12 : 12, now.tm_min);
    if (ampm) *ampm = now.tm_hour < 12 ? "am" : "pm";
}

}  // namespace app
