"""The Settings page: it opens, sits in the sidebar, and only calls the server for things that exist.

    uv run python -m unittest discover -s tests -v
"""

import os
import re
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="settings-tests-"))  # never the real library

from fastapi.testclient import TestClient

from app import main
from app.platforms import routes as platform_routes

STATIC = Path(main.__file__).parent / "static"
JS = (STATIC / "tools" / "settings" / "settings.js").read_text()


class SettingsPage(unittest.TestCase):
    def setUp(self):
        self.api = TestClient(main.app)  # not entered: the background workers don't start

    def test_it_opens_with_its_script_and_styles(self):
        r = self.api.get("/settings")
        self.assertEqual(r.status_code, 200)
        for f in ("/static/tools/settings/settings.js", "/static/tools/settings/settings.css",
                  "/static/tools/platforms/platforms.css", "/static/shared/shell.js"):
            self.assertIn(f, r.text)
            self.assertEqual(self.api.get(f).status_code, 200, f)

    def test_it_is_in_the_sidebar_not_among_the_tools(self):
        self.assertIn("href: '/settings'", (STATIC / "shared" / "shell.js").read_text())
        self.assertNotIn("id: 'settings'", (STATIC / "tools" / "registry.js").read_text())

    def test_it_imports_only_what_the_helpers_export(self):
        util = (STATIC / "tools" / "platforms" / "util.js").read_text()
        exported = set(re.findall(r"export (?:const|async function|function) ([\w$]+)", util))
        wanted = re.search(r"import \{([^}]*)\} from '../platforms/util.js'", JS).group(1)
        for name in (n.strip() for n in wanted.split(",")):
            self.assertIn(name, exported)

    def test_every_call_it_makes_is_a_server_route(self):
        router = platform_routes.router  # the Platforms API, where every call of this page goes
        routes = {(m, r.path) for r in router.routes for m in getattr(r, "methods", ())}
        calls = [("GET", "/api/platforms")]
        calls += [(m, "/api/platforms" + p) for p, m in re.findall(r"send\(`?'?([^'`,]+)[`']?, '(\w+)'", JS)]
        calls += [("GET", "/api/platforms" + p) for p in re.findall(r"api\(`(/youtube[^`]+)`\)", JS)]
        calls = [(m, p.replace("${platform}", site)) for m, p in calls for site in (("youtube", "facebook") if "${platform}" in p else ("",))]
        self.assertGreaterEqual(len(calls), 12)
        for method, path in calls:
            path = re.sub(r"\$\{[^}]+\}", "{account_pk}", path)
            self.assertIn((method, path), routes, f"{method} {path}")

    def test_every_platform_has_a_card_and_a_mark(self):
        util = (STATIC / "tools" / "platforms" / "util.js").read_text()
        for p in ("youtube", "facebook", "instagram", "tiktok"):
            self.assertIn(f"id: '{p}'", JS)
            self.assertRegex(util, rf"\n  {p}: '")


if __name__ == "__main__":
    unittest.main()
