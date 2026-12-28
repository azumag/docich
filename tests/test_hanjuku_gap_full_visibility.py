"""Regression contracts for Hanjuku's bounded, non-rotating news strip."""
import re
import unittest
from pathlib import Path


OVERLAY = (Path(__file__).resolve().parents[1]
           / "overlays" / "direct_broadcast_overlay.html")


class HanjukuGapFixedNewsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = OVERLAY.read_text(encoding="utf-8")
        css = cls.html.split("<style>", 1)[1].split("</style>", 1)[0]
        cls.gap_css = css

    def gap_rule(self, selector):
        match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", self.gap_css)
        self.assertIsNotNone(match, selector)
        return match.group(1)

    def test_news_has_fixed_height_and_hides_overflow(self):
        rules = [
            self.gap_rule(".hanjuku-gap-news"),
            self.gap_rule(".hanjuku-gap-decisions"),
            self.gap_rule(".hanjuku-gap-toasts"),
        ]
        self.assertIn("height: 210px;", rules[0])
        for rule in rules:
            self.assertIn("overflow: hidden", rule)
            self.assertNotIn("overflow-y: auto", rule)
            self.assertNotIn("text-overflow: ellipsis", rule)

    def test_news_does_not_scale_or_rotate_history(self):
        self.assertIn("gapDom.news.append(gapDom.decisionBox, gapDom.toastBox)", self.html)
        self.assertIn("gapDom.content.append(gapDom.news, gapDom.progress, gapDom.flow)", self.html)
        self.assertIn("while (gapDom.decisionBox.children.length > 4)", self.html)
        self.assertIn("item.textContent = fullText;", self.html)
        self.assertNotIn("fitHanjukuGap(", self.html)
        self.assertNotIn("hanjuku-gap-page-info", self.html)
        self.assertNotIn("hanjuku-gap-decision-chunk", self.html)
        self.assertNotIn("pagingStartedAt", self.html)
        self.assertNotIn("content.style.transform", self.html)

    def test_chart_remains_own_non_shrinking_region(self):
        self.assertRegex(self.gap_css, r"\.hanjuku-gap-content \{[^}]*display: grid;")
        self.assertRegex(self.gap_css, r"\.hanjuku-gap-content \{[^}]*grid-template-rows: 210px 64px minmax\(0, 1fr\);")
        self.assertRegex(self.gap_css, r"\.hanjuku-gap-content \{[^}]*overflow: hidden;")
        self.assertRegex(self.gap_css, r"\.hanjuku-gap-flow \{[^}]*flex: 1 1 auto;")
        self.assertIn("if (sig === gapDom.flowSig) return;", self.html)
        self.assertIn("overflow-wrap: anywhere;", self.gap_css)


if __name__ == "__main__":
    unittest.main()
