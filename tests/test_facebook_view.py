"""Platforms → Facebook (static/tools/platforms/facebook.js): every call it makes is a server route, it uses only what
util.js exports, and its controls stay apart from YouTube's (data-fb-*), so a click on one never runs the other.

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


class FacebookView(unittest.TestCase):
    def test_every_call_it_makes_is_a_server_route(self):
        routes = {(m, r.path) for r in platform_routes.router.routes for m in getattr(r, "methods", ())}
        calls = [(m, p) for p, m in re.findall(r"send\(`?'?([^'`,]+)[`']?, '(\w+)'", JS)]
        calls += [("GET", p) for p in re.findall(r"api\(`(/[^`]+)`\)", JS)]
        self.assertGreaterEqual(len(calls), 5)
        for method, path in calls:
            path = "/api/platforms" + re.sub(r"\$\{[^}]+\}", "{account_pk}", path)
            self.assertIn((method, path), routes, f"{method} {path}")

    def test_it_imports_only_what_util_exports(self):
        util = (HERE / "util.js").read_text()
        have = set(re.findall(r"export (?:const|function|async function) ([\w$]+)", util))
        wanted = re.search(r"import \{([^}]*)\} from './util.js'", JS).group(1)
        for name in (n.strip() for n in wanted.split(",") if n.strip()):
            self.assertIn(name, have, name)
        page = (HERE / "platforms.js").read_text()
        for name in re.search(r"import \{([^}]*)\} from './facebook.js'", page).group(1).split(","):
            self.assertRegex(JS, rf"export (?:async )?function {name.strip()}\b")

    def test_its_controls_are_its_own(self):
        # YouTube's handlers (platforms.js, library.js) act on these; the Facebook view must not use them
        for shared in ("data-video=", "data-sync ", "data-sync>", "data-filter=", "data-view=", "data-account=", "data-act=", "up-open"):
            self.assertNotIn(shared, JS, shared)
        for kind in re.findall(r"data-side=\"([\w-]+)\"", JS):
            self.assertTrue(kind.startswith("fb-"), kind)
            self.assertIn(f"sideKind('{kind}'", JS)


if __name__ == "__main__":
    unittest.main()
