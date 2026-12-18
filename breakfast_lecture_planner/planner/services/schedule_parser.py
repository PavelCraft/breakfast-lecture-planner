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
    def __init__(self, messages):
        self.messages = list(messages)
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
        raise ScheduleStructureError(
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
    days = []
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
        for offset, node in enumerate(block):
            candidates = [node, *node.find_all(True)]
            for candidate in candidates:
                match = DAY_MARKER.fullmatch(_text(candidate).casefold())
                if match:
                    if candidate.name in {"ul", "ol", "li"} or candidate.find_parent(["ul", "ol", "li"]):
                        errors.append(
                            f"Вынесите «{_text(candidate)}» из маркированного списка недели №{number} и оформите отдельным заголовком: сейчас он внутри списка."
                        )
                    day_positions.append((offset, candidate, match))
                    break
        present = {WEEKDAYS[match.group(2).casefold()] for _, _, match in day_positions}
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
            days.append(ParsedDay(expected, content))
    current_monday = reference_date - timedelta(days=reference_date.weekday())
    if require_current_week and not any(monday == current_monday for monday, _ in week_blocks):
        errors.append(
            f"Добавьте текущую неделю «savaitė — {current_monday.isocalendar().week}», которая начинается {current_monday:%d.%m.%Y}."
        )
    if errors:
        raise ScheduleStructureError(errors)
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
        ])
    return parsed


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
