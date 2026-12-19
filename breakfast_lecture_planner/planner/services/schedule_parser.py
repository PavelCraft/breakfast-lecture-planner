import re
from dataclasses import dataclass
from datetime import date, timedelta

from bs4 import BeautifulSoup, Tag


DAY_MARKER = re.compile(
    r"^(\d{1,2})\s*d\s*\.\s*(pirmadienis|antradienis|trečiadienis|ketvirtadienis|penktadienis|šeštadienis|sekmadienis)$",
    re.I,
)
WEEKDAYS = {
    "pirmadienis": 0,
    "antradienis": 1,
    "trečiadienis": 2,
    "ketvirtadienis": 3,
    "penktadienis": 4,
    "šeštadienis": 5,
    "sekmadienis": 6,
}
WEEK_SEPARATORS = ("-", "‐", "‑", "‒", "–", "—", "―", "−", "№", "#", "no", "n°")


class ScheduleStructureError(ValueError):
    def __init__(self, messages, *, readable_days=()):
        self.messages = list(messages)
        self.readable_days = readable_days
        super().__init__("\n".join(self.messages))


@dataclass(frozen=True)
class ParsedDay:
    date: date
    content: str


@dataclass
class ParsedSchedule:
    soup: BeautifulSoup
    days: list[ParsedDay]
    week_blocks: list[tuple[date, list[Tag]]]


def _text(tag):
    return " ".join(tag.get_text(" ", strip=True).split())


def parse_week_number(text):
    compact = "".join(text.casefold().split())
    for prefix in ("savaitė", "savaite"):
        if not compact.startswith(prefix):
            continue
        remainder = compact[len(prefix) :]
        for separator in WEEK_SEPARATORS:
            if remainder.startswith(separator):
                number = remainder[len(separator) :]
                if number.isdigit() and 1 <= len(number) <= 2:
                    return int(number)
    return None


def _top_level_tag(tag, soup):
    current = tag
    while current.parent is not soup and isinstance(current.parent, Tag):
        current = current.parent
    return current


def _without_trailing_week_separator(nodes):
    """Exclude an <hr> and empty spacer headings placed between two weeks."""
    separator = len(nodes)
    while separator and nodes[separator - 1].name != "hr" and not _text(nodes[separator - 1]):
        separator -= 1
    if separator and nodes[separator - 1].name == "hr":
        return nodes[: separator - 1]
    return nodes


def _week_monday(week_number, reference):
    candidates = []
    for year in range(reference.year - 1, reference.year + 2):
        try:
            monday = date.fromisocalendar(year, week_number, 1)
        except ValueError:
            continue
        candidates.append(monday)
    if not candidates:
        raise ScheduleStructureError(
            [f"Проверьте номер недели №{week_number} и укажите номер, соответствующий её датам."]
        )
    current_monday = reference - timedelta(days=reference.weekday())
    return min(candidates, key=lambda value: abs((value - current_monday).days))


def _day_headings(nodes):
    for node in nodes:
        for candidate in [node, *node.find_all(True)]:
            match = DAY_MARKER.fullmatch(_text(candidate).casefold())
            if match:
                yield candidate, match
                break


def _missing_week_heading(headings, monday=None):
    heading, _ = headings[0]
    if monday and len(headings) >= 7 and all(
        WEEKDAYS[match.group(2).casefold()] == index
        and int(match.group(1)) == (monday + timedelta(days=index)).day
        for index, (_, match) in enumerate(headings[:7])
    ):
        return (
            f"Добавьте заголовок «savaitė — {monday.isocalendar().week}» перед "
            f"«{_text(heading)}». Эта неделя начинается {monday:%d.%m.%Y}."
        )
    return f"Добавьте отдельный заголовок недели перед «{_text(heading)}». Сверьте номер недели с её датами."


def parse_schedule(html, reference_date=None, *, require_current_week=True):
    reference_date = reference_date or date.today()
    soup = BeautifulSoup(html or "", "html.parser")
    top_tags = [node for node in soup.contents if isinstance(node, Tag)]
    week_markers = []
    for tag in soup.find_all(True):
        number = parse_week_number(_text(tag))
        if number and not any(
            parse_week_number(_text(child)) for child in tag.find_all(True)
        ):
            week_markers.append((_top_level_tag(tag, soup), number))

    # Один и тот же маркер может совпасть с несколькими предками; оставляем самый внутренний.
    unique_weeks = []
    for marker in week_markers:
        if marker not in unique_weeks:
            unique_weeks.append(marker)
    week_markers = unique_weeks
    errors = []
    if not week_markers:
        headings = list(_day_headings(top_tags))
        raise ScheduleStructureError(
            [_missing_week_heading(headings)] if headings else
            ["Добавьте отдельный заголовок недели в формате «savaitė — 33», заменив 33 на нужный номер."]
        )

    marker_positions = []
    for marker, number in week_markers:
        try:
            marker_positions.append((top_tags.index(marker), marker, number))
        except ValueError:
            errors.append(
                f"Вынесите «{_text(marker)}» в отдельный заголовок перед расписанием этой недели."
            )
    marker_positions.sort(key=lambda item: item[0])
    if marker_positions:
        first_position, _, first_number = marker_positions[0]
        leading_days = list(_day_headings(top_tags[:first_position]))
        if leading_days:
            previous = _week_monday(first_number, reference_date) - timedelta(days=7)
            errors.append(_missing_week_heading(leading_days, previous if len(leading_days) == 7 else None))
    days = []
    readable_days = []
    week_blocks = []
    previous_monday = None
    for index, (start, marker, number) in enumerate(marker_positions):
        end = (
            marker_positions[index + 1][0]
            if index + 1 < len(marker_positions)
            else len(top_tags)
        )
        monday = _week_monday(number, reference_date)
        if previous_monday and monday <= previous_monday:
            while monday <= previous_monday:
                try:
                    monday = date.fromisocalendar(monday.year + 1, number, 1)
                except ValueError:
                    break
        previous_monday = monday
        block = top_tags[start:end]
        week_blocks.append((monday, block))
        day_positions = []
        nested_positions = set()
        for offset, node in enumerate(block):
            candidates = [node, *node.find_all(True)]
            for candidate in candidates:
                match = DAY_MARKER.fullmatch(_text(candidate).casefold())
                if match:
                    if candidate.name in {"ul", "ol", "li"} or candidate.find_parent(["ul", "ol", "li"]):
                        nested_positions.add(offset)
                        errors.append(
                            f"Вынесите «{_text(candidate)}» из маркированного списка недели №{number} и оформите отдельным заголовком: сейчас он внутри списка."
                        )
                    day_positions.append((offset, candidate, match))
                    break
        if len(day_positions) > 7 and [
            WEEKDAYS[match.group(2).casefold()] for _, _, match in day_positions[:8]
        ] == [0, 1, 2, 3, 4, 5, 6, 0]:
            anchored = all(
                int(match.group(1)) == (monday + timedelta(days=index)).day
                for index, (_, _, match) in enumerate(day_positions[:7])
            )
            errors.append(_missing_week_heading(
                [(heading, match) for _, heading, match in day_positions[7:]],
                monday + timedelta(days=7) if anchored else None,
            ))
            block = block[:day_positions[7][0]]
            day_positions = day_positions[:7]
        weekdays = [WEEKDAYS[match.group(2).casefold()] for _, _, match in day_positions]
        present = set(weekdays)
        missing = [
            f"{(monday + timedelta(days=index)).day} d. {name.capitalize()}"
            for name, index in WEEKDAYS.items() if index not in present
        ]
        if missing:
            errors.append(f"Добавьте в неделю №{number} отдельные заголовки дней: {', '.join(missing)}.")
        seen_weekdays = set()
        for day_index, (position, heading, match) in enumerate(day_positions):
            day_number = int(match.group(1))
            weekday = WEEKDAYS[match.group(2).casefold()]
            expected = monday + timedelta(days=weekday)
            if weekday in seen_weekdays:
                errors.append(
                    f"Объедините записи дня «{match.group(2)}» в неделе №{number} под одним заголовком."
                )
            seen_weekdays.add(weekday)
            if weekday != day_index:
                instruction = f"Расположите дни недели №{number} по порядку, с понедельника по воскресенье."
                if not missing and instruction not in errors:
                    errors.append(instruction)
            if expected.day != day_number:
                errors.append(
                    f"В неделе №{number} замените «{_text(heading)}» на «{expected.day} d. {match.group(2).capitalize()}»."
                )
            next_position = (
                day_positions[day_index + 1][0] if day_index + 1 < len(day_positions) else len(block)
            )
            content_nodes = block[position + 1 : next_position]
            if day_index == len(day_positions) - 1:
                content_nodes = _without_trailing_week_separator(content_nodes)
            content = "".join(str(node) for node in content_nodes).strip()
            day = ParsedDay(expected, content)
            days.append(day)
            # Keep advisory checks for other identifiable days even when this
            # week cannot be published, without guessing ambiguous boundaries.
            if (expected.day == day_number and weekdays.count(weekday) == 1
                    and position not in nested_positions and next_position not in nested_positions):
                readable_days.append(day)
    current_monday = reference_date - timedelta(days=reference_date.weekday())
    if require_current_week and not any(monday == current_monday for monday, _ in week_blocks):
        errors.append(
            f"Добавьте текущую неделю «savaitė — {current_monday.isocalendar().week}», которая начинается {current_monday:%d.%m.%Y}."
        )
    if errors:
        raise ScheduleStructureError(errors, readable_days=readable_days)
    return ParsedSchedule(soup=soup, days=days, week_blocks=week_blocks)


def validate_schedule_edit(html, previous_html, reference_date):
    parsed = parse_schedule(html, reference_date)
    try:
        previous = parse_schedule(previous_html, reference_date, require_current_week=False)
    except ScheduleStructureError:
        # A legacy malformed schedule must still be repairable.
        return parsed
    missing = sorted({m for m, _ in previous.week_blocks} - {m for m, _ in parsed.week_blocks})
    if missing:
        raise ScheduleStructureError([
            "Верните в черновик опубликованные недели: "
            + ", ".join(f"№{m.isocalendar().week} (с {m:%d.%m.%Y})" for m in missing)
            + "."
        ], readable_days=parsed.days)
    return parsed


EVENT_TIME = re.compile(r"^(\d{1,2})[:.](\d{2})(?=\s|[–—-]|$)")
REGULAR_EVENTS = (
    (re.compile(r"^(?:(?:[01]?\d|2[0-3])[:.][0-5]\d\s*(?:[–—-]\s*)?)?harinama[.!]?$", re.I), 6),
    (re.compile(r"\bsekmadieninė svečių programa\b", re.I), 6),
    (re.compile(r"\bkirtanų vakaras\b", re.I), 2),
    (re.compile(r"\bbhakta programa\b", re.I), 3),
)
RUSSIAN_WEEKDAYS = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")


def schedule_timing_warnings(days):
    warnings = []
    for day in days:
        soup = BeautifulSoup(day.content, "html.parser")
        for tag in soup.find_all(["br", "p", "li", "div"]):
            if tag.name == "br":
                tag.replace_with("\n")
            else:
                tag.insert_before("\n")
                tag.insert_after("\n")
        previous = None
        seen = set()
        repeated = set()
        has_programme = False
        for raw in soup.get_text().splitlines():
            line = " ".join(raw.split()).lstrip("• ").strip()
            if not line or re.fullmatch(r"(?:#[\w-]+\s*)+", line):
                continue
            has_programme = True
            key = line.casefold()
            if key in seen and key not in repeated:
                warnings.append(f"{day.date:%d.%m.%Y}: строка «{line}» указана несколько раз.")
                repeated.add(key)
            if key not in seen and any(
                pattern.search(line) and day.date.weekday() != weekday
                for pattern, weekday in REGULAR_EVENTS
            ):
                warnings.append(
                    f"Событие «{line}» указано в необычный день: "
                    f"{RUSSIAN_WEEKDAYS[day.date.weekday()]}, {day.date:%d.%m.%Y}. Убедитесь, что так и нужно."
                )
            seen.add(key)
            match = EVENT_TIME.match(line)
            if not match:
                continue
            hour, minute = map(int, match.groups())
            if hour > 23 or minute > 59:
                warnings.append(
                    f"{day.date:%d.%m.%Y}: в строке «{line}» указано время {match.group(0)}. "
                    "Часы должны быть от 00 до 23, а минуты — от 00 до 59."
                )
                continue
            time = hour * 60 + minute
            if previous and time < previous[0]:
                warnings.append(
                    f"{day.date:%d.%m.%Y}: «{line}» указано после «{previous[1]}», "
                    f"хотя {hour:02d}:{minute:02d} раньше {previous[0] // 60:02d}:{previous[0] % 60:02d}."
                )
            previous = (time, line)
        if not has_programme and not soup.find(["img", "video", "audio", "iframe"]):
            name = tuple(WEEKDAYS)[day.date.weekday()].capitalize()
            warnings.append(
                f"{day.date:%d.%m.%Y}: под заголовком «{day.date.day} d. {name}» нет программы. "
                "Убедитесь, что так и должно быть."
            )
    return warnings


def replace_day_content(html, target_date, new_content, reference_date=None):
    parsed = parse_schedule(html, reference_date=reference_date or target_date)
    target = next((day for day in parsed.days if day.date == target_date), None)
    if not target:
        raise ScheduleStructureError(
            [f"В большом расписании нет дня {target_date:%d.%m.%Y}."]
        )

    # Повторно ищем границы на верхнем уровне и заменяем только тело дня.
    soup = BeautifulSoup(html or "", "html.parser")
    top_tags = [node for node in soup.contents if isinstance(node, Tag)]
    headings = []
    for index, node in enumerate(top_tags):
        for candidate in [node, *node.find_all(True)]:
            match = DAY_MARKER.fullmatch(_text(candidate).casefold())
            if match:
                headings.append((index, match))
                break
    parsed_dates = [day.date for day in parsed.days]
    target_index = parsed_dates.index(target_date)
    start = headings[target_index][0]
    next_heading = (
        headings[target_index + 1][0]
        if target_index + 1 < len(headings)
        else len(top_tags)
    )
    # The marker of the next week sits between Sunday and the following Monday.
    # It belongs to neither day's body and must survive a Sunday edit.
    next_week_marker = next(
        (
            index
            for index, node in enumerate(top_tags[start + 1 :], start=start + 1)
            if parse_week_number(_text(node)) is not None
        ),
        len(top_tags),
    )
    end = min(next_heading, next_week_marker)
    day_nodes = top_tags[start + 1 : end]
    end = start + 1 + len(_without_trailing_week_separator(day_nodes))
    for node in top_tags[start + 1 : end]:
        node.extract()
    anchor = top_tags[start]
    fragment = BeautifulSoup(new_content or "", "html.parser")
    for node in reversed(list(fragment.contents)):
        anchor.insert_after(node)
    return str(soup)
