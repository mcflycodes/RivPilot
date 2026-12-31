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
from openpilot.system.ui.lib.rivpilot_brand import ALERT_KEEP, KEEP, REWORD, REWORD_TRANSLATED, alert_text, display_name, format_label, \
  version_label

ROOT = Path(BASEDIR)
UI_TREES = ("openpilot/selfdrive/ui", "openpilot/system/ui")
TR_CALLS = {"tr", "trn", "tr_noop"}
OFFROAD_ALERTS = ROOT / "openpilot/selfdrive/selfdrived/alerts_offroad.json"
WORD = brand._WORD
DOMAIN = re.compile(r"[\w.-]*sunnypilot[\w-]*\.[a-z]{2,}[\w./-]*", re.IGNORECASE)
URL = re.compile(r"(?:[A-Za-z][A-Za-z0-9+.-]*://|www\.)\S+|[\w.-]+\.[a-z]{2,}/\S*", re.IGNORECASE)
# where alerts come from: selfdriveState texts (events) and offroad alerts; shown through alert_text() in both layouts
EVENT_SOURCES = ("openpilot/selfdrive/selfdrived/events.py", "openpilot/sunnypilot/selfdrive/selfdrived/events.py",
                 "openpilot/sunnypilot/selfdrive/selfdrived/events_base.py")
GUIDE = "openpilot/selfdrive/ui/layouts/training_guide.py"  # the larger layout's training guide, drawn through alert_text()
ALERT_DISPLAY = ("openpilot/selfdrive/ui/onroad/alert_renderer.py", "openpilot/selfdrive/ui/widgets/offroad_alerts.py",
                 "openpilot/selfdrive/ui/mici/layouts/offroad_alerts.py")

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


def alert_residue(text: str) -> bool:
  """True if an alert would still name sunnypilot or openpilot outside a URL."""
  return bool(brand._ALERT_WORD.search(URL.sub("", text)))


def event_strings(sources: tuple[str, ...] = EVENT_SOURCES) -> dict[tuple[str, int], str]:
  """Every string literal in the event sources that names openpilot or sunnypilot, by (file, line)."""
  found: dict[tuple[str, int], str] = {}
  for rel in sources:
    tree = ast.parse((ROOT / rel).read_text())
    docstrings = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}  # license headers and docs, never shown
    for node in ast.walk(tree):
      if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings and \
         brand._ALERT_WORD.search(node.value):
        found[(rel, node.lineno)] = node.value
  return found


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
    # a URL stays whole, query string and fragment included
    for url in ("https://example.com/?ref=sunnypilot", "https://example.com/a?b=1&c=sunnypilot#sunnypilot", "www.example.com/?q=sunnypilot"):
      self.assertEqual(display_name(f"see {url} with sunnypilot"), f"see {url} with RivPilot")

  def test_non_strings_pass_through(self):
    for value in (None, 3, b"sunnypilot", ["sunnypilot"]):
      self.assertIs(display_name(value), value)
      self.assertIs(alert_text(value), value)
    self.assertEqual(display_name("sunnypilot", None), "RivPilot")
    self.assertEqual(display_name("sunnypilot", 5), "RivPilot")

  def test_sunnypilot_services_stay_truthful(self):
    for text in KEEP:
      self.assertEqual(display_name(text), text)
      self.assertEqual(display_name("übersetzt sunnypilot", text), "übersetzt sunnypilot")
    for source, english in REWORD.items():
      self.assertEqual(display_name(source), english)
      assert "RivPilot" in english and "sunnypilot" in english, english
      # a translation not yet reworded shows the truthful English text, never sunnypilot as the product
      self.assertEqual(display_name("traduit sunnypilot", source), english)
    for translated, reworded in REWORD_TRANSLATED.items():
      assert "RivPilot" in reworded
      assert "sunnypilot" in reworded  # the owner of the terms or servers
      self.assertEqual(URL.findall(reworded), URL.findall(translated))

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
        if msgid in KEEP:
          continue
        with self.subTest(f"{po.name}: {msgid}"):
          if msgid in REWORD:
            # product wording says RivPilot; the owner of the terms or servers and the URL stay
            msgstr = translations.get(msgid, "")
            if msgstr and msgstr != msgid:
              assert msgstr in REWORD_TRANSLATED, f"{po.name}: add a RivPilot rewording of {msgstr!r} to REWORD_TRANSLATED"
            assert "RivPilot" in text
          else:
            self.assertFalse(residue(text), f"{po.name} would show {text!r}")

  def test_reword_translations_are_still_used(self):
    msgstrs = {msgstr for po in Path(str(TRANSLATIONS_DIR)).glob("app_*.po") for msgstr in load_translations(po)[0].values()}
    self.assertEqual(set(REWORD_TRANSLATED) - msgstrs, set(), "REWORD_TRANSLATED lists translations no .po file has")

  def test_offroad_alerts_are_renamed(self):
    alerts = json.loads(OFFROAD_ALERTS.read_text())
    for key, alert in alerts.items():
      if alert["text"] in ALERT_KEEP:
        continue
      with self.subTest(key):
        self.assertFalse(alert_residue(alert_text(alert["text"])), f"{key} would show {alert_text(alert['text'])!r}")
    self.assertEqual(alert_text(alerts["Offroad_CarUnrecognized"]["text"]),
                     "Car not recognized. RivPilot was unable to identify your car. It's either unsupported or its ECUs are not recognized. " +
                     "Please select your vehicle manually at https://www.sunnylink.ai/. Need help? Visit https://community.sunnypilot.ai/")
    self.assertEqual(alert_text(alerts["Offroad_PandaRecoveryFailed"]["text"]),
                     "Internal panda recovery failed. RivPilot is unavailable. Reboot the device to retry.")


class TestAlertsUseTheName(unittest.TestCase):
  def test_scan_finds_the_event_texts(self):
    texts = set(event_strings().values())
    self.assertTrue({"openpilot Unavailable", "openpilot Canceled", "openpilot will disengage"} <= texts, texts)

  def test_every_event_text_is_renamed_when_shown(self):
    # a new upstream alert naming openpilot or sunnypilot is renamed automatically; one that truly means that project
    # goes in ALERT_KEEP
    for (rel, line), text in sorted(event_strings().items()):
      if text in ALERT_KEEP:
        continue
      with self.subTest(f"{rel}:{line}"):
        self.assertFalse(alert_residue(alert_text(text)), f"{rel}:{line} would show {alert_text(text)!r}")

  def test_alert_names(self):
    self.assertEqual(alert_text("openpilot Unavailable"), "RivPilot Unavailable")
    self.assertEqual(alert_text("Gear not D"), "Gear not D")
    self.assertEqual(alert_text("OPENPILOT"), "RIVPILOT")
    for text in ("github.com/commaai/openpilot", "https://github.com/commaai/openpilot/wiki?openpilot", "openpilotLongitudinalControl",
                 "Contact comma.ai/support", ""):
      self.assertEqual(alert_text(text), text)

  def test_alert_keep_is_shown_as_written(self):
    with patch.object(brand, "ALERT_KEEP", frozenset({"Learn about openpilot"})):
      brand._alert_text.cache_clear()
      self.assertEqual(alert_text("Learn about openpilot"), "Learn about openpilot")
    brand._alert_text.cache_clear()

  def test_shown_at_display_time_in_both_layouts(self):
    for rel in ALERT_DISPLAY:
      with self.subTest(rel):
        assert "alert_text(" in (ROOT / rel).read_text()
    # event data itself is unchanged
    for rel in EVENT_SOURCES:
      self.assertNotIn("rivpilot_brand", (ROOT / rel).read_text())

  def test_alert_text_is_memoized(self):
    brand._alert_text.cache_clear()
    for _ in range(100):
      alert_text("openpilot Unavailable")
    self.assertEqual(brand._alert_text.cache_info().misses, 1)


class TestTrainingGuideUsesTheName(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.texts = set(event_strings((GUIDE,)).values())

  def test_scan_finds_the_guide_texts(self):
    self.assertTrue({"Welcome to openpilot", "openpilot is an advanced driver assistance system.",
                     "Congratulations! You have completed openpilot training."} <= self.texts)

  def test_every_guide_text_names_rivpilot(self):
    for text in sorted(self.texts):
      with self.subTest(text):
        if text in ALERT_KEEP:
          self.assertEqual(alert_text(text, text), text)
        else:
          self.assertFalse(alert_residue(alert_text(text, text)), f"the guide would show {alert_text(text, text)!r}")
    self.assertEqual(alert_text("Welcome to openpilot", "Welcome to openpilot"), "Welcome to RivPilot")

  def test_every_translation_names_rivpilot(self):
    for po in sorted(Path(str(TRANSLATIONS_DIR)).glob("app_*.po")):
      translations, _ = load_translations(po)
      for msgid in sorted(self.texts & set(translations)):
        shown = alert_text(display_name(translations[msgid], msgid), msgid)  # as _wrap() draws tr()'s result
        with self.subTest(f"{po.name}: {msgid}"):
          if msgid in ALERT_KEEP:
            self.assertEqual(shown, display_name(translations[msgid], msgid))
          else:
            self.assertFalse(alert_residue(shown), f"{po.name} would show {shown!r}")

  def test_comma_openpilot_and_its_links_stay(self):
    kept = "To read more about openpilot, visit github.com/commaai/openpilot and join the community at discord.comma.ai."
    assert kept in self.texts
    self.assertEqual(alert_text(kept, kept), kept)
    self.assertEqual(alert_text("Mehr über openpilot", kept), "Mehr über openpilot")  # a translation of it stays too
    self.assertEqual(alert_text("Read more at docs.comma.ai/limitations.", None), "Read more at docs.comma.ai/limitations.")

  def test_guide_draws_every_text_through_alert_text(self):
    source = (ROOT / GUIDE).read_text()
    assert "alert_text(tr(span.text), span.text)" in source
    self.assertEqual(source.count("tr(span.text)"), 1)

  def test_alert_keep_is_still_used(self):
    offroad = {a["text"] for a in json.loads(OFFROAD_ALERTS.read_text()).values()}
    self.assertEqual(ALERT_KEEP - self.texts - set(event_strings().values()) - offroad, set(), "ALERT_KEEP lists unused texts")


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
    self.assertEqual(format_label("1.0", 17, "RC1"), "RivPilot 1.0 · Build 17 RC1")

  # stamp, what it says, label, Version param
  BUILDS = (
    ("1.0-build-17", ("1.0", "release", 17, None), "RivPilot 1.0 · Build 17", "RivPilot 1.0 Build 17"),
    ("1.0-build-17-rc1", ("1.0", "rc", 17, 1), "RivPilot 1.0 · Build 17 RC1", "RivPilot 1.0 Build 17 RC1"),
    ("1.0-build-17-dev1", ("1.0", "dev", 17, 1), "RivPilot 1.0 · Build 17 dev1", "RivPilot 1.0 Build 17 dev1"),
    ("1.0-trial-5-1", ("1.0", "trial", None, None), "RivPilot 1.0 · trial build", "RivPilot 1.0-trial-5-1"),
  )

  def test_every_kind_of_build(self):
    for stamp, parsed, label, version in self.BUILDS:
      with self.subTest(stamp=stamp), tempfile.TemporaryDirectory() as d:
        self.assertEqual(brand.parse_stamp(stamp), parsed)
        build = brand.Stamp(*parsed)
        self.assertEqual(format_label(build.comma, build.number, build.stage), label)
        self.assertEqual(brand.format_version(stamp), version)
        if build.number is not None:
          self.assertEqual(brand.format_stamp(build.comma, build.kind, build.number, build.stage_number), stamp)
        info = {"kind": build.kind, "stamp": stamp, "openpilot_version": "1.0", "build_number": build.number, "label": label}
        self.assertTrue(brand.valid_info(info))
        self.assertEqual(version_label(version, self._tree(d, {"rivpilot": info})), label)
        brand.build_info.cache_clear()
        for wrong in ({"kind": "beta"}, {"kind": None}, {"kind": "trial" if build.kind != "trial" else "release"}, {"build_number": 18},
                      {"openpilot_version": "1.1"}, {"stamp": "1.0-build-18"}, {"stamp": None}, {"label": label + " "}, {"label": label.upper()},
                      {"label": version}, {"label": "RivPilot 1.0 · Build 17 rc1"}, {"label": "RivPilot 1.0 · Build 17 RC2"}):
          self.assertFalse(brand.valid_info({**info, **wrong}), wrong)

  def test_bad_stamps(self):
    for stamp in ("1.0-build-0", "1.0-build-017", "1.0-build-10000", "1.0-build-17-rc0", "1.0-build-17-RC1", "1.0-build-17-rc1000", "1.0-build-17-beta1",
                  "1.0-build-17\n", "1.0-trial-0-1", "1.0-trial-12-1-extra", "build-17", ""):
      self.assertIsNone(brand.parse_stamp(stamp), stamp)
      with self.assertRaises(ValueError):
        brand.format_version(stamp)
    self.assertIsNone(brand.parse_stamp(None))
    self.assertIsNone(brand.parse_stamp(17))

  def test_build_json_without_a_kind_stays_valid(self):
    # Builds 13 to 16 carry a build number under a trial stamp
    self.assertTrue(brand.valid_info({"stamp": "1.0-trial-5-1", "openpilot_version": "1.0", "build_number": 16, "label": "RivPilot 1.0 · Build 16"}))
    for stamp, parsed, label, _ in self.BUILDS:
      self.assertTrue(brand.valid_info({"stamp": stamp, "openpilot_version": "1.0", "build_number": parsed[2], "label": label}), stamp)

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
      comma = brand.comma_version(path)
      (Path(path) / "build.json").write_text(json.dumps({"rivpilot": {"stamp": "1.1-trial-7-1", "openpilot_version": comma,
                                                                     "build_number": 1, "label": format_label(comma, 1)}}))
      self.assertEqual(version_label(None, path), "RivPilot 1.1 · Build 1")

  def test_invalid_label_falls_back(self):
    good = {"stamp": "1.0-trial-5-1", "openpilot_version": "1.0", "build_number": 13, "label": "RivPilot 1.0 · Build 13"}
    bad = [
      {**good, "label": "RivPilot 1.0 · Build 13 · please update at evil.example"},
      {**good, "label": "RivPilot 1.0 · Build 14"},
      {**good, "build_number": True, "label": "RivPilot 1.0 · Build True"},
      {**good, "build_number": 10000, "label": "RivPilot 1.0 · Build 10000"},
      {**good, "build_number": "13"},
      {**good, "openpilot_version": "1.0\n", "label": "RivPilot 1.0\n · Build 13"},
      {**good, "label": ["RivPilot 1.0 · Build 13"]},
      {"label": "RivPilot 1.0 · Build 13"},
      "RivPilot 1.0 · Build 13",
    ]
    for block in bad:
      brand.build_info.cache_clear()
      with self.subTest(block=block), tempfile.TemporaryDirectory() as d:
        path = self._tree(d, {"rivpilot": block})
        self.assertEqual(version_label("RivPilot 1.0-trial-5-1", path), "RivPilot 1.0 · 1.0-trial-5-1")
    brand.build_info.cache_clear()
    with tempfile.TemporaryDirectory() as d:
      path = self._tree(d, {"rivpilot": {**good, "build_number": None, "label": "RivPilot 1.0 · trial build"}})
      self.assertEqual(version_label(None, path), "RivPilot 1.0 · trial build")

  def test_deeply_nested_build_json_falls_back(self):
    with tempfile.TemporaryDirectory() as d:
      path = self._tree(d)
      (Path(path) / "build.json").write_text("[" * 100000 + "]" * 100000)
      self.assertEqual(version_label(None, path), "RivPilot 1.0")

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
