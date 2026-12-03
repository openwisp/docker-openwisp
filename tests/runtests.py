import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock
from urllib import error as urlerror
from urllib import request
from urllib.parse import urlsplit, urlunsplit

import requests
from scripts.precompress_static import ASSETS
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from utils import BaseTestUtils, FunctionalTestUtils

TEST_TOPOLOGY_ID = "00000000-0000-0000-0000-000000000000"


# 0 in the name is on purpose for alphabetical discovery
class Test0Preconditions(BaseTestUtils, unittest.TestCase):
    """Checks to perform before tests"""

    def test_wait_for_services(self):
        """This test wait for services to be started up.

        Then checks if the openwisp-dashboard login page is reachable.
        Should be called first before calling another test.
        """

        isServiceReachable = False
        max_retries = self.config["services_max_retries"]
        delay_retries = self.config["services_delay_retries"]
        for _ in range(1, max_retries):
            try:
                admin_login_page = (
                    f"{self.config['app_url']}{self.reverse_url('admin:login')}"
                )
                # check if we can reach to admin login page
                # and the page return 200 OK status code
                if request.urlopen(admin_login_page, context=self.ctx).getcode() == 200:
                    isServiceReachable = True
                    break
            except (RuntimeError, urlerror.HTTPError, OSError, ConnectionResetError):
                # if error occurred, retry to reach the admin
                # login page after delay_retries second(s)
                time.sleep(delay_retries)
        if not isServiceReachable:
            self.fail("ERROR: openwisp-dashboard login page not reachable!")

        # Ensure all celery workers are online
        container_id = self.docker_compose_get_container_id("celery")
        celery_container = self.docker_client.containers.get(container_id)
        for _ in range(0, max_retries):
            result = celery_container.exec_run("celery -A openwisp status")
            online_workers = result.output.decode("utf-8").split("\n")[-2]
            try:
                assert online_workers == "5 nodes online."
                break
            except AssertionError:
                # if error occurred, retry to reach the celery workers
                # after delay_retries second(s)
                time.sleep(delay_retries)
        else:
            self.fail(f"All celery workers are not online: {online_workers}")


class Test1Dashboard(BaseTestUtils, unittest.TestCase):
    def test_dashboard_uses_same_origin_api_urls(self):
        """Ensure dashboard browser requests use module default relative URLs."""
        output, _ = self._execute_django_shell_command(
            "from openwisp_controller.settings import OPENWISP_CONTROLLER_API_HOST; "
            "from openwisp_firmware_upgrader.settings import FIRMWARE_API_BASEURL; "
            "from openwisp_monitoring.settings import MONITORING_API_BASEURL; "
            "from openwisp_network_topology.settings import TOPOLOGY_API_BASEURL; "
            "from openwisp_notifications.settings import HOST; "
            "from openwisp_radius.settings import RADIUS_API_BASEURL; "
            "print(OPENWISP_CONTROLLER_API_HOST, FIRMWARE_API_BASEURL, "
            "MONITORING_API_BASEURL, TOPOLOGY_API_BASEURL, HOST, "
            "RADIUS_API_BASEURL)"
        )
        self.assertEqual(
            output.strip().splitlines()[-1],
            "None / None None None /",
            "Dashboard API URLs must use same-origin module defaults.",
        )

    def test_dashboard_resolves_topology_api_urls(self):
        topology_url = self.reverse_url(
            "network_graph", kwargs={"pk": TEST_TOPOLOGY_ID}
        )
        output, _ = self._execute_django_shell_command(
            "from django.urls import is_valid_path; "
            f"print(bool(is_valid_path({topology_url!r})))"
        )
        self.assertEqual(
            output.strip().splitlines()[-1],
            "True",
            "Dashboard must serve topology API URLs.",
        )

    def test_dashboard_excludes_disabled_topology_api_urls(self):
        topology_url = self.reverse_url(
            "network_graph", kwargs={"pk": TEST_TOPOLOGY_ID}
        )
        output, _ = self._execute_django_shell_command(
            "from django.urls import is_valid_path; "
            f"print(bool(is_valid_path({topology_url!r})))",
            environment={"USE_OPENWISP_TOPOLOGY": "False"},
        )
        self.assertEqual(
            output.strip().splitlines()[-1],
            "False",
            "Dashboard must not serve disabled topology API URLs.",
        )

    def test_dashboard_resolves_radius_api_urls(self):
        radius_url = self.reverse_url(
            "radius:rest_register", kwargs={"slug": "default"}
        )
        output, _ = self._execute_django_shell_command(
            "from django.urls import is_valid_path; "
            f"print(bool(is_valid_path({radius_url!r})))"
        )
        self.assertEqual(
            output.strip().splitlines()[-1],
            "True",
            "Dashboard must serve RADIUS API URLs.",
        )

    def test_dashboard_excludes_disabled_radius_api_urls(self):
        radius_url = self.reverse_url(
            "radius:rest_register", kwargs={"slug": "default"}
        )
        output, _ = self._execute_django_shell_command(
            "from django.urls import is_valid_path; "
            f"print(bool(is_valid_path({radius_url!r})))",
            environment={"USE_OPENWISP_RADIUS": "False"},
        )
        self.assertEqual(
            output.strip().splitlines()[-1],
            "False",
            "Dashboard must not serve disabled RADIUS API URLs.",
        )

    def test_dashboard_channels_redis_socket_timeout(self):
        channel_redis_url = "redis://redis:6379/1"
        output, _ = self._execute_django_shell_command(
            "from django.conf import settings; import json; print(json.dumps("
            "settings.CHANNEL_LAYERS['default']['CONFIG']['hosts'][0]))",
            environment={"CHANNEL_REDIS_URL": channel_redis_url},
        )
        self.assertEqual(
            json.loads(output.strip().splitlines()[-1]),
            {"address": channel_redis_url, "socket_timeout": None},
            "Channels Redis host must have an unlimited socket timeout.",
        )

    def _firmware_beat_schedule(self, **environment):
        script = Path(__file__).parent / "scripts" / "firmware_schedule.py"
        output, _ = self._execute_django_shell_command(
            script.read_text(),
            environment={
                "TEST_FIRMWARE_SCHEDULE": json.dumps(
                    {
                        "USE_OPENWISP_FIRMWARE": "True",
                        "USE_OPENWISP_CELERY_FIRMWARE": "True",
                        **environment,
                    }
                )
            },
        )
        return json.loads(output.strip().splitlines()[-1])

    def test_firmware_beat_schedule_defaults(self):
        self.assertEqual(
            self._firmware_beat_schedule(),
            {
                "openwisp_firmware_upgrader.tasks.check_pending_upgrades": 600,
                "openwisp_firmware_upgrader.tasks.send_pending_upgrade_reminders": 604800,  # noqa: E501
                "openwisp_firmware_upgrader.tasks.execute_scheduled_upgrades": 60,
            },
        )

    def test_firmware_beat_schedule_interval_overrides(self):
        self.assertEqual(
            self._firmware_beat_schedule(
                OPENWISP_FIRMWARE_UPGRADER_CHECK_PENDING_FREQUENCY="2",
                OPENWISP_FIRMWARE_UPGRADER_REMINDER_FREQUENCY="30",
                OPENWISP_FIRMWARE_UPGRADER_SCHEDULED_UPGRADE_FREQUENCY="5",
            ),
            {
                "openwisp_firmware_upgrader.tasks.check_pending_upgrades": 120,
                "openwisp_firmware_upgrader.tasks.send_pending_upgrade_reminders": 1800,
                "openwisp_firmware_upgrader.tasks.execute_scheduled_upgrades": 300,
            },
        )

    def test_firmware_beat_schedule_requires_both_feature_flags(self):
        with self.subTest("Firmware module disabled"):
            self.assertEqual(
                self._firmware_beat_schedule(USE_OPENWISP_FIRMWARE="False"), {}
            )

        with self.subTest("Firmware worker disabled"):
            self.assertEqual(
                self._firmware_beat_schedule(USE_OPENWISP_CELERY_FIRMWARE="False"),
                {},
            )


class TestInitialData(BaseTestUtils, unittest.TestCase):
    """Tests for default data created before the dashboard starts."""

    def test_names_do_not_select_initial_data(self):
        script = Path(__file__).parent / "scripts" / "initial_data.py"
        output, _ = self._execute_docker_compose_command(
            [
                "docker",
                "compose",
                "run",
                "--rm",
                "--no-deps",
                "--volume",
                f"{script}:/test_initial_data.py:ro",
                "--entrypoint",
                "python",
                "dashboard",
                "manage.py",
                "shell",
                "-c",
                "exec(open('/test_initial_data.py').read())",
            ],
            use_text_mode=True,
        )
        self.assertEqual(
            output.strip().splitlines()[-1], "initial data selectors passed"
        )


class TestServices(FunctionalTestUtils, unittest.TestCase):
    custom_static_token = None
    custom_settings_path = (
        Path(BaseTestUtils.root_location)
        / "customization"
        / "configuration"
        / "django"
        / "custom_django_settings.py"
    )

    @property
    def failureException(self):
        TestServices.failed_test = True
        return super().failureException

    @classmethod
    def _setup_admin_theme_links(cls):
        """Configure custom assets before creating Selenium sessions."""
        cls.custom_settings_existed = cls.custom_settings_path.exists()
        if cls.custom_settings_existed:
            cls.custom_settings = cls.custom_settings_path.read_text()
        cls.addClassCleanup(cls._cleanup_admin_theme_links)
        cls.custom_static_token = str(time.time_ns())
        cls.custom_css_path = (
            Path(cls.root_location)
            / "customization"
            / "theme"
            / "custom"
            / cls.config["custom_css_filename"]
        )
        cls.custom_css_directory_existed = cls.custom_css_path.parent.exists()
        cls.custom_css_existed = cls.custom_css_path.exists()
        if cls.custom_css_existed:
            cls.custom_css = cls.custom_css_path.read_bytes()
        cls.custom_css_path.parent.mkdir(parents=True, exist_ok=True)
        cls.custom_css_path.write_text(
            f"body{{--openwisp-test: {cls.custom_static_token};}}"
        )
        theme_links = [
            {
                "type": "text/css",
                "href": "/static/admin/css/openwisp.css",
                "rel": "stylesheet",
                "media": "all",
            },
            {
                "type": "text/css",
                "href": f"/static/custom/{cls.config['custom_css_filename']}",
                "rel": "stylesheet",
                "media": "all",
            },
            {
                "type": "image/svg+xml",
                "href": "/static/ui/openwisp/images/favicon.svg",
                "rel": "icon",
            },
        ]
        with cls.custom_settings_path.open("a") as custom_settings:
            custom_settings.write(f"\nOPENWISP_ADMIN_THEME_LINKS = {theme_links!r}\n")
        cls._execute_docker_compose_command(
            ["docker", "compose", "up", "--detach", "--force-recreate", "dashboard"]
        )
        for _ in range(cls.config["services_max_retries"]):
            try:
                admin_login_page = (
                    f"{cls.config['app_url']}{cls.reverse_url('admin:login')}"
                )
                if request.urlopen(admin_login_page, context=cls.ctx, timeout=10):
                    return
            except (RuntimeError, urlerror.HTTPError, OSError, ConnectionResetError):
                time.sleep(cls.config["services_delay_retries"])
        raise RuntimeError(
            "Dashboard did not start after applying test theme settings."
        )

    @classmethod
    def _cleanup_admin_theme_links(cls):
        if cls.custom_settings_existed:
            cls.custom_settings_path.write_text(cls.custom_settings)
        else:
            cls.custom_settings_path.unlink(missing_ok=True)
        if cls.custom_css_existed:
            cls.custom_css_path.write_bytes(cls.custom_css)
        else:
            cls.custom_css_path.unlink(missing_ok=True)
        if not cls.custom_css_directory_existed:
            cls.custom_css_path.parent.rmdir()
        cls._execute_docker_compose_command(
            ["docker", "compose", "up", "--detach", "--force-recreate", "dashboard"]
        )

    @classmethod
    def _cleanup_stale_test_data(cls):
        """Delete test-created users that may remain from a previous failed run.

        Runs before tests start so each CI attempt begins with a clean
        slate. Uses the Django ORM directly (via docker compose exec) to
        avoid any Selenium dependency during setup.
        """
        try:
            cls.delete_test_users("signup-user", "test_superuser", "test_superuser2")
        except Exception as e:
            exc_type = type(e).__name__
            print(
                f"Warning: stale test data cleanup failed ({exc_type}: {e}). "
                "Individual tests may fail if stale data is present."
            )

    @classmethod
    def setUpClass(cls):
        cls.failed_test = False
        cls.live_server_url = cls.config["app_url"]
        cls.admin_username = cls.config["username"]
        cls.admin_password = cls.config["password"]
        # Django Test Setup
        if cls.config["load_init_data"]:
            test_data_file = os.path.join(
                os.path.dirname(os.path.realpath(__file__)), "data.py"
            )
            entrypoint = "python manage.py shell --command='import data; data.setup()'"
            cls._execute_docker_compose_command(
                [
                    "docker",
                    "compose",
                    "run",
                    "--rm",
                    "--entrypoint",
                    entrypoint,
                    "--volume",
                    f"{test_data_file}:/opt/openwisp/data.py",
                    "dashboard",
                ]
            )
            cls._execute_docker_compose_command(
                ["docker", "compose", "up", "--detach"],
            )
        cls._setup_admin_theme_links()
        cls._cleanup_stale_test_data()
        # Create base drivers (Firefox)
        if cls.config["driver"] == "firefox":
            cls.base_driver = cls.get_firefox_webdriver()
            cls.second_driver = cls.get_firefox_webdriver()
        # Create base drivers (Chromium)
        if cls.config["driver"] == "chromium":
            cls.base_driver = cls.get_chrome_webdriver()
            cls.second_driver = cls.get_chrome_webdriver()
        cls.web_driver = cls.base_driver

    @classmethod
    def tearDownClass(cls):
        try:
            cls.delete_test_users(*cls.test_usernames_to_delete)
            cls.test_usernames_to_delete.clear()
        except Exception as e:
            exc_type = type(e).__name__
            print(f"Unable to delete test users: {exc_type}: {e}")
        cls.second_driver.quit()
        cls.base_driver.quit()
        if cls.failed_test and cls.config["logs"]:
            cmd = subprocess.Popen(
                ["docker", "compose", "logs"],
                universal_newlines=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=cls.root_location,
            )
            output, _ = map(str, cmd.communicate())
            print(f"One of the containers are down!\nOutput:\n{output}")

    def test_admin_login(self):
        self.login()
        self.login(driver=self.second_driver)
        try:
            self.wait_for_presence(By.CLASS_NAME, "logout")
            self.wait_for_presence(By.CLASS_NAME, "logout", driver=self.second_driver)
        except TimeoutError:
            message = (
                "Login failed. Credentials used were username: "
                f"{self.config['username']} & Password: {self.config['password']}"
            )
            self.fail(message)

    def test_dev_mode_admin_access(self):
        """Ensure the development profile permits browser access to the admin."""
        app_url = urlsplit(self.config["app_url"])
        login_url = self.reverse_url("admin:login")
        http_url = urlunsplit(("http", app_url.netloc, login_url, "", ""))
        https_url = urlunsplit(("https", app_url.netloc, login_url, "", ""))
        http_response = requests.get(http_url, allow_redirects=False, timeout=10)
        https_response = request.urlopen(https_url, context=self.ctx, timeout=10)
        self.assertEqual(
            http_response.status_code,
            200,
            "DEV_MODE must serve the admin login page over HTTP without a redirect.",
        )
        self.assertEqual(
            https_response.headers.get("Strict-Transport-Security"),
            "max-age=0",
            "DEV_MODE must clear previously cached HSTS policies.",
        )
        output, _ = self._execute_django_shell_command(
            "from django.conf import settings; "
            "print(*settings.CORS_ALLOWED_ORIGINS[:2])"
        )
        self.assertEqual(
            set(output.strip().splitlines()[-1].split()),
            {self.config["app_url"], self.config["api_url"]},
            "DEV_MODE must retain HTTPS canonical application URLs.",
        )
        self.base_driver.get(https_url)
        self.assertIn("OpenWISP", self.base_driver.title)

    def test_redis_tls_certificate_policy(self):
        for dev_mode, expected_certificate_requirement in (
            ("False", "True"),
            ("True", "False"),
        ):
            with self.subTest(dev_mode=dev_mode):
                output, _ = self._execute_django_shell_command(
                    "import ssl; from django.conf import settings; "
                    "print(settings.CELERY_BROKER_USE_SSL['ssl_cert_reqs'] "
                    "== ssl.CERT_REQUIRED)",
                    environment={
                        "DEV_MODE": dev_mode,
                        "REDIS_USE_TLS": "True",
                    },
                )
                self.assertEqual(
                    output.strip().splitlines()[-1],
                    expected_certificate_requirement,
                )

    def test_redis_buckets_are_separated(self):
        output, _ = self._execute_django_shell_command(
            "from django.conf import settings; "
            "print(settings.SESSION_CACHE_ALIAS, "
            "settings.CACHES['default']['LOCATION'], "
            "settings.CACHES['sessions']['LOCATION'], "
            "settings.CHANNEL_LAYERS['default']['CONFIG']['hosts'][0]['address'], "
            "settings.CELERY_BROKER_URL, "
            "settings.CACHES['default']['OPTIONS'].get('PASSWORD'), "
            "settings.CACHES['sessions']['OPTIONS'].get('PASSWORD'))",
            environment={"REDIS_PASS": "test-password"},
        )
        values = output.strip().splitlines()[-1].split()
        self.assertEqual(
            values[0],
            "sessions",
        )
        self.assertEqual(
            [urlsplit(value).path for value in values[1:5]],
            ["/0", "/1", "/3", "/2"],
            "Django cache, sessions, Channels and Celery must use distinct "
            "Redis buckets.",
        )
        self.assertEqual(
            values[5:],
            ["test-password", "test-password"],
            "Django cache and sessions must use the configured Redis password.",
        )

    def test_custom_static_files_loaded(self):
        self.login()
        self.open(self.reverse_url("admin:index"))
        favicon_href = self.web_driver.find_element(
            By.CSS_SELECTOR, 'link[rel="icon"]'
        ).get_attribute("href")
        self.assertRegex(
            favicon_href,
            r"/static/ui/openwisp/images/favicon(\.[0-9a-f]+)?\.svg$",
        )
        value = self.web_driver.execute_script(
            "return getComputedStyle(document.body)"
            ".getPropertyValue('--openwisp-test');"
        )
        self.assertEqual(value.strip(), self.custom_static_token)

    def test_nginx_serves_precompressed_static_files(self):
        script = Path(__file__).parent / "scripts" / "precompress_static.py"
        path = "/opt/openwisp/static/precompressed-static.txt"
        custom_nginx_directory = Path(self.root_location) / "customization" / "nginx"
        custom_static_directory = custom_nginx_directory / "static"
        custom_path = custom_static_directory / "precompressed-static.txt"
        custom_assets = {
            "br": (
                b"\x1b \x00\xf8\x8dT\xb5\xbf\x1ek\x83\x93\x93 eoI\x08#\xb5\xf4\x15\x94"
                b"\xccc\x12\\"
                b"\xc7\xe6\xa1\xec\x01"
            ),
            "gzip": (
                b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x02\xffK.-.\xc9\xcfU((JM"
                b"\xce\xcf\x05\x92"
                b"\xc5\xc5\xa9)\n\xc5%\x89%\x99\xc9\n\x89@N\t"
                b"\x00i\xf5y\x8e!\x00\x00\x00"
            ),
        }
        custom_files = {
            custom_path: b"custom static asset",
            Path(f"{custom_path}.br"): custom_assets["br"],
            Path(f"{custom_path}.gz"): custom_assets["gzip"],
        }
        original_custom_files = {
            file_path: file_path.read_bytes() if file_path.exists() else None
            for file_path in custom_files
        }
        custom_nginx_directory_existed = custom_nginx_directory.exists()
        custom_static_directory_existed = custom_static_directory.exists()
        try:
            for file_path in custom_files:
                file_path.unlink(missing_ok=True)
            self._execute_docker_compose_command(
                [
                    "docker",
                    "compose",
                    "run",
                    "--rm",
                    "--no-deps",
                    "--volume",
                    f"{script}:/test_precompress_static.py:ro",
                    "--entrypoint",
                    "python",
                    "dashboard",
                    "/test_precompress_static.py",
                ]
            )
            app_url = urlsplit(self.live_server_url)
            static_url = urlunsplit(
                ("https", app_url.netloc, "/static/precompressed-static.txt", "", "")
            )

            def assert_precompressed_assets(expected_assets, location):
                for scheme in ("http", "https"):
                    url = static_url.replace("https", scheme, 1)
                    for encoding in ("br", "gzip"):
                        with self.subTest(
                            location=location, scheme=scheme, encoding=encoding
                        ):
                            request_info = request.Request(
                                url,
                                headers={"Accept-Encoding": encoding},
                            )
                            with request.urlopen(
                                request_info, context=self.ctx, timeout=10
                            ) as response:
                                self.assertEqual(
                                    response.getcode(),
                                    200,
                                    "Nginx must serve precompressed static files.",
                                )
                                self.assertEqual(
                                    response.headers.get("Content-Encoding"),
                                    encoding,
                                    "Nginx must honor the requested static file "
                                    "encoding.",
                                )
                                self.assertEqual(
                                    response.read(),
                                    expected_assets[encoding],
                                    "Nginx must serve the precompressed asset, "
                                    "not its fallback.",
                                )

            assert_precompressed_assets(
                {
                    "br": ASSETS[f"{custom_path.name}.br"],
                    "gzip": ASSETS[f"{custom_path.name}.gz"],
                },
                "shared",
            )
            custom_static_directory.mkdir(parents=True, exist_ok=True)
            for file_path, content in custom_files.items():
                file_path.write_bytes(content)
            assert_precompressed_assets(custom_assets, "custom")
        finally:
            for file_path, content in original_custom_files.items():
                if content is None:
                    file_path.unlink(missing_ok=True)
                else:
                    file_path.write_bytes(content)
            if not custom_static_directory_existed and custom_static_directory.exists():
                custom_static_directory.rmdir()
            if not custom_nginx_directory_existed and custom_nginx_directory.exists():
                custom_nginx_directory.rmdir()
            self._execute_docker_compose_command(
                [
                    "docker",
                    "compose",
                    "exec",
                    "-T",
                    "dashboard",
                    "rm",
                    "-f",
                    path,
                    f"{path}.br",
                    f"{path}.gz",
                ]
            )

    def test_device_monitoring_charts(self):
        self.login()
        self.get_resource("test-device", "admin:config_device_changelist")
        self.find_element(By.CSS_SELECTOR, "ul.tabs li.charts").click()
        try:
            WebDriverWait(self.base_driver, 3).until(EC.alert_is_present())
        except TimeoutException:
            # No alert means that the request to fetch
            # monitoring charts was successful.
            pass
        else:
            # When the request to fetch monitoring charts fails,
            # an error is shown.
            self.fail("An alert was found on the device chart page.")

    def test_default_topology(self):
        self.login()
        self.get_resource(
            "test-device",
            "admin:topology_topology_changelist",
            select_field="field-label",
        )

    def test_websocket_marker(self):
        """Ensure location marker updates are sent to another browser session."""
        cls = type(self)
        for driver in (cls.base_driver, cls.second_driver):
            try:
                driver.quit()
            except Exception:
                pass
        if self.config["driver"] == "firefox":
            cls.base_driver = self.get_firefox_webdriver()
            cls.second_driver = self.get_firefox_webdriver()
        if self.config["driver"] == "chromium":
            cls.base_driver = self.get_chrome_webdriver()
            cls.second_driver = self.get_chrome_webdriver()
        cls.web_driver = cls.base_driver
        location_name = "automated-websocket-selenium-loc01"

        def dismiss_location_alert():
            try:
                alert = WebDriverWait(self.second_driver, 5).until(
                    EC.alert_is_present()
                )
            except TimeoutException:
                return
            if "Could not find any address related to this location." in alert.text:
                alert.accept()

        def add_location_point():
            self.get_resource(
                location_name,
                "admin:geo_location_changelist",
                driver=self.second_driver,
            )
            self.find_element(By.NAME, "is_mobile", driver=self.second_driver).click()
            dismiss_location_alert()
            self.find_element(
                By.CLASS_NAME,
                "leaflet-draw-draw-marker",
                driver=self.second_driver,
            ).click()
            self.find_element(
                By.ID, "id_geometry-map", driver=self.second_driver
            ).click()
            self.find_element(By.NAME, "is_mobile", driver=self.second_driver).click()
            dismiss_location_alert()
            geometry = json.loads(
                self.find_element(
                    By.ID,
                    "id_geometry",
                    driver=self.second_driver,
                    wait_for="presence",
                ).get_attribute("value")
            )
            self._click_save_btn(self.second_driver)
            return geometry

        self._execute_django_shell_command(
            "from openwisp_controller.geo.models import Location; "
            "from openwisp_users.models import Organization; "
            f"Location.objects.filter(name={location_name!r}).delete(); "
            f"Location.objects.create(name={location_name!r}, type='outdoor', "
            "is_mobile=True, organization=Organization.objects.get(slug='default'))"
        )
        try:
            self.login()
            self.login(driver=self.second_driver)
            self.get_resource(location_name, "admin:geo_location_changelist")
            self.get_resource(
                location_name,
                "admin:geo_location_changelist",
                driver=self.second_driver,
            )
            self.assertEqual(
                self.find_element(
                    By.ID,
                    "id_geometry",
                    driver=self.base_driver,
                    wait_for="presence",
                ).get_attribute("value"),
                "",
            )
            geometry = add_location_point()

            def geometry_updated(driver):
                value = driver.find_element(By.ID, "id_geometry").get_attribute("value")
                return bool(value) and json.loads(value) == geometry

            try:
                WebDriverWait(self.base_driver, 10).until(geometry_updated)
            except TimeoutException:
                self.fail(
                    "Location geometry update was not received by the first browser."
                )
        finally:
            self._execute_django_shell_command(
                "from openwisp_controller.geo.models import Location; "
                f"Location.objects.filter(name={location_name!r}).delete()"
            )

    def test_topology_graph(self):
        """Ensure the admin graph visualizer renders database-backed topology data."""
        cls = type(self)
        cls.base_driver.quit()
        if self.config["driver"] == "firefox":
            cls.base_driver = self.get_firefox_webdriver()
        if self.config["driver"] == "chromium":
            cls.base_driver = self.get_chrome_webdriver()
        cls.web_driver = cls.base_driver
        label = "automated-selenium-test-02"

        def delete_topology():
            self._execute_django_shell_command(
                "from openwisp_network_topology.models import Topology; "
                f"Topology.objects.filter(label={label!r}).delete()"
            )

        fixture = (Path(__file__).parent / "static" / "network-graph.json").read_text()
        self.addCleanup(delete_topology)
        output, _ = self._execute_django_shell_command(
            "from openwisp_network_topology.models import Topology; "
            "from openwisp_users.models import Organization; "
            f"Topology.objects.filter(label={label!r}).delete(); "
            f"data = {fixture!r}; "
            f"topology = Topology(label={label!r}, "
            "parser='netdiff.NetJsonParser', strategy='receive', "
            "organization=Organization.objects.get(slug='default')); "
            "topology.full_clean(); topology.save(); "
            "graph = topology.get_topology_data(data); "
            "topology.update_topology(topology.diff(graph)); print(topology.pk)"
        )
        topology_url = self.reverse_url(
            "admin:topology_topology_change",
            {"object_id": output.strip().splitlines()[-1]},
        )
        self.login()
        self.open(topology_url)
        self.find_element(By.CSS_SELECTOR, "input.visualizelink").click()
        self.find_element(By.CSS_SELECTOR, "button.sideBarHandle").click()
        values = self.find_elements(By.CSS_SELECTOR, ".njg-valueLabel")
        self.assertEqual(
            [value.text.lower() for value in values],
            [label, "olsrv2", "0.14.1-1", "ff_dat_metric", "23", "18"],
        )
        self.assertEqual([], self.console_error_check())

    def test_create_prefix_users(self):
        """Ensure RADIUS prefix batches generate downloadable credentials."""
        batch_name = "automated-prefix-test-01"

        def delete_batch():
            self._execute_django_shell_command(
                "from openwisp_radius.models import RadiusBatch; "
                f"RadiusBatch.objects.filter(name={batch_name!r}).delete()"
            )

        self.login()
        self.open(self.reverse_url("admin:openwisp_radius_radiusbatch_add"))
        self.find_element(By.NAME, "strategy").find_element(
            By.XPATH, '//option[@value="prefix"]'
        ).click()
        self.find_element(By.NAME, "organization").find_element(
            By.XPATH, '//option[text()="default"]'
        ).click()
        self.find_element(By.NAME, "name").send_keys(batch_name)
        self.find_element(By.NAME, "prefix").send_keys("automated-prefix")
        self.find_element(By.NAME, "number_of_users").send_keys("1")
        self._click_save_btn()
        self.addCleanup(delete_batch)
        self.get_resource(batch_name, "admin:openwisp_radius_radiusbatch_changelist")
        credentials_url = self.base_driver.find_element(
            By.XPATH, '//a[text()="Download User Credentials"]'
        ).get_property("href")
        cookies = {
            cookie["name"]: cookie["value"] for cookie in self.base_driver.get_cookies()
        }
        request_info = request.Request(
            credentials_url,
            headers={
                "Cookie": "; ".join(
                    f"{name}={value}" for name, value in cookies.items()
                )
            },
        )
        try:
            response = request.urlopen(request_info, context=self.ctx, timeout=10)
        except (urlerror.HTTPError, OSError, ConnectionResetError) as error:
            self.fail(f"Cannot download PDF file: {error}")
        self.assertEqual(response.getcode(), 200)
        self.assertEqual(response.headers.get_content_type(), "application/pdf")
        self.assertEqual(response.read(4), b"%PDF")

    def test_console_errors(self):
        """Ensure key account and admin pages have no browser console errors."""
        view_names = [
            "admin:index",
            "account_reset_password",
            "admin:config_device_add",
            "admin:config_template_add",
            "admin:openwisp_radius_radiuscheck_add",
            "admin:openwisp_radius_radiusgroup_add",
            "admin:openwisp_radius_radiusbatch_add",
            "admin:openwisp_radius_nas_add",
            "admin:openwisp_radius_radiusreply_changelist",
            "admin:geo_floorplan_add",
            "admin:topology_link_add",
            "admin:topology_node_add",
            "admin:topology_topology_add",
            "admin:pki_ca_add",
            "admin:pki_cert_add",
            "admin:openwisp_users_user_add",
            "admin:firmware_upgrader_build_changelist",
            "admin:firmware_upgrader_build_add",
            "admin:firmware_upgrader_category_changelist",
            "admin:firmware_upgrader_category_add",
        ]
        change_form_list = [
            ["users", "admin:openwisp_radius_radiusgroup_changelist"],
            ["default-management-vpn", "admin:config_template_changelist"],
            ["default", "admin:config_vpn_changelist"],
            ["default", "admin:pki_ca_changelist"],
            ["default", "admin:pki_cert_changelist"],
            ["default", "admin:openwisp_users_organization_changelist"],
            [
                "test_superuser2",
                "admin:openwisp_users_user_changelist",
                "field-username",
            ],
        ]
        self.login()
        self.create_superuser("sample@email.com", "test_superuser2")
        for view_name in view_names:
            with self.subTest(view_name=view_name):
                self.open(self.reverse_url(view_name))
                self.assertEqual([], self.console_error_check())
                self.assertIn("OpenWISP", self.base_driver.title)
        for change_form in change_form_list:
            with self.subTest(resource=change_form[0], path=change_form[1]):
                self.get_resource(*change_form)
                self.assertEqual([], self.console_error_check())
                self.assertIn("OpenWISP", self.base_driver.title)

    def test_add_superuser(self):
        """Create new user to ensure a new user can be added."""
        self.login()
        self.create_superuser()
        self.assertEqual(
            "The user “test_superuser” was changed successfully.",
            self.find_element(By.CLASS_NAME, "success").text,
        )

    def test_forgot_password(self):
        """Test forgot password to ensure that postfix is working properly."""

        self.login()
        self.logout()
        logout_title = self.find_element(
            By.CSS_SELECTOR, ".title-wrapper h1", timeout=3, wait_for="presence"
        )
        self.assertEqual(logout_title.text, "Logged out", "Logout failed.")
        self.open(self.reverse_url("account_reset_password"))
        self.find_element(By.NAME, "email").send_keys("admin@example.com")
        self._click_and_wait(
            self.find_element(By.CSS_SELECTOR, 'button[type="submit"]')
        )
        self.assertIn(
            "We have sent you an email. If you have not received "
            "it please check your spam folder. Otherwise contact us "
            "if you do not receive it in a few minutes.",
            self.base_driver.page_source,
        )

    def test_celery(self):
        """Ensure celery and celery-beat tasks are registered."""
        expected_output_list = [
            "openwisp.tasks.radius_tasks",
            "openwisp.tasks.save_snapshot",
            "openwisp.tasks.update_topology",
            "openwisp_controller.config.tasks.change_devices_templates",
            "openwisp_controller.config.tasks.create_vpn_dh",
            "openwisp_controller.config.tasks.invalidate_devicegroup_cache_change",
            "openwisp_controller.config.tasks.invalidate_devicegroup_cache_delete",
            "openwisp_controller.config.tasks.invalidate_vpn_server_devices_cache_change",  # noqa: E501
            "openwisp_controller.config.tasks.trigger_vpn_server_endpoint",
            "openwisp_controller.config.tasks.update_template_related_config_status",
            "openwisp_controller.connection.tasks.auto_add_credentials_to_devices",
            "openwisp_controller.connection.tasks.launch_command",
            "openwisp_controller.connection.tasks.update_config",
            "openwisp_controller.subnet_division.tasks.provision_extra_ips",
            "openwisp_controller.subnet_division.tasks.provision_subnet_ip_for_existing_devices",  # noqa: E501
            "openwisp_controller.subnet_division.tasks.update_subnet_division_index",
            "openwisp_controller.subnet_division.tasks.update_subnet_name_description",
            "openwisp_firmware_upgrader.tasks.batch_upgrade_operation",
            "openwisp_firmware_upgrader.tasks.check_pending_upgrades",
            "openwisp_firmware_upgrader.tasks.create_all_device_firmwares",
            "openwisp_firmware_upgrader.tasks.create_device_firmware",
            "openwisp_firmware_upgrader.tasks.retry_pending_upgrade",
            "openwisp_firmware_upgrader.tasks.send_pending_upgrade_reminders",
            "openwisp_firmware_upgrader.tasks.upgrade_firmware",
            "openwisp_monitoring.check.tasks.auto_create_check",
            "openwisp_monitoring.check.tasks.perform_check",
            "openwisp_monitoring.check.tasks.run_checks",
            "openwisp_monitoring.device.tasks.delete_wifi_clients_and_sessions",
            "openwisp_monitoring.device.tasks.offline_device_close_session",
            "openwisp_monitoring.device.tasks.trigger_device_checks",
            "openwisp_monitoring.device.tasks.write_device_metrics",
            "openwisp_monitoring.device.tasks.handle_disabled_organization",
            "openwisp_monitoring.monitoring.tasks.delete_timeseries",
            "openwisp_monitoring.monitoring.tasks.migrate_timeseries_database",
            "openwisp_monitoring.monitoring.tasks.timeseries_batch_write",
            "openwisp_monitoring.monitoring.tasks.timeseries_write",
            "openwisp_notifications.tasks.delete_ignore_object_notification",
            "openwisp_notifications.tasks.delete_notification",
            "openwisp_notifications.tasks.delete_obsolete_objects",
            "openwisp_notifications.tasks.delete_old_notifications",
            "openwisp_notifications.tasks.ns_organization_created",
            "openwisp_notifications.tasks.ns_organization_user_deleted",
            "openwisp_notifications.tasks.ns_register_unregister_notification_type",
            "openwisp_notifications.tasks.update_org_user_notificationsetting",
            "openwisp_radius.tasks.cleanup_stale_radacct",
            "openwisp_radius.tasks.convert_called_station_id",
            "openwisp_radius.tasks.delete_old_postauth",
            "openwisp_radius.tasks.delete_old_radacct",
            "openwisp_radius.tasks.delete_old_radiusbatch_users",
            "openwisp_radius.tasks.delete_unverified_users",
            "openwisp_radius.tasks.perform_change_of_authorization",
            "openwisp_radius.tasks.send_login_email",
            "openwisp_users.tasks.deactivate_expired_users",
            "openwisp_users.tasks.expiration_reminder_email",
            "openwisp_users.tasks.password_expiration_email",
        ]
        output, _ = self._execute_django_shell_command(
            "from django.conf import settings; print(settings.EMAIL_BACKEND)"
        )
        if (
            output.strip().splitlines()[-1]
            == "djcelery_email.backends.CeleryEmailBackend"
        ):
            expected_output_list.insert(0, "djcelery_email_send_multiple")

        def _test_celery_task_registered(container_name):
            container_id = self.docker_compose_get_container_id(container_name)
            celery_container = self.docker_client.containers.get(container_id)
            result = celery_container.exec_run("celery -A openwisp inspect registered")
            self.assertEqual(result.exit_code, 0)

            output = result.output.decode("utf-8")
            for expected_output in expected_output_list:
                if expected_output not in output:
                    self.fail(
                        "Not all celery / celery-beat tasks are registered.\n"
                        f"Expected celery task not found:\n{expected_output}"
                    )

        with self.subTest("Test celery container"):
            _test_celery_task_registered("celery")

        with self.subTest("Test celery_monitoring container"):
            _test_celery_task_registered("celery_monitoring")

    def _assert_celery_warm_shutdown(self, service, since):
        self._assert_celery_log_message(service, since, "Warm shutdown")

    def _assert_celery_log_message(self, service, since, message):
        for _ in range(10):
            compose_output, _ = self._execute_docker_compose_command(
                [
                    "docker",
                    "compose",
                    "logs",
                    "--no-color",
                    "--since",
                    since,
                    "--tail",
                    "200",
                    service,
                ]
            )
            if message in compose_output:
                break
            time.sleep(1)
        else:
            self.fail(f"Celery restart must show {message!r} in Compose logs.")

    def test_celery_workers_can_restart_individually(self):
        expected = {
            "celery": ("celery", "network", "firmware_upgrader"),
            "celery_monitoring": ("monitoring", "monitoring_checks"),
        }
        # Check that every expected worker is running under Supervisor.
        for service, names in expected.items():
            with self.subTest(service=service):
                container_id = self.docker_compose_get_container_id(service)
                container = self.docker_client.containers.get(container_id)
                status = container.exec_run(["supervisorctl", "status"])
                self.assertEqual(status.exit_code, 0, status.output.decode())
                output = status.output.decode()
                for name in names:
                    self.assertRegex(output, rf"{name}\s+RUNNING")

        container_id = self.docker_compose_get_container_id("celery")
        container = self.docker_client.containers.get(container_id)

        def worker_pid(name):
            result = container.exec_run(
                [
                    "supervisorctl",
                    "pid",
                    f"workers:{name}",
                ]
            )
            self.assertEqual(result.exit_code, 0, result.output.decode())
            return result.output.decode().strip()

        def wait_for_new_worker_pid(previous_pid):
            for _ in range(self.config["services_max_retries"]):
                status = container.exec_run(
                    ["supervisorctl", "status", "workers:network"]
                )
                if status.exit_code == 0 and re.search(
                    r"network\s+RUNNING", status.output.decode()
                ):
                    new_pid = worker_pid("network")
                    if new_pid != previous_pid:
                        return new_pid
                time.sleep(self.config["services_delay_retries"])
            self.fail(status.output.decode())

        default_pid = worker_pid("celery")
        network_pid = worker_pid("network")
        since = str(int(time.time()) - 1)
        # Restart one worker and verify that the other worker remains running.
        restart = container.exec_run(
            [
                "supervisorctl",
                "restart",
                "workers:network",
            ]
        )
        self.assertEqual(restart.exit_code, 0, restart.output.decode())
        restarted_network_pid = wait_for_new_worker_pid(network_pid)
        self.assertEqual(worker_pid("celery"), default_pid)
        self.assertNotEqual(restarted_network_pid, network_pid)

        # Terminate one worker and verify that Supervisor restarts it.
        terminate = container.exec_run(
            [
                "supervisorctl",
                "signal",
                "TERM",
                "workers:network",
            ]
        )
        self.assertEqual(terminate.exit_code, 0, terminate.output.decode())
        self.assertEqual(worker_pid("celery"), default_pid)
        new_network_pid = wait_for_new_worker_pid(restarted_network_pid)
        self.assertNotEqual(new_network_pid, restarted_network_pid)

        self._assert_celery_warm_shutdown("celery", since)

    def test_celery_workers_shutdown_gracefully_on_docker_restart(self):
        since = str(int(time.time()) - 1)
        self._execute_docker_compose_command(["docker", "compose", "restart", "celery"])
        self._assert_celery_warm_shutdown("celery", since)
        container_id = self.docker_compose_get_container_id("celery")
        container = self.docker_client.containers.get(container_id)
        for _ in range(self.config["services_max_retries"]):
            status = container.exec_run(["supervisorctl", "status"])
            output = status.output.decode()
            if status.exit_code == 0 and all(
                re.search(rf"{name}\s+RUNNING", output)
                for name in ("celery", "network", "firmware_upgrader")
            ):
                break
            time.sleep(self.config["services_delay_retries"])
        else:
            self.fail(output)
        for name in ("celery", "network", "firmware_upgrader"):
            self.assertRegex(output, rf"{name}\s+RUNNING")

    def test_celery_beat_shutdown_gracefully_on_docker_restart(self):
        container_id = self.docker_compose_get_container_id("celerybeat")
        container = self.docker_client.containers.get(container_id)
        command = container.exec_run(["cat", "/proc/1/cmdline"])
        self.assertEqual(command.exit_code, 0, command.output.decode())
        self.assertIn(
            "celery -A openwisp beat", command.output.decode().replace("\0", " ")
        )
        since = str(int(time.time()) - 1)
        self._execute_docker_compose_command(
            ["docker", "compose", "restart", "celerybeat"]
        )
        self._assert_celery_log_message("celerybeat", since, "beat: Starting...")

    def test_celery_beat_schedule_without_radius(self):
        """Ensure user expiration tasks are scheduled without RADIUS."""
        output, _ = self._execute_django_shell_command(
            (
                "from openwisp.celery import app; "
                "print('\\n'.join(entry['task'] "
                "for entry in app.conf.beat_schedule.values() "
                "if entry['task'].startswith('openwisp_users.')))"
            ),
            environment={"USE_OPENWISP_RADIUS": "False"},
        )
        self.assertIn("openwisp_users.tasks.deactivate_expired_users", output)
        self.assertIn("openwisp_users.tasks.expiration_reminder_email", output)
        output, _ = self._execute_django_shell_command(
            "from django.conf import settings; "
            "from openwisp.celery import app; "
            "print(settings.TIME_ZONE, app.conf.timezone)"
        )
        self.assertEqual(*output.strip().splitlines()[-1].split())

    def test_radius_user_registration(self):
        """Ensure users can register using the RADIUS API."""
        registration_url = self.reverse_url("radius:rest_register", {"slug": "default"})
        url = f"{self.config['api_url']}{registration_url}"
        username = "signup-user"
        try:
            response = requests.post(
                url,
                json={
                    "username": username,
                    "email": "user@signup.com",
                    "password1": "rLx6OH%[",
                    "password2": "rLx6OH%[",
                },
                verify=False,
                timeout=10,
            )
            self.assertEqual(response.status_code, 201, response.text)
        finally:
            self.delete_test_users(username)

    def test_freeradius(self):
        """Ensure freeradius service is working correctly."""
        token_url = self.reverse_url("radius:user_auth_token", {"slug": "default"})
        token_page = f"{self.config['api_url']}{token_url}"
        request_body = "username=admin&password=admin".encode("utf-8")
        request_info = request.Request(token_page, data=request_body)
        try:
            response = request.urlopen(request_info, context=self.ctx)
        except (urlerror.HTTPError, OSError, ConnectionResetError):
            self.fail(f"Couldn't get radius-token, check {self.config['api_url']}")
        self.assertIn('"is_active":true', response.read().decode())

        container_id = self.docker_compose_get_container_id("freeradius")
        freeradius_container = self.docker_client.containers.get(container_id)
        freeradius_container.exec_run("apk add freeradius freeradius-radclient")
        result = freeradius_container.exec_run(
            "radtest admin admin localhost 0 testing123"
        )
        self.assertEqual(result.exit_code, 0)
        self.assertIn("Received Access-Accept", result.output.decode("utf-8"))

        remove_tainted_container = [
            "docker compose rm -sf freeradius",
            "docker compose up -d freeradius",
        ]
        for command in remove_tainted_container:
            subprocess.Popen(
                command.split(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                cwd=self.root_location,
            ).communicate()

    def test_containers_down(self):
        """Ensure Compose succeeds and no container has stopped."""
        cmd = subprocess.Popen(
            ["docker", "compose", "ps"],
            universal_newlines=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=self.root_location,
        )
        output, error = cmd.communicate()
        self.assertEqual(cmd.returncode, 0, error)
        if "Exit" in output:
            self.fail(
                f"One of the containers is down!\nOutput:\n{output}\nError:\n{error}"
            )


class TestLocalUtils(BaseTestUtils, unittest.TestCase):
    """Tests for local utilities"""

    def test_compose_ingress_network_is_ipv4_by_default(self):
        environment = os.environ.copy()
        environment.pop("INGRESS_IPV6_ENABLED", None)
        environment.pop("DEFAULT_NETWORK_SUBNET", None)
        environment.pop("INGRESS_NETWORK_SUBNET", None)
        with tempfile.NamedTemporaryFile() as env_file:
            result = subprocess.run(
                [
                    "docker",
                    "compose",
                    "--env-file",
                    env_file.name,
                    "config",
                    "--format",
                    "json",
                ],
                cwd=self.root_location,
                capture_output=True,
                text=True,
                check=False,
                env=environment,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        config = json.loads(result.stdout)
        self.assertEqual(config["networks"]["ingress"]["enable_ipv6"], False)
        self.assertEqual(
            config["networks"]["ingress"]["ipam"]["config"][0]["subnet"],
            "172.19.0.0/16",
        )
        self.assertEqual(
            config["networks"]["default"]["ipam"]["config"][0]["subnet"],
            "172.18.0.0/16",
        )
        services = config["services"]
        ingress_networks = {"default": {}, "ingress": {"gw_priority": 1}}
        self.assertEqual(services["openvpn"]["networks"], ingress_networks)
        self.assertEqual(services["freeradius"]["networks"], ingress_networks)
        self.assertEqual(services["nginx"]["networks"]["ingress"], {"gw_priority": 1})
        self.assertEqual(set(services["nginx"]["networks"]), {"default", "ingress"})
        self.assertEqual(services["dashboard"]["networks"], {"default": None})
        self.assertEqual(services["api"]["networks"], {"default": None})
        self.assertEqual(
            services["nginx"]["environment"]["INGRESS_IPV6_ENABLED"], "false"
        )
        self.assertEqual(
            services["freeradius"]["environment"]["INGRESS_IPV6_ENABLED"], "false"
        )
        self.assertEqual(
            set(config["services"]["nginx"]["networks"]["default"]["aliases"]),
            {"dashboard.internal", "api.internal"},
        )

    def test_compose_network_subnets_can_be_configured(self):
        environment = os.environ.copy()
        environment["DEFAULT_NETWORK_SUBNET"] = "10.250.10.0/24"
        environment["INGRESS_NETWORK_SUBNET"] = "10.250.11.0/24"
        with tempfile.NamedTemporaryFile() as env_file:
            result = subprocess.run(
                [
                    "docker",
                    "compose",
                    "--env-file",
                    env_file.name,
                    "config",
                    "--format",
                    "json",
                ],
                cwd=self.root_location,
                capture_output=True,
                text=True,
                check=False,
                env=environment,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        config = json.loads(result.stdout)
        self.assertEqual(
            config["networks"]["default"]["ipam"]["config"][0]["subnet"],
            "10.250.10.0/24",
        )
        self.assertEqual(
            config["networks"]["ingress"]["ipam"]["config"][0]["subnet"],
            "10.250.11.0/24",
        )
        services = config["services"]
        self.assertEqual(services["celery"]["environment"]["MODULE_NAME"], "celery")
        self.assertEqual(
            services["celery_monitoring"]["environment"]["MODULE_NAME"],
            "celery_monitoring",
        )
        self.assertEqual(
            services["celerybeat"]["environment"]["MODULE_NAME"], "celerybeat"
        )

    def test_radius_allowlist_follows_default_network_subnet(self):
        repository_root = Path(self.root_location)
        script = repository_root / "tests" / "scripts" / "radius_allowed_hosts.py"
        settings = repository_root / "images" / "common" / "openwisp" / "settings.py"
        image = os.environ.get(
            "OPENWISP_TEST_DASHBOARD_IMAGE", "openwisp/openwisp-dashboard:edge"
        )
        result = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "--entrypoint",
                "python",
                "--volume",
                f"{script}:/opt/openwisp/test_radius_allowed_hosts.py:ro",
                "--volume",
                f"{settings}:/opt/openwisp/openwisp/settings.py:ro",
                image,
                "/opt/openwisp/test_radius_allowed_hosts.py",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Ran 5 tests", result.stderr)
        self.assertIn("OK", result.stderr)
        dockerfile = repository_root / "images" / "openwisp_base" / "Dockerfile"
        self.assertNotIn(
            "OPENWISP_RADIUS_FREERADIUS_ALLOWED_HOSTS=",
            dockerfile.read_text(),
            "A baked-in allowlist would override the configured default subnet.",
        )

    def test_compose_ingress_ipv6_can_be_enabled(self):
        environment = os.environ.copy()
        environment["INGRESS_IPV6_ENABLED"] = "true"
        with tempfile.NamedTemporaryFile() as env_file:
            result = subprocess.run(
                [
                    "docker",
                    "compose",
                    "--env-file",
                    env_file.name,
                    "config",
                    "--format",
                    "json",
                ],
                cwd=self.root_location,
                capture_output=True,
                text=True,
                check=False,
                env=environment,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        config = json.loads(result.stdout)
        self.assertEqual(config["networks"]["ingress"]["enable_ipv6"], True)
        self.assertEqual(
            config["services"]["nginx"]["environment"]["INGRESS_IPV6_ENABLED"],
            "true",
        )
        self.assertEqual(
            config["services"]["freeradius"]["environment"]["INGRESS_IPV6_ENABLED"],
            "true",
        )

    def test_nginx_ipv6_listeners_follow_ingress_setting(self):
        utils = Path(self.root_location) / "images" / "common" / "utils.sh"
        command = (
            f'. "{utils}"; configure_nginx_ipv6; '
            'printf "%s\\n%s\\n" "$NGINX_IP6_80_STRING" "$NGINX_IP6_STRING"'
        )
        environment = os.environ.copy()
        environment.pop("NGINX_IP6_STRING", None)
        environment.pop("NGINX_IP6_80_STRING", None)
        environment.pop("INGRESS_IPV6_ENABLED", None)
        environment.pop("NGINX_HTTP2", None)
        result = subprocess.run(
            ["bash", "-c", command], capture_output=True, text=True, env=environment
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "\n\n")
        environment["INGRESS_IPV6_ENABLED"] = "true"
        result = subprocess.run(
            ["bash", "-c", command], capture_output=True, text=True, env=environment
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "listen [::]:80;\nlisten [::]:443 ssl http2;\n")
        environment["INGRESS_IPV6_ENABLED"] = "false"
        result = subprocess.run(
            ["bash", "-c", command], capture_output=True, text=True, env=environment
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "\n\n")
        environment["INGRESS_IPV6_ENABLED"] = "true"
        environment["NGINX_IP6_STRING"] = ""
        result = subprocess.run(
            ["bash", "-c", command], capture_output=True, text=True, env=environment
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "listen [::]:80;\n\n")
        environment["NGINX_IP6_80_STRING"] = ""
        result = subprocess.run(
            ["bash", "-c", command], capture_output=True, text=True, env=environment
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "\n\n")
        environment["NGINX_IP6_STRING"] = "listen [::]:8443 ssl;"
        environment["NGINX_IP6_80_STRING"] = "listen [::]:8080;"
        environment["INGRESS_IPV6_ENABLED"] = "false"
        result = subprocess.run(
            ["bash", "-c", command], capture_output=True, text=True, env=environment
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "listen [::]:8080;\nlisten [::]:8443 ssl;\n")
        environment.pop("NGINX_IP6_STRING")
        environment.pop("NGINX_IP6_80_STRING")
        environment["INGRESS_IPV6_ENABLED"] = "true"
        environment["NGINX_HTTP2"] = ""
        result = subprocess.run(
            ["bash", "-c", command], capture_output=True, text=True, env=environment
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "listen [::]:80;\nlisten [::]:443 ssl ;\n")

    def test_freeradius_ipv6_listener_configuration(self):
        image = os.environ.get(
            "OPENWISP_TEST_FREERADIUS_IMAGE", "openwisp/openwisp-freeradius:edge"
        )
        script = Path(self.root_location) / "tests" / "scripts" / "freeradius_ipv6.sh"
        enabled = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "--entrypoint",
                "sh",
                "--volume",
                f"{script}:/test_freeradius_ipv6.sh:ro",
                "-e",
                "INGRESS_IPV6_ENABLED=true",
                image,
                "/test_freeradius_ipv6.sh",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(enabled.returncode, 0, enabled.stdout + enabled.stderr)
        self.assertIn("type = auth", enabled.stdout)
        self.assertIn("type = acct", enabled.stdout)
        self.assertIn("ipv6addr = ::", enabled.stdout)
        disabled = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "--entrypoint",
                "sh",
                "--volume",
                f"{script}:/test_freeradius_ipv6.sh:ro",
                image,
                "/test_freeradius_ipv6.sh",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(disabled.returncode, 0, disabled.stdout + disabled.stderr)
        self.assertEqual(disabled.stdout, "")

    def test_celery_supervisor_config_preserves_enabled_workers(self):
        supervisor_config = (
            Path(self.root_location) / "images" / "common" / "celery_supervisord.conf"
        ).read_text()
        self.assertIn(
            "file=/opt/openwisp/supervisor/supervisor.sock", supervisor_config
        )
        self.assertIn(
            "serverurl=unix:///opt/openwisp/supervisor/supervisor.sock",
            supervisor_config,
        )
        self.assertIn(
            "pidfile=/opt/openwisp/supervisor/supervisord.pid", supervisor_config
        )
        self.assertIn("logfile=/dev/stdout", supervisor_config)
        self.assertIn("files=/opt/openwisp/supervisor/conf.d/*.conf", supervisor_config)
        init_command = (
            Path(self.root_location) / "images" / "common" / "init_command.sh"
        ).read_text()
        self.assertIn("exec celery -A openwisp beat", init_command)
        with tempfile.TemporaryDirectory() as tmpdir:
            config = Path(tmpdir) / "workers.conf"
            environment = os.environ.copy()
            environment.update(
                {
                    "DJANGO_LOG_LEVEL": "INFO",
                    "USE_OPENWISP_CELERY_NETWORK": "True",
                    "USE_OPENWISP_FIRMWARE": "True",
                    "USE_OPENWISP_CELERY_FIRMWARE": "True",
                    "USE_OPENWISP_MONITORING": "True",
                    "USE_OPENWISP_CELERY_MONITORING": "True",
                    "OPENWISP_CELERY_COMMAND_FLAGS": "--concurrency=2",
                    "OPENWISP_CELERY_NETWORK_COMMAND_FLAGS": "--concurrency=3",
                    "OPENWISP_CELERY_FIRMWARE_COMMAND_FLAGS": "--concurrency=4",
                    "OPENWISP_CELERY_MONITORING_COMMAND_FLAGS": "--concurrency=5",
                    "OPENWISP_CELERY_MONITORING_CHECKS_COMMAND_FLAGS": (
                        "--concurrency=6 --hostname=checks%h"
                    ),
                }
            )

            def generate():
                result = subprocess.run(
                    [
                        "bash",
                        "-c",
                        "source images/common/celery_supervisor.sh; "
                        'generate_celery_supervisor_config "$1"',
                        "bash",
                        str(config),
                    ],
                    cwd=self.root_location,
                    check=False,
                    capture_output=True,
                    text=True,
                    env=environment,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                return config.read_text()

            for module, expected in (
                ("celery", {"celery": "2", "network": "3", "firmware_upgrader": "4"}),
                ("celery_monitoring", {"monitoring": "5", "monitoring_checks": "6"}),
            ):
                with self.subTest(module=module):
                    environment["MODULE_NAME"] = module
                    content = generate()
                    self.assertIn("stopsignal=TERM", content)
                    self.assertIn("stopwaitsecs=90", content)
                    self.assertIn("stopasgroup=false", content)
                    self.assertIn("killasgroup=true", content)
                    self.assertIn("stdout_logfile=/dev/stdout", content)
                    self.assertNotIn("--detach", content)
                    self.assertIn("[group:workers]", content)
                    self.assertIn("priority=100", content)
                    self.assertIn(
                        f"programs={','.join(expected)}",
                        content,
                    )
                    for name, concurrency in expected.items():
                        self.assertIn(f"[program:{name}]", content)
                        self.assertIn(f"--queues {name}", content)
                        self.assertIn(f"-n {name}@%%h", content)
                        self.assertIn(f"--concurrency={concurrency}", content)
                    if module == "celery_monitoring":
                        self.assertIn("--hostname=checks%%h", content)

            environment.update(
                {
                    "MODULE_NAME": "celery",
                    "USE_OPENWISP_CELERY_NETWORK": "False",
                    "USE_OPENWISP_CELERY_FIRMWARE": "False",
                }
            )
            content = generate()
            self.assertNotIn("[program:network]", content)
            self.assertNotIn("[program:firmware_upgrader]", content)

    def test_profile_configures_shell_defaults_and_preserves_overrides(self):
        for dev_mode, settings, expected in (
            (
                "True",
                {},
                "True False False",
            ),
            (
                "True",
                {
                    "NGINX_HTTP_ALLOW": "False",
                    "OPENWISP_GEOCODING_CHECK": "True",
                    "FREERADIUS_DEBUG_MODE": "True",
                },
                "False True True",
            ),
            (
                "False",
                {},
                "False True False",
            ),
        ):
            with self.subTest(dev_mode=dev_mode, settings=settings):
                environment = os.environ.copy()
                for variable in (
                    "NGINX_HTTP_ALLOW",
                    "OPENWISP_GEOCODING_CHECK",
                    "FREERADIUS_DEBUG_MODE",
                ):
                    environment.pop(variable, None)
                environment["DEV_MODE"] = dev_mode
                environment.update(settings)
                result = subprocess.run(
                    [
                        "bash",
                        "-c",
                        "source images/common/utils.sh; "
                        "configure_dev_mode; "
                        'printf "%s %s %s" '
                        '"$NGINX_HTTP_ALLOW" "$OPENWISP_GEOCODING_CHECK" '
                        '"$FREERADIUS_DEBUG_MODE"',
                    ],
                    cwd=self.root_location,
                    check=False,
                    capture_output=True,
                    text=True,
                    env=environment,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, expected)

    def test_curl_download_uses_the_profile_tls_policy(self):
        for dev_mode, expected_arguments in (
            ("False", "--silent https://example.com"),
            ("True", "--insecure --silent https://example.com"),
        ):
            with self.subTest(dev_mode=dev_mode):
                environment = os.environ.copy()
                environment["DEV_MODE"] = dev_mode
                result = subprocess.run(
                    [
                        "bash",
                        "-c",
                        "source images/common/utils.sh; "
                        'curl() { printf "%s" "$*"; }; '
                        "curl_download --silent https://example.com",
                    ],
                    cwd=self.root_location,
                    check=False,
                    capture_output=True,
                    text=True,
                    env=environment,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, expected_arguments)

    def test_freeradius_debug_mode_is_independent(self):
        repository_root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            (tmpdir / "init_command.sh").write_text(
                (repository_root / "images" / "common" / "init_command.sh").read_text()
            )
            (tmpdir / "utils.sh").write_text(
                "init_conf() { :; }\nwait_nginx_services() { :; }\n"
                "configure_freeradius_ipv6() { :; }\n"
            )
            (tmpdir / "docker-entrypoint.sh").write_text('printf "%s" "$*"\n')
            environment = os.environ.copy()
            environment.update(
                {
                    "DEBUG_MODE": "True",
                    "MODULE_NAME": "freeradius",
                    "PATH": f"{tmpdir}:{environment['PATH']}",
                }
            )
            for freeradius_debug_mode, expected in (("False", ""), ("True", "-X")):
                with self.subTest(freeradius_debug_mode=freeradius_debug_mode):
                    environment["FREERADIUS_DEBUG_MODE"] = freeradius_debug_mode
                    result = subprocess.run(
                        ["bash", "init_command.sh"],
                        cwd=tmpdir,
                        check=False,
                        capture_output=True,
                        text=True,
                        env=environment,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, expected)

    def test_nginx_trusted_proxies(self):
        repository_root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            config_directory = tmpdir / "nginx_config"
            config_directory.mkdir()
            (config_directory / "nginx.template.conf").write_text(
                (
                    repository_root
                    / "images"
                    / "openwisp_nginx"
                    / "nginx.template.conf"
                ).read_text()
            )
            (tmpdir / "init_command.sh").write_text(
                (repository_root / "images" / "common" / "init_command.sh")
                .read_text()
                .replace("/etc/nginx", str(config_directory))
            )
            (tmpdir / "utils.sh").write_text(
                "init_conf() { :; }\nenvsubst_create_config() { :; }\n"
                "configure_nginx_ipv6() { :; }\n"
            )
            (tmpdir / "envsubst").write_text(
                "#!/usr/bin/env python3\n"
                "import os\n"
                "import sys\n"
                "content = sys.stdin.read()\n"
                "for key, value in os.environ.items():\n"
                "    content = content.replace(f'${{{key}}}', value)\n"
                "sys.stdout.write(content)\n"
            )
            (tmpdir / "nginx").write_text("#!/bin/sh\n:\n")
            (tmpdir / "envsubst").chmod(0o755)
            (tmpdir / "nginx").chmod(0o755)
            environment = os.environ.copy()
            environment.update(
                {
                    "MODULE_NAME": "nginx",
                    "SSL_CERT_MODE": "No",
                    "NGINX_CUSTOM_FILE": "False",
                    "PATH": f"{tmpdir}:{environment['PATH']}",
                }
            )
            for proxy, expected_returncode in (
                ("deadbeef", 1),
                ("192.0.2.10/33", 1),
                ("2001:db8::1/129", 1),
                ("999.999.999.999/32", 1),
                ("192.0.2.10,2001:db8::/32", 0),
            ):
                with self.subTest(proxy=proxy):
                    environment["NGINX_TRUSTED_PROXIES"] = proxy
                    result = subprocess.run(
                        ["bash", "init_command.sh"],
                        cwd=tmpdir,
                        check=False,
                        capture_output=True,
                        text=True,
                        env=environment,
                    )
                    self.assertEqual(result.returncode, expected_returncode)
                    if expected_returncode:
                        self.assertIn(
                            "invalid NGINX_TRUSTED_PROXIES entry", result.stderr
                        )
                    else:
                        config = (config_directory / "nginx.conf").read_text()
                        self.assertIn("set_real_ip_from 192.0.2.10;", config)
                        self.assertIn("set_real_ip_from 2001:db8::/32;", config)
                        self.assertIn("real_ip_header X-Forwarded-For;", config)
                        self.assertIn("real_ip_recursive on;", config)

    def test_nginx_development_headers_clear_hsts(self):
        repository_root = Path(__file__).resolve().parents[1]
        header_file = (
            repository_root / "images" / "openwisp_nginx" / "openwisp.security.dev.conf"
        )
        self.assertEqual(
            header_file.read_text().strip(),
            'add_header Strict-Transport-Security "max-age=0" always;',
        )
        utils = (repository_root / "images" / "common" / "utils.sh").read_text()
        self.assertIn("if is_dev_mode; then", utils)
        self.assertIn("header_file=/etc/nginx/openwisp.security.dev.conf", utils)
        for template in (
            "openwisp.ssl.template.conf",
            "openwisp.template.conf",
        ):
            with self.subTest(template=template):
                content = (
                    repository_root / "images" / "openwisp_nginx" / template
                ).read_text()
                self.assertIn("include $NGINX_SECURITY_HEADERS_FILE;", content)

    def test_workflows_publish_to_gitlab_registry(self):
        repository_root = Path(__file__).resolve().parents[1]
        options = "IMAGE_PREFIX=registry.gitlab.com/openwisp/docker-openwisp"
        ci_workflow = (repository_root / ".github" / "workflows" / "ci.yml").read_text()
        release_workflow = (
            repository_root / ".github" / "workflows" / "release.yml"
        ).read_text()
        self.assertIn(
            f"make publish {options} TAG=edge SKIP_BUILD=true SKIP_TESTS=true",
            ci_workflow,
        )
        self.assertIn(
            f"make release {options} SKIP_BUILD=true",
            release_workflow,
        )

    def test_docker_compose_config_uses_image_registry_and_namespace(self):
        """Verify Compose resolves configured registry and namespace settings."""
        repository_root = Path(__file__).resolve().parents[1]
        registry = "registry.example.com"
        namespace = "openwisp-images"
        version = "25.10.4"
        environment = os.environ.copy()
        environment.update(
            {
                "IMAGE_OWNER": "",
                "IMAGE_REGISTRY": registry,
                "IMAGE_NAMESPACE": namespace,
                "OPENWISP_VERSION": version,
            }
        )
        result = subprocess.run(
            ["docker", "compose", "config", "--format", "json"],
            cwd=repository_root,
            check=False,
            capture_output=True,
            text=True,
            env=environment,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        services = json.loads(result.stdout)["services"]
        expected_images = {
            "dashboard": "openwisp-dashboard",
            "api": "openwisp-api",
            "websocket": "openwisp-websocket",
            "celery": "openwisp-dashboard",
            "celery_monitoring": "openwisp-dashboard",
            "celerybeat": "openwisp-dashboard",
            "nginx": "openwisp-nginx",
            "freeradius": "openwisp-freeradius",
            "postfix": "openwisp-postfix",
            "openvpn": "openwisp-openvpn",
        }
        for service, image in expected_images.items():
            with self.subTest(service=service):
                self.assertEqual(
                    services[service]["image"],
                    f"{registry}/{namespace}/{image}:{version}",
                )
        for service in ("dashboard", "api", "websocket"):
            with self.subTest(service=service):
                arguments = services[service]["build"]["args"]
                self.assertEqual(arguments["IMAGE_REGISTRY"], registry)
                self.assertEqual(arguments["IMAGE_NAMESPACE"], namespace)

        legacy_namespace = "legacy-images"
        environment["IMAGE_NAMESPACE"] = ""
        environment["IMAGE_OWNER"] = legacy_namespace
        result = subprocess.run(
            ["docker", "compose", "config", "--format", "json"],
            cwd=repository_root,
            check=False,
            capture_output=True,
            text=True,
            env=environment,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        services = json.loads(result.stdout)["services"]
        for service, image in expected_images.items():
            with self.subTest(service=service, image_namespace=legacy_namespace):
                self.assertEqual(
                    services[service]["image"],
                    f"{registry}/{legacy_namespace}/{image}:{version}",
                )
        for service in ("dashboard", "api", "websocket"):
            with self.subTest(service=service, image_namespace=legacy_namespace):
                self.assertEqual(
                    services[service]["build"]["args"]["IMAGE_REGISTRY"], registry
                )
                self.assertEqual(
                    services[service]["build"]["args"]["IMAGE_NAMESPACE"],
                    legacy_namespace,
                )

    @contextmanager
    def _makefile_test_environment(self):
        """Yield an isolated Makefile runner, Docker command log, and environment.

        The temporary directory uses a copied Makefile and a mock Docker
        command, allowing tests to assert Makefile behavior without
        executing Docker. Its contents are removed when the context exits.
        """
        repository_root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            bin_directory = tmpdir / "bin"
            bin_directory.mkdir()
            docker_log = tmpdir / "docker.log"
            docker_command = bin_directory / "docker"
            docker_command.write_text(
                "#!/bin/bash\n"
                'printf "%s\\n" "$*" >> "$DOCKER_LOG"\n'
                'if [ "$1" = "$FAIL_COMMAND" ]; then\n'
                "    exit 1\n"
                "fi\n"
            )
            docker_command.chmod(0o755)
            (tmpdir / "Makefile").write_text((repository_root / "Makefile").read_text())
            (tmpdir / ".env").write_text("")
            version_file = tmpdir / "images" / "common" / "openwisp" / "VERSION"
            version_file.parent.mkdir(parents=True)
            version_file.write_text("25.10.4")
            environment = os.environ.copy()
            environment["DOCKER_LOG"] = str(docker_log)
            environment["PATH"] = f"{bin_directory}:{environment['PATH']}"

            def run_make(*arguments):
                return subprocess.run(
                    ["make", *arguments],
                    cwd=tmpdir,
                    check=False,
                    capture_output=True,
                    text=True,
                    env=environment,
                )

            yield run_make, docker_log, environment

    def test_make_start_rejects_development_mode(self):
        with self._makefile_test_environment() as (run_make, docker_log, _):
            docker_log.write_text("")
            for dev_mode in ("True", "true", "TRUE", "Yes", "yes", "YES"):
                with self.subTest(dev_mode=dev_mode):
                    development_start = run_make("start", f"DEV_MODE={dev_mode}")
                    self.assertNotEqual(development_start.returncode, 0)
                    self.assertIn("Set DEV_MODE=False", development_start.stdout)
                    self.assertEqual(docker_log.read_text(), "")

    def test_makefile_uses_configured_image_prefixes(self):
        """Verify image commands use configured prefixes and propagate failures."""
        with self._makefile_test_environment() as (run_make, docker_log, environment):
            registry = "registry.example.com"
            namespace = "openwisp-images"
            image_prefix = f"{registry}/{namespace}"
            pull = run_make(
                "pull",
                f"IMAGE_REGISTRY={registry}",
                f"IMAGE_NAMESPACE={namespace}",
                "OPENWISP_VERSION=25.10.4",
            )
            self.assertEqual(pull.returncode, 0, pull.stderr)
            commands = docker_log.read_text().splitlines()
            self.assertEqual(len(commands), 9, "The Makefile must pull all images.")
            self.assertTrue(
                all(
                    command.startswith(f"pull --quiet {image_prefix}/")
                    for command in commands
                ),
                "The configured registry and namespace must be used for pulls.",
            )

            docker_log.write_text("")
            empty_registry_pull = run_make(
                "pull",
                "IMAGE_REGISTRY=",
                f"IMAGE_NAMESPACE={namespace}",
                "OPENWISP_VERSION=25.10.4",
            )
            self.assertEqual(
                empty_registry_pull.returncode, 0, empty_registry_pull.stderr
            )
            self.assertTrue(
                all(
                    command.startswith(f"pull --quiet docker.io/{namespace}/")
                    for command in docker_log.read_text().splitlines()
                ),
                "An empty registry must use docker.io.",
            )

            docker_log.write_text("")
            legacy_namespace = "legacy-images"
            legacy_prefix = f"{registry}/{legacy_namespace}"
            legacy_pull = run_make(
                "pull",
                f"IMAGE_REGISTRY={registry}",
                f"IMAGE_OWNER={legacy_namespace}",
                "OPENWISP_VERSION=25.10.4",
            )
            self.assertEqual(legacy_pull.returncode, 0, legacy_pull.stderr)
            self.assertIn("IMAGE_OWNER is deprecated", legacy_pull.stderr)
            self.assertTrue(
                all(
                    command.startswith(f"pull --quiet {legacy_prefix}/")
                    for command in docker_log.read_text().splitlines()
                ),
                "The legacy image prefix must be used during the deprecation period.",
            )

            for image_owner, expected_namespace in (
                (legacy_namespace, legacy_namespace),
                ("", "openwisp"),
            ):
                with self.subTest(image_owner=image_owner):
                    docker_log.write_text("")
                    pull = run_make(
                        "pull",
                        f"IMAGE_REGISTRY={registry}",
                        "IMAGE_NAMESPACE=",
                        f"IMAGE_OWNER={image_owner}",
                        "OPENWISP_VERSION=25.10.4",
                    )
                    self.assertEqual(pull.returncode, 0, pull.stderr)
                    self.assertTrue(
                        all(
                            command.startswith(
                                f"pull --quiet {registry}/{expected_namespace}/"
                            )
                            for command in docker_log.read_text().splitlines()
                        ),
                        "An empty namespace must use the configured fallback.",
                    )

            environment["FAIL_COMMAND"] = "pull"
            failed_pull = run_make("pull", "OPENWISP_VERSION=25.10.4")
            self.assertNotEqual(
                failed_pull.returncode,
                0,
                "A failed image pull must fail make pull.",
            )

            environment.pop("FAIL_COMMAND")
            docker_log.write_text("")
            publish_arguments = (
                "publish",
                f"IMAGE_REGISTRY={registry}",
                f"IMAGE_NAMESPACE={namespace}",
                "TAG=latest",
                "OPENWISP_VERSION=25.10.4",
                "SKIP_BUILD=true",
                "SKIP_TESTS=true",
            )
            publish = run_make(*publish_arguments)
            self.assertEqual(publish.returncode, 0, publish.stderr)
            commands = docker_log.read_text().splitlines()
            self.assertEqual(
                len(commands), 18, "Publishing must tag and push all images."
            )
            self.assertTrue(
                all(
                    command.startswith(f"tag {namespace}/")
                    and f" {image_prefix}/" in command
                    for command in commands[::2]
                ),
                "Publishing must use the configured destination prefix.",
            )
            self.assertTrue(
                all(
                    command.startswith(f"push {image_prefix}/")
                    for command in commands[1::2]
                ),
                "Publishing must push the configured destination prefix.",
            )

            docker_log.write_text("")
            publish = run_make(
                "publish",
                f"IMAGE_REGISTRY={registry}",
                f"IMAGE_NAMESPACE={namespace}",
                "TAG=latest",
                "OPENWISP_VERSION=25.10.4",
                "SKIP_TESTS=true",
            )
            self.assertEqual(publish.returncode, 0, publish.stderr)
            tag_commands = [
                command
                for command in docker_log.read_text().splitlines()
                if command.startswith("tag ")
            ]
            self.assertEqual(len(tag_commands), 9)
            self.assertTrue(
                all(
                    command.startswith(f"tag {image_prefix}/")
                    for command in tag_commands
                ),
                "Publishing after a build must use the configured source prefix.",
            )

            docker_log.write_text("")
            release = run_make(
                "release",
                f"IMAGE_REGISTRY={registry}",
                f"IMAGE_NAMESPACE={namespace}",
            )
            self.assertEqual(release.returncode, 0, release.stderr)
            commands = docker_log.read_text().splitlines()
            self.assertEqual(
                commands.count("compose build --parallel"),
                2,
                "Custom-registry releases must rebuild before the versioned publish.",
            )

            for command in ("tag", "push"):
                with self.subTest(target="publish", command=command):
                    environment["FAIL_COMMAND"] = command
                    failed_publish = run_make(*publish_arguments)
                    self.assertNotEqual(
                        failed_publish.returncode,
                        0,
                        f"A failed image {command} must fail make publish.",
                    )

    def test_update_version_updates_only_version_file(self):
        """Verify version updates and rejected legacy bump commands."""
        repository_root = Path(__file__).resolve().parents[1]
        makefile_content = (
            "RELEASE_VERSION = $(shell cat images/common/openwisp/VERSION)\n"
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            version_file = tmpdir / "images" / "common" / "openwisp" / "VERSION"
            version_file.parent.mkdir(parents=True)
            version_file.write_text("25.10.3\n")
            makefile = tmpdir / "Makefile"
            makefile.write_text((repository_root / "Makefile").read_text())
            (tmpdir / ".env").write_text("")
            (tmpdir / "build.py").write_text((repository_root / "build.py").read_text())

            with self.subTest(command="bump with version"):
                result = subprocess.run(
                    ["make", "bump", "VERSION=26.01.0"],
                    cwd=tmpdir,
                    check=False,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(version_file.read_text(), "26.01.0\n")
                self.assertIn(makefile_content, makefile.read_text())
                self.assertFalse((version_file.parent / "_version.py").exists())

            with self.subTest(command="bump without version"):
                missing_argument = subprocess.run(
                    ["make", "bump"],
                    cwd=tmpdir,
                    check=False,
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(missing_argument.returncode, 0)

            with self.subTest(command="legacy bump-version"):
                old_target = subprocess.run(
                    ["make", "bump-version"],
                    cwd=tmpdir,
                    check=False,
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(old_target.returncode, 0)

    def test_auto_install_argument_parsing(self):
        script = Path(self.root_location) / "deploy" / "auto-install.sh"
        command = (
            "source <(sed '/^## Init script$/,$d' \"$AUTO_INSTALL_SCRIPT\"); "
            'printf "%s|%s" "$action" "$USER_INSTALL_PATH"; '
            'bash -c \'printf "|%s" "${GIT_TERMINAL_PROMPT-unset}"\''
        )
        environment = os.environ.copy()
        environment["AUTO_INSTALL_SCRIPT"] = str(script)
        environment["GIT_TERMINAL_PROMPT"] = "1"
        cases = (
            (
                ("--install", "/srv/openwisp installation"),
                "install|/srv/openwisp installation|1",
            ),
            (
                ("--upgrade", "/srv/openwisp installation"),
                "upgrade|/srv/openwisp installation|1",
            ),
            (("--upgrade", "--help"), "help|/opt/openwisp|1"),
            (
                ("--install", "/srv/openwisp installation", "--version", "edge"),
                "install|/srv/openwisp installation|1",
            ),
            (
                (
                    "--upgrade",
                    "/srv/openwisp installation",
                    "--non-interactive",
                    "--version",
                    "edge",
                ),
                "upgrade|/srv/openwisp installation|0",
            ),
        )
        for arguments, expected in cases:
            with self.subTest(arguments=arguments):
                result = subprocess.run(
                    ["bash", "-c", command, "auto-install.sh", *arguments],
                    check=False,
                    capture_output=True,
                    text=True,
                    env=environment,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, expected)

    def test_auto_install_non_interactive_validation(self):
        script = Path(self.root_location) / "deploy/auto-install.sh"
        cases = (
            (["--non-interactive"], "--version is required"),
            (["--non-interactive", "--version", "edge"], "--env-file is required"),
            (["--version"], "--version requires a value"),
            (["--version", "--non-interactive"], "--version requires a value"),
            (["--env-file"], "--env-file requires a value"),
            (["--env-file", ""], "--env-file requires a value"),
            (["--env-file", "/missing/openwisp.env"], "Cannot read --env-file"),
            (["--env-file", "/tmp"], "Cannot read --env-file"),
            (
                ["--upgrade", "--env-file", "/tmp/config.env"],
                "--env-file cannot be used with --upgrade",
            ),
            (["--unknown"], "Unknown option"),
        )
        for arguments, message in cases:
            with self.subTest(arguments=arguments):
                result = subprocess.run(
                    ["bash", str(script), *arguments],
                    input="",
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertNotIn("Checking your system capabilities", result.stdout)

    def test_auto_install_rejects_malformed_version_before_setup(self):
        command = (
            "source <(sed '/^## Init script$/,$d' \"$AUTO_INSTALL_SCRIPT\"); "
            "printf 'setup reached'"
        )
        invalid = (
            "bad ref",
            "mast*",
            "a..b",
            "a@{b",
            "a?b",
            "a[b",
            "a\\b",
            "a~b",
            "a^b",
            "a:b",
            "a\tb",
            "a\x7fb",
            "/start",
            "end/",
            "a//b",
            "a/.hidden",
            "a.lock/b",
            "end.",
        )
        valid = ("edge", "26.09.3", "feature/path", "v1+build", "a@b", "UPPER_case")
        for version in (*invalid, *valid):
            with self.subTest(version=version):
                environment = os.environ.copy()
                environment["AUTO_INSTALL_SCRIPT"] = str(
                    Path(self.root_location) / "deploy/auto-install.sh"
                )
                result = subprocess.run(
                    [
                        "bash",
                        "-c",
                        command,
                        "bash",
                        "--upgrade",
                        "--non-interactive",
                        "--version",
                        version,
                    ],
                    env=environment,
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                self.assertEqual(
                    result.returncode,
                    1 if version in invalid else 0,
                    result.stdout + result.stderr,
                )
                if version in invalid:
                    self.assertIn("Invalid --version", result.stderr)
                    self.assertNotIn("setup reached", result.stdout)
                else:
                    self.assertEqual(result.stdout, "setup reached")

    @mock.patch.dict(
        os.environ,
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_COUNT="0",
        GIT_CONFIG_PARAMETERS="",
    )
    def test_auto_install_download_validates_version_before_replacing_checkout(self):
        """Invalid releases and unavailable repositories preserve existing files."""
        script = Path(self.root_location) / "tests/scripts/auto_install_download.sh"
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            repository = tmpdir / "repository"
            subprocess.run(
                ["git", "init", "--initial-branch=master", str(repository)],
                check=True,
                capture_output=True,
            )
            (repository / ".env").write_text("DEV_MODE=True\n")
            subprocess.run(
                ["git", "-C", str(repository), "add", ".env"],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(repository),
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.com",
                    "-c",
                    "commit.gpgsign=false",
                    "commit",
                    "-m",
                    "Initial checkout",
                ],
                check=True,
                capture_output=True,
            )
            # Exercise the fixture with signing enabled and no usable signer.
            for key, value in (("tag.gpgSign", "true"), ("gpg.program", "/bin/false")):
                subprocess.run(
                    ["git", "-C", str(repository), "config", key, value],
                    check=True,
                    capture_output=True,
                )
            subprocess.run(
                ["git", "-C", str(repository), "tag", "--no-sign", "26.09.3"],
                check=True,
                capture_output=True,
            )
            for branch in ("archive/refs/heads/stable", "archive/refs/heads/master"):
                subprocess.run(
                    ["git", "-C", str(repository), "branch", branch],
                    check=True,
                    capture_output=True,
                )
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(repository),
                    "tag",
                    "--no-sign",
                    "archive/refs/tags/release",
                ],
                check=True,
                capture_output=True,
            )
            broken_repository = tmpdir / "broken-repository"
            shutil.copytree(repository, broken_repository)
            for object_file in (broken_repository / ".git/objects").rglob("*"):
                if object_file.is_file():
                    object_file.unlink()
            cases = (
                ("missing-release", repository, "", "invalid-ref"),
                ("stable", repository, "", "invalid-ref"),
                ("release", repository, "", "invalid-ref"),
                ("mast*", repository, "", "invalid-syntax"),
                ("edge", tmpdir / "missing-repository", "", "invalid-ref"),
                ("edge", repository, "missing-branch", "invalid-ref"),
                ("edge", repository, "", "success"),
                ("26.09.3", repository, "", "success"),
                ("edge", repository, "master", "success"),
                ("edge", repository, "", "occupied-path"),
                ("edge", repository, "", "backup-directory"),
                ("edge", broken_repository, "", "broken-clone"),
                ("edge", repository, "", "partial-with-env"),
                ("edge", repository, "", "partial-without-env"),
            )
            for index, (version, remote, branch, outcome) in enumerate(cases):
                with self.subTest(
                    version=version, remote=remote.name, branch=branch, outcome=outcome
                ):
                    directory = tmpdir / str(index)
                    checkout = directory / "existing checkout"
                    checkout.mkdir(parents=True)
                    content = "DB_PASS=existing-password\n"
                    if outcome != "occupied-path":
                        (checkout / ".env").write_text(content)
                    (checkout / "keep.txt").write_text("existing checkout")
                    backup = directory / "backup.env"
                    if outcome == "backup-directory":
                        backup.mkdir()
                        (backup / "keep.txt").write_text("existing backup directory")
                    else:
                        backup.write_text("previous backup\n")
                    environment = os.environ.copy()
                    environment.update(
                        {
                            "AUTO_INSTALL_SCRIPT": str(
                                Path(self.root_location) / "deploy/auto-install.sh"
                            ),
                            "GIT_PATH": str(remote),
                            "GIT_BRANCH": branch,
                            "TEST_INSTALL_PATH": str(checkout),
                            "TEST_ENV_BACKUP": str(backup),
                            "TEST_LOG_FILE": str(directory / "install.log"),
                        }
                    )
                    if outcome.startswith("partial-"):
                        hooks = directory / "hooks"
                        hooks.mkdir()
                        hook = hooks / "post-checkout"
                        shutil.copyfile(
                            Path(self.root_location)
                            / "tests/scripts/auto_install_checkout_failure.sh",
                            hook,
                        )
                        hook.chmod(0o755)
                        environment.update(
                            {
                                "GIT_CONFIG_COUNT": "1",
                                "GIT_CONFIG_KEY_0": "core.hooksPath",
                                "GIT_CONFIG_VALUE_0": str(hooks),
                                "TEST_REMOVE_ENV": str(
                                    outcome == "partial-without-env"
                                ).lower(),
                                "TEST_UPGRADE": "true",
                                "SKIP_PULL": "true",
                                "TEST_COMMANDS": str(directory / "commands.log"),
                            }
                        )
                    arguments = [
                        "bash",
                        str(script),
                        "--upgrade",
                        "--non-interactive",
                        "--version",
                        version,
                    ]
                    result = subprocess.run(
                        arguments,
                        env=environment,
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    if outcome.startswith("partial-"):
                        before_retry = {
                            "temporary_downloads": list(
                                directory.glob("existing checkout.download.*")
                            ),
                            "checkout": (
                                (checkout / ".env").read_bytes()
                                if (checkout / ".env").exists()
                                else None
                            ),
                            "backup": backup.read_bytes(),
                            "sentinel": (checkout / "keep.txt").exists(),
                            "services_called": (directory / "commands.log").exists(),
                        }
                        hook.unlink()
                        retry = subprocess.run(
                            arguments,
                            env=environment,
                            capture_output=True,
                            text=True,
                            timeout=10,
                        )
                        with self.subTest(phase="failure"):
                            self.assertEqual(
                                result.returncode, 1, result.stdout + result.stderr
                            )
                            self.assertEqual(
                                before_retry["checkout"],
                                content.encode(),
                                "Failed clone changed the live configuration",
                            )
                            self.assertEqual(
                                before_retry["backup"],
                                b"previous backup\n",
                                "Failed clone overwrote an older backup",
                            )
                            self.assertTrue(
                                before_retry["sentinel"],
                                "Failed clone removed the live checkout",
                            )
                            self.assertEqual(
                                before_retry["temporary_downloads"],
                                [],
                                "Failed clone left a temporary checkout",
                            )
                            self.assertFalse(
                                before_retry["services_called"],
                                "Services ran after a failed clone",
                            )

                        with self.subTest(phase="retry"):
                            self.assertEqual(
                                retry.returncode, 0, retry.stdout + retry.stderr
                            )
                            self.assertEqual(
                                backup.read_bytes(),
                                content.encode(),
                                "Retry overwrote saved settings with defaults",
                            )
                            self.assertEqual(
                                sorted(
                                    (checkout / "started.env").read_text().splitlines()
                                ),
                                [
                                    "DB_PASS=existing-password",
                                    "DEV_MODE=False",
                                    "OPENWISP_VERSION=edge",
                                ],
                            )
                            self.assertFalse((checkout / "keep.txt").exists())
                            self.assertEqual(
                                (directory / "commands.log").read_text().splitlines(),
                                ["docker compose down", "make start"],
                            )
                        self.assertEqual(
                            list(directory.glob("existing checkout.download.*")), []
                        )
                        continue
                    self.assertEqual(
                        list(directory.glob("existing checkout.download.*")), []
                    )
                    if outcome == "success":
                        self.assertEqual(
                            result.returncode, 0, result.stdout + result.stderr
                        )
                        self.assertEqual(backup.read_text(), content)
                        self.assertEqual(
                            (checkout / ".env").read_text(), "DEV_MODE=True\n"
                        )
                        self.assertFalse((checkout / "keep.txt").exists())
                    elif outcome == "broken-clone":
                        self.assertEqual(
                            result.returncode, 1, result.stdout + result.stderr
                        )
                        self.assertNotIn("Download completed.", result.stdout)
                        self.assertTrue(
                            (checkout / ".env").is_file(),
                            "Failed clone removed the live configuration",
                        )
                        self.assertEqual((checkout / ".env").read_text(), content)
                        self.assertEqual(
                            (checkout / "keep.txt").read_text(), "existing checkout"
                        )
                        self.assertEqual(backup.read_text(), "previous backup\n")
                    elif outcome == "backup-directory":
                        self.assertEqual(
                            result.returncode, 1, result.stdout + result.stderr
                        )
                        self.assertEqual((checkout / ".env").read_text(), content)
                        self.assertTrue((checkout / "keep.txt").is_file())
                        self.assertEqual(
                            (backup / "keep.txt").read_text(),
                            "existing backup directory",
                        )
                        self.assertFalse(
                            (backup / ".env").exists(),
                            "Settings moved into a backup directory",
                        )
                    elif outcome == "occupied-path":
                        self.assertEqual(
                            result.returncode, 1, result.stdout + result.stderr
                        )
                        self.assertNotIn("Download completed.", result.stdout)
                        self.assertEqual(
                            (checkout / "keep.txt").read_text(), "existing checkout"
                        )
                        self.assertEqual(backup.read_text(), "previous backup\n")
                        self.assertNotIn(str(backup), result.stdout)
                    else:
                        if outcome == "invalid-syntax":
                            self.assertIn("Invalid --version", result.stderr)
                        else:
                            self.assertIn(
                                "Cannot find or access version/branch", result.stdout
                            )
                        self.assertTrue(
                            (checkout / "keep.txt").is_file(),
                            "Failed download removed the existing checkout.",
                        )
                        self.assertEqual((checkout / ".env").read_text(), content)
                        self.assertEqual(backup.read_text(), "previous backup\n")
                        self.assertEqual(
                            result.returncode, 1, result.stdout + result.stderr
                        )

    @mock.patch.dict(
        os.environ,
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_COUNT="0",
        GIT_CONFIG_PARAMETERS="",
    )
    def test_auto_install_retries_preserve_original_settings(self):
        """Keep original settings through failure, retry and a later upgrade."""
        script = Path(self.root_location) / "tests/scripts/auto_install_recovery.sh"
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            remote = root / "remote"
            subprocess.run(
                ["git", "init", "-b", "master", str(remote)],
                check=True,
                capture_output=True,
            )
            (remote / ".env").write_text(
                "DB_PASS=default-password\nDJANGO_SECRET_KEY=default-key\n"
                "DEV_MODE=True\nNEW_DEFAULT=added\n"
            )
            subprocess.run(
                ["git", "-C", str(remote), "add", ".env"],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(remote),
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.com",
                    "-c",
                    "commit.gpgsign=false",
                    "commit",
                    "-m",
                    "Fixture",
                ],
                check=True,
                capture_output=True,
            )
            original = (
                "DB_PASS=operator-password\nDJANGO_SECRET_KEY=operator-key\n"
                "DEV_MODE=True\n"
            )
            expected = [
                "DB_PASS=operator-password",
                "DJANGO_SECRET_KEY=operator-key",
                "DEV_MODE=False",
                "NEW_DEFAULT=added",
                "OPENWISP_VERSION=edge",
            ]
            failures = (
                "pending-directory",
                "pending-symlink",
                "pending-copy",
                "pending-move",
                "after-pending",
                "backup-copy",
                "backup-move",
                "after-backup",
                "remove-checkout",
                "checkout-move",
                "after-checkout",
                "settings-move",
                "settings-mode",
                "restore",
                "restore-kill",
                "make-pull",
                "docker-pull",
                "docker-down",
                "make-start",
                "finish",
            )
            cases = [("upgrade", failure) for failure in failures]
            cases += [
                ("install", failure)
                for failure in (
                    "staging-copy",
                    "staging-move",
                    "restore-copy",
                    "settings-move",
                    "make-start",
                    "finish",
                )
            ]
            for action, failure in cases:
                with self.subTest(action=action, failure=failure):
                    folder = root / (action + "-" + failure)
                    checkout = folder / "checkout with spaces"
                    checkout.mkdir(parents=True)
                    (checkout / ".env").write_text(original)
                    (checkout / ".env").chmod(0o600)
                    backup = folder / "backup.env"
                    backup.write_text("previous successful backup\n")
                    pending = folder / "backup.env.pending"
                    if failure == "pending-directory":
                        pending.mkdir()
                    elif failure == "pending-symlink":
                        pending.symlink_to(backup)
                    if action == "install":
                        (folder / "config.env").write_text(original)
                    started = folder / "started.env"
                    environment = os.environ.copy()
                    environment.update(
                        AUTO_INSTALL_SCRIPT=str(
                            Path(self.root_location) / "deploy/auto-install.sh"
                        ),
                        GIT_PATH=str(remote),
                        GIT_BRANCH="",
                        SKIP_PULL="false",
                        TEST_INSTALL_PATH=str(checkout),
                        TEST_ENV_BACKUP=str(backup),
                        TEST_ENV_USER=str(folder / "config.env"),
                        TEST_LOG_FILE=str(folder / "install.log"),
                        TEST_STARTED=str(started),
                        TEST_COMMANDS=str(folder / "commands.log"),
                        TEST_FAILURE=failure,
                    )
                    args = [
                        "bash",
                        str(script),
                        "--" + action,
                        "--non-interactive",
                        "--version",
                        "edge",
                    ]
                    if action == "install":
                        args += ["--env-file", str(folder / "config.env")]
                    failed = subprocess.run(
                        args,
                        env=environment,
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    self.assertNotEqual(
                        failed.returncode,
                        0,
                        "Injected failure was ignored: " + failed.stdout,
                    )
                    if failure not in ("make-start", "finish"):
                        self.assertFalse(
                            started.exists(),
                            "Services started after an earlier failure",
                        )
                    if failure in (
                        "pending-copy",
                        "pending-move",
                        "staging-move",
                        "staging-copy",
                        "pending-directory",
                        "pending-symlink",
                    ):
                        self.assertEqual((checkout / ".env").read_text(), original)
                        self.assertEqual(
                            backup.read_text(), "previous successful backup\n"
                        )
                    else:
                        self.assertTrue(
                            pending.is_file(), "Original recovery backup is missing"
                        )
                        self.assertEqual(pending.read_text(), original)
                        self.assertEqual(pending.stat().st_mode & 0o777, 0o600)
                    if failure == "pending-directory":
                        self.assertTrue(pending.is_dir())
                        pending.rmdir()
                    elif failure == "pending-symlink":
                        self.assertTrue(pending.is_symlink())
                        pending.unlink()
                    environment["TEST_FAILURE"] = ""
                    retry = subprocess.run(
                        args,
                        env=environment,
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    self.assertEqual(retry.returncode, 0, retry.stdout + retry.stderr)
                    started_expected = (
                        expected
                        if action == "upgrade"
                        else [
                            line
                            for line in expected
                            if not line.startswith("NEW_DEFAULT=")
                        ]
                    )
                    self.assertEqual(
                        sorted(started.read_text().splitlines()),
                        sorted(started_expected),
                    )
                    self.assertEqual(
                        backup.read_text(),
                        original,
                        "Retry replaced the original backup",
                    )
                    self.assertFalse(
                        pending.exists(),
                        "Successful upgrade left an active recovery backup",
                    )
                    self.assertEqual(
                        list(folder.glob("checkout with spaces.download.*")), []
                    )
                    # A later upgrade must save the new settings.
                    changed = original.replace("operator-key", "later-operator-key")
                    (checkout / ".env").write_text(changed)
                    later = subprocess.run(
                        [
                            "bash",
                            str(script),
                            "--upgrade",
                            "--non-interactive",
                            "--version",
                            "edge",
                        ],
                        env=environment,
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    self.assertEqual(later.returncode, 0, later.stdout + later.stderr)
                    self.assertEqual(backup.read_text(), changed)
                    self.assertIn(
                        "DJANGO_SECRET_KEY=later-operator-key", started.read_text()
                    )

    def test_auto_install_keeps_modified_package_configuration(self):
        script = Path(self.root_location) / "tests/scripts/auto_install_packages.sh"
        for unattended in (False, True):
            with self.subTest(unattended=unattended):
                with tempfile.TemporaryDirectory() as tmpdir:
                    root = Path(tmpdir)
                    environment = os.environ.copy()
                    environment.update(
                        AUTO_INSTALL_SCRIPT=str(
                            Path(self.root_location) / "deploy/auto-install.sh"
                        ),
                        TEST_DIRECTORY=tmpdir,
                    )
                    args = ["bash", str(script), "--upgrade", "--version", "edge"]
                    if unattended:
                        args.append("--non-interactive")
                    result = subprocess.run(
                        args,
                        env=environment,
                        input="" if unattended else "N\n",
                        capture_output=True,
                        text=True,
                        timeout=15,
                    )
                    log = (root / "install.log").read_text()
                    self.assertEqual(
                        result.returncode, 0, result.stdout + result.stderr + log
                    )
                    self.assertEqual(
                        (root / "root/etc/openwisp-config-test.conf").read_text(),
                        "operator configuration\n",
                    )
                    self.assertEqual("What would you like to do" in log, not unattended)
                    status = (root / "root/var/lib/dpkg/status").read_text()
                    self.assertIn("Version: 2", status)
                    self.assertIn("Status: install ok installed", status)

    def test_auto_install_non_interactive_hides_credentials(self):
        command = (
            "source <(sed '/^## Init script$/,$d' \"$AUTO_INSTALL_SCRIPT\"); "
            "INSTALL_PATH=$TEST_INSTALL_PATH; give_information_to_user"
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / ".env").write_text(
                "DASHBOARD_DOMAIN=example.test\nDB_USER=private-user\n"
                "DB_PASS=private-password\n"
            )
            environment = os.environ.copy()
            environment.update(
                AUTO_INSTALL_SCRIPT=str(
                    Path(self.root_location) / "deploy/auto-install.sh"
                ),
                TEST_INSTALL_PATH=tmpdir,
            )
            for unattended in (False, True):
                with self.subTest(unattended=unattended):
                    args = [
                        "bash",
                        "-c",
                        command,
                        "bash",
                        "--upgrade",
                        "--version",
                        "edge",
                    ]
                    if unattended:
                        args.append("--non-interactive")
                    result = subprocess.run(
                        args, env=environment, capture_output=True, text=True, timeout=5
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("example.test", result.stdout)
                    if unattended:
                        self.assertNotIn("private-user", result.stdout + result.stderr)
                        self.assertNotIn(
                            "private-password", result.stdout + result.stderr
                        )
                        self.assertIn("credentials are stored", result.stdout)
                    else:
                        self.assertIn("private-user", result.stdout)
                        self.assertIn("private-password", result.stdout)

    def test_auto_install_staging_failures_preserve_files(self):
        script = Path(self.root_location) / "tests/scripts/auto_install.sh"
        for alias in ("directory", "linked-directory"):
            with self.subTest(alias=alias):
                with tempfile.TemporaryDirectory() as tmpdir:
                    root = Path(tmpdir)
                    checkout = root / "checkout"
                    checkout.mkdir()
                    original = "DB_PASS=original\n"
                    (checkout / ".env").write_text(original)
                    backup = root / "backup.env"
                    backup.write_text("previous backup\n")
                    supplied = root / "supplied.env"
                    supplied.write_text("DB_PASS=supplied\n")
                    directory = root / "unrelated"
                    directory.mkdir()
                    (directory / "keep.txt").write_text("keep me")
                    staging = root / "config.env"
                    if alias == "directory":
                        directory.rename(staging)
                        directory = staging
                    else:
                        staging.symlink_to(directory, target_is_directory=True)
                    environment = os.environ.copy()
                    environment.update(
                        AUTO_INSTALL_SCRIPT=str(
                            Path(self.root_location) / "deploy/auto-install.sh"
                        ),
                        TEST_INSTALL_PATH=str(checkout),
                        TEST_ENV_BACKUP=str(backup),
                        TEST_ENV_USER=str(staging),
                        TEST_LOG_FILE=str(root / "install.log"),
                        TEST_ACTION="install",
                        TEST_REPLACE_CHECKOUT="true",
                    )
                    args = [
                        "bash",
                        str(script),
                        "--non-interactive",
                        "--version",
                        "edge",
                        "--env-file",
                        str(supplied),
                    ]
                    result = subprocess.run(
                        args, env=environment, capture_output=True, text=True, timeout=5
                    )
                    self.assertEqual(
                        result.returncode, 1, result.stdout + result.stderr
                    )
                    self.assertIn("staging", result.stdout.lower())
                    self.assertEqual((directory / "keep.txt").read_text(), "keep me")
                    self.assertEqual((checkout / ".env").read_text(), original)
                    self.assertEqual(backup.read_text(), "previous backup\n")
                    self.assertEqual(supplied.read_text(), "DB_PASS=supplied\n")
                    self.assertFalse((checkout / "started.env").exists())

    def test_auto_install_rejects_configuration_in_log(self):
        script = Path(self.root_location) / "deploy/auto-install.sh"
        command = (
            "source <(sed '/^## Init script$/,$d' \"$AUTO_INSTALL_SCRIPT\"); "
            "printf 'Validated'"
        )
        for alias in ("direct", "symlink", "hardlink", "normal"):
            with self.subTest(alias=alias):
                with tempfile.TemporaryDirectory() as tmpdir:
                    directory = Path(tmpdir)
                    log = directory / "autoinstall.log"
                    content = b"DB_PASS=keep-this-test-value\n"
                    log.write_bytes(content)
                    supplied = log
                    if alias != "direct":
                        supplied = directory / "supplied.env"
                        if alias == "symlink":
                            supplied.symlink_to(log)
                        elif alias == "hardlink":
                            os.link(log, supplied)
                        else:
                            supplied.write_bytes(content)
                    environment = os.environ.copy()
                    environment["AUTO_INSTALL_SCRIPT"] = str(script)
                    result = subprocess.run(
                        [
                            "bash",
                            "-c",
                            command,
                            "bash",
                            "--install",
                            str(directory),
                            "--non-interactive",
                            "--version",
                            "edge",
                            "--env-file",
                            str(supplied),
                        ],
                        env=environment,
                        capture_output=True,
                        text=True,
                        timeout=5,
                    )
                    self.assertEqual(
                        result.returncode,
                        0 if alias == "normal" else 1,
                        result.stdout + result.stderr,
                    )
                    self.assertEqual(log.read_bytes(), content)
                    self.assertEqual(supplied.read_bytes(), content)
                    if alias == "normal":
                        self.assertEqual(result.stdout, "Validated")
                    else:
                        self.assertIn("installer log", result.stderr)
                        self.assertNotIn("Validated", result.stdout)

    def test_auto_install_options_preserve_configuration(self):
        """Preserve supplied settings when staging and replacing the checkout."""
        script = Path(self.root_location) / "tests/scripts/auto_install.sh"
        cases = (
            (
                "install",
                [
                    "--non-interactive",
                    "--version",
                    "edge",
                    "--env-file",
                    "supplied config.env",
                ],
                "",
                "edge",
            ),
            (
                "upgrade",
                ["--upgrade", "--non-interactive", "--version", "26.09.3"],
                "",
                "26.09.3",
            ),
            ("install", [], "edge\nsupplied config.env\n", "edge"),
            ("install", [], "edge\r\nsupplied config.env\r\n", "edge"),
            ("install", [], "  edge \r\n  supplied config.env \r\n", "edge"),
            ("upgrade", ["--upgrade"], "edge\r\n", "edge"),
            ("install", [], "  edge \n  supplied config.env \n", "edge"),
            ("upgrade", ["--upgrade"], "  edge \n", "edge"),
            ("install", [], "\tedge\t\n\tsupplied config.env\t", "edge"),
            ("install", ["--version", "edge"], "supplied config.env\n", "edge"),
            ("install", ["--env-file", "supplied config.env"], "26.09.3\n", "26.09.3"),
            ("install", [], "edge\nsupplied config.env", "edge"),
            ("install", ["--env-file", "supplied config.env"], "26.09.3", "26.09.3"),
        )
        cases += tuple(
            (
                "install",
                ["--non-interactive", "--version", "edge", "--env-file", filename],
                "",
                "edge",
            )
            for filename in (
                "install with spaces/supplied config.env",
                "config.env",
                "linked config.env",
                "newline config.env\n",
                "newline config.env\n\n",
            )
        )
        cases = tuple((*case, False) for case in cases) + (
            (
                "install",
                ["--non-interactive", "--version", "edge", "--env-file", "config.env"],
                "",
                "edge",
                True,
            ),
        )
        for action, arguments, user_input, version, symlink_staging in cases:
            with self.subTest(
                action=action, arguments=arguments, symlink_staging=symlink_staging
            ):
                with tempfile.TemporaryDirectory() as tmpdir:
                    tmpdir = Path(tmpdir)
                    install_path = tmpdir / "install with spaces"
                    install_path.mkdir()
                    (install_path / ".env").write_text("DEV_MODE=True\n")
                    filename = (
                        arguments[arguments.index("--env-file") + 1]
                        if "--env-file" in arguments
                        else "supplied config.env"
                    )
                    supplied_file = tmpdir / filename
                    staged_file = tmpdir / "config.env"
                    if symlink_staging:
                        staged_file.symlink_to(install_path / ".env")
                    if filename == "linked config.env":
                        supplied_file.symlink_to(staged_file)
                    content = (
                        "OPENWISP_VERSION=old\nDEV_MODE=True\n"
                        "DB_PASS=existing-password\n"
                    )
                    supplied_file.write_text(content)
                    if filename.endswith("\n"):
                        (tmpdir / filename.rstrip("\n")).write_text(
                            "DB_PASS=wrong-file\n"
                        )
                    is_staged_file = staged_file.exists() and supplied_file.samefile(
                        staged_file
                    )
                    backup_file = tmpdir / "backup.env"
                    backup_file.write_text(content)
                    environment = os.environ.copy()
                    environment.update(
                        {
                            "AUTO_INSTALL_SCRIPT": str(
                                Path(self.root_location) / "deploy/auto-install.sh"
                            ),
                            "TEST_ENV_BACKUP": str(backup_file),
                            "TEST_ENV_USER": str(staged_file),
                            "TEST_REPLACE_CHECKOUT": str(action == "install").lower(),
                            "TEST_INSTALL_PATH": str(install_path),
                            "TEST_LOG_FILE": str(tmpdir / "auto-install.log"),
                            "TEST_ACTION": action,
                        }
                    )
                    result = subprocess.run(
                        ["bash", str(script), *arguments],
                        cwd=tmpdir,
                        input=user_input,
                        capture_output=True,
                        text=True,
                        env=environment,
                        timeout=5,
                    )
                    self.assertEqual(
                        result.returncode, 0, result.stdout + result.stderr
                    )
                    expected = content.replace(
                        "OPENWISP_VERSION=old", f"OPENWISP_VERSION={version}"
                    ).replace("DEV_MODE=True", "DEV_MODE=False")
                    self.assertFalse((install_path / ".env").is_symlink())
                    self.assertNotIn(b"\r", (install_path / "started.env").read_bytes())
                    self.assertEqual(
                        sorted((install_path / "started.env").read_text().splitlines()),
                        sorted(expected.splitlines()),
                    )
                    if supplied_file.parent == tmpdir and not is_staged_file:
                        self.assertEqual(supplied_file.read_text(), content)
                    else:
                        self.assertFalse(supplied_file.exists())
                    if "--non-interactive" in arguments:
                        self.assertNotIn("leave blank", result.stdout)

    def test_auto_install_rejects_empty_input(self):
        script = Path(self.root_location) / "tests/scripts/auto_install.sh"
        cases = (
            ([], "No version input received."),
            (["--version", "edge"], "No configuration input received."),
        )
        for arguments, message in cases:
            with self.subTest(arguments=arguments):
                with tempfile.TemporaryDirectory() as tmpdir:
                    environment = os.environ.copy()
                    environment.update(
                        {
                            "AUTO_INSTALL_SCRIPT": str(
                                Path(self.root_location) / "deploy/auto-install.sh"
                            ),
                            "TEST_INSTALL_PATH": tmpdir,
                            "TEST_LOG_FILE": str(Path(tmpdir) / "auto-install.log"),
                            "TEST_ACTION": "install",
                        }
                    )
                    result = subprocess.run(
                        ["bash", str(script), *arguments],
                        input="",
                        capture_output=True,
                        text=True,
                        env=environment,
                        timeout=5,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(message, result.stdout)

    def test_auto_install_non_interactive_rejects_unsupported_system(self):
        command = (
            "source <(sed '/^## Init script$/,$d' \"$AUTO_INSTALL_SCRIPT\"); "
            "error_msg_with_continue 'Unsupported system, continue? '"
        )
        environment = os.environ.copy()
        environment["AUTO_INSTALL_SCRIPT"] = str(
            Path(self.root_location) / "deploy/auto-install.sh"
        )
        result = subprocess.run(
            [
                "bash",
                "-c",
                command,
                "auto-install.sh",
                "--upgrade",
                "--non-interactive",
                "--version",
                "edge",
            ],
            input="y\n",
            capture_output=True,
            text=True,
            env=environment,
            timeout=5,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Cannot continue in non-interactive mode", result.stdout)

    def test_auto_install_upgrade_checks_compose_before_download(self):
        script = Path(self.root_location) / "tests/scripts/auto_install.sh"
        auto_install_script = Path(self.root_location) / "deploy/auto-install.sh"

        def run_upgrade(compose_version, expected_status, compose_status=0):
            with tempfile.TemporaryDirectory() as tmpdir:
                tmpdir = Path(tmpdir)
                install_path = tmpdir / "install"
                install_path.mkdir()
                environment_file = install_path / ".env"
                environment_file.write_text("DEV_MODE=True\n")
                backup_file = tmpdir / "backup.env"
                backup_file.write_text("DASHBOARD_DOMAIN=dashboard.example.com\n")
                environment = os.environ.copy()
                environment.update(
                    {
                        "AUTO_INSTALL_SCRIPT": str(auto_install_script),
                        "TEST_ENV_BACKUP": str(backup_file),
                        "TEST_INSTALL_PATH": str(install_path),
                        "TEST_LOG_FILE": str(tmpdir / "auto-install.log"),
                        "TEST_COMPOSE_VERSION": compose_version,
                        "TEST_COMPOSE_STATUS": str(compose_status),
                    }
                )
                result = subprocess.run(
                    ["bash", str(script)],
                    cwd=self.root_location,
                    input="edge\n",
                    check=False,
                    capture_output=True,
                    text=True,
                    env=environment,
                )
                self.assertEqual(
                    result.returncode, expected_status, result.stdout + result.stderr
                )
                if expected_status:
                    self.assertIn(
                        "Docker Compose 2.33.1 or later is required. "
                        "Upgrade the Docker Compose plugin and retry.",
                        result.stdout,
                    )
                    self.assertEqual(
                        (install_path / "downloaded").exists(),
                        False,
                        "An unsupported Compose version must not replace the checkout.",
                    )
                    self.assertEqual(environment_file.read_text(), "DEV_MODE=True\n")
                    self.assertEqual(
                        backup_file.read_text(),
                        "DASHBOARD_DOMAIN=dashboard.example.com\n",
                    )
                else:
                    self.assertEqual((install_path / "downloaded").exists(), True)

        with self.subTest("Compose below the minimum preserves the installation"):
            run_upgrade(compose_version="2.33.0", expected_status=1)

        with self.subTest("Compose at the minimum permits the upgrade"):
            run_upgrade(compose_version="2.33.1", expected_status=0)

        with self.subTest("Newer Compose permits the upgrade"):
            run_upgrade(compose_version="2.34.0", expected_status=0)

        with self.subTest("Missing Compose preserves the installation"):
            run_upgrade(compose_version="", expected_status=1, compose_status=1)

    def test_auto_install_upgrade_pulls_before_recreating_networks(self):
        script = Path(self.root_location) / "tests/scripts/auto_install.sh"
        auto_install_script = Path(self.root_location) / "deploy/auto-install.sh"

        def run_upgrade(
            *,
            expected_commands,
            failed_command="",
            expected_error="",
            skip_pull="false",
        ):
            with tempfile.TemporaryDirectory() as tmpdir:
                tmpdir = Path(tmpdir)
                install_path = tmpdir / "install with spaces"
                install_path.mkdir()
                (install_path / ".env").write_text("DEV_MODE=True\n")
                backup_file = tmpdir / "backup.env"
                backup_file.write_text("DASHBOARD_DOMAIN=dashboard.example.com\n")
                environment = os.environ.copy()
                environment.update(
                    {
                        "AUTO_INSTALL_SCRIPT": str(auto_install_script),
                        "TEST_ENV_BACKUP": str(backup_file),
                        "TEST_INSTALL_PATH": str(install_path),
                        "TEST_LOG_FILE": str(tmpdir / "auto-install.log"),
                        "TEST_FAIL_COMMAND": failed_command,
                        "SKIP_PULL": skip_pull,
                    }
                )
                result = subprocess.run(
                    ["bash", str(script)],
                    cwd=self.root_location,
                    input="edge\n",
                    check=False,
                    capture_output=True,
                    text=True,
                    env=environment,
                )
                self.assertEqual(
                    result.returncode,
                    1 if failed_command else 0,
                    result.stdout + result.stderr,
                )
                commands = (install_path / "commands.log").read_text()
                self.assertEqual(
                    commands.replace(str(install_path), "<install>").splitlines(),
                    expected_commands,
                    "Upgrade must pull before shutdown and not pull during startup.",
                )
                if expected_error:
                    self.assertIn(expected_error, result.stdout)

        with self.subTest("Successful upgrade recreates networks after pulling"):
            run_upgrade(
                expected_commands=[
                    "make pull -C <install>/",
                    "docker compose pull --ignore-buildable --policy missing",
                    "docker compose down",
                    "make start -C <install>/ SKIP_PULL=true",
                ]
            )

        with self.subTest("Failed pull leaves services running"):
            run_upgrade(
                failed_command="pull",
                expected_error="Downloading OpenWISP images failed.",
                expected_commands=["make pull -C <install>/"],
            )

        with self.subTest("Failed dependency pull leaves services running"):
            run_upgrade(
                failed_command="compose-pull",
                expected_error="Downloading dependency images failed.",
                expected_commands=[
                    "make pull -C <install>/",
                    "docker compose pull --ignore-buildable --policy missing",
                ],
            )

        with self.subTest("Failed shutdown prevents startup"):
            run_upgrade(
                failed_command="compose-down",
                expected_error="Stopping OpenWISP services failed.",
                expected_commands=[
                    "make pull -C <install>/",
                    "docker compose pull --ignore-buildable --policy missing",
                    "docker compose down",
                ],
            )

        with self.subTest("Failed startup reports the failure"):
            run_upgrade(
                failed_command="start",
                expected_error="Starting openwisp failed.",
                expected_commands=[
                    "make pull -C <install>/",
                    "docker compose pull --ignore-buildable --policy missing",
                    "docker compose down",
                    "make start -C <install>/ SKIP_PULL=true",
                ],
            )

        with self.subTest("Explicit skip uses existing images"):
            run_upgrade(
                skip_pull="true",
                expected_commands=[
                    "docker compose down",
                    "make start -C <install>/ SKIP_PULL=true",
                ],
            )

    def test_auto_install_upgrade_ignores_commented_settings(self):
        script = Path(self.root_location) / "tests" / "scripts" / "auto_install.sh"
        auto_install_script = Path(self.root_location) / "deploy" / "auto-install.sh"
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            install_path = tmpdir / "install"
            install_path.mkdir()
            environment_file = install_path / ".env"
            environment_file.write_text(
                "# IMAGE_REGISTRY=docker.io\n# IMAGE_NAMESPACE=openwisp\n"
            )
            backup_file = tmpdir / "backup.env"
            environment = os.environ.copy()
            environment.update(
                {
                    "AUTO_INSTALL_SCRIPT": str(auto_install_script),
                    "TEST_ENV_BACKUP": str(backup_file),
                    "TEST_INSTALL_PATH": str(install_path),
                    "TEST_LOG_FILE": str(tmpdir / "auto-install.log"),
                }
            )

            for trailing_newline in (True, False):
                with self.subTest(trailing_newline=trailing_newline):
                    environment_file.write_text(
                        "# IMAGE_REGISTRY=docker.io\n# IMAGE_NAMESPACE=openwisp\n"
                    )
                    backup_file.write_text(
                        "# IMAGE_REGISTRY=docker.io\n"
                        "# IMAGE_NAMESPACE=openwisp"
                        "\n#IMAGE_REGISTRY=docker.io"
                        "\nINVALID-NAME=value"
                        "\n=missing_name"
                        "\nexport IMAGE_REGISTRY=docker.io"
                        "\n IMAGE_REGISTRY=docker.io"
                        "\nNOT_AN_ASSIGNMENT"
                        "\nEMPTY_SETTING="
                        "\nDASHBOARD_DOMAIN=dashboard.example.com"
                        + ("\n" if trailing_newline else "")
                    )
                    result = subprocess.run(
                        ["bash", str(script)],
                        cwd=self.root_location,
                        input="edge\n",
                        check=False,
                        capture_output=True,
                        text=True,
                        env=environment,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    content = environment_file.read_text()
                    self.assertIn("DASHBOARD_DOMAIN=dashboard.example.com", content)
                    self.assertIn("EMPTY_SETTING=", content)
                    self.assertNotIn("\nIMAGE_REGISTRY=", content)
                    self.assertNotIn("\nIMAGE_NAMESPACE=", content)
                    self.assertNotIn("\nINVALID-NAME=", content)
                    self.assertNotIn("\nNOT_AN_ASSIGNMENT=", content)
                    self.assertNotIn("\nexport IMAGE_REGISTRY=", content)
                    self.assertNotIn("\n#=", content)

    def test_auto_install_uses_selected_version(self):
        """Preserve supplied settings but use the selected image tag at startup."""
        script = Path(self.root_location) / "tests/scripts/auto_install.sh"
        auto_install_script = Path(self.root_location) / "deploy/auto-install.sh"
        settings = {
            "OPENWISP_VERSION": "26.09.2",
            "DEV_MODE": "True",
            "DASHBOARD_DOMAIN": "dashboard.example.com",
            "DB_USER": "existing_user",
            "DB_PASS": "existing_password",
            "DJANGO_SECRET_KEY": "existing_secret",
        }
        supplied_content = "".join(
            f"{key}={value}\n" for key, value in settings.items()
        )
        expected_edge = "".join(
            f"{key}={value}\n"
            for key, value in {
                **settings,
                "OPENWISP_VERSION": "edge",
                "DEV_MODE": "False",
            }.items()
        )
        expected_release = expected_edge.replace(
            "OPENWISP_VERSION=edge\n", "OPENWISP_VERSION=26.09.3\n"
        )

        def run_installer(*, action, version, content, expected):
            with tempfile.TemporaryDirectory() as tmpdir:
                tmpdir = Path(tmpdir)
                install_path = tmpdir / "install"
                install_path.mkdir()
                (install_path / ".env").write_text(
                    "OPENWISP_VERSION=edge\nDEV_MODE=True\n"
                )
                supplied_file = tmpdir / "supplied.env"
                supplied_file.write_text(content)
                environment = os.environ.copy()
                environment.update(
                    {
                        "AUTO_INSTALL_SCRIPT": str(auto_install_script),
                        "TEST_ENV_BACKUP": str(supplied_file),
                        "TEST_INSTALL_PATH": str(install_path),
                        "TEST_LOG_FILE": str(tmpdir / "auto-install.log"),
                        "TEST_ACTION": action,
                    }
                )
                result = subprocess.run(
                    ["bash", str(script)],
                    cwd=self.root_location,
                    input=f"{version}\n{supplied_file}\n",
                    check=False,
                    capture_output=True,
                    text=True,
                    env=environment,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("OpenWISP Configuration:", result.stdout)
                self.assertEqual((install_path / ".env").read_text(), expected)
                self.assertEqual((install_path / "started.env").read_text(), expected)

        with self.subTest("Install selects edge over the supplied version"):
            run_installer(
                action="install",
                version="edge",
                content=supplied_content,
                expected=expected_edge,
            )

        with self.subTest("Install selects a release over the supplied version"):
            run_installer(
                action="install",
                version="26.09.3",
                content=supplied_content,
                expected=expected_release,
            )

        with self.subTest("Upgrade selects edge over the backed-up version"):
            run_installer(
                action="upgrade",
                version="edge",
                content=supplied_content,
                expected=expected_edge,
            )

        with self.subTest("Upgrade selects a release over the backed-up version"):
            run_installer(
                action="upgrade",
                version="26.09.3",
                content=supplied_content,
                expected=expected_release,
            )

        with self.subTest("Missing version and final newline preserve the password"):
            run_installer(
                action="install",
                version="edge",
                content="DEV_MODE=True\nDB_PASS=existing_password",
                expected=(
                    "DEV_MODE=False\nDB_PASS=existing_password\nOPENWISP_VERSION=edge\n"
                ),
            )

        with self.subTest("Existing final newline does not gain a blank line"):
            run_installer(
                action="install",
                version="edge",
                content="DEV_MODE=True\nDB_PASS=existing_password\n",
                expected=(
                    "DEV_MODE=False\nDB_PASS=existing_password\nOPENWISP_VERSION=edge\n"
                ),
            )

        with self.subTest("Existing version is replaced without changing the password"):
            run_installer(
                action="install",
                version="edge",
                content=(
                    "OPENWISP_VERSION=26.09.2\nDEV_MODE=True\nDB_PASS=existing_password"
                ),
                expected=(
                    "OPENWISP_VERSION=edge\nDEV_MODE=False\nDB_PASS=existing_password\n"
                ),
            )

        with self.subTest("Empty configuration does not gain a leading blank line"):
            run_installer(
                action="install",
                version="edge",
                content="",
                expected="OPENWISP_VERSION=edge\nDEV_MODE=False\n",
            )

    def test_nginx_source_verification_tracks_version(self):
        """Ensure Dependabot Nginx bumps retain source authentication."""
        dockerfile = (
            Path(self.root_location) / "images" / "openwisp_nginx" / "Dockerfile"
        ).read_text()
        self.assertNotIn("NGINX_TARBALL_SHA256", dockerfile)
        self.assertNotIn("ARG NGINX_VERSION", dockerfile)
        image_tags = re.findall(r"FROM nginx:(\d+\.\d+\.\d+-alpine)", dockerfile)
        self.assertEqual(
            len(image_tags),
            2,
            "Dependabot must be able to detect both Nginx image references.",
        )
        self.assertEqual(
            image_tags[0],
            image_tags[1],
            "The builder and runtime images must use the same Nginx tag.",
        )
        self.assertIn('NGINX_VERSION="$(nginx -v 2>&1)"', dockerfile)
        self.assertIn('NGINX_VERSION="${NGINX_VERSION##*/}"', dockerfile)
        self.assertIn("nginx-${NGINX_VERSION}.tar.gz.asc", dockerfile)
        self.assertIn("gpg --batch --verify", dockerfile)
        self.assertIn(
            'grep -Fqx "fpr:::::::::${fingerprint}:" '
            "/tmp/nginx_signing_key_details || exit 1;",
            dockerfile,
        )
        self.assertRegex(
            dockerfile,
            r"cmp -s /tmp/nginx_actual_primary_fingerprints \\\s+"
            r"/tmp/nginx_expected_primary_fingerprints",
        )
        for key, fingerprint in (
            ("arut", "43387825DDB1BB97EC36BA5D007C8D7C15D87369"),
            ("pluknet", "D6786CE303D9A9022998DC6CC8464D549AF75C0A"),
            ("sb", "7338973069ED3F443F4D37DFA64FD5B17ADB39A8"),
            ("thresh", "13C82A63B603576156E30A4EA0EA981B66B0D967"),
        ):
            with self.subTest(key=key):
                self.assertIn(f"nginx.org/keys/{key}.key", dockerfile)
                self.assertIn(fingerprint, dockerfile)

    def test_admin_theme_cleanup_handles_custom_css(self):
        """Ensure test cleanup preserves user CSS and removes generated files.

        This prevents test cleanup from deleting user customizations or
        leaving test files in the theme directory.
        """
        for custom_css_exists in (True, False):
            with self.subTest(custom_css_exists=custom_css_exists):
                with tempfile.TemporaryDirectory() as tmpdir:
                    root = Path(tmpdir)
                    css_path = (
                        root
                        / "customization"
                        / "theme"
                        / "custom"
                        / "custom-openwisp-test.css"
                    )
                    original_css = b"/* existing custom theme */\n"
                    if custom_css_exists:
                        css_path.parent.mkdir(parents=True)
                        css_path.write_bytes(original_css)

                    class CleanupTestServices(TestServices):
                        pass

                    CleanupTestServices.custom_settings_path = root / "settings.py"
                    CleanupTestServices.custom_settings_path.write_text("")
                    CleanupTestServices.root_location = root
                    CleanupTestServices.config = {
                        "app_url": "https://dashboard.openwisp.org",
                        "custom_css_filename": css_path.name,
                        "services_delay_retries": 0,
                        "services_max_retries": 1,
                    }
                    with mock.patch.object(
                        CleanupTestServices, "addClassCleanup"
                    ), mock.patch.object(
                        CleanupTestServices, "reverse_url", return_value="/admin/login/"
                    ), mock.patch.object(
                        CleanupTestServices,
                        "_execute_docker_compose_command",
                        return_value=("", ""),
                    ), mock.patch.object(
                        request, "urlopen", return_value=mock.Mock()
                    ):
                        CleanupTestServices._setup_admin_theme_links()
                        CleanupTestServices._cleanup_admin_theme_links()
                    if custom_css_exists:
                        self.assertEqual(css_path.read_bytes(), original_css)
                    else:
                        self.assertFalse(css_path.exists())
                        self.assertFalse(css_path.parent.exists())

    @mock.patch("utils.subprocess.run")
    def test_compose_failures_include_output(self, run):
        """Keep inner failures visible in CI without flooding the traceback."""
        for text_mode in (False, True):
            with self.subTest(text_mode=text_mode):
                output = "stdout prefix\n" + "a" * 4000
                error = "stderr prefix\n" + "b" * 4000
                result = subprocess.CompletedProcess(
                    ["docker", "compose", "run"],
                    1,
                    output if text_mode else output.encode(),
                    error if text_mode else error.encode(),
                )
                run.return_value = result
                with tempfile.TemporaryDirectory() as directory:
                    log = Path(directory) / "compose.log"
                    with mock.patch.dict(self.config, logs_file=str(log)):
                        with self.assertRaises(RuntimeError) as raised:
                            self._execute_docker_compose_command(
                                result.args, use_text_mode=text_mode
                            )
                    message = str(raised.exception)
                    diagnostics = message.split(
                        "\nstdout (last 4000 characters):\n", 1
                    )[1]
                    stdout_tail, stderr_tail = diagnostics.split(
                        "\nstderr (last 4000 characters):\n", 1
                    )
                    self.assertEqual(stdout_tail, "a" * 4000)
                    self.assertEqual(stderr_tail, "b" * 4000)
                    self.assertLess(len(message), 9000)
                    self.assertEqual(log.read_text(), output + error)

    @mock.patch("utils.subprocess.run")
    def test_compose_timeout_includes_output(self, run):
        """TimeoutExpired can contain bytes even when text mode is requested."""
        output = "partial stdout prefix\n" + "a" * 4000
        error = "partial stderr prefix\n" + "b" * 4000
        run.side_effect = subprocess.TimeoutExpired(
            ["docker", "compose", "exec"],
            120,
            output=output.encode(),
            stderr=error.encode(),
        )
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "compose.log"
            with mock.patch.dict(self.config, logs_file=str(log)):
                with self.assertRaises(RuntimeError) as raised:
                    self._execute_docker_compose_command(
                        ["docker", "compose", "exec"], use_text_mode=True
                    )
            message = str(raised.exception)
            self.assertIn("timed out after 120s", message)
            diagnostics = message.split("\nstdout (last 4000 characters):\n", 1)[1]
            stdout_tail, stderr_tail = diagnostics.split(
                "\nstderr (last 4000 characters):\n", 1
            )
            self.assertEqual(stdout_tail, "a" * 4000)
            self.assertEqual(stderr_tail, "b" * 4000)
            self.assertEqual(log.read_text(), output + error)

    @mock.patch.object(FunctionalTestUtils, "get_browser_logs")
    def test_console_error_check_ignores_django_admin_unload_warning(self, get_logs):
        utils = FunctionalTestUtils()
        utils.base_driver = mock.sentinel.driver
        source = (
            "https://dashboard.openwisp.org/static/admin/js/admin/"
            "RelatedObjectLookups.js"
        )
        warning = (
            "Permissions policy violation: unload is not allowed in this document."
        )
        error = f"{source} 215 Uncaught TypeError: popup is not a function"
        get_logs.return_value = [
            {"level": "SEVERE", "message": f"{source} 214 {warning}"},
            {"level": "SEVERE", "message": f"{source} 214:7 {warning}"},
            {"level": "WARNING", "message": "An ordinary warning"},
            {"level": "SEVERE", "message": error},
        ]
        self.assertEqual(
            utils.console_error_check(),
            [error],
            "Only the exact Django admin unload policy warning should be ignored.",
        )
        get_logs.assert_called_once_with(driver=mock.sentinel.driver)

    @mock.patch.object(FunctionalTestUtils, "get_browser_logs")
    def test_console_error_check_keeps_other_policy_and_javascript_errors(
        self, get_logs
    ):
        utils = FunctionalTestUtils()
        utils.base_driver = mock.sentinel.driver
        source = (
            "https://dashboard.openwisp.org/static/admin/js/admin/"
            "RelatedObjectLookups.js"
        )
        warning = (
            "Permissions policy violation: unload is not allowed in this document."
        )
        messages = [
            f"https://dashboard.openwisp.org/static/app.js 214 {warning}",
            f"{source} 214 Permissions policy violation: "
            "camera is not allowed in this document.",
            f"{source} 214 Uncaught Error: {warning}",
            f"{source} 214 {warning} Additional error",
            "Uncaught ReferenceError: missing is not defined",
        ]
        get_logs.return_value = [
            {"level": "SEVERE", "message": message} for message in messages
        ]
        self.assertEqual(
            utils.console_error_check(),
            messages,
            "Other scripts, policy violations and JavaScript errors must stay visible.",
        )


class TestOpenVPN(unittest.TestCase):
    def test_crl_refresh_checks_expiry_and_last_modified(self):
        """Refresh expired CRLs and those with a changed Last-Modified value."""
        script = Path(__file__).parent / "scripts" / "openvpn.sh"
        image = os.environ.get("OPENWISP_TEST_OPENVPN_IMAGE")
        name = f"openvpn-test-{os.getpid()}-{time.time_ns()}"
        if not image:
            self.fail("OPENWISP_TEST_OPENVPN_IMAGE is required for OpenVPN tests.")
        try:
            result = subprocess.run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--name",
                    name,
                    "--volume",
                    f"{script}:/test_openvpn.sh:ro",
                    "--entrypoint",
                    "sh",
                    image,
                    "/test_openvpn.sh",
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
        except subprocess.TimeoutExpired as error:
            # Remove the container if it is still running after the timeout.
            subprocess.run(
                ["docker", "rm", "--force", name],
                check=False,
                capture_output=True,
                text=True,
            )
            self.fail(
                f"OpenVPN test timed out:\n{error.stdout or ''}{error.stderr or ''}"
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
