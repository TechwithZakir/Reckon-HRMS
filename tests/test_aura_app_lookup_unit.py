"""The setup AI uses the Aura app installed on the site, whatever other Aura folder can be imported (no Frappe site)."""

import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / "reckon_hrms" / "api" / "ai_setup.py"
NEW, OLD = "reckon_aura_ai", "reckon_aura_theme"


def load(test, installed, importable=(NEW, OLD), ai_on=True):
    """ai_setup.py with a stand-in site: ``installed`` apps on the site, ``importable`` Aura folders on the server."""
    frappe = types.ModuleType("frappe")
    frappe._ = lambda t: t
    frappe.whitelist = lambda **_kw: lambda fn: fn
    frappe.get_installed_apps = lambda: list(installed)
    limiter = types.ModuleType("frappe.rate_limiter")
    limiter.rate_limit = lambda **_kw: lambda fn: fn
    home = types.ModuleType("reckon_hrms.api.home")
    home._company = lambda: "Acme"
    mods = {"frappe": frappe, "frappe.rate_limiter": limiter, "reckon_hrms.api.home": home}
    for app in (NEW, OLD):
        if app not in importable:
            mods[app] = mods[f"{app}.api"] = None  # importing it raises ImportError
            continue
        pkg, api = types.ModuleType(app), types.ModuleType(f"{app}.api")
        pkg.__path__, pkg.api = [], api
        api._settings = lambda app=app: {"app": app}
        api._ai_ready = lambda settings: ai_on
        api._complete = lambda settings, system, user, **_kw: f"answer from {settings['app']}"
        mods[app], mods[f"{app}.api"] = pkg, api
    patcher = patch.dict(sys.modules, mods)
    patcher.start()
    test.addCleanup(patcher.stop)
    spec = importlib.util.spec_from_file_location("ai_setup_under_test", SOURCE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class AuraAppLookupTests(unittest.TestCase):
    def assertUses(self, mod, app):
        aura, settings = mod._ai_ready()
        self.assertEqual(aura.__name__, f"{app}.api")
        self.assertEqual(settings, {"app": app})
        self.assertEqual(mod._ai_text("system", "user"), f"answer from {app}")

    def test_a_site_with_the_new_app_uses_it_while_the_old_folder_is_still_on_the_server(self):
        self.assertUses(load(self, ["frappe", "reckon_hrms", NEW]), NEW)

    def test_a_site_with_the_new_app_works_after_the_old_folder_is_deleted(self):
        self.assertUses(load(self, ["frappe", NEW], importable=(NEW,)), NEW)

    def test_a_site_with_the_old_app_keeps_it_while_the_new_folder_is_on_the_server(self):
        self.assertUses(load(self, ["frappe", OLD, "reckon_hrms"]), OLD)

    def test_the_new_app_wins_when_a_site_has_both(self):
        self.assertUses(load(self, [OLD, NEW]), NEW)

    def test_a_site_with_neither_has_no_ai_even_when_both_folders_can_be_imported(self):
        mod = load(self, ["frappe", "reckon_hrms"])
        self.assertIsNone(mod._ai_ready())
        self.assertIsNone(mod._ai_text("system", "user"))
        self.assertIsNone(mod._ai_json("prompt", "user"))

    def test_the_installed_app_with_its_ai_off_or_its_folder_missing_gives_no_ai_and_never_the_other_app(self):
        self.assertIsNone(load(self, [NEW], ai_on=False)._ai_ready())
        self.assertIsNone(load(self, [NEW], importable=(OLD,))._ai_ready())


if __name__ == "__main__":
    unittest.main()
