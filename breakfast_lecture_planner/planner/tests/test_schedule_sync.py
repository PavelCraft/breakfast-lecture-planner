from datetime import date, timedelta
from importlib import import_module
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.apps import apps
from django.contrib.auth.models import Group
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from planner.models import CalendarPeriod, DailySchedule, Post
from planner.services.calendar_markers import (
    categories_in_html,
    decorated_main_content,
    public_day_content,
    set_markers_in_html,
)
from planner.services.schedule_parser import (
    ScheduleStructureError,
    parse_schedule,
    parse_week_number,
    replace_day_content,
    validate_schedule_edit,
    schedule_timing_warnings,
)
from planner.services.schedule_archive import archive_previous_week


WEEKDAYS = [
    "Pirmadienis",
    "Antradienis",
    "Trečiadienis",
    "Ketvirtadienis",
    "Penktadienis",
    "Šeštadienis",
    "Sekmadienis",
]


def week_html(year, week, wrapped=False):
    heading = f'<h2 style="margin-left:0">SAVAITĖ № {week}</h2>'
    if wrapped:
        heading = f"<blockquote>{heading}</blockquote>"
    days = []
    for weekday, name in enumerate(WEEKDAYS, start=1):
        value = date.fromisocalendar(year, week, weekday)
        days.append(
            f'<h6 style="margin-left:0">{value.day} d. {name}</h6><p>day-{weekday}</p>'
        )
    return heading + "".join(days)


class ScheduleParserTests(TestCase):
    def test_out_of_order_events_are_advisory_and_name_both_events(self):
        source = week_html(2026, 51).replace(
            "<p>day-1</p>",
            "<ul><li>18:30 — Vakaro programa</li><li><b>7:50</b> — Šrimad-Bhagavatam</li></ul>",
        )
        parsed = parse_schedule(source, date(2026, 12, 14))
        warnings = schedule_timing_warnings(parsed.days)
        self.assertEqual(len(warnings), 1)
        self.assertIn("14.12.2026", warnings[0])
        self.assertIn("7:50 — Šrimad-Bhagavatam» указано после «18:30 — Vakaro programa", warnings[0])

    def test_missing_week_heading_is_named_after_complete_previous_week(self):
        following = week_html(2026, 52).split("</h2>", 1)[1]
        with self.assertRaisesRegex(ScheduleStructureError, "savaitė — 52.*21 d. Pirmadienis"):
            parse_schedule(week_html(2026, 51) + following, date(2026, 12, 14))

    def test_schedule_advisories_name_unusual_event_repetition_invalid_time_and_empty_day(self):
        source = week_html(2026, 51).replace(
            "<p>day-1</p>",
            "<ul><li>15:00 — Harinama</li><li>15:00 — Harinama</li><li>25:30 — Pietūs</li></ul>",
        ).replace("<p>day-2</p>", "<p>#Pasninkas</p>")
        warnings = schedule_timing_warnings(parse_schedule(source, date(2026, 12, 14)).days)
        self.assertEqual(len(warnings), 4)
        for expected in ("необычный день: понедельник", "несколько раз", "время 25:30", "Убедитесь, что так и должно быть"):
            self.assertTrue(any(expected in warning for warning in warnings), warnings)

    def test_harinama_in_a_persons_name_is_not_an_event(self):
        source = week_html(2026, 52).replace(
            "<p>day-3</p>",
            "<ul><li>pusryčiai — Harinama Cintamani matadži</li>"
            "<li>15:00 — Harinama Cintamani matadži</li></ul>",
        )
        self.assertEqual(schedule_timing_warnings(parse_schedule(source, date(2026, 12, 23)).days), [])

    def test_schedule_edit_cannot_drop_an_entire_week(self):
        reference = date(2026, 12, 14)
        current = week_html(2026, 51)
        previous = week_html(2026, 50)
        with self.assertRaisesRegex(ScheduleStructureError, "№50"):
            validate_schedule_edit(current, previous + current, reference)

    def test_day_heading_must_not_be_inside_programme_list(self):
        content = week_html(2026, 51).replace(
            '<h6 style="margin-left:0">14 d. Pirmadienis</h6>',
            '<ul><li><h6>14 d. Pirmadienis</h6></li></ul>',
        )
        with self.assertRaisesRegex(ScheduleStructureError, "внутри списка"):
            parse_schedule(content, date(2026, 12, 14))

    def test_accepts_tolerant_week_markers_without_regular_expression(self):
        for marker in ("savaitė—33", "SAVAITĖ - 33", "savaitė № 33", "savaite#33"):
            self.assertEqual(parse_week_number(marker), 33)

    def test_resolves_previous_year_week_before_week_one(self):
        content = week_html(2025, 52, wrapped=True) + week_html(2026, 1)
        parsed = parse_schedule(content, reference_date=date(2026, 1, 2))
        self.assertEqual(parsed.days[0].date, date(2025, 12, 22))
        self.assertEqual(parsed.days[-1].date, date(2026, 1, 4))

    def test_replaces_only_selected_day_body(self):
        content = week_html(2026, 1)
        changed = replace_day_content(
            content, date(2026, 1, 2), "<ul><li>Changed</li></ul>"
        )
        parsed = parse_schedule(changed, reference_date=date(2026, 1, 2))
        self.assertEqual(parsed.days[4].content, "<ul><li>Changed</li></ul>")
        self.assertEqual(parsed.days[3].content, "<p>day-4</p>")

    def test_replacing_sunday_preserves_next_week_marker(self):
        separator = "<hr><h1>&nbsp;</h1>"
        content = week_html(2026, 40) + separator + week_html(2026, 41)

        original = parse_schedule(content, reference_date=date(2026, 10, 4))
        self.assertEqual(original.days[6].content, "<p>day-7</p>")

        changed = replace_day_content(
            content, date(2026, 10, 4), "<p>[Экадаши]</p><p>Changed Sunday</p>"
        )

        parsed = parse_schedule(changed, reference_date=date(2026, 10, 4))
        self.assertEqual(len(parsed.week_blocks), 2)
        self.assertEqual(len(parsed.days), 14)
        self.assertIn("SAVAITĖ № 41", changed)
        self.assertIn("<hr/>", changed)
        self.assertEqual(parsed.days[6].content, "<p>[Экадаши]</p><p>Changed Sunday</p>")
        self.assertEqual(parsed.days[7].content, "<p>day-1</p>")

    def test_calendar_markers_are_standalone_and_hidden_only_in_daily_card(self):
        content = "<p>[Экадаши]</p><p>[Пост]</p><p>Текст [Праздник] внутри записи</p>"
        self.assertEqual(categories_in_html(content), ["ekadashi", "fast"])
        self.assertNotIn("[Экадаши]", public_day_content(content))
        self.assertIn("Текст [Праздник]", public_day_content(content))
        self.assertIn("schedule-marker--ekadashi", decorated_main_content(content))

    def test_hashtags_are_detected_inline_and_hidden_from_public_card(self):
        content = "<p>Program #Ekadaši #ŠventųjųDienos</p>"
        self.assertEqual(categories_in_html(content), ["ekadashi", "saints"])
        public = public_day_content(content)
        self.assertNotIn("#Ekadaši", public)
        self.assertNotIn("#ŠventųjųDienos", public)
        self.assertIn("Program", public)

    def test_marker_normalization_preserves_spaces_in_ordinary_schedule_text(self):
        content = (
            '<ul><li>7:50 — <span>„Šrimad-Bhagavatam“</span>'
            '  10.13.42  <span>Dojal Govinda prabhu</span></li></ul>'
        )

        normalized = set_markers_in_html(content, [])

        self.assertIn('</span>  10.13.42  <span>', normalized)

    def test_similar_or_unknown_hashtags_do_not_assign_categories(self):
        content = "<p>#Pasninkass #ŠventėsExtra #Nežinoma</p>"
        self.assertEqual(categories_in_html(content), [])

    def test_known_hashtags_are_normalized_to_separate_leading_paragraphs(self):
        content = "<p>Program #Šventės #Pasninkas #Nežinoma</p>"

        normalized = set_markers_in_html(
            content,
            ["holiday", "fast"],
        )

        self.assertEqual(
            normalized,
            "<p>#Pasninkas</p><p>#Šventės</p><p>Program #Nežinoma</p>",
        )

    def test_marker_migration_converts_existing_posts_and_daily_rows(self):
        post = Post.objects.create(pk=99, title="Legacy", content="<p>[Экадаши]</p>")
        daily = DailySchedule.objects.create(
            date=date(2030, 1, 1), content="<p>[Картика: начало]</p>"
        )
        migration = import_module("planner.migrations.0012_calendar_hashtags")

        migration.convert_markers_to_hashtags(apps, None)

        post.refresh_from_db()
        daily.refresh_from_db()
        self.assertEqual(post.content, "<p>#Ekadaši</p>")
        self.assertEqual(daily.content, "<p>#KartikaPradžia</p>")


class ScheduleEditingTests(TestCase):
    def setUp(self):
        group = Group.objects.create(name="Админ")
        self.user = get_user_model().objects.create_user("admin", password="secret")
        self.user.groups.add(group)
        today = timezone.localdate()
        iso_year, iso_week, _ = today.isocalendar()
        self.content = week_html(iso_year, iso_week)
        Post.objects.create(pk=12, title="Schedule", content=self.content)
        Post.objects.create(pk=17, title="Archive", content="<p>Old archive</p>")
        self.first = Client()
        self.second = Client()
        self.first.force_login(self.user)
        self.second.force_login(self.user)

    def test_browser_can_replace_its_own_stale_lease_without_affecting_other_browsers(self):
        url = reverse("planner:schedule_edit_lock")
        previous = f"browser:{'a' * 24}:{'b' * 24}"
        replacement = f"browser:{'a' * 24}:{'c' * 24}"
        other_browser = f"browser:{'d' * 24}:{'e' * 24}"

        def lock(action, token):
            return self.first.post(url, {"action": action, "token": token}).status_code

        self.assertEqual(lock("acquire", previous), 200)
        self.assertEqual(lock("acquire", other_browser), 409)
        self.assertEqual(lock("acquire", replacement), 200)
        self.assertEqual(lock("release", previous), 200)
        self.assertEqual(lock("renew", replacement), 200)
        self.assertEqual(lock("renew", previous), 409)

    def test_late_heartbeat_cannot_recreate_released_lock(self):
        url = reverse("planner:schedule_edit_lock")
        for action in ("acquire", "renew", "release"):
            self.assertEqual(self.first.post(url, {"action": action, "token": "first"}).status_code, 200)
        self.assertEqual(self.first.post(url, {"action": "renew", "token": "first"}).status_code, 409)
        self.assertEqual(self.first.post(url, {"action": "acquire", "token": "second"}).status_code, 200)

    def test_second_tab_cannot_acquire_lock(self):
        url = reverse("planner:schedule_edit_lock")
        self.assertEqual(
            self.first.post(url, {"action": "acquire", "token": "first"}).status_code,
            200,
        )
        self.assertEqual(
            self.second.post(url, {"action": "acquire", "token": "second"}).status_code,
            409,
        )
        self.first.post(url, {"action": "release", "token": "first"})
        self.assertEqual(
            self.second.post(url, {"action": "acquire", "token": "second"}).status_code,
            200,
        )

    def test_archive_lock_is_independent_but_blocks_another_archive_tab(self):
        url = reverse("planner:schedule_edit_lock")
        self.assertEqual(
            self.first.post(url, {"action": "acquire", "token": "schedule-tab"}).status_code,
            200,
        )
        self.assertEqual(
            self.second.post(url, {"action": "acquire", "token": "archive-tab", "scope": "archive"}).status_code,
            200,
        )
        self.assertEqual(
            self.first.post(url, {"action": "acquire", "token": "other-archive-tab", "scope": "archive"}).status_code,
            409,
        )

    def test_archive_editor_loads_ckeditor_and_requires_its_own_lock(self):
        page = self.first.get(reverse("planner:archive"))
        self.assertContains(page, 'id="archive-editor-form"')
        self.assertContains(page, 'id="id_content"')
        self.assertContains(page, 'js/archive_editor.js')
        self.assertContains(page, 'window.scheduleEditLockScope = "archive"')

        edit_url = reverse("planner:post-edit", args=[17])
        lock_url = reverse("planner:schedule_edit_lock")
        self.first.post(lock_url, {"action": "acquire", "token": "schedule-tab"})
        denied = self.first.post(
            edit_url,
            {"content": "<p>New archive</p>", "edit_lock_token": "schedule-tab"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(denied.status_code, 409)

        self.second.post(lock_url, {"action": "acquire", "token": "archive-tab", "scope": "archive"})
        response = self.second.post(
            edit_url,
            {"content": "<p>New archive</p>", "edit_lock_token": "archive-tab"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Post.objects.get(pk=17).content, "<p>New archive</p>")

    def test_editor_gets_fresh_content_after_another_tab_saved(self):
        lock_url = reverse("planner:schedule_edit_lock")
        edit_url = reverse("planner:post-edit", args=[12])
        changed = self.content.replace("<p>day-1</p>", "<p>Fresh value</p>")
        self.first.post(lock_url, {"action": "acquire", "token": "first"})
        self.first.post(
            edit_url,
            {"content": changed, "edit_lock_token": "first"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.first.post(lock_url, {"action": "release", "token": "first"})
        self.second.post(lock_url, {"action": "acquire", "token": "second"})

        response = self.second.get(
            edit_url, HTTP_X_REQUESTED_WITH="XMLHttpRequest"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["content"], changed)
        self.assertEqual(response.headers["Cache-Control"], "no-store, private")

        daily_response = self.second.get(
            reverse("planner:daily_schedule"),
            {"date": timezone.localdate().isoformat()},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(daily_response.headers["Cache-Control"], "no-store, private")

    def test_big_schedule_updates_daily_rows(self):
        lock_url = reverse("planner:schedule_edit_lock")
        self.first.post(lock_url, {"action": "acquire", "token": "first"})
        response = self.first.post(
            reverse("planner:post-edit", args=[12]),
            {"content": self.content, "edit_lock_token": "first"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(DailySchedule.objects.count(), 7)

    def test_kartika_start_without_end_remains_open(self):
        start = timezone.localdate() - timedelta(days=timezone.localdate().weekday())
        marked = self.content.replace("<p>day-1</p>", "<p>[Картика: начало]</p><p>day-1</p>")
        post = Post.objects.get(pk=12)
        post.content = marked
        post.save(update_fields=["content"])
        from planner.services.schedule_sync import sync_daily_schedules
        sync_daily_schedules(post)
        period = CalendarPeriod.objects.get(starts_on=start)
        self.assertEqual(period.starts_on, start)
        self.assertIsNone(period.ends_on)

        response = self.first.get(reverse("planner:daily_schedule"), {"date": start.isoformat()})
        self.assertTrue(response.json()["kartika"])
        self.assertNotIn("[Картика: начало]", response.json()["content"])

        post.content = self.content
        post.save(update_fields=["content"])
        sync_daily_schedules(post)
        self.assertFalse(CalendarPeriod.objects.exists())

    def test_multiple_non_overlapping_kartika_periods_are_saved(self):
        reference = date(2026, 10, 27)
        content = week_html(2026, 44)
        for day_number, marker in (
            (1, "[Картика: начало]"),
            (2, "[Картика: конец]"),
            (4, "[Картика: начало]"),
            (5, "[Картика: конец]"),
        ):
            content = content.replace(
                f"<p>day-{day_number}</p>",
                f"<p>{marker}</p><p>day-{day_number}</p>",
            )
        post = Post.objects.get(pk=12)
        post.content = content
        post.save(update_fields=["content"])

        from planner.services.schedule_sync import sync_daily_schedules
        sync_daily_schedules(post, reference_date=reference)

        self.assertEqual(
            list(CalendarPeriod.objects.order_by("starts_on").values_list("starts_on", "ends_on")),
            [
                (date(2026, 10, 26), date(2026, 10, 27)),
                (date(2026, 10, 29), date(2026, 10, 30)),
            ],
        )

    def test_calendar_api_keeps_separate_kartika_periods_separate(self):
        monday = timezone.localdate() - timedelta(days=timezone.localdate().weekday())
        content = self.content
        for day_number, marker in (
            (1, "[Картика: начало]"),
            (2, "[Картика: конец]"),
            (4, "[Картика: начало]"),
            (5, "[Картика: конец]"),
        ):
            content = content.replace(
                f"<p>day-{day_number}</p>",
                f"<p>{marker}</p><p>day-{day_number}</p>",
            )
        post = Post.objects.get(pk=12)
        post.content = content
        post.save(update_fields=["content"])

        from planner.services.schedule_sync import sync_daily_schedules
        sync_daily_schedules(post)

        expected = {
            monday: monday.isoformat(),
            monday + timedelta(days=1): monday.isoformat(),
            monday + timedelta(days=2): None,
            monday + timedelta(days=3): (monday + timedelta(days=3)).isoformat(),
            monday + timedelta(days=4): (monday + timedelta(days=3)).isoformat(),
        }
        for day, period_start in expected.items():
            data = self.first.get(
                reverse("planner:daily_schedule"),
                {"date": day.isoformat()},
            ).json()
            self.assertEqual(data["kartika_period"], period_start)
            self.assertEqual(data["kartika"], period_start is not None)

    def test_kartika_period_can_cross_gregorian_year(self):
        content = week_html(2026, 53)
        content = content.replace(
            "<p>day-4</p>",
            "<p>[Картика: начало]</p><p>day-4</p>",
        ).replace(
            "<p>day-5</p>",
            "<p>[Картика: конец]</p><p>day-5</p>",
        )
        post = Post.objects.get(pk=12)
        post.content = content
        post.save(update_fields=["content"])

        from planner.services.schedule_sync import sync_daily_schedules
        sync_daily_schedules(post, reference_date=date(2026, 12, 31))

        period = CalendarPeriod.objects.get()
        self.assertEqual(period.starts_on, date(2026, 12, 31))
        self.assertEqual(period.ends_on, date(2027, 1, 1))

    def test_overlapping_kartika_periods_are_rejected(self):
        content = week_html(2026, 44).replace(
            "<p>day-1</p>",
            "<p>[Картика: начало]</p><p>day-1</p>",
        ).replace(
            "<p>day-2</p>",
            "<p>[Картика: начало]</p><p>day-2</p>",
        )
        post = Post.objects.get(pk=12)
        post.content = content
        post.save(update_fields=["content"])

        from planner.services.schedule_sync import sync_daily_schedules
        with self.assertRaisesMessage(ScheduleStructureError, "до завершения"):
            sync_daily_schedules(post, reference_date=date(2026, 10, 27))
        self.assertFalse(CalendarPeriod.objects.exists())

    def test_daily_editor_does_not_treat_a_future_kartika_period_as_started(self):
        CalendarPeriod.objects.create(
            starts_on=date(2026, 10, 10),
        )

        response = self.first.get(
            reverse("planner:daily_schedule"),
            {"date": "2026-10-01"},
        )

        self.assertIsNone(response.json()["kartika_start"])
        self.assertIsNone(response.json()["kartika_end"])

    def test_kartika_end_before_start_does_not_update_daily_rows(self):
        marked = self.content.replace("<p>day-1</p>", "<p>[Картика: конец]</p><p>day-1</p>")
        marked = marked.replace("<p>day-2</p>", "<p>[Картика: начало]</p><p>day-2</p>")
        self.first.post(reverse("planner:schedule_edit_lock"), {"action": "acquire", "token": "first"})
        response = self.first.post(
            reverse("planner:post-edit", args=[12]),
            {"content": marked, "edit_lock_token": "first"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("Конец Картики", response.json()["error"])
        self.assertEqual(Post.objects.get(pk=12).content, self.content)
        self.assertFalse(CalendarPeriod.objects.exists())

    def test_daily_marker_edit_updates_metadata_and_normalizes_hashtags(self):
        today = timezone.localdate()
        self.first.post(reverse("planner:schedule_edit_lock"), {"action": "acquire", "token": "first"})
        response = self.first.post(
            reverse("planner:daily_schedule"),
            {
                "date": today.isoformat(),
                "daily-content": "<p>[Экадаши]</p><p>[Праздник]</p><p>Program</p>",
                "edit_lock_token": "first",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["categories"], ["ekadashi", "holiday"])
        self.assertNotIn("[Экадаши]", response.json()["content"])
        self.assertNotIn("#Ekadaši", response.json()["content"])
        self.assertIn("#Ekadaši", response.json()["raw_content"])
        self.assertIn("schedule-marker--ekadashi", response.json()["main_content"])
        self.assertIn("#Ekadaši", Post.objects.get(pk=12).content)
        self.assertIn(
            "schedule-marker--ekadashi",
            self.first.get(reverse("planner:new")).content.decode(),
        )
        public = Client().get(reverse("planner:daily_schedule"), {"date": today.isoformat()}).json()
        self.assertEqual(public["raw_content"], "")
        self.assertNotIn("[Экадаши]", public["content"])
        self.assertNotIn("#Ekadaši", public["content"])

    def test_daily_hashtag_edit_updates_matching_vaishnava_calendar_date(self):
        today = timezone.localdate()
        month_names = {
            1: "Sausio", 2: "Vasario", 3: "Kovo", 4: "Balandžio",
            5: "Gegužės", 6: "Birželio", 7: "Liepos", 8: "Rugpjūčio",
            9: "Rugsėjo", 10: "Spalio", 11: "Lapkričio", 12: "Gruodžio",
        }
        Post.objects.create(
            pk=14,
            title="Calendar",
            content=(
                f"<h2>Vaišnavų Kalendorius {today.year}-{today.year + 1}</h2>"
                f"<p>{today.day} {month_names[today.month]} Įvykis</p>"
            ),
        )
        self.first.post(
            reverse("planner:schedule_edit_lock"),
            {"action": "acquire", "token": "first"},
        )

        response = self.first.post(
            reverse("planner:daily_schedule"),
            {
                "date": today.isoformat(),
                "daily-content": "<p>#Pasninkas</p><p>Program</p>",
                "edit_lock_token": "first",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 200, response.content)
        calendar = Post.objects.get(pk=14)
        self.assertIn(f"{today.day} {month_names[today.month]} Įvykis #Pasninkas", calendar.content)

    def test_big_editor_adds_and_removes_daily_categories(self):
        today = timezone.localdate()
        self.first.post(reverse("planner:schedule_edit_lock"), {"action": "acquire", "token": "first"})
        edit_url = reverse("planner:post-edit", args=[12])
        daily_url = reverse("planner:daily_schedule")
        marked = self.content.replace(
            f"<p>day-{today.isoweekday()}</p>",
            f"<p>[Экадаши]</p><p>day-{today.isoweekday()}</p>",
        )
        response = self.first.post(
            edit_url,
            {"content": marked, "edit_lock_token": "first"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["warning"])
        self.assertEqual(
            self.first.get(daily_url, {"date": today.isoformat()}).json()["categories"],
            ["ekadashi"],
        )

        response = self.first.post(
            edit_url,
            {"content": self.content, "edit_lock_token": "first"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["warning"])
        self.assertEqual(
            self.first.get(daily_url, {"date": today.isoformat()}).json()["categories"],
            [],
        )

    def test_big_editor_normalizes_inline_hashtags_at_start_of_the_day(self):
        today = timezone.localdate()
        self.first.post(reverse("planner:schedule_edit_lock"), {"action": "acquire", "token": "first"})
        marked = self.content.replace(
            f"<p>day-{today.isoweekday()}</p>",
            f"<p>day-{today.isoweekday()} #Šventės #Pasninkas</p>",
        )

        response = self.first.post(
            reverse("planner:post-edit", args=[12]),
            {"content": marked, "edit_lock_token": "first"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 200)
        saved = Post.objects.get(pk=12).content
        parsed = parse_schedule(saved, reference_date=today)
        day = next(item for item in parsed.days if item.date == today)
        self.assertTrue(day.content.startswith("<p>#Pasninkas</p><p>#Šventės</p>"))
        self.assertIn(f"<p>day-{today.isoweekday()}</p>", day.content)
        self.assertEqual(DailySchedule.objects.get(date=today).content, day.content)

    def test_daily_editor_normalizes_inline_hashtags_at_start_of_the_day(self):
        today = timezone.localdate()
        self.first.post(reverse("planner:schedule_edit_lock"), {"action": "acquire", "token": "first"})

        response = self.first.post(
            reverse("planner:daily_schedule"),
            {
                "date": today.isoformat(),
                "daily-content": "<p>Program #Šventės #Pasninkas</p>",
                "edit_lock_token": "first",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 200, response.content)
        expected = "<p>#Pasninkas</p><p>#Šventės</p><p>Program</p>"
        self.assertEqual(DailySchedule.objects.get(date=today).content, expected)
        self.assertIn(expected, Post.objects.get(pk=12).content)

    def test_service_markers_are_highlighted_for_admin_but_hidden_from_public_home(self):
        post = Post.objects.get(pk=12)
        post.content = self.content.replace("<p>day-1</p>", "<p>[Экадаши]</p><p>day-1</p>")
        post.save(update_fields=["content"])
        admin_html = self.first.get(reverse("planner:new")).content.decode()
        self.assertIn("schedule-marker--ekadashi", admin_html)
        self.assertIn('id="today"', admin_html)
        self.assertNotIn("[Экадаши]", Client().get(reverse("planner:new")).content.decode())

    def test_kartika_boundaries_can_be_set_in_separate_day_editors(self):
        monday = timezone.localdate() - timedelta(days=timezone.localdate().weekday())
        tuesday = monday + timedelta(days=1)
        self.first.post(reverse("planner:schedule_edit_lock"), {"action": "acquire", "token": "first"})
        url = reverse("planner:daily_schedule")
        for value, marker in (
            (monday, "[Картика: начало]"),
            (tuesday, "[Картика: конец]"),
        ):
            response = self.first.post(
                url,
                {
                    "date": value.isoformat(),
                    "daily-content": f"<p>{marker}</p><p>Program</p>",
                    "edit_lock_token": "first",
                },
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(response.status_code, 200, response.content)
        period = CalendarPeriod.objects.get(starts_on=monday)
        self.assertEqual(period.starts_on, monday)
        self.assertEqual(period.ends_on, tuesday)
        self.assertFalse(self.first.get(url, {"date": (tuesday + timedelta(days=1)).isoformat()}).json()["kartika"])

    def test_archiving_does_not_erase_open_kartika_period(self):
        today = timezone.localdate()
        current_monday = today - timedelta(days=today.weekday())
        previous_monday = current_monday - timedelta(days=7)
        previous_year, previous_week, _ = previous_monday.isocalendar()
        current_year, current_week, _ = current_monday.isocalendar()
        previous = week_html(previous_year, previous_week).replace(
            "<p>day-1</p>", "<p>[Картика: начало]</p><p>day-1</p>"
        )
        post = Post.objects.get(pk=12)
        post.content = previous + week_html(current_year, current_week)
        post.save(update_fields=["content"])
        from planner.services.schedule_sync import sync_daily_schedules
        sync_daily_schedules(post)

        archive_previous_week(reference_date=today)
        period = CalendarPeriod.objects.get(starts_on=previous_monday)
        self.assertEqual(period.starts_on, previous_monday)
        self.assertIsNone(period.ends_on)
        archived_response = self.first.get(
            reverse("planner:daily_schedule"),
            {"date": previous_monday.isoformat()},
        ).json()
        self.assertEqual(archived_response["content"], "")
        self.assertEqual(archived_response["raw_content"], "")
        self.assertEqual(archived_response["categories"], [])
        self.assertFalse(archived_response["kartika"])
        self.assertFalse(archived_response["exists"])
        self.assertTrue(archived_response["archived"])
        self.assertFalse(archived_response["editable"])
        response = self.first.get(
            reverse("planner:daily_schedule"), {"date": current_monday.isoformat()}
        )
        self.assertTrue(response.json()["kartika"])
        self.first.post(reverse("planner:schedule_edit_lock"), {"action": "acquire", "token": "first"})
        end_response = self.first.post(
            reverse("planner:daily_schedule"),
            {
                "date": current_monday.isoformat(),
                "daily-content": "<p>[Картика: конец]</p><p>Program</p>",
                "edit_lock_token": "first",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(end_response.status_code, 200, end_response.content)
        period.refresh_from_db()
        self.assertEqual(period.ends_on, current_monday)

    @patch("planner.views.queue_admin_notification")
    def test_invalid_big_text_leaves_published_schedule_unchanged(self, notify):
        today = timezone.localdate()
        DailySchedule.objects.create(date=today, content="<p>Published</p>")
        lock_url = reverse("planner:schedule_edit_lock")
        self.first.post(lock_url, {"action": "acquire", "token": "first"})
        response = self.first.post(
            reverse("planner:post-edit", args=[12]),
            {"content": "<p>savanna — 33</p>", "edit_lock_token": "first"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.json()["error"])
        self.assertEqual(Post.objects.get(pk=12).content, self.content)
        self.assertEqual(
            DailySchedule.objects.get(date=today).content, "<p>Published</p>"
        )
        notify.assert_not_called()

    def test_draft_reports_error_and_warning_in_same_week(self):
        today = timezone.localdate()
        monday = today - timedelta(days=today.weekday())
        draft = week_html(*monday.isocalendar()[:2])
        draft = draft.replace("<p>day-1</p>", "<p>15:00 — Harinama</p>")
        draft = draft[:draft.rindex("<h6")]
        self.first.post(reverse("planner:schedule_edit_lock"), {"action": "acquire", "token": "first"})
        response = self.first.post(
            reverse("planner:post-edit", args=[12]),
            {"action": "validate-schedule-draft", "content": draft, "edit_lock_token": "first"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("Sekmadienis", response.json()["error"])
        self.assertTrue(any("15:00 — Harinama" in warning for warning in response.json()["warnings"]))
        self.assertEqual(Post.objects.get(pk=12).content, self.content)

    def test_validating_schedule_draft_uses_submitted_text_without_saving(self):
        today = timezone.localdate()
        monday = today - timedelta(days=today.weekday())
        following = monday + timedelta(days=7)
        original = Post.objects.get(pk=12).content
        draft = "".join(week_html(*day.isocalendar()[:2]) for day in (monday, following))
        self.first.post(reverse("planner:schedule_edit_lock"), {"action": "acquire", "token": "first"})
        response = self.first.post(
            reverse("planner:post-edit", args=[12]),
            {"action": "validate-schedule-draft", "content": draft, "edit_lock_token": "first"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["day_dates"][-1], (following + timedelta(days=6)).isoformat())
        self.assertEqual(Post.objects.get(pk=12).content, original)

    def test_daily_edit_updates_big_schedule(self):
        today = timezone.localdate()
        lock_url = reverse("planner:schedule_edit_lock")
        self.first.post(lock_url, {"action": "acquire", "token": "first"})
        response = self.first.post(
            reverse("planner:daily_schedule"),
            {
                "date": today.isoformat(),
                "daily-content": "<p>Updated in calendar</p>",
                "edit_lock_token": "first",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn("Updated in calendar", Post.objects.get(pk=12).content)

    @patch("planner.views.queue_admin_notification")
    def test_failed_daily_sync_does_not_notify_bot(self, notify):
        self.first.post(
            reverse("planner:schedule_edit_lock"),
            {"action": "acquire", "token": "first"},
        )
        response = self.first.post(
            reverse("planner:daily_schedule"),
            {
                "date": "2025-01-01",
                "daily-content": "<p>Missing day</p>",
                "edit_lock_token": "first",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("архиве", response.json()["error"])
        notify.assert_not_called()

    @patch("planner.tasks.send_admin_notification.delay")
    @patch("planner.tasks.archive_previous_week")
    def test_archive_error_does_not_notify_bot(self, archive, notify):
        from planner.tasks import archive_previous_schedule_week

        archive.side_effect = ScheduleStructureError(["Broken schedule"])
        with self.assertRaises(ScheduleStructureError):
            archive_previous_schedule_week()
        notify.assert_not_called()

    def test_archives_past_week_and_keeps_daily_history(self):
        today = timezone.localdate()
        current_monday = today - timedelta(days=today.weekday())
        previous_monday = current_monday - timedelta(days=7)
        previous_year, previous_week, _ = previous_monday.isocalendar()
        current_year, current_week, _ = current_monday.isocalendar()
        source = Post.objects.get(pk=12)
        source.content = week_html(previous_year, previous_week) + week_html(
            current_year, current_week
        )
        source.save(update_fields=["content"])
        DailySchedule.objects.create(date=previous_monday, content="<p>History</p>")

        self.assertEqual(archive_previous_week(reference_date=today), 1)
        self.assertNotIn(f"№ {previous_week}</h2>", Post.objects.get(pk=12).content)
        self.assertIn(f"№ {previous_week}</h2>", Post.objects.get(pk=17).content)
        self.assertTrue(DailySchedule.objects.filter(date=previous_monday).exists())

    def test_archives_all_past_weeks_with_hashtags_and_keeps_current_week(self):
        today = timezone.localdate()
        current_monday = today - timedelta(days=today.weekday())
        older_monday = current_monday - timedelta(days=14)
        previous_monday = current_monday - timedelta(days=7)

        def marked_week(monday, marker):
            year, week, _ = monday.isocalendar()
            return week_html(year, week).replace(
                "<p>day-1</p>", f"<p>{marker}</p><p>day-1</p>"
            )

        source = Post.objects.get(pk=12)
        source.content = (
            marked_week(older_monday, "#Ekadaši")
            + marked_week(previous_monday, "#Šventės")
            + marked_week(current_monday, "#Pasninkas")
        )
        source.save(update_fields=["content"])

        self.assertEqual(archive_previous_week(reference_date=today), 2)

        source.refresh_from_db()
        archive = Post.objects.get(pk=17)
        older_week = older_monday.isocalendar().week
        previous_week = previous_monday.isocalendar().week
        current_week = current_monday.isocalendar().week
        self.assertNotIn(f"№ {older_week}</h2>", source.content)
        self.assertNotIn(f"№ {previous_week}</h2>", source.content)
        self.assertIn(f"№ {current_week}</h2>", source.content)
        self.assertIn("#Ekadaši", archive.content)
        self.assertIn("#Šventės", archive.content)
        self.assertIn("#Pasninkas", source.content)
        self.assertEqual(
            categories_in_html(
                DailySchedule.objects.get(date=current_monday).content
            ),
            ["fast"],
        )
