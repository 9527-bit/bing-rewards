"""会话持久化回归测试，所有账号和 Cookie 均为测试数据。"""

import importlib
import hashlib
import json
import runpy
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from bing_rewards import accounts
from bing_rewards.auth import AuthMixin
from bing_rewards.browser_core import BrowserCoreMixin
from bing_rewards.tasks_read import ReadTasksMixin

main_module = importlib.import_module("bing_rewards.main")
debug_module = importlib.import_module("bing_rewards.debug_login")
core_module = importlib.import_module("bing_rewards.browser_core")


class CookieTests(unittest.TestCase):
    def setUp(self):
        self.browser = BrowserCoreMixin.__new__(BrowserCoreMixin)
        self.browser.page = Mock()

    def test_export_keeps_login_domains_and_attributes(self):
        cookies = [
            {"name": "session", "value": "fixture", "domain": ".login.live.com",
             "path": "/oauth", "expires": 2000000000, "secure": True,
             "httpOnly": True, "sameSite": "None", "size": 20},
            {"name": "rewards", "value": "fixture", "domain": "rewards.bing.com", "expires": -1},
            {"name": "identity", "value": "fixture", "domain": ".login.microsoftonline.com"},
            {"name": "unrelated", "value": "fixture", "domain": "bing.com.example.org"},
        ]
        self.browser.page.run_cdp.return_value = {"cookies": cookies}
        result = json.loads(self.browser._get_cookie_string())
        self.assertEqual([c["name"] for c in result], ["session", "rewards", "identity"])
        self.assertEqual(result[0], {k: v for k, v in cookies[0].items() if k != "size"})
        self.assertNotIn("expires", result[1])

    def test_restore_legacy_expiry_and_host_cookie(self):
        cookies = [
            {"name": "legacy", "value": "fixture", "domain": ".bing.com", "path": "/"},
            {"name": "expired", "value": "fixture", "domain": ".bing.com", "expires": time.time() - 10},
            {"name": "__Host-session", "value": "fixture", "domain": "login.live.com", "path": "/"},
        ]
        self.browser.page.run_cdp.return_value = {"success": True}
        self.assertTrue(self.browser._inject_cookies(json.dumps(cookies)))
        calls = self.browser.page.run_cdp.call_args_list
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0].kwargs["name"], "legacy")
        self.assertEqual(calls[1].kwargs["url"], "https://login.live.com/")
        self.assertNotIn("domain", calls[1].kwargs)
        self.assertTrue(calls[1].kwargs["secure"])

    def test_export_failure_does_not_read_default_browser_context(self):
        self.browser.page.run_cdp.side_effect = RuntimeError("fixture context failure")
        self.assertIsNone(self.browser._get_cookie_string())
        self.browser.page.cookies.assert_not_called()

    def test_failed_injections_do_not_report_success(self):
        self.browser.page.run_cdp.return_value = {"success": False}
        self.assertFalse(self.browser._inject_cookies('[{"name":"session","value":"fixture","domain":".bing.com"}]'))

    def test_header_uses_request_destination(self):
        self.browser.page.run_cdp.return_value = {"cookies": [{"name": "rewards", "value": "fixture"}]}
        self.assertEqual(self.browser._get_cookie_header(), "rewards=fixture")
        self.browser.page.run_cdp.assert_called_once_with("Network.getCookies", urls=["https://rewards.bing.com/earn"])
        self.browser.page.run_cdp.reset_mock()
        self.browser._get_cookie_header("https://rewards.bing.com/welcome")
        self.browser.page.run_cdp.assert_called_once_with("Network.getCookies", urls=["https://rewards.bing.com/welcome"])


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "cookies.json"
        self.patch = patch.object(accounts, "COOKIES_FILE", str(self.path))
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_failed_replace_preserves_previous_cache(self):
        self.path.write_text('{"existing":"value"}')
        with patch.object(accounts.os, "replace", side_effect=OSError("fixture write failure")):
            self.assertFalse(accounts.save_cookie_to_local("new", "value"))
        self.assertEqual(json.loads(self.path.read_text()), {"existing": "value"})
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])

    def test_corrupt_cache_is_preserved(self):
        self.path.write_text('{"incomplete":')
        self.assertFalse(accounts.save_cookie_to_local("new", "value"))
        self.assertEqual(self.path.read_text(), '{"incomplete":')

    def test_concurrent_account_updates_are_preserved(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda i: accounts.save_cookie_to_local(str(i), f"cookie-{i}"), range(24)))
        self.assertTrue(all(results))
        self.assertEqual(json.loads(self.path.read_text()), {str(i): f"cookie-{i}" for i in range(24)})


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.core_path = Path(self.temp.name) / "bing_rewards" / "browser_core.py"
        self.patches = [
            patch.object(core_module, "__file__", str(self.core_path)),
            patch.object(core_module, "HAS_DISPLAY", False),
            patch("DrissionPage.Chromium", side_effect=lambda options: Mock(latest_tab=Mock(user_agent="fixture"))),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def test_private_profiles_are_temporary_and_accounts_are_locked(self):
        first = BrowserCoreMixin("first@example.invalid")
        self.addCleanup(first.cleanup)
        second = BrowserCoreMixin("second@example.invalid")
        self.addCleanup(second.cleanup)
        self.assertNotEqual(first.profile_dir, second.profile_dir)
        self.assertTrue(first.profile_dir.exists())
        with self.assertRaises(RuntimeError):
            BrowserCoreMixin("FIRST@example.invalid")
        first.cleanup()
        self.assertFalse(first.profile_dir.exists())
        restored = BrowserCoreMixin("first@example.invalid")
        self.addCleanup(restored.cleanup)
        self.assertNotEqual(restored.profile_dir, first.profile_dir)
        self.assertTrue(restored.profile_dir.exists())

    def test_previous_profile_data_is_preserved(self):
        account_key = "first@example.invalid"
        account_id = hashlib.sha256(account_key.encode()).hexdigest()
        old_profile = Path(self.temp.name) / "browser_profiles" / account_id
        old_profile.mkdir(parents=True)
        sentinel = old_profile / "fixture-session"
        sentinel.write_text("saved")
        browser = BrowserCoreMixin(account_key)
        self.assertNotEqual(browser.profile_dir, old_profile)
        browser.cleanup()
        self.assertEqual(sentinel.read_text(), "saved")

    def test_chrome_and_edge_use_private_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            options = BrowserCoreMixin._create_chromium_options(profile_dir=directory)
        self.assertIn("--incognito", options.arguments)
        self.assertIn("--inprivate", options.arguments)

    def test_anonymous_browser_remains_temporary(self):
        browser = BrowserCoreMixin()
        directory = browser.profile_dir
        self.assertTrue(directory.exists())
        browser.cleanup()
        self.assertFalse(directory.exists())

    def test_launch_failure_releases_account_lock(self):
        with patch("DrissionPage.Chromium", side_effect=RuntimeError("fixture launch failure")):
            with self.assertRaises(RuntimeError):
                BrowserCoreMixin("first@example.invalid")
        restored = BrowserCoreMixin("first@example.invalid")
        restored.cleanup()

    def test_explicit_gui_overrides_headless_environment(self):
        with patch.dict("os.environ", {"HEADLESS": "1"}), \
                patch.object(BrowserCoreMixin, "_create_chromium_options", return_value=Mock()) as options:
            browser = BrowserCoreMixin("first@example.invalid", headless=False)
            self.addCleanup(browser.cleanup)
        self.assertFalse(options.call_args.kwargs["headless"])

    def test_post_launch_failure_releases_account_lock(self):
        with patch("DrissionPage.Chromium", return_value=Mock(latest_tab=None)):
            with self.assertRaises(AttributeError):
                BrowserCoreMixin("first@example.invalid")
        restored = BrowserCoreMixin("first@example.invalid")
        restored.cleanup()


class LoginTests(unittest.TestCase):
    def test_public_dashboard_link_is_not_a_login(self):
        browser = AuthMixin()
        browser.page = SimpleNamespace(url="https://rewards.bing.com/about", html='<a href="/dashboard">Dashboard</a>')
        self.assertFalse(browser._is_rewards_logged_in())
        browser.page.html = '{"balance":0}'
        self.assertTrue(browser._is_rewards_logged_in())
        browser.page.url = "https://login.live.com/"
        self.assertFalse(browser._is_rewards_logged_in())

    def test_private_session_imports_cookie_before_verification(self):
        browser = AuthMixin()
        operations = Mock()
        browser._verify_login = operations.verify
        browser._inject_cookies = operations.inject
        operations.inject.return_value = True
        operations.verify.return_value = True
        self.assertTrue(browser.login_with_cookie("cached-cookie"))
        self.assertEqual([call[0] for call in operations.mock_calls], ["inject", "verify"])
        operations.inject.assert_called_once_with("cached-cookie")

    def test_private_session_without_cookie_requires_login(self):
        browser = AuthMixin()
        browser._verify_login = Mock()
        browser._inject_cookies = Mock()
        self.assertFalse(browser.login_with_cookie(None))
        browser._verify_login.assert_not_called()
        browser._inject_cookies.assert_not_called()

    def test_manual_login_persists_verified_session(self):
        account = {"index": 1, "username": "fixture", "password": "fixture", "cookie_key": "fixture"}
        browser = Mock()
        browser.login_with_cookie.return_value = False
        browser.login.return_value = False
        browser.page.url = "https://login.live.com/verify"
        browser._is_rewards_logged_in.side_effect = [False, True]
        browser._get_cookie_string.return_value = "updated-cookie"
        with patch.object(debug_module, "get_accounts", return_value=[account]), \
                patch.object(debug_module, "get_cookie_from_local", return_value="cached-cookie"), \
                patch.object(debug_module, "BingRewardsBrowser", return_value=browser), \
                patch.object(debug_module.time, "sleep"), \
                patch.object(accounts, "save_cookie_to_local", return_value=True) as save:
            debug_module.debug_account(1, manual=True)
        save.assert_called_once_with("fixture", "updated-cookie")
        browser.login_with_cookie.assert_called_once_with("cached-cookie", 1)
        browser.login.assert_called_once_with("fixture", "fixture", 1)
        methods = [call[0] for call in browser.mock_calls]
        self.assertLess(methods.index("login_with_cookie"), methods.index("login"))
        self.assertLess(methods.index("login"), methods.index("_is_rewards_logged_in"))
        browser.page.get.assert_not_called()
        browser.cleanup.assert_called_once()

    def test_manual_mode_finishes_after_automatic_login(self):
        account = {"index": 1, "username": "fixture", "password": "fixture", "cookie_key": "fixture"}
        for cookie_success in (True, False):
            with self.subTest(cookie_success=cookie_success):
                browser = Mock()
                browser.login_with_cookie.return_value = cookie_success
                browser.login.return_value = True
                browser._get_cookie_string.return_value = "updated-cookie"
                with patch.object(debug_module, "get_accounts", return_value=[account]), \
                        patch.object(debug_module, "get_cookie_from_local", return_value="cached-cookie"), \
                        patch.object(debug_module, "BingRewardsBrowser", return_value=browser), \
                        patch.object(debug_module, "wait_for_manual_login") as wait, \
                        patch.object(debug_module.time, "sleep"), \
                        patch.object(accounts, "save_cookie_to_local", return_value=True) as save:
                    debug_module.debug_account(1, manual=True)
                if cookie_success:
                    browser.login.assert_not_called()
                else:
                    browser.login.assert_called_once_with("fixture", "fixture", 1)
                wait.assert_not_called()
                save.assert_called_once_with("fixture", "updated-cookie")
                browser.cleanup.assert_called_once()

    def test_no_cookie_manual_mode_starts_with_password(self):
        account = {"index": 1, "username": "fixture", "password": "fixture", "cookie_key": "fixture"}
        browser = Mock()
        browser.login.return_value = True
        browser._get_cookie_string.return_value = "updated-cookie"
        with patch.object(debug_module, "get_accounts", return_value=[account]), \
                patch.object(debug_module, "BingRewardsBrowser", return_value=browser) as create, \
                patch.object(debug_module, "get_cookie_from_local") as read, \
                patch.object(debug_module, "wait_for_manual_login") as wait, \
                patch.object(accounts, "save_cookie_to_local", return_value=True) as save:
            debug_module.debug_account(1, use_cookie=False, manual=True)
        create.assert_called_once_with(account_key=None, headless=False)
        browser.login.assert_called_once_with("fixture", "fixture", 1)
        browser.login_with_cookie.assert_not_called()
        read.assert_not_called()
        wait.assert_not_called()
        save.assert_called_once_with("fixture", "updated-cookie")

    def test_manual_timeout_does_not_overwrite_cache(self):
        account = {"index": 1, "username": "fixture", "password": "fixture", "cookie_key": "fixture"}
        browser = Mock()
        browser.login.return_value = False
        browser._is_rewards_logged_in.return_value = False
        with patch.object(debug_module, "get_accounts", return_value=[account]), \
                patch.object(debug_module, "BingRewardsBrowser", return_value=browser), \
                patch.object(debug_module.time, "monotonic", side_effect=[0, 301]), \
                patch.object(accounts, "save_cookie_to_local") as save:
            debug_module.debug_account(1, use_cookie=False, manual=True)
        save.assert_not_called()
        browser.cleanup.assert_called_once()

    def test_manual_completion_syncs_rewards_once(self):
        browser = Mock()
        browser.page.url = "https://rewards.bing.com/about"
        browser._is_rewards_logged_in.side_effect = [False, False, True]
        with patch.object(debug_module.time, "sleep"):
            self.assertTrue(debug_module.wait_for_manual_login(browser))
        browser.page.get.assert_called_once_with(debug_module.REWARDS_SIGNIN_URL)

    def test_stay_signed_in_requires_visible_prompt(self):
        browser = AuthMixin()
        browser.page = Mock()
        browser.page.html = '<script>"Stay signed in?", "KMSI"</script>'
        browser.page.run_js.return_value = "输入你的密码"
        with patch("bing_rewards.auth.time.sleep"):
            browser._handle_stay_signed_in()
            browser.page.ele.assert_not_called()
            browser.page.run_js.return_value = "Stay signed in?"
            browser._handle_stay_signed_in()
        browser.page.ele.return_value.click.assert_called_once()


class WorkflowTests(unittest.TestCase):
    account = {"index": 1, "username": "fixture", "password": "fixture", "cookie_key": "fixture"}

    def test_task_failure_still_saves_refreshed_cookies(self):
        browser = Mock()
        browser.login_with_cookie.return_value = True
        browser._get_cookie_string.side_effect = ["initial-cookie", "updated-cookie"]
        browser.get_rewards_points.side_effect = RuntimeError("fixture task failure")
        with patch.object(main_module, "get_cookie_from_local", return_value="old-cookie"), \
                patch.object(main_module, "save_cookie_to_local") as save:
            with self.assertRaises(RuntimeError):
                main_module.process_account(browser, self.account)
        self.assertEqual([call.args for call in save.call_args_list], [("fixture", "initial-cookie"), ("fixture", "updated-cookie")])

    def test_login_failure_keeps_previous_cache(self):
        browser = Mock()
        browser.login_with_cookie.return_value = False
        browser.login.return_value = False
        with patch.object(main_module, "get_cookie_from_local", return_value="old-cookie"), \
                patch.object(main_module, "save_cookie_to_local") as save:
            self.assertIsNone(main_module.process_account(browser, self.account))
        save.assert_not_called()

    def test_account_failure_does_not_stop_other_accounts(self):
        second = dict(self.account, index=2, cookie_key="second")
        browser = Mock()
        with patch.object(main_module, "get_accounts", return_value=[self.account, second]), \
                patch.object(main_module, "BingRewardsBrowser", side_effect=[RuntimeError("busy"), browser]), \
                patch.object(main_module, "process_account", return_value={"points": 0}) as process:
            main_module.main()
        process.assert_called_once_with(browser, second)
        browser.cleanup.assert_called_once()

    def test_refreshed_token_is_saved_by_each_refresh(self):
        reader = ReadTasksMixin()
        reader.account_key = "fixture"
        response = Mock(status_code=200)
        response.json.return_value = {"access_token": "access", "refresh_token": "rotated"}
        with patch("bing_rewards.tasks_read.requests.post", return_value=response), \
                patch("bing_rewards.tasks_read.save_cookie_to_local") as save:
            self.assertEqual(reader.get_access_token("old")["refresh_token"], "rotated")
        save.assert_called_once_with("fixture_token", "rotated")

    def test_reading_uses_token_rotated_during_sign_in(self):
        browser = Mock()
        browser.login_with_cookie.return_value = True
        browser._get_cookie_string.return_value = "updated-cookie"
        browser.get_rewards_points.return_value = {"points": 0}
        browser.get_access_token.return_value = {"access_token": "access", "refresh_token": "refreshed"}
        cache = {"fixture": "old-cookie", "fixture_token": "original"}
        def sign_in(token, index):
            cache["fixture_token"] = "rotated-during-sign-in"
            return 0
        browser.complete_app_sign_in_task.side_effect = sign_in
        with patch.object(main_module, "get_cookie_from_local", side_effect=cache.get), \
                patch.object(main_module, "save_cookie_to_local", side_effect=lambda key, value: cache.update({key: value})):
            main_module.process_account(browser, self.account)
        browser.complete_read_tasks.assert_called_once_with("rotated-during-sign-in", 1)

    def test_legacy_cli_uses_package_main(self):
        path = Path(main_module.__file__).resolve().parent.parent / "bing.py"
        with patch.object(main_module, "main") as main:
            with self.assertRaises(SystemExit):
                runpy.run_path(str(path), run_name="__main__")
        main.assert_called_once()


if __name__ == "__main__":
    unittest.main()
