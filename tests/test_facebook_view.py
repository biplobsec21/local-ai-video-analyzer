"""Platforms → Facebook (static/tools/platforms/facebook.js, and fbpost.js: posting a reel): every call they make is a
server route, they use only what the modules they import export, and their controls stay apart from YouTube's
(data-fb-*, data-fp-*), so a click on one never runs the other.

    uv run python -m unittest tests.test_facebook_view -v
"""

import os
import re
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="facebook-view-tests-"))  # never the real library

from app.platforms import routes as platform_routes

HERE = Path(__file__).resolve().parent.parent / "app" / "static" / "tools" / "platforms"
JS = (HERE / "facebook.js").read_text()
POST = (HERE / "fbpost.js").read_text()


class FacebookView(unittest.TestCase):
    def test_every_call_it_makes_is_a_server_route(self):
        routes = {(m, re.sub(r"\{\w+\}", "{}", r.path)) for r in platform_routes.router.routes for m in getattr(r, "methods", ())}
        calls = []
        for js in (JS, POST):
            calls += [(m, p) for p, m in re.findall(r"send\(`?'?([^'`,]+)[`']?, '(\w+)'", js)]
            calls += [("GET", p) for p in re.findall(r"api\(`(/[^`]+)`\)", js)]
            calls += [(m, p) for p, m in re.findall(r"api\(`(/[^`]+)`, \{ method: '(\w+)'", js)]
            calls += [("GET", p) for p in re.findall(r"api\('(/[^']+)'", js)]
        self.assertGreaterEqual(len(calls), 10)
        for method, path in calls:
            path = "/api/platforms" + re.sub(r"\$\{[^}]+\}", "{}", path.split("?")[0])
            self.assertIn((method, path), routes, f"{method} {path}")
        self.assertIn(("POST", "/api/platforms/facebook/accounts/{}/uploads"), [(m, "/api/platforms" + re.sub(r"\$\{[^}]+\}", "{}", p)) for m, p in calls])

    def test_it_imports_only_what_util_exports(self):
        util = (HERE / "util.js").read_text()
        have = set(re.findall(r"export (?:const|function|async function) ([\w$]+)", util))
        for js in (JS, POST):
            for names, mod in re.findall(r"import \{([^}]*)\} from './(\w+)\.js'", js):
                src = (HERE / f"{mod}.js").read_text()
                for name in (n.strip() for n in names.split(",") if n.strip()):
                    self.assertRegex(src, rf"export (?:const|function|async function) {re.escape(name)}(?![\w$])", f"{mod}.js: {name}")
        self.assertTrue(have)
        page = (HERE / "platforms.js").read_text()
        for name in re.search(r"import \{([^}]*)\} from './facebook.js'", page).group(1).split(","):
            self.assertRegex(JS, rf"export (?:async )?function {name.strip()}\b")

    def test_its_controls_are_its_own(self):
        # YouTube's handlers (platforms.js, library.js) act on these; the Facebook view must not use them
        for shared in ("data-video=", "data-sync ", "data-sync>", "data-filter=", "data-view=", "data-account=", "data-act=", "up-open"):
            self.assertNotIn(shared, JS, shared)
            self.assertNotIn(shared, POST, shared)
        for kind in re.findall(r"data-side=\"([\w-]+)\"", JS):
            self.assertTrue(kind.startswith("fb-"), kind)
            self.assertIn(f"sideKind('{kind}'", JS)


if __name__ == "__main__":
    unittest.main()
