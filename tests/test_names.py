"""Offline checks. Run on Windows with python -m unittest discover -s tests."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import danxi
import name_dx


class Forum:
    def __init__(self):
        self.calls = []

    def get(self, site, path, **params):
        assert site == "forum"
        if path.startswith("/holes/"):
            return {"hole_id": 1, "tags": [{"name": "选课"}]}
        assert path == "/floors/search"
        self.calls.append(params["search"])
        records = {
            "张小明": [(1, "马原 张小明 zxm"), (2, "张小明的高数")],
            "zxm": [(1, "马原 张小明 zxm"), (3, "马原 ZXM老师"),
                    (4, "马原 azxma"), (5, "马原 zxm 广告"), (6, "马基 ＺＸＭ")],
        }
        return [dict(floor_id=f, hole_id=1, content=t) for f,t in records[params["search"]]]


class NameTests(unittest.TestCase):
    def test_windows_icu(self):
        if name_dx.pinyin_initials("张明") is None:
            self.skipTest("Windows ICU transliteration unavailable")
        for name, expected in [("张小明", "zxm"), ("单明", "sm"), ("曾明", "zm"), ("欧阳明", "oym")]:
            self.assertEqual(name_dx.pinyin_initials(name), expected)

    def test_boundaries(self):
        p = name_dx.Person("张小明", ["zxm"])
        self.assertEqual(p.match("张小明 (zxm)"), "full_name")
        for s in ["ZxM老师", "ＺＸＭ", "Z.X.M.", "z-x-m", "z x m"]:
            self.assertEqual(p.match(s), "initials")
        for s in ["azxm", "zxmail", "just friends"]:
            self.assertIsNone(p.match(s))

    def search(self, flags):
        forum = Forum()
        opts = danxi.parse(("tree --details --ignore-saved --ignore-saved-tags " + flags).split())
        with patch.object(danxi, "blocklist", side_effect=AssertionError("read user preferences")):
            result = danxi.search(forum, opts)
        return forum.calls, result

    def test_name_and_keywords(self):
        with patch.object(name_dx, "pinyin_initials", return_value="zxm"):
            calls, result = self.search("--name 张小明 -i 马原 -i 马基 --match any -x 广告 --tag 选课")
        self.assertEqual(calls, ["张小明", "zxm"])
        self.assertEqual([x["floor_id"] for x in result["items"]], [1, 3, 6])
        self.assertEqual(result["name_matches"], {"full_name": 1, "initials": 2})
        self.assertEqual(result["tag_lookups"], 1)

    def test_override_and_exclusion(self):
        with patch.object(name_dx, "pinyin_initials", side_effect=AssertionError("override ignored")):
            calls, result = self.search("--name 张小明 --initials ZXM --initials zxm --exclude-tag 选课")
        self.assertEqual(calls, ["张小明", "zxm"])
        self.assertEqual(result["returned"], 0)
        calls, result = self.search("--initials ZXM -i 马基")
        self.assertEqual(calls, ["zxm"])
        self.assertEqual(result["items"][0]["name_match"], "initials")

    def test_fallback(self):
        with patch.object(name_dx, "pinyin_initials", return_value=None):
            calls, result = self.search("--name 张小明")
        self.assertEqual(calls, ["张小明"])
        self.assertIn("warning", result)
        self.assertEqual(result["returned"], 2)
