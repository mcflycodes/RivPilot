"""RivPilot shows the product name sunnypilot as RivPilot on every screen.

The scan covers both UIs (openpilot/selfdrive/ui and openpilot/system/ui): every string literal naming sunnypilot
must reach the screen through tr()/trn()/tr_noop(), where display_name() renames it, or be listed in RAW_KEPT with
its reason. A sunnypilot merge that adds a new on-screen literal fails here until it is renamed or listed.
"""
import ast
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpilot.common.basedir import BASEDIR
from openpilot.system.ui.lib import multilang as multilang_module
from openpilot.system.ui.lib import rivpilot_brand as brand
from openpilot.system.ui.lib.multilang import TRANSLATIONS_DIR, Multilang, load_translations
from openpilot.system.ui.lib.rivpilot_brand import KEEP, REWORD, display_name, format_label, version_label

ROOT = Path(BASEDIR)
UI_TREES = ("openpilot/selfdrive/ui", "openpilot/system/ui")
TR_CALLS = {"tr", "trn", "tr_noop"}
OFFROAD_ALERTS = ROOT / "openpilot/selfdrive/selfdrived/alerts_offroad.json"
WORD = brand._WORD
DOMAIN = re.compile(r"[\w.-]*sunnypilot[\w-]*\.[a-z]{2,}[\w./-]*", re.IGNORECASE)

# Literals that name sunnypilot but are not on-screen product names: (file, literal) -> reason.
RAW_KEPT = {
  ("openpilot/system/ui/lib/wifi_manager.py", "sunnypilot connection "):
    "NetworkManager connection id for saved networks; renaming it would orphan existing connections",
  ("openpilot/selfdrive/ui/sunnypilot/layouts/settings/steering_sub_layouts/torque_settings.py", "sunnypilot"):
    "file path component (openpilot/sunnypilot/...)",
  ("openpilot/selfdrive/ui/sunnypilot/layouts/settings/vehicle/platform_selector.py", "sunnypilot"):
    "file path component (openpilot/sunnypilot/...)",
  ("openpilot/selfdrive/ui/mici/layouts/onboarding.py", "You must accept sunnypilot's Terms of Service to use RivPilot."):
    "already RivPilot; the terms you accept are sunnypilot's (HasAcceptedTermsSP, sunnypilot.ai/terms)",
}
HELPER = "openpilot/system/ui/lib/rivpilot_brand.py"  # its KEEP and REWORD tables


def _literal(node: ast.AST) -> str | None:
  """The value of a string constant or a + concatenation of them, else None."""
  if isinstance(node, ast.Constant) and isinstance(node.value, str):
    return node.value
  if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
    left, right = _literal(node.left), _literal(node.right)
    return left + right if left is not None and right is not None else None
  return None


def _call_name(node: ast.Call) -> str:
  return node.func.id if isinstance(node.func, ast.Name) else node.func.attr if isinstance(node.func, ast.Attribute) else ""


def scan() -> tuple[dict[tuple[str, int], str], dict[tuple[str, int], str]]:
  """(translated, raw): every string naming sunnypilot in both UIs, by (file, line)."""
  translated: dict[tuple[str, int], str] = {}
  raw: dict[tuple[str, int], str] = {}
  for tree_dir in UI_TREES:
    for path in sorted((ROOT / tree_dir).rglob("*.py")):
      rel = path.relative_to(ROOT).as_posix()
      if "/tests/" in rel or rel == HELPER:
        continue
      module = ast.parse(path.read_text(), rel)
      docstrings = {id(n.body[0].value) for n in ast.walk(module)
                    if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body and
                    isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
      inside_tr: set[int] = set()
      for node in ast.walk(module):
        if isinstance(node, ast.Call) and _call_name(node) in TR_CALLS:
          for arg in node.args:
            value = _literal(arg)
            if value is not None and WORD.search(value):
              translated[(rel, arg.lineno)] = value
            inside_tr.update(id(n) for n in ast.walk(arg))
      for node in ast.walk(module):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in inside_tr and \
           id(node) not in docstrings and WORD.search(node.value):
          raw[(rel, node.lineno)] = node.value
  return translated, raw


def residue(text: str) -> bool:
  """Whether the product name sunnypilot is still shown, ignoring domains and URLs."""
  return "sunnypilot" in DOMAIN.sub("", text).lower()


class TestDisplayName(unittest.TestCase):
  def test_renames_the_standalone_word(self):
    self.assertEqual(display_name("Enable sunnypilot"), "Enable RivPilot")
    self.assertEqual(display_name("sunnypilot's settings"), "RivPilot's settings")
    self.assertEqual(display_name("Sunnypilot Unavailable"), "RivPilot Unavailable")
    self.assertEqual(display_name("SUNNYPILOT"), "RIVPILOT")
    self.assertEqual(display_name("sunnypilot-Längsregelung"), "RivPilot-Längsregelung")
    self.assertEqual(display_name("sunnypilot을 사용"), "RivPilot을 사용")
    self.assertEqual(display_name("Restart {} sunnypilot %1"), "Restart {} RivPilot %1")

  def test_leaves_urls_paths_and_identifiers(self):
    for text in ("https://community.sunnypilot.ai/", "sunnypilot.ai/terms", "../../sunnypilot/selfdrive/assets/logo.png",
                 "openpilot.sunnypilot.models", "SUNNYPILOT_UI", "sunnypilot_ui", "mailto:x@sunnypilot.ai", "github.com/sunnypilot/sunnypilot",
                 "RivPilot", "sunnylink", ""):
      self.assertEqual(display_name(text), text, text)
    self.assertEqual(display_name("Visit https://community.sunnypilot.ai/ for sunnypilot help"),
                     "Visit https://community.sunnypilot.ai/ for RivPilot help")

  def test_sunnypilot_services_stay_truthful(self):
    for text in KEEP:
      self.assertEqual(display_name(text), text)
      self.assertEqual(display_name("übersetzt sunnypilot", text), "übersetzt sunnypilot")
    for source, english in REWORD.items():
      self.assertEqual(display_name(source), english)
      assert "RivPilot" in english and "sunnypilot" in english, english
      self.assertEqual(display_name("traduit sunnypilot", source), "traduit sunnypilot")

  def test_translations_use_their_source_for_exceptions(self):
    self.assertEqual(display_name("sunnypilot aktivieren", "Enable sunnypilot"), "RivPilot aktivieren")


class TestScreensUseTheName(unittest.TestCase):
  translated: dict[tuple[str, int], str]
  raw: dict[tuple[str, int], str]

  @classmethod
  def setUpClass(cls):
    cls.translated, cls.raw = scan()

  def test_scan_finds_the_strings(self):
    # guard against a scan that silently stops matching (about 70 strings when written)
    self.assertGreater(len(self.translated), 40)

  def test_every_translated_string_is_renamed(self):
    for (rel, line), text in sorted(self.translated.items()):
      if text in KEEP or text in REWORD:
        continue
      with self.subTest(f"{rel}:{line}"):
        self.assertFalse(residue(display_name(text)), f"{rel}:{line} would show {display_name(text)!r}")

  def test_no_raw_on_screen_literal_names_sunnypilot(self):
    kept = {(rel, text) for (rel, _), text in self.raw.items() if (rel, text) in RAW_KEPT}
    unexpected = {f"{rel}:{line}": text for (rel, line), text in sorted(self.raw.items()) if (rel, text) not in RAW_KEPT}
    self.assertEqual(unexpected, {}, "show these through tr() or name RivPilot, or list them in RAW_KEPT with a reason")
    self.assertEqual(kept, set(RAW_KEPT), "RAW_KEPT lists literals that no longer exist")

  def test_exceptions_are_still_used(self):
    texts = set(self.translated.values())
    self.assertEqual(KEEP - texts, set(), "KEEP lists strings the UI no longer shows")
    self.assertEqual(set(REWORD) - texts, set(), "REWORD lists strings the UI no longer shows")

  def test_every_translation_is_renamed(self):
    for po in sorted(Path(str(TRANSLATIONS_DIR)).glob("app_*.po")):
      translations, plurals = load_translations(po)
      shown = {msgid: display_name(msgstr, msgid) for msgid, msgstr in translations.items()}
      shown |= {msgid: display_name(form, msgid) for msgid, forms in plurals.items() for form in forms}
      for msgid, text in shown.items():
        if msgid in KEEP or msgid in REWORD:
          continue
        with self.subTest(f"{po.name}: {msgid}"):
          self.assertFalse(residue(text), f"{po.name} would show {text!r}")

  def test_offroad_alerts_are_renamed(self):
    alerts = json.loads(OFFROAD_ALERTS.read_text())
    for key, alert in alerts.items():
      with self.subTest(key):
        self.assertFalse(residue(display_name(alert["text"])), key)
    assert "https://community.sunnypilot.ai/" in display_name(alerts["Offroad_CarUnrecognized"]["text"])


class TestMultilang(unittest.TestCase):
  def _multilang(self, translations=None):
    ml = Multilang.__new__(Multilang)
    ml._translations, ml._plurals, ml._shown = translations or {}, {}, {}
    ml._plural_selector = lambda n: 0 if n == 1 else 1
    return ml

  def test_tr_shows_rivpilot_in_every_language(self):
    ml = self._multilang({"Enable sunnypilot": "sunnypilot aktivieren"})
    self.assertEqual(ml.tr("Enable sunnypilot"), "RivPilot aktivieren")
    self.assertEqual(ml.tr("sunnypilot Unavailable"), "RivPilot Unavailable")
    self.assertEqual(ml.trn("{} sunnypilot", "{} sunnypilots", 1), "{} RivPilot")

  def test_tr_is_memoized(self):
    # one dict lookup per call after the first, as before: no added per-frame cost onroad
    ml = self._multilang()
    with patch.object(multilang_module, "display_name", wraps=display_name) as wrapped:
      for _ in range(100):
        ml.tr("sunnypilot Unavailable")
      self.assertEqual(wrapped.call_count, 1)

  def test_tr_cache_is_bounded(self):
    ml = self._multilang()
    for i in range(multilang_module.SHOWN_CACHE_MAX + 50):
      self.assertEqual(ml.tr(f"value {i}"), f"value {i}")
    self.assertEqual(len(ml._shown), multilang_module.SHOWN_CACHE_MAX)


class TestVersionLabel(unittest.TestCase):
  def setUp(self):
    brand.build_info.cache_clear()
    brand.comma_version.cache_clear()

  def tearDown(self):
    brand.build_info.cache_clear()
    brand.comma_version.cache_clear()

  def _tree(self, directory, build=None, comma="1.0"):
    root = Path(directory)
    (root / "openpilot/common").mkdir(parents=True)
    (root / "openpilot/common/version.h").write_text(f'#define COMMA_VERSION "{comma}"\n')
    if build is not None:
      (root / "build.json").write_text(json.dumps(build))
    return str(root)

  def test_format(self):
    self.assertEqual(format_label("1.0", 13), "RivPilot 1.0 · Build 13")
    self.assertEqual(format_label("1.1", 1), "RivPilot 1.1 · Build 1")
    self.assertEqual(format_label("1.0", None), "RivPilot 1.0 · trial build")

  def test_comma_version_comes_from_the_tree(self):
    header = (ROOT / "openpilot/common/version.h").read_text()
    self.assertEqual(brand.comma_version(), header.split('"')[1])

  def test_built_tree_uses_its_label(self):
    with tempfile.TemporaryDirectory() as d:
      path = self._tree(d, {"openpilot": {"version": "RivPilot 1.0-trial-5-1"},
                            "rivpilot": {"stamp": "1.0-trial-5-1", "openpilot_version": "1.0", "build_number": 13,
                                         "label": "RivPilot 1.0 · Build 13"}})
      self.assertEqual(version_label("RivPilot 1.0-trial-5-1", path), "RivPilot 1.0 · Build 13")
      self.assertEqual(brand.build_stamp(path), "1.0-trial-5-1")

  def test_build_numbers_restart_with_the_openpilot_version(self):
    # the label pairs the tree's openpilot version with the build number: Build 1 of 1.1 follows Build 13 of 1.0
    with tempfile.TemporaryDirectory() as d:
      path = self._tree(d, comma="1.1")
      (Path(path) / "build.json").write_text(json.dumps({"rivpilot": {"label": format_label(brand.comma_version(path), 1)}}))
      self.assertEqual(version_label(None, path), "RivPilot 1.1 · Build 1")

  def test_fallback_outside_a_built_tree(self):
    with tempfile.TemporaryDirectory() as d:
      path = self._tree(d, comma="1.2")
      self.assertEqual(version_label("2026.003.000", path), "RivPilot 1.2 · 2026.003.000")
      self.assertEqual(version_label(None, path), "RivPilot 1.2")
      self.assertEqual(brand.build_stamp(path), "")
    with tempfile.TemporaryDirectory() as d:
      (Path(d) / "build.json").write_text("not json")
      self.assertEqual(version_label("RivPilot x", d), "RivPilot x")


if __name__ == "__main__":
  unittest.main()
