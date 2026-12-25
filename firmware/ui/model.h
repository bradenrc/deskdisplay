// The data the dashboard shows, parsed from the server's /api/dashboard JSON.
#pragma once
#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

struct Event {
    std::string title, start_label, start_ampm, status;  // status: past | now | soon | upcoming
    int minutes_until = -1;
    int minutes_left = -1;
    std::string leave;          // e.g. "Leave by 1:34 pm  ·  21 min drive"; empty if no drive
    std::string leave_urgency;  // later | soon | now
};

struct Hour {
    std::string label, icon;
    int temp = 0;
};

struct NewsItem {
    std::string title, source, age;
};

// A game, small enough to sit beside the clock: "IU @ WASH" over "Sat 1:30 pm" or "17–24 · 3rd 8:42".
struct Game {
    std::string state, line1, line2;  // state: pre | in | post
    uint32_t colors[2] = {0, 0};      // the followed team's colours
    int color_count = 0;
};

// Fresh snow at a ski area: 4" over "+2" by tomorrow".
struct Snow {
    std::string name, amount, detail, temp;  // temp like "24°", may be empty
};

// One card on the markets page.
struct Stock {
    std::string name, price, change, direction;  // direction: up | down | flat
    std::vector<uint8_t> points;                 // the day's prices scaled to 0..100
    int baseline = -1;                           // yesterday's close on that scale
};

// One line on the tasks page: the name of a list, or a task in it.
struct TaskRow {
    std::string title, due, tone;  // tone: late | today | soon | ""
    bool header = false;
    int indent = 0;  // 1 for a subtask
};

struct Model {
    bool valid = false;
    long long epoch = 0;  // server time when this was fetched
    int utc_offset = 0;   // seconds; lets the device show local time without a timezone table

    bool has_agenda = false;  // false until a calendar link is added on the server
    bool agenda_hidden = false;  // switched off for this screen on the start page
    std::vector<Event> events;
    std::vector<Event> tomorrow;
    std::vector<std::string> all_day;
    std::string free_after;  // e.g. "5:30 pm", empty when nothing is left today

    bool has_weather = false;
    bool has_today = false;  // high/low/sunrise/sunset present
    int temp = 0, high = 0, low = 0;
    int weather_code = -1;  // the weather service's own code for the conditions
    std::string condition, icon, sunrise, sunset;
    int sunrise_min = 7 * 60, sunset_min = 18 * 60;  // minutes after local midnight
    std::vector<Hour> hourly;
    bool has_air = false;
    int aqi = 0, aqi_level = 0;  // level 0 (good) to 5 (hazardous)
    std::string aqi_label;

    float moon_phase = 0;  // 0 new, 0.5 full
    std::string moon_name;

    std::vector<NewsItem> news;
    std::vector<Game> games;
    std::vector<Stock> stocks;
    bool has_tasks = false;  // false until Google Tasks is connected on the server
    std::vector<TaskRow> tasks;
    int tasks_total = 0;  // open tasks in all, which may be more than were sent
    bool market_open = false;
    std::string clock_mode = "sun";  // "sun", "white" or "#rrggbb"
    std::string mode = "desk";  // desk | house | both | tap: where the House screen is
    std::vector<std::string> hidden_screens;  // screens this board does without, by name
    int rotate_seconds = 0;  // how long each screen stays up; 0 = stays where it is put
    std::vector<std::string> rotate_screens;  // the screens to move through, by name
    std::vector<Snow> snow;  // empty unless there has been new snow in the last 48 hours
    int photo_count = 0;
    bool night = false;  // server says it is quiet hours
};

bool parse_model(const char* json, size_t len, Model& out);
