"""Almanac layout: a Chinese tear-off calendar page (通勝日曆) on the left, in
Traditional Chinese, and the week's school lunches on the right, in English.

Chosen with "layout": "almanac" in config.json ("weather" is the old layout).
"""

from datetime import timedelta

from lunar_python import Solar
from opencc import OpenCC
from PIL import Image, ImageDraw

from icons import BLACK, GREY, LIGHT, WHITE
from render import HEIGHT, MARGIN, WIDTH, finish, fit, font, text_width, wrap

SPLIT = 400
WEEKDAYS = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
MONTHS_EN = ["JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE", "JULY",
             "AUGUST", "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER"]
MONTHS_ZH = ["一月", "二月", "三月", "四月", "五月", "六月", "七月", "八月",
             "九月", "十月", "十一月", "十二月"]

# lunar_python speaks Simplified Chinese. s2tw gives 安床 and 作灶 (s2t gives
# the old forms 安牀, 作竈); almanacs write 沖, not 衝.
_cc = OpenCC("s2tw")


def zh(text):
    return _cc.convert(text).replace("衝", "沖")


def almanac_day(day):
    """Everything the left page shows for `day`, already in Traditional Chinese."""
    lunar = Solar.fromYmd(day.year, day.month, day.day).getLunar()
    special = lunar.getFestivals() + lunar.getSolar().getFestivals()
    if lunar.getJieQi():
        special.insert(0, lunar.getJieQi())
    nxt = lunar.getNextJieQi()
    nxt_day = nxt.getSolar()
    return {
        "lunar": zh(f"{lunar.getMonthInChinese()}月{lunar.getDayInChinese()}"),
        "year": zh(f"{lunar.getYearInGanZhi()}年 · 屬{lunar.getYearShengXiao()}"),
        "ganzhi": zh(f"{lunar.getMonthInGanZhi()}月 {lunar.getDayInGanZhi()}日"),
        "special": zh("  ".join(special)),
        "next_term": zh(f"下個節氣：{nxt.getName()} {nxt_day.getMonth()}月{nxt_day.getDay()}日"),
        "yi": [zh(x) for x in lunar.getDayYi()],
        "ji": [zh(x) for x in lunar.getDayJi()],
        "chong": zh(f"沖{lunar.getDayChongShengXiao()} 煞{lunar.getDaySha()}"),
    }


def _centre(d, cx, y, text, f, fill=BLACK, anchor="ms"):
    d.text((cx, y), text, font=f, fill=fill, anchor=anchor)


def _seal(d, x, y, char, size=44):
    """宜 / 忌 in a black circle, like the printed calendar's stamps."""
    d.ellipse([x, y, x + size, y + size], fill=BLACK)
    d.text((x + size / 2, y + size / 2), char, font=font(26, "serif"), fill=WHITE, anchor="mm")


def _wrap_items(items, f, width, max_lines):
    """Lay almanac words out in lines, never splitting a word; '…' if cut."""
    lines, line = [], ""
    for item in items:
        trial = f"{line}  {item}" if line else item
        if line and text_width(trial, f) > width:
            lines.append(line)
            line = item
        else:
            line = trial
    if line:
        lines.append(line)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = fit(lines[-1] + "  …", f, width)
    return lines


def _draw_page(d, now, left, right):
    """The tear-off calendar page."""
    day = now.date()
    info = almanac_day(day)
    cx = (left + right) / 2

    # Month bar, then a double rule as on the printed page.
    d.text((left, 44), f"{day.year}", font=font(24, "bold"), fill=BLACK, anchor="ls")
    _centre(d, cx, 44, MONTHS_EN[day.month - 1], font(24, "bold"))
    d.text((right, 44), MONTHS_ZH[day.month - 1], font=font(24, "serif"), fill=BLACK, anchor="rs")
    d.line([(left, 56), (right, 56)], fill=BLACK, width=3)
    d.line([(left, 61), (right, 61)], fill=BLACK, width=1)

    # Huge day number.
    _centre(d, cx, 262, str(day.day), font(220, "serif"))

    # Weekday (left) and lunar date (right), split by a thin line.
    mid = cx
    d.line([(mid, 284), (mid, 360)], fill=GREY, width=1)
    _centre(d, (left + mid) / 2, 322, WEEKDAYS[day.weekday()], font(34, "serif"))
    _centre(d, (left + mid) / 2, 352, day.strftime("%A").upper(), font(16), GREY)
    _centre(d, (mid + right) / 2, 322, info["lunar"], font(34, "serif"))
    _centre(d, (mid + right) / 2, 352, info["year"], font(16), GREY)

    d.line([(left, 372), (right, 372)], fill=BLACK, width=1)
    # Festival / solar term today, otherwise the next solar term.
    if info["special"]:
        _centre(d, cx, 400, fit(info["special"], font(22, "bold"), right - left), font(22, "bold"))
    else:
        _centre(d, cx, 400, info["next_term"], font(18), GREY)

    # 宜 and 忌.
    f, text_left = font(20), left + 58
    width = right - text_left
    y = 418
    for char, items, lines in (("宜", info["yi"], 3), ("忌", info["ji"], 3)):
        _seal(d, left, y, char)
        rows = _wrap_items(items, f, width, lines) or ["—"]
        for i, row in enumerate(rows):
            d.text((text_left, y + 30 + i * 26), row, font=f, fill=BLACK, anchor="ls")
        y += max(56, 12 + len(rows) * 26) + 8

    d.text((left, 584), f"{info['ganzhi']}  {info['chong']}", font=font(16), fill=GREY, anchor="ls")


def _draw_lunches(d, now, week, left, right):
    """Monday to Friday's school lunches, today's row shaded."""
    today = now.date()
    monday = week[0][0]
    title = "This week's lunch" if monday <= today else "Next week's lunch"
    d.text((left, 44), title, font=font(26, "bold"), fill=BLACK, anchor="ls")
    friday = week[-1][0]
    span = f"{monday.day} {monday:%b} – {friday.day} {friday:%b}"
    d.text((right, 44), span, font=font(17), fill=GREY, anchor="rs")
    d.line([(left, 56), (right, 56)], fill=BLACK, width=3)
    d.line([(left, 61), (right, 61)], fill=BLACK, width=1)

    if not any(lunch for _, lunch in week):
        d.text((left, 110), "No lunch menu for this week yet", font=font(20), fill=GREY, anchor="ls")
        return

    top, bottom = 70, 556
    row_h = (bottom - top) / 5
    width = right - left - 20
    for i, (day, lunch) in enumerate(week):
        y = top + i * row_h
        if day == today:
            d.rounded_rectangle([left, y + 1, right, y + row_h - 1], radius=10, fill=LIGHT)
        elif i and week[i - 1][0] != today:
            d.line([(left + 10, y), (right - 10, y)], fill=LIGHT, width=1)
        x = left + 10
        label = f"{day:%A} {day.day} {day:%b}"
        if day == today:
            label += "  · Today"
        d.text((x, y + 24), label, font=font(19, "bold"), fill=BLACK, anchor="ls")
        if not lunch:
            d.text((x, y + 48), "No menu", font=font(17), fill=GREY, anchor="ls")
            continue
        main = wrap(lunch.main, font(18), width, 2)
        for j, line in enumerate(main):
            d.text((x, y + 46 + j * 21), line, font=font(18), fill=BLACK, anchor="ls")
        if lunch.dessert:
            dy = y + 46 + len(main) * 21
            d.text((x, dy), fit("Dessert: " + lunch.dessert, font(16), width),
                   font=font(16), fill=BLACK if day == today else GREY, anchor="ls")


def render_almanac(cfg, now, week):
    img = Image.new("L", (WIDTH, HEIGHT), WHITE)
    d = ImageDraw.Draw(img)
    right = WIDTH - MARGIN  # the strip past this is left for the battery text

    _draw_page(d, now, MARGIN, SPLIT - 18)
    d.line([(SPLIT, 24), (SPLIT, 576)], fill=GREY, width=1)
    _draw_lunches(d, now, week, SPLIT + 18, right)

    stamp = f"Updated {now.day} {now:%b} {now:%H:%M}"
    d.text((right, 584), stamp, font=font(15), fill=GREY, anchor="rs")
    return finish(img, cfg)


def lunch_week_start(today):
    """This week's Monday; from Saturday on, next week's."""
    monday = today - timedelta(days=today.weekday())
    return monday + timedelta(days=7) if today.weekday() >= 5 else monday
