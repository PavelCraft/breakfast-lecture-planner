from importlib import import_module
from unittest.mock import patch

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase
from django.urls import reverse

from planner.models import Post
from planner.forms import MainPostEditorForm


class TextPostPageTests(TestCase):
    def setUp(self):
        admin_group = Group.objects.create(name="Админ")
        self.admin = get_user_model().objects.create_user("admin", password="secret")
        self.admin.groups.add(admin_group)
        for post_id, title in (
            (14, "Calendar text"),
            (15, "Links"),
            (21, "Old renovation title"),
            (22, "Principles"),
        ):
            Post.objects.create(pk=post_id, title=title, content=f"<p>Text {post_id}</p>")

    def test_guest_menu_pages_are_text_only(self):
        for view_name in ("vaishnava_calendar", "nuorodos", "bhaktu_perliukai", "principai"):
            with self.subTest(view_name=view_name):
                response = self.client.get(reverse(f"planner:{view_name}"))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'class="post-content text-post-content"')
                self.assertNotContains(response, "data-schedule-calendar")
                self.assertNotContains(response, 'id="text-post-editor"')

    def test_links_page_has_public_title_and_design_hook(self):
        response = self.client.get(reverse("planner:nuorodos"))

        self.assertContains(response, '<h1 class="text-post-title">Nuorodos</h1>', html=True)
        self.assertContains(response, 'class="text-post-card text-post-card--post-15"')

    def test_principles_page_has_descriptive_title(self):
        response = self.client.get(reverse("planner:principai"))

        self.assertContains(
            response,
            '<h1 class="text-post-title">ISKCON Lietuvoje: Pagrindiniai veiklos principai</h1>',
            html=True,
        )

    def test_faq_has_table_carousel_for_admins(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("planner:faq"))

        self.assertContains(response, "Как создать и заполнить таблицу в CKEditor?")
        self.assertContains(response, 'data-faq-carousel')
        self.assertContains(response, "img/faq/table-step-1.png")
        self.assertContains(response, "img/faq/table-step-6.png")
        self.assertContains(response, "js/faq_carousel.js")

    def test_old_renovation_url_is_removed(self):
        response = self.client.get("/remonto-darbai/")
        self.assertEqual(response.status_code, 404)

    def test_intermediate_kuryba_url_is_removed(self):
        response = self.client.get("/kuryba/")
        self.assertEqual(response.status_code, 404)

    def test_public_menu_is_one_column_with_expected_links(self):
        response = self.client.get(reverse("planner:bhaktu_perliukai"))
        html = response.content.decode()
        expected = [
            reverse("planner:new"),
            reverse("planner:vaishnava_calendar"),
            reverse("planner:bhaktu_perliukai"),
            reverse("planner:principai"),
            reverse("planner:nuorodos"),
        ]
        first_menu = html.split('<ul class="dropdown', 1)[1].split("</ul>", 1)[0]
        positions = [first_menu.index(f'href="{url}"') for url in expected]
        self.assertEqual(positions, sorted(positions))
        self.assertNotIn("Events and projects", first_menu)
        self.assertNotIn("About us", first_menu)

    def test_data_migration_renames_only_the_legacy_heading(self):
        post = Post.objects.get(pk=21)
        post.title = "Šventyklos remonto darbai"
        post.content = "# Šventyklos remonto darbai\n\n<p>Keep this text</p>"
        post.save(update_fields=["title", "content"])
        migration = import_module("planner.migrations.0008_rename_creativity_page")

        migration.rename_creativity_page(apps, None)

        post.refresh_from_db()
        self.assertEqual(post.title, "Kūryba")
        self.assertEqual(post.content, "# Kūryba\n\n<p>Keep this text</p>")

    def test_admin_gets_ckeditor_without_schedule_controls(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("planner:bhaktu_perliukai"))
        self.assertContains(response, 'id="text-post-editor"')
        self.assertContains(response, 'id="id_content"')
        self.assertContains(response, "insertTable")
        self.assertContains(response, "css/ckeditor_tables.css")
        self.assertContains(response, 'window.scheduleEditLockScope = "post\\u002D21"')
        self.assertContains(response, "js/text_post_editor.js")
        self.assertNotContains(response, "js/hashtag_mentions.js")
        self.assertNotContains(response, 'data-marker-controls="main"')

    def test_calendar_text_page_uses_hashtag_suggestions_and_schedule_lock(self):
        self.client.force_login(self.admin)
        post = Post.objects.get(pk=14)
        form = MainPostEditorForm(instance=post)
        response = self.client.get(reverse("planner:vaishnava_calendar"))

        self.assertIn("mention", form.fields["content"].widget.config)
        self.assertIn("#Ekadaši", str(form.fields["content"].widget.config))
        self.assertContains(response, 'window.scheduleEditLockScope = "schedule"')
        self.assertContains(response, "js/hashtag_mentions.js")

    def test_calendar_hashtags_are_only_visible_to_signed_in_users(self):
        Post.objects.filter(pk=14).update(content="<p>Programa #Pasninkas</p>")
        url = reverse("planner:vaishnava_calendar")
        response = self.client.get(url)
        self.assertContains(response, "Programa")
        self.assertNotContains(response, "#Pasninkas")
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(url), "Programa #Pasninkas")

    def test_latest_data_migration_renames_the_intermediate_heading(self):
        post = Post.objects.get(pk=21)
        post.title = "Kūryba"
        post.content = "# Kūryba\n\n<p>Keep this text</p>"
        post.save(update_fields=["title", "content"])
        migration = import_module("planner.migrations.0009_rename_bhaktu_perliukai_page")

        migration.rename_bhaktu_perliukai_page(apps, None)

        post.refresh_from_db()
        self.assertEqual(post.title, "Bhaktų perliukai")
        self.assertEqual(post.content, "# Bhaktų perliukai\n\n<p>Keep this text</p>")

    def test_principles_heading_data_migration_replaces_only_isd_heading(self):
        post = Post.objects.get(pk=22)
        post.title = "isd"
        post.content = "# isd\n\n<p>Keep this text</p>"
        post.save(update_fields=["title", "content"])
        migration = import_module("planner.migrations.0011_rename_principles_heading")

        migration.rename_principles_heading(apps, None)

        post.refresh_from_db()
        expected = "ISKCON Lietuvoje: Pagrindiniai veiklos principai"
        self.assertEqual(post.title, expected)
        self.assertEqual(post.content, f"# {expected}\n\n<p>Keep this text</p>")

    def test_same_page_is_locked_but_different_page_can_be_edited(self):
        first = Client()
        second = Client()
        first.force_login(self.admin)
        second.force_login(self.admin)
        lock_url = reverse("planner:schedule_edit_lock")

        self.assertEqual(
            first.post(lock_url, {"action": "acquire", "token": "tab-one", "scope": "post-21"}).status_code,
            200,
        )
        self.assertEqual(
            second.post(lock_url, {"action": "acquire", "token": "tab-two", "scope": "post-21"}).status_code,
            409,
        )
        self.assertEqual(
            second.post(lock_url, {"action": "acquire", "token": "links-tab", "scope": "post-15"}).status_code,
            200,
        )

    @patch("planner.views.sync_daily_schedules")
    def test_ajax_save_requires_own_lock_and_does_not_parse_schedule(self, sync_schedule):
        self.client.force_login(self.admin)
        edit_url = reverse("planner:post-edit", args=[21])
        denied = self.client.post(
            edit_url,
            {"content": "<p>New creative text</p>", "edit_lock_token": "page-tab"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(denied.status_code, 409)

        self.client.post(
            reverse("planner:schedule_edit_lock"),
            {"action": "acquire", "token": "page-tab", "scope": "post-21"},
        )
        response = self.client.post(
            edit_url,
            {"content": "<p>New creative text</p>", "edit_lock_token": "page-tab"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["content"], "<p>New creative text</p>")
        self.assertEqual(Post.objects.get(pk=21).content, "<p>New creative text</p>")
        sync_schedule.assert_not_called()

    def test_editor_fetches_fresh_text_without_cache(self):
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse("planner:post-edit", args=[21]),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["content"], "<p>Text 21</p>")
        self.assertEqual(response.headers["Cache-Control"], "no-store, private")
