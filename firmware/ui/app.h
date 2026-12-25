// The whole user interface. Both the simulator and the ESP32 call app::init() once after
// LVGL and a display exist, then keep calling lv_timer_handler().
#pragma once
#include <ctime>

#include "lvgl.h"
#include "model.h"

namespace app {
void init();
enum Page { PAGE_DASHBOARD, PAGE_TASKS, PAGE_MARKETS, PAGE_PHOTO, PAGE_AQUARIUM, PAGE_HOUSE, PAGE_COUNT };
void show_page(int index);  // a Page; swiping left and right moves between them
void hold_swipe();           // the finger now down is working a control, not changing page
int active_page();
bool local_time(struct tm& out);            // false until the first reply from the server
void clock_text(char* out, size_t n, const char** ampm = nullptr);  // "10:52"
void force_night(bool on);  // show the night clock regardless of the hour (simulator)
}  // namespace app

namespace dashboard {
void build(lv_obj_t* tile);
void update(const Model& model);
void set_status(const char* text);  // shown in place of the date until data arrives
void tick();                        // once a second
void next_headline();
}  // namespace dashboard

namespace tasks {
void build(lv_obj_t* tile);
void update(const Model& model);
void tick(bool active);  // once a second
}  // namespace tasks

namespace markets {
void build(lv_obj_t* tile);
void update(const Model& model);
void tick(bool active);  // once a second
}  // namespace markets

namespace photo {
constexpr int SECONDS_PER_PHOTO = 30;
void build(lv_obj_t* tile);
void tick(bool active);  // once a second
}  // namespace photo

// The house: Home Assistant devices chosen on the server's setup page, controlled by touch.
namespace house {
void build(lv_obj_t* tile);
void tick(bool active);  // ten times a second
bool blank(lv_obj_t* touched);  // true where a touch lands on no device or section
}  // namespace house

namespace aquarium {
void build(lv_obj_t* tile);
void update(const Model& model);
void tick(bool active);  // ten times a second: starts or stops the tank
bool running_now();
}  // namespace aquarium
