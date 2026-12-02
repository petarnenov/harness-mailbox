import re
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / 'static'
OWN_FILES = ('index.html', 'app.js', 'theme.js', 'factory3d.js', 'governance.js', 'style.css')
NAMESPACE_IDENTIFIERS = {'http://www.w3.org/2000/svg'}
REMOTE_ADDRESS = re.compile(r'^(?:[A-Za-z][A-Za-z0-9+.-]*:)?//')
QUOTE = r'''["']'''
QUOTED = r'''(?P<quote>["'`])(?P<target>[^"'`]*)(?P=quote)'''
LOAD_PATTERNS = (
    r'\b(?:src|href|action|poster|srcset)\s*=\s*' + QUOTED,
    r'url\(\s*' + QUOTED + r'\s*\)',
    r'url\(\s*(?P<target>[^"\'`)\s]+)\s*\)',
    r'@import\s+' + QUOTED,
    r'\bfetch\(\s*' + QUOTED,
    r'\bimport\(\s*' + QUOTED,
    r'\bimport\s[^;]*?\bfrom\s+' + QUOTED,
    r'\.(?:src|href)\s*=\s*' + QUOTED,
    r'\.setAttribute\(\s*' + QUOTE + r'(?:src|href)' + QUOTE + r'\s*,\s*' + QUOTED,
    r'\.open\(\s*' + QUOTE + r'[A-Z]+' + QUOTE + r'\s*,\s*' + QUOTED,
    r'\bnew\s+(?:WebSocket|EventSource|Worker|SharedWorker|URL)\(\s*' + QUOTED,
    r'\bimportScripts\(\s*' + QUOTED,
)
STRING_LITERAL = re.compile(QUOTED)
def load_targets(text):
    """Every address a source file hands to the browser to load, as the load patterns find it."""
    return [match.group('target').strip() for pattern in LOAD_PATTERNS for match in re.finditer(pattern, text)]


def remote_literals(text):
    """String literals that name a remote address, except the namespace identifiers that load nothing."""
    literals = (match.group('target') for match in STRING_LITERAL.finditer(text))
    return [literal for literal in literals if REMOTE_ADDRESS.match(literal) and literal not in NAMESPACE_IDENTIFIERS]


class UnityBuildTests(unittest.TestCase):
    def test_the_static_tree_holds_no_vendored_library_and_the_old_scene_script(self):
        self.assertFalse((STATIC / 'vendor').exists())
        self.assertFalse((STATIC / 'factory.js').exists())

class OwnStaticFileTests(unittest.TestCase):
    def test_the_dashboard_own_static_files_name_no_remote_address(self):
        remote = {}
        for name in OWN_FILES:
            text = (STATIC / name).read_text(encoding='utf-8')
            names_remote = [target for target in load_targets(text) if REMOTE_ADDRESS.match(target)]
            if name.endswith('.js'):
                names_remote += remote_literals(text)
            if names_remote:
                remote[name] = names_remote
        self.assertEqual({}, remote)

    def test_the_load_patterns_find_the_local_loads_of_the_page_and_reject_a_remote_one(self):
        page = (STATIC / 'index.html').read_text(encoding='utf-8')
        self.assertTrue({'/theme.js', '/style.css', '/app.js'} <= set(load_targets(page)))
        samples = ('<script src="https://cdn.example.test/x.js"></script>', 'a { background: url(//cdn.example.test/x.png) }',
                   "fetch('http://example.test/api')", "script.src = 'https://cdn.example.test/x.js'", "import('//example.test/m.js')")
        for sample in samples:
            with self.subTest(sample):
                self.assertTrue(any(REMOTE_ADDRESS.match(target) for target in load_targets(sample)))
        self.assertEqual([], remote_literals("document.createElementNS('http://www.w3.org/2000/svg', 'svg')"))
        self.assertEqual(['https://example.test/'], remote_literals("const link = 'https://example.test/'"))


if __name__ == '__main__':
    unittest.main()
