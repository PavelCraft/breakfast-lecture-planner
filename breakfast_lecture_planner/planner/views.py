import html
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup

from calendar_utils.utils import lunch_countdown_context, lunch_registration_deadline
from django.contrib.auth.decorators import login_required, user_passes_test
from django.conf import settings
from django.db import models, transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views import View
from django.views.generic import DeleteView, DetailView, ListView
from django.views.generic.edit import CreateView, UpdateView
from markdown import markdown

from .forms import (
    FeedbackForm,
    HomeSceneForm,
    LunchParticipantForm,
    MainPostEditorForm,
    DailyScheduleForm,
    PostForm,
)
from .models import CalendarPeriod, DailySchedule, HomeScene, LunchParticipant, Post, ScheduleEditLock
from .services.calendar_markers import categories_in_html, decorated_main_content, public_day_content
from .services.schedule_parser import ScheduleStructureError, parse_schedule, schedule_timing_warnings, validate_schedule_edit
from .services.schedule_sync import sync_daily_schedules, sync_day_to_main_schedule
from .services.vaishnava_calendar_sync import (
    sync_calendar_post_to_main,
    sync_main_post_to_calendar,
)
from .tasks import queue_admin_notification

def is_admin(user):
    return user.groups.filter(name="Админ").exists()


LOCK_LIFETIME = timedelta(minutes=3)
VILNIUS_TIME_ZONE = ZoneInfo("Europe/Vilnius")


def _vilnius_today():
    return timezone.now().astimezone(VILNIUS_TIME_ZONE).date()


def _post_id_for_edit_scope(scope):
    """Return the post protected by an editor lock scope."""
    if scope == "schedule":
        return 12
    if scope == "archive":
        return 17
    match = re.fullmatch(r"post-(\d+)", scope or "")
    if match:
        post_id = int(match.group(1))
        if post_id not in {12, 17}:
            return post_id
    return None


def _edit_scope_for_post(post_id):
    if post_id in {12, 14}:
        return "schedule"
    if post_id == 17:
        return "archive"
    return f"post-{post_id}"


def _clear_expired_edit_locks():
    ScheduleEditLock.objects.filter(expires_at__lte=timezone.now()).delete()


def _active_schedule_lock(scope="schedule"):
    _clear_expired_edit_locks()
    return ScheduleEditLock.objects.select_related("user").filter(scope=scope).first()


def _owns_schedule_lock(request, scope="schedule"):
    token = request.POST.get("edit_lock_token", "")
    lock = _active_schedule_lock(scope)
    return bool(lock and lock.token == token and lock.user_id == request.user.id)


class ContactsView(View):
    template_name = "planner/contacts.html"

    def get(self, request):
        return render(request, self.template_name)


@method_decorator(login_required, name="dispatch")
class FaqView(View):
    template_name = "planner/FAQ.html"

    def get(self, request):
        return render(request, self.template_name)


@method_decorator(xframe_options_sameorigin, name="dispatch")
class CombinedView(DetailView):
    model = Post
    template_name = "planner/combined.html"

    def get_object(self, queryset=None):
        return get_object_or_404(Post, pk=12)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        post = self.get_object()

        # Получаем текущий день недели на литовском
        days_of_week = [
            "Pirmadienis",  # Понедельник
            "Antradienis",  # Вторник
            "Trečiadienis",  # Среда
            "Ketvirtadienis",  # Четверг
            "Penktadienis",  # Пятница
            "Šeštadienis",  # Суббота
            "Sekmadienis",  # Воскресенье
        ]
        local_today = _vilnius_today()
        current_day = days_of_week[local_today.weekday()]
        current_date_heading = f"{local_today.day} d. {current_day}"
        current_week_friday = local_today + timedelta(days=4 - local_today.weekday())
        current_friday_heading = f"{current_week_friday.day} d. Penktadienis"

        # Разделяем контент на строки
        lines = post.content.splitlines()
        is_ckeditor_html = bool(
            re.search(r"<h[1-6]\b", post.content, flags=re.IGNORECASE)
        )

        # Обрамляем строку с текущим днем и добавляем ссылку только для первой недели
        highlighted_lines = []
        user_content_lines = []
        data = {"not_schedule_text": []}
        key = None

        # Получаем URL для регистрации
        registration_url = reverse("planner:lunch_register")

        for line in lines:
            if "savaitė" in line:
                if key:
                    data[key].extend(highlighted_lines)
                    user_content_lines.extend(highlighted_lines)
                    highlighted_lines = []
                key = line
                data[key] = []
            if key in data:
                if line == key:
                    continue
                highlighted_lines.append(line)
            else:
                data["not_schedule_text"].append(line)
        if key and key in data:
            data[key].extend(highlighted_lines)
            user_content_lines.extend(highlighted_lines)

        # Соединяем строки обратно в один текст
        highlighted_content = "\n".join(user_content_lines)

        context["title"] = _("Home")
        context["content"] = markdown(
            post.content if is_ckeditor_html else highlighted_content
        )
        context["home_scene"] = HomeScene.objects.filter(pk=1).first()
        context["calendar_today"] = local_today.isoformat()
        context["lunch_form"] = LunchParticipantForm(prefix="lunch")
        context["feedback_form"] = FeedbackForm(prefix="feedback")
        context["recaptcha_site_key"] = settings.RECAPTCHA_PUBLIC_KEY
        context.update(lunch_countdown_context())

        not_schedule_text = data["not_schedule_text"]
        del data["not_schedule_text"]

        data = {
            markdown(key): (
                markdown("\n".join(value))
                if isinstance(value, list)
                else markdown(value)
            )
            for key, value in data.items()
        }
        if is_ckeditor_html:
            # HTML CKEditor не нужно повторно делить на недели как Markdown.
            # Иначе вся однострочная разметка становится ключом data, и шаблон
            # выводит её до того, как добавлены today и Registracija.
            data = {}

        # CKEditor может добавлять атрибуты и вложенные теги в заголовок.
        # Сравниваем только его текст, а сохранённое содержимое поста не меняем.
        heading_pattern = re.compile(r"<h6\b[^>]*>.*?</h6>", re.IGNORECASE | re.DOTALL)
        today_anchor_added = False
        registration_link_added = False
        registration_link = (
            '<span style="color: red; font-weight: bold;">'
            f'<a href="{registration_url}" style="color: red;">Registracija</a>'
            "</span>"
        )

        def decorate_schedule_heading(match):
            nonlocal today_anchor_added, registration_link_added

            heading_html = match.group(0)
            heading_text = re.sub(r"<[^>]+>", "", heading_html)
            heading_text = " ".join(html.unescape(heading_text).split())
            heading_without_registration = re.sub(
                r"\s+Registracija\s*$", "", heading_text, flags=re.IGNORECASE
            )

            if (
                not registration_link_added
                and heading_without_registration.casefold()
                == current_friday_heading.casefold()
            ):
                if heading_text == heading_without_registration:
                    heading_html = re.sub(
                        r"</h6>\s*$",
                        f" {registration_link}</h6>",
                        heading_html,
                        count=1,
                        flags=re.IGNORECASE,
                    )
                registration_link_added = True

            if (
                not today_anchor_added
                and heading_without_registration.casefold()
                == current_date_heading.casefold()
            ):
                heading_html = f'<div id="today">{heading_html}</div>'
                today_anchor_added = True

            return heading_html

        # CKEditor обычно сохраняет весь HTML без переводов строк. В этом случае
        # старый разбор по неделям оставляет data пустым, и шаблон выводит content.
        context["content"] = heading_pattern.sub(
            decorate_schedule_heading, context["content"]
        )
        marker_display = decorated_main_content if self.request.user.is_authenticated else public_day_content
        context["content"] = marker_display(context["content"])

        for key, value in data.items():
            data[key] = marker_display(heading_pattern.sub(decorate_schedule_heading, value))

        if not_schedule_text and not is_ckeditor_html:
            data["not_schedule_text"] = markdown("\n".join(not_schedule_text))

        context["data"] = data

        # Добавляем список групп, которым будет разрешено редактирование страницы
        context["allowed_groups"] = ["Админ"]
        if self.request.user.is_authenticated and is_admin(self.request.user):
            context["editor_form"] = MainPostEditorForm(instance=post)
            context["daily_schedule_form"] = DailyScheduleForm(prefix="daily")
            context["unified_editor"] = True
        print("/n---------------/n")
        # print(context["now_tuple"])
        print("/n------------/n")
        print("/n---------------/n")
        print(context.keys())
        print("/n------------/n")
        return context


class DailyScheduleView(View):
    def get(self, request):
        date_value = request.GET.get("date", "")
        try:
            schedule_date = date.fromisoformat(date_value)
        except ValueError:
            return JsonResponse({"error": "Некорректная дата"}, status=400)

        today = _vilnius_today()
        current_monday = today - timedelta(days=today.weekday())
        archived = schedule_date < current_monday
        schedule = None
        period = None
        editing_period = None
        if not archived:
            schedule = DailySchedule.objects.filter(date=schedule_date).first()
            period = CalendarPeriod.objects.filter(
                starts_on__lte=schedule_date
            ).filter(
                models.Q(ends_on__gte=schedule_date) | models.Q(ends_on__isnull=True)
            ).order_by("-starts_on").first()
            editing_period = CalendarPeriod.objects.filter(
                starts_on__lte=schedule_date,
            ).order_by("-starts_on").first()
        raw_content = schedule.content if schedule else ""
        response = JsonResponse(
            {
                "date": schedule_date.isoformat(),
                "content": public_day_content(raw_content),
                "raw_content": raw_content if request.user.is_authenticated and is_admin(request.user) else "",
                "categories": categories_in_html(raw_content),
                "kartika": period is not None,
                "kartika_period": period.starts_on.isoformat() if period else None,
                "kartika_start": editing_period.starts_on.isoformat() if editing_period else None,
                "kartika_end": editing_period.ends_on.isoformat() if editing_period and editing_period.ends_on else None,
                "exists": schedule is not None,
                "archived": archived,
                "editable": not archived,
            }
        )
        response["Cache-Control"] = "no-store, private"
        return response

    def post(self, request):
        if not request.user.is_authenticated or not is_admin(request.user):
            return JsonResponse({"error": "Недостаточно прав"}, status=403)
        if not _owns_schedule_lock(request):
            return JsonResponse(
                {"error": "Блокировка редактирования истекла или принадлежит другой вкладке."}, status=409
            )

        date_value = request.POST.get("date", "")
        try:
            schedule_date = date.fromisoformat(date_value)
        except ValueError:
            return JsonResponse({"error": "Некорректная дата"}, status=400)
        today = _vilnius_today()
        current_monday = today - timedelta(days=today.weekday())
        if schedule_date < current_monday:
            return JsonResponse(
                {"error": "Расписание прошедших недель доступно только в архиве."},
                status=400,
            )

        schedule = DailySchedule.objects.filter(date=schedule_date).first()
        form = DailyScheduleForm(request.POST, instance=schedule, prefix="daily")
        if not form.is_valid():
            return JsonResponse({"errors": form.errors.get_json_data()}, status=400)

        try:
            schedule, post = sync_day_to_main_schedule(
                schedule_date, form.cleaned_data["content"]
            )
        except ScheduleStructureError as error:
            return JsonResponse({"error": str(error)}, status=400)
        period = (
            CalendarPeriod.objects.filter(starts_on__lte=schedule_date)
            .filter(
                models.Q(ends_on__gte=schedule_date)
                | models.Q(ends_on__isnull=True)
            )
            .order_by("-starts_on")
            .first()
        )
        return JsonResponse(
            {
                "date": schedule.date.isoformat(),
                "content": public_day_content(schedule.content),
                "raw_content": schedule.content,
                "categories": categories_in_html(schedule.content),
                "kartika": period is not None,
                "kartika_period": period.starts_on.isoformat() if period else None,
                "main_content": decorated_main_content(markdown(post.content)),
                "updated_at": schedule.updated_at.isoformat(),
                "archived": False,
                "editable": True,
            }
        )


@method_decorator(login_required, name="dispatch")
@method_decorator(user_passes_test(is_admin), name="dispatch")
class ScheduleEditLockView(View):
    def post(self, request):
        action = request.POST.get("action")
        token = request.POST.get("token", "")
        scope = request.POST.get("scope", "schedule")
        post_id = _post_id_for_edit_scope(scope)
        if post_id is None:
            return JsonResponse({"error": "Неизвестная область редактирования."}, status=400)
        if not token:
            return JsonResponse({"error": "Не передан идентификатор вкладки."}, status=400)
        with transaction.atomic():
            try:
                Post.objects.select_for_update().get(pk=post_id)
            except Post.DoesNotExist:
                return JsonResponse({"error": "Страница не найдена."}, status=404)
            lock = _active_schedule_lock(scope)
            if action == "acquire":
                # Only tokens issued by a browser using a held Web Lock can
                # replace a leftover lease from that same browser and account.
                browser_token = re.fullmatch(r"browser:([a-f0-9]{24}):[a-f0-9]{24}", token)
                previous_browser = re.fullmatch(r"browser:([a-f0-9]{24}):[a-f0-9]{24}", lock.token) if lock else None
                if (lock and lock.user_id == request.user.id and lock.token != token
                        and browser_token and previous_browser
                        and browser_token[1] == previous_browser[1]):
                    lock.token = token
                    lock.expires_at = timezone.now() + LOCK_LIFETIME
                    lock.save(update_fields=["token", "expires_at"])
                    return JsonResponse({"acquired": True})
                if lock and (lock.token != token or lock.user_id != request.user.id):
                    return JsonResponse({
                        "error": f"Эту страницу уже редактирует {lock.user.get_username()}. Дождитесь сохранения или выхода из режима редактирования.",
                        "locked_by": lock.user.get_username(),
                        "same_user": lock.user_id == request.user.id,
                    }, status=409)
                if lock:
                    lock.expires_at = timezone.now() + LOCK_LIFETIME
                    lock.save(update_fields=["expires_at"])
                else:
                    ScheduleEditLock.objects.create(scope=scope, user=request.user, token=token, expires_at=timezone.now() + LOCK_LIFETIME)
                return JsonResponse({"acquired": True})
            if action == "renew":
                if not lock or lock.token != token or lock.user_id != request.user.id:
                    return JsonResponse({"error": "Блокировка редактирования больше не принадлежит этой вкладке."}, status=409)
                lock.expires_at = timezone.now() + LOCK_LIFETIME
                lock.save(update_fields=["expires_at"])
                return JsonResponse({"acquired": True})
            if action == "release":
                ScheduleEditLock.objects.filter(scope=scope, token=token, user=request.user).delete()
                return JsonResponse({"released": True})
        return JsonResponse({"error": "Неизвестное действие."}, status=400)


@method_decorator(login_required, name="dispatch")
@method_decorator(user_passes_test(is_admin), name="dispatch")
class ScheduleEditUnlockView(View):
    template_name = "planner/schedule_edit_unlock.html"

    def get(self, request):
        _clear_expired_edit_locks()
        return render(request, self.template_name, {
            "edit_locks": ScheduleEditLock.objects.select_related("user").order_by("scope"),
        })

    def post(self, request):
        scope = request.POST.get("scope")
        if _post_id_for_edit_scope(scope) is None:
            return JsonResponse({"error": "Неизвестная область редактирования."}, status=400)
        ScheduleEditLock.objects.filter(scope=scope).delete()
        return render(request, self.template_name, {
            "edit_locks": ScheduleEditLock.objects.select_related("user").order_by("scope"),
            "unlocked": True,
        })


class Main(View):
    template_name = "planner/main.html"

    def get(self, request):
        return render(request, self.template_name, lunch_countdown_context())


@method_decorator(login_required, name="dispatch")
@method_decorator(user_passes_test(is_admin), name="dispatch")
class CabinetView(View):
    template_name = "planner/cabinet.html"

    def get(self, request, *args, **kwargs):
        return render(request, self.template_name)


class Planner(DetailView):
    model = Post
    template_name = "planner/post.html"

    def get(self, request, *args, **kwargs):
        return redirect("planner:new")

    def get_object(self, queryset=None):
        return get_object_or_404(Post, pk=12)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        post = self.get_object()

        # Получаем текущий день недели на литовском
        days_of_week = [
            "Pirmadienis",  # Понедельник
            "Antradienis",  # Вторник
            "Trečiadienis",  # Среда
            "Ketvirtadienis",  # Четверг
            "Penktadienis",  # Пятница
            "Šeštadienis",  # Суббота
            "Sekmadienis",  # Воскресенье
        ]
        current_day = days_of_week[datetime.now().weekday()]

        # Разделяем контент на строки
        lines = post.content.splitlines()

        # Обрамляем строку с текущим днем и добавляем ссылку только для первой недели
        highlighted_lines = []
        user_content_lines = []
        current_day_found = False
        saturday_found = False
        data = {"not_schedule_text": []}
        key = None

        # Получаем URL для регистрации
        registration_url = reverse("planner:lunch_register")

        for line in lines:
            if "savaitė" in line:
                if key:
                    data[key].extend(highlighted_lines)
                    user_content_lines.extend(highlighted_lines)
                    highlighted_lines = []
                key = line
                data[key] = []
            if key in data:
                if line == key:
                    continue
                if "Šeštadienis" in line and not saturday_found:
                    path = '{% url "planner:lunch_register" %}'
                    registration_link = (
                        '<span style="color: red; font-weight: bold;">'
                        f'<a href="{registration_url}">Registracija</a>'
                        "</span>"
                    )
                    line = line.replace(line, f"{line} {registration_link}")
                    saturday_found = True
                # Обрабатываем строку с текущим днем
                if current_day in line and not current_day_found:
                    highlighted_line = (
                        f'<div id="today"">'
                        f'<h6>{line.replace("#", "").strip()}</h6>'
                        f"</div>"
                    )
                    highlighted_lines.append(highlighted_line)
                    current_day_found = True
                else:
                    highlighted_lines.append(line)
            else:
                data["not_schedule_text"].append(line)
        data[key].extend(highlighted_lines)
        user_content_lines.extend(highlighted_lines)

        # Соединяем строки обратно в один текст
        highlighted_content = "\n".join(user_content_lines)

        context["content"] = markdown(highlighted_content)
        context["title"] = "Tvarkaraštis"
        context["image"] = post.image

        not_schedule_text = data["not_schedule_text"]
        del data["not_schedule_text"]

        data = {
            markdown(key): (
                markdown("\n".join(value))
                if isinstance(value, list)
                else markdown(value)
            )
            for key, value in data.items()
        }

        if not_schedule_text:  # Проверяем, что значение не пустое
            data["not_schedule_text"] = markdown("\n".join(not_schedule_text))

        context["data"] = data
        context["allowed_groups"] = ["Админ"]
        return context


@method_decorator(login_required, name="dispatch")
@method_decorator(user_passes_test(is_admin), name="dispatch")
class PostCreateView(CreateView):
    model = Post
    form_class = PostForm
    template_name = "planner/post_form.html"

    def get_success_url(self):
        return reverse_lazy("planner:post-detail", kwargs={"pk": self.object.pk})


class PostDetailView(DetailView):
    model = Post
    template_name = "planner/text_post.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        post = self.get_object()
        context["content"] = markdown(post.content)
        if post.pk == 14 and not self.request.user.is_authenticated:
            context["content"] = public_day_content(context["content"])
        context["content_has_heading"] = bool(
            re.search(r"<h[1-3]\b", context["content"], flags=re.IGNORECASE)
        )
        context["allowed_groups"] = ["Админ"]
        if self.request.user.is_authenticated and is_admin(self.request.user):
            context["editor_form"] = MainPostEditorForm(instance=post)
            context["unified_editor"] = True
            context["edit_lock_scope"] = _edit_scope_for_post(post.pk)
        return context


@method_decorator(login_required, name="dispatch")
@method_decorator(user_passes_test(is_admin), name="dispatch")
class PostUpdateView(UpdateView):
    model = Post
    form_class = MainPostEditorForm
    template_name = "planner/post_form.html"

    def get(self, request, *args, **kwargs):
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            post = self.get_object()
            day_dates = []
            period = None
            if post.pk == 12:
                try:
                    parsed = parse_schedule(post.content, reference_date=timezone.localdate())
                    day_dates = [day.date.isoformat() for day in parsed.days]
                    first_date = parsed.days[0].date
                    period = (
                        CalendarPeriod.objects.filter(starts_on__lt=first_date)
                        .filter(
                            models.Q(ends_on__gte=first_date)
                            | models.Q(ends_on__isnull=True)
                        )
                        .order_by("-starts_on")
                        .first()
                    )
                except ScheduleStructureError:
                    pass
            response = JsonResponse(
                {
                    "id": post.pk,
                    "content": post.content,
                    "day_dates": day_dates,
                    "kartika_start": period.starts_on.isoformat() if period else None,
                    "kartika_end": period.ends_on.isoformat() if period and period.ends_on else None,
                }
            )
            response["Cache-Control"] = "no-store, private"
            return response
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        post_id = self.kwargs.get("pk")
        scope = _edit_scope_for_post(post_id)
        if not _owns_schedule_lock(request, scope):
            return JsonResponse(
                {"error": "Блокировка редактирования истекла или принадлежит другой вкладке."}, status=409
            )
        self.object = self.get_object()
        previous_content = self.object.content
        form = self.get_form()

        if post_id == 12 and request.POST.get("action") == "validate-schedule-draft":
            if not form.is_valid():
                return JsonResponse({"error": "Введите текст расписания."}, status=400)
            try:
                parsed = validate_schedule_edit(form.cleaned_data["content"], previous_content, _vilnius_today())
            except ScheduleStructureError as error:
                return JsonResponse({
                    "error": str(error),
                    "warnings": schedule_timing_warnings(error.readable_days),
                }, status=400)
            result = {
                "day_dates": [day.date.isoformat() for day in parsed.days],
                "warnings": schedule_timing_warnings(parsed.days),
            }
            if request.POST.get("preview") == "1":
                result["preview"] = [
                    {"date": day.date.isoformat(), "text": BeautifulSoup(day.content, "html.parser").get_text("\n", strip=True)}
                    for day in parsed.days
                ]
            return JsonResponse(result)

        if form.is_valid():
            warning = None
            if self.object.pk == 12:
                try:
                    with transaction.atomic():
                        published = Post.objects.select_for_update().get(pk=12)
                        previous_content = published.content
                        validate_schedule_edit(form.cleaned_data["content"], previous_content, _vilnius_today())
                        self.object = form.save()
                        self.object, _ = sync_main_post_to_calendar(
                            self.object,
                            previous_content,
                            reference_date=_vilnius_today(),
                        )
                except ScheduleStructureError as error:
                    return JsonResponse({"error": str(error)}, status=400)
            else:
                self.object = form.save()
            if self.object.pk == 14:
                try:
                    self.object, _ = sync_calendar_post_to_main(
                        self.object,
                        previous_content,
                        reference_date=_vilnius_today(),
                    )
                except ScheduleStructureError as error:
                    warning = str(error)
            rendered_content = markdown(self.object.content)
            if self.object.pk == 12:
                rendered_content = decorated_main_content(rendered_content)
            return JsonResponse({
                "content": rendered_content,
                "warning": warning,
                "schedule_updated": self.object.pk in {12, 14} and warning is None,
            })

        return JsonResponse({"error": "Invalid form"}, status=400)


class NuarodosView(PostDetailView):
    def get_object(self, queryset=None):
        # Возвращаем объект с pk=15
        return Post.objects.get(pk=15)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["title"] = _("Links")
        return context


class VaishnavaCalendar(PostDetailView):
    extra_context = {"title": "Vaišnavų kalendorius"}

    def get_object(self, queryset=None):
        return Post.objects.get(pk=14)

class VaishnavaEtiquette(PostDetailView):
    extra_context = {"title": "Vaišnavų etiketas"}

    def get_object(self, queryset=None):
        return Post.objects.get(pk=20)


class BhaktuPerliukaiView(PostDetailView):
    extra_context = {"title": "Bhaktų perliukai"}

    def get_object(self, queryset=None):
        return Post.objects.get(pk=21)


class IsdView(PostDetailView):
    extra_context = {"title": "ISKCON Lietuvoje: Pagrindiniai veiklos principai"}

    def get_object(self, queryset=None):
        return Post.objects.get(pk=22)


class CleanlinessStandards(PostDetailView):
    extra_context = {"title": "Švaros standartai"}

    def get_object(self, queryset=None):
        return Post.objects.get(pk=23)


class Philosophy(PostDetailView):
    extra_context = {"title": "filosofija"}

    def get_object(self, queryset=None):
        return Post.objects.get(pk=24)


class Practice(PostDetailView):
    extra_context = {"title": "praktika"}

    def get_object(self, queryset=None):
        return Post.objects.get(pk=25)


@method_decorator(login_required, name="dispatch")
class ArchiveView(PostDetailView):
    template_name = "planner/post.html"

    def get_object(self, queryset=None):
        return Post.objects.get(pk=17)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if is_admin(self.request.user):
            context["editor_form"] = MainPostEditorForm(instance=self.object)
            context["unified_editor"] = True
            context["archive_editor"] = True
        return context


@method_decorator(login_required, name="dispatch")
class ImageListView(View):
    def get(self, request):
        scene = HomeScene.objects.filter(pk=1).first()
        context = {"form": HomeSceneForm(instance=scene), "home_scene": scene}
        return render(request, "planner/image_list.html", context)

    def post(self, request):
        scene = HomeScene.objects.filter(pk=1).first() or HomeScene(pk=1)
        form = HomeSceneForm(request.POST, request.FILES, instance=scene)
        if form.is_valid():
            form.save()
            return redirect("planner:image_list")
        return render(request, "planner/image_list.html", {"form": form, "home_scene": scene}, status=400)


@method_decorator(login_required, name="dispatch")
class HomeSceneLayoutView(View):
    def post(self, request):
        import json

        scene = HomeScene.objects.filter(pk=1).first()
        if not scene or not scene.background:
            return JsonResponse({"error": "Сначала загрузите фон."}, status=400)
        try:
            submitted = json.loads(request.body)
            limits = {
                "background_height": (160, 1800),
                "background_y": (-1000, 1000),
                "object_x": (-50, 150),
                "object_y": (-1000, 1800),
                "object_width": (30, 1000),
            }
            layout = {}
            for name in ("watch", "smartphone", "shovel", "tablet", "computer", "tv"):
                values = submitted[name]
                layout[name] = {}
                for key, (minimum, maximum) in limits.items():
                    value = float(values[key])
                    if not value.is_integer() or not minimum <= value <= maximum:
                        raise ValueError(key)
                    layout[name][key] = int(value)
        except (TypeError, ValueError, KeyError, OverflowError):
            return JsonResponse({"error": "Некорректные настройки оформления."}, status=400)
        scene.layout = layout
        scene.save(update_fields=["layout", "updated_at"])
        return JsonResponse({"success": True})

class LunchRegistrationView(View):
    template_name = "planner/registration_or_feedback.html"

    def get(self, request):
        if lunch_registration_deadline() is None:
            error_message = "Registration is over"
            return redirect(
                f"{reverse('planner:lunch_closed')}?message={error_message}"
            )

        form = LunchParticipantForm()
        return render(
            request,
            self.template_name,
            {
                "form": form,
                "title": _("Saturday lunch registration"),
                "register_lunch": True,
                "header_title": _("Saturday lunch registration"),
                "text": _("Dear guests of Sri Sri Nitai Gaurasundara Temple! To make sure there is enough prasadam for everyone, please tell us in advance how many lunch portions you would like."),
            },
        )

    def post(self, request):
        ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"
        if lunch_registration_deadline() is None:
            if ajax:
                return JsonResponse({"closed": True}, status=400)
            return redirect(f"{reverse('planner:lunch_closed')}?message=Registration is over")
        form = LunchParticipantForm(request.POST, prefix="lunch" if ajax else None)

        # Защита от спама роботов
        if form.is_valid():
            if form.cleaned_data.get("robot"):
                print("Это робот")
                if ajax:
                    return JsonResponse({"success": True})
                return redirect("planner:lunch_success")
            if lunch_registration_deadline() is None:
                if ajax:
                    return JsonResponse({"closed": True}, status=400)
                return redirect(f"{reverse('planner:lunch_closed')}?message=Registration is over")
            if not form.cleaned_data.get("error_message"):
                participant = form.save()

                # Формируем текст уведомления
                subject = (
                    f"{participant.name} зарегистрировался на обед {participant.date}"
                )
                message = (
                    f"Пользователь по имени {participant.name} с email {participant.email},\n"
                    f"зарегистрировался на субботний обед, который состоится: {participant.date}.\n"
                    f"Количество порций: {participant.portions}"
                )
                if participant.comment:
                    message += f",\nКомментарий: {participant.comment}"

                queue_admin_notification(subject, message, participant.email)

                if ajax:
                    return JsonResponse({"success": True})
                return redirect("planner:lunch_success")

        print("Форма не валидна")
        if form.cleaned_data.get("error_message"):
            error_message = form.cleaned_data.get("error_message")
            if ajax:
                return JsonResponse({"closed": True}, status=400)
            return redirect(
                f"{reverse('planner:lunch_closed')}?message={error_message}"
            )

        if ajax:
            return JsonResponse(
                {"errors": {field: list(messages) for field, messages in form.errors.items()}},
                status=400,
            )

        return render(
            request,
            self.template_name,
            {
                "form": form,
                "title": _("Lunch registration"),
                "errors": form.errors,  # Можно передать ошибки в контекст для отображения на странице
            },
        )


class LunchSuccessView(View):
    template_name = "planner/success.html"

    def get(self, request):
        return render(
            request,
            self.template_name,
            context={"title": _("You are registered!"), "form": "lunch"},
        )


class LunchClosedView(View):
    template_name = "planner/success.html"

    def get(self, request):
        message = request.GET.get("message")
        context = {
            "title": _("Registration failed"),
            "form": "registration_failed",
            "message": message,
        }
        return render(request, self.template_name, context=context)


class LunchParticipantListView(ListView):
    template_name = "planner/lunch_participants.html"

    def get(self, request):
        one_day_ago = timezone.now() - timedelta(days=1)
        participants = LunchParticipant.objects.filter(date__gte=one_day_ago)
        context = {
            "participants": participants,
        }

        return render(request, self.template_name, context)


class AllLunchParticipantListView(ListView):
    model = LunchParticipant
    template_name = "planner/lunch_participants.html"
    context_object_name = "participants"


class FeedbackView(View):
    template_name = "planner/registration_or_feedback.html"  # Универсальное название

    def get_context_data(self):
        return {"title": _("Feedback"), "header_title": _("Feedback")}

    def get(self, request):
        context = self.get_context_data()
        form = FeedbackForm()
        context["form"] = form
        return render(request, self.template_name, context)

    def post(self, request):
        ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"
        form = FeedbackForm(request.POST, prefix="feedback" if ajax else None)
        if form.is_valid():
            if form.cleaned_data.get("robot"):
                print("Это робот")
                if ajax:
                    return JsonResponse({"success": True})
                return redirect("planner:feedback_success")

            feedback = form.save()

            subject = f"Обратная связь от {feedback.name}"
            message = f"Пользователь по имени {feedback.name} с email {feedback.email}, оставил обратную связь:\n{feedback.text}"
            queue_admin_notification(subject, message, feedback.email)

            if ajax:
                return JsonResponse({"success": True})
            return redirect(
                "planner:feedback_success"
            )  # Перенаправление на страницу успеха

        if ajax:
            return JsonResponse(
                {"errors": {field: list(messages) for field, messages in form.errors.items()}},
                status=400,
            )

        context = self.get_context_data()
        context["form"] = form
        return render(request, self.template_name, context)


class FeedbackSuccessView(View):
    template_name = "planner/success.html"

    def get(self, request):
        return render(
            request,
            self.template_name,
            context={"title": _("Message sent!"), "form": "feedback"},
        )


@method_decorator(login_required, name="dispatch")
@method_decorator(user_passes_test(is_admin), name="dispatch")
class LunchParticipantDeleteView(DeleteView):
    model = LunchParticipant
    template_name = "planner/delete_person.html"
    success_url = reverse_lazy("planner:lunch_participants")
    extra_context = {"path": "planner:lunch_participants"}


class PageNotFoundView(View):
    def get(self, request, *args, **kwargs):
        return render(request, "planner/404.html", {"path": request.path}, status=404)


from django.shortcuts import render
from django.views import View

from .forms import TextForm
from .models import Text


@method_decorator(login_required, name="dispatch")
@method_decorator(user_passes_test(is_admin), name="dispatch")
class TextView(View):
    template_name = "planner/text.html"

    def get(self, request, *args, **kwargs):
        form = TextForm()
        return render(
            request,
            self.template_name,
            {"myform": form, "editor_open": True},
        )

    def post(self, request, *args, **kwargs):
        form = TextForm(request.POST)
        if form.is_valid():
            text = form.save()
            return redirect("planner:text_detail", pk=text.pk)
        return render(
            request,
            self.template_name,
            {"myform": form, "editor_open": True},
        )


class TextDetailView(DetailView):
    model = Text
    template_name = (
        "planner/text_detail.html"  # Укажи свой шаблон для отображения текста
    )
    context_object_name = "text"

    def get_object(self):
        # Получаем объект текста по pk
        return get_object_or_404(Text, pk=self.kwargs["pk"])


@method_decorator(login_required, name="dispatch")
@method_decorator(user_passes_test(is_admin), name="dispatch")
class TextUpdateView(UpdateView):
    model = Text
    form_class = TextForm
    template_name = "planner/text.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["myform"] = context["form"]
        return context

    def get_success_url(self):
        return reverse_lazy("planner:text_detail", kwargs={"pk": self.object.pk})


@method_decorator(login_required, name="dispatch")
@method_decorator(user_passes_test(is_admin), name="dispatch")
class DraftTextView(DetailView):
    template_name = "planner/post.html"
    extra_context = {"title": "Черновик"}

    def get_object(self, queryset=None):
        return Post.objects.get(pk=18)
