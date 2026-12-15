#!/usr/bin/env python3
"""Tests for docs-sync.py — run with: /usr/bin/python3 bin/test_docs_sync.py

No network and no Zammad access: the docs-site navigation is pinned as a
fixture below.  These cover the parts that silently broke when docs.prudai.com
migrated from Docsify to Astro Starlight (2026-05-24) and went unnoticed for
81 nights, plus the guards that keep a half-read navigation from pruning the
knowledge base.
"""
from __future__ import annotations

import importlib.util
import io
import os
import re
import shutil
import sys
import tempfile
import unittest

# Overridable so the break-the-test probe can point the same suite at a mutated
# copy of the script (see the "niet-vacuum" note at the bottom of this file).
MODULE_PATH = os.environ.get("DOCS_SYNC_PATH", "/root/zammad/bin/docs-sync.py")
spec = importlib.util.spec_from_file_location("docs_sync", MODULE_PATH)
ds = importlib.util.module_from_spec(spec)
sys.modules["docs_sync"] = ds
spec.loader.exec_module(ds)

# The gated report lives next to docs-sync.py and imports it by relative path,
# so a probe that mutates a copy of bin/ moves both together.
REPORT_PATH = os.path.join(os.path.dirname(os.path.abspath(MODULE_PATH)), "docs-sync-gated-report.py")


def load_report_module():
    """Import bin/docs-sync-gated-report.py fresh (it re-execs docs-sync.py)."""
    report_spec = importlib.util.spec_from_file_location("docs_sync_gated_report", REPORT_PATH)
    report = importlib.util.module_from_spec(report_spec)
    report_spec.loader.exec_module(report)
    return report

DOCS = "https://docs.prudai.com"


# Trimmed but structurally faithful copy of the rendered Starlight sidebar
# (hashed astro-* classes kept, since the parser must ignore them).
SIDEBAR_HTML = """
<nav class="sidebar" aria-label="Hoofdnavigatie"><div class="sidebar-content">
<ul class="top-level astro-3ii7xxms">
  <li><details open class="astro-3ii7xxms"><summary>
      <span class="group-label astro-3ii7xxms"><span class="large">Intro</span></span>
      <svg class="caret"><path d="m14"/></svg></summary>
    <ul class="astro-3ii7xxms">
      <li><a href="/" aria-current="page"><span>Prudai | Documentatie</span></a></li>
      <li><a href="/getting-started/"><span>Snelstart</span></a></li>
    </ul></details></li>
  <li><details open><summary>
      <span class="group-label"><span class="large">Basis</span></span></summary>
    <ul>
      <li><a href="/authentication/"><span>Inloggen &amp; productkeuze</span></a></li>
      <li><a href="/knowledge/"><span>Kennis (bronnen &amp; tools)</span></a></li>
    </ul></details></li>
</ul></div></nav>
"""

# A sidebar that offers the gated slugs in every path shape the discovery can
# produce: with and without a trailing slash, as a .md route, and behind /en/.
GATED_SIDEBAR_HTML = """
<ul class="top-level">
  <li><details open><summary><span class="group-label"><span>Basis</span></span></summary>
    <ul>
      <li><a href="/"><span>Home</span></a></li>
      <li><a href="/getting-started/"><span>Snelstart</span></a></li>
      <li><a href="/knowledge/"><span>Kennis</span></a></li>
      <li><a href="/knowledge-model"><span>Het kennismodel</span></a></li>
      <li><a href="/citations.md"><span>Bronvermelding</span></a></li>
      <li><a href="/research/index.html"><span>Onderzoek</span></a></li>
      <li><a href="/changelog/"><span>Wijzigingslog</span></a></li>
    </ul></details></li>
</ul>
"""

GATED_SIDEBAR_HTML_EN = """
<ul class="top-level">
  <li><details open><summary><span class="group-label"><span>Basics</span></span></summary>
    <ul>
      <li><a href="/en/"><span>Home</span></a></li>
      <li><a href="/en/getting-started/"><span>Quickstart</span></a></li>
      <li><a href="/en/knowledge/"><span>Knowledge</span></a></li>
      <li><a href="/en/knowledge-model"><span>The knowledge model</span></a></li>
      <li><a href="/en/citations.md"><span>Citations</span></a></li>
      <li><a href="/en/research/index.html"><span>Research</span></a></li>
      <li><a href="/en/changelog/"><span>Changelog</span></a></li>
    </ul></details></li>
</ul>
"""

MARKDOWN_WITH_FRONTMATTER = (
    '---\ntitle: "Snelstart (Prudai Platform)"\n'
    'description: "De kortste route."\nsidebar: {"hidden":false}\n---\n\n'
    "Dit is de kortste route.\n\n## 0) Kies bewust je product\n"
)


class MarkdownPathTests(unittest.TestCase):
    """Starlight routes carry a trailing slash; the home pages are special."""

    def test_dutch_routes(self):
        self.assertEqual(ds.to_markdown_path("nl", "/"), "/index.md")
        self.assertEqual(ds.to_markdown_path("nl", "/getting-started/"), "/getting-started.md")
        self.assertEqual(ds.to_markdown_path("nl", "/getting-started"), "/getting-started.md")

    def test_english_routes(self):
        self.assertEqual(ds.to_markdown_path("en", "/en/"), "/en.md")
        self.assertEqual(ds.to_markdown_path("en", "/en/getting-started/"), "/en/getting-started.md")

    def test_no_docsify_readme_paths_remain(self):
        for language, route in (("nl", "/"), ("en", "/en/")):
            self.assertNotIn("README", ds.to_markdown_path(language, route))

    def test_slug_and_page_url_identity_is_stable(self):
        """Article identity is matched via the stored Source: URL — keep it stable."""
        base = "https://docs.prudai.com"
        for language, route, slug, url in (
            ("nl", "/", "README", "https://docs.prudai.com/"),
            ("nl", "/authentication/", "authentication", "https://docs.prudai.com/authentication"),
            ("en", "/en/", "README", "https://docs.prudai.com/en/"),
            ("en", "/en/authentication/", "authentication", "https://docs.prudai.com/en/authentication"),
        ):
            self.assertEqual(ds.to_slug(language, route), slug)
            self.assertEqual(ds.to_page_url(base, language, slug), url)
            self.assertEqual(ds.infer_page_identity(url), (language, slug))


class FrontmatterTests(unittest.TestCase):
    def test_frontmatter_is_removed(self):
        out = ds.strip_frontmatter(MARKDOWN_WITH_FRONTMATTER)
        self.assertTrue(out.startswith("Dit is de kortste route."))
        for leaked in ("---", "title:", "sidebar:"):
            self.assertNotIn(leaked, out.split("\n")[0])

    def test_body_without_frontmatter_is_untouched(self):
        body = "# Titel\n\nTekst met --- streepje.\n"
        self.assertEqual(ds.strip_frontmatter(body), body)

    def test_horizontal_rule_body_is_not_eaten(self):
        self.assertIn("Slot", ds.strip_frontmatter("---\ntitle: \"x\"\n---\n\nStart\n\n---\n\nSlot\n"))


class SidebarParserTests(unittest.TestCase):
    def test_tree_titles_order_and_categories(self):
        entries = ds.parse_sidebar_nav("https://docs.prudai.com/", SIDEBAR_HTML)
        categories, pages, gated = ds.build_sidebar("nl", "https://docs.prudai.com", entries)
        self.assertEqual(gated, set())
        self.assertEqual([c.title for c in categories.values()], ["Intro", "Basis"])
        self.assertEqual([p.title for p in pages],
                         ["Prudai | Documentatie", "Snelstart",
                          "Inloggen & productkeuze", "Kennis (bronnen & tools)"])
        self.assertEqual([p.slug for p in pages],
                         ["README", "getting-started", "authentication", "knowledge"])
        self.assertEqual([p.category_path for p in pages],
                         [("Intro",), ("Intro",), ("Basis",), ("Basis",)])
        self.assertEqual([p.order for p in pages], [0, 1, 0, 1])

    def test_entities_in_labels_are_decoded(self):
        entries = ds.parse_sidebar_nav("https://docs.prudai.com/", SIDEBAR_HTML)
        titles = [title for kind, _, _, title in entries if kind == "link"]
        self.assertIn("Inloggen & productkeuze", titles)
        self.assertNotIn("Inloggen &amp; productkeuze", titles)

    def test_page_without_navigation_raises_readable_error(self):
        """A 200 that is no longer a Starlight page must fail loudly, not silently."""
        with self.assertRaises(ds.DocsIndexError) as caught:
            ds.parse_sidebar_nav("https://docs.prudai.com/", "<html><body><h1>Docs</h1></body></html>")
        message = str(caught.exception)
        self.assertIn("geen leesbare index", message)
        self.assertIn("https://docs.prudai.com/", message)

    def test_renamed_top_level_class_fails_safe(self):
        with self.assertRaises(ds.DocsIndexError):
            ds.parse_sidebar_nav("https://docs.prudai.com/",
                                 SIDEBAR_HTML.replace("top-level", "sl-nav-root"))


class DeletionGuardTests(unittest.TestCase):
    """A half-read navigation looks like 'those pages were deleted' — refuse it."""

    def test_small_cleanup_is_allowed(self):
        ds.guard_deletions("artikelen", 1, ["oude-pagina"], 26)  # must not raise

    def test_bulk_deletion_is_refused_with_readable_error(self):
        doomed = [f"pagina-{n}" for n in range(12)]
        with self.assertRaises(ds.DocsIndexError) as caught:
            ds.guard_deletions("artikelen", 1, doomed, 26)
        message = str(caught.exception)
        self.assertIn("Er is niets verwijderd", message)
        self.assertIn("DOCS_SYNC_ALLOW_DELETE", message)

    def test_override_allows_bulk_deletion(self):
        import os
        os.environ[ds.DELETE_OVERRIDE_ENV] = "1"
        try:
            ds.guard_deletions("artikelen", 1, [f"p{n}" for n in range(12)], 26)
        finally:
            del os.environ[ds.DELETE_OVERRIDE_ENV]

    def test_allowance_scales_with_kb_size(self):
        self.assertEqual(ds.deletion_allowance(0), 2)
        self.assertEqual(ds.deletion_allowance(26), 2)
        self.assertEqual(ds.deletion_allowance(200), 20)


class BodyCompareTests(unittest.TestCase):
    """Zammad rewrites stored HTML; unchanged articles must not be re-written."""

    def test_autolinked_bare_url_compares_equal(self):
        stored = '<p>zie <a href="https://app.prudai.com" rel="nofollow">https://app.prudai.com</a></p>'
        generated = "<p>zie https://app.prudai.com</p>"
        self.assertEqual(ds.normalize_body_for_compare(stored),
                         ds.normalize_body_for_compare(generated))

    def test_entity_escaping_compares_equal(self):
        self.assertEqual(ds.normalize_body_for_compare('<p>Taken (voorheen "kanban")</p>'),
                         ds.normalize_body_for_compare("<p>Taken (voorheen &quot;kanban&quot;)</p>"))

    def test_real_content_change_is_still_detected(self):
        self.assertNotEqual(ds.normalize_body_for_compare("<p>Ja, dit kan.</p>"),
                            ds.normalize_body_for_compare("<p>Nee, dit kan niet.</p>"))

    def test_changed_link_label_is_still_detected(self):
        self.assertNotEqual(
            ds.normalize_body_for_compare('<p><a href="https://a.example">Handleiding</a></p>'),
            ds.normalize_body_for_compare('<p><a href="https://a.example">Snelstart</a></p>'))

    def test_autolink_filling_a_whole_code_span_compares_equal(self):
        stored = ('<p><code><a href="https://app.prudai.com" rel="nofollow noreferrer noopener" '
                  'target="_blank">https://app.prudai.com</a></code></p>')
        self.assertEqual(ds.normalize_body_for_compare(stored),
                         ds.normalize_body_for_compare("<p><code>https://app.prudai.com</code></p>"))

    def test_partial_autolink_inside_code_compares_equal(self):
        """Zammad's autolinker stops at the first '<', so a URL with a placeholder
        comes back as an anchor covering only *part* of the code span -- and the
        text between two such spans used to be swallowed whole by a non-greedy
        <code>...</a></code> match, which re-PATCHed admin-sso-sharepoint on every
        single run.  Two code spans in one body is what reproduces it."""
        stored = (
            '<p><code><a href="https://login.prudai.com/realms/" rel="nofollow">'
            "https://login.prudai.com/realms/</a>&lt;realm&gt;/broker</code>"
            " Vervang <code>&lt;realm&gt;</code> door je realm. Open"
            ' <code><a href="https://app.prudai.com" rel="nofollow" target="_blank">'
            "https://app.prudai.com</a></code> daarna.</p>"
        )
        generated = (
            "<p><code>https://login.prudai.com/realms/&lt;realm&gt;/broker</code>"
            " Vervang <code>&lt;realm&gt;</code> door je realm. Open"
            " <code>https://app.prudai.com</code> daarna.</p>"
        )
        self.assertEqual(ds.normalize_body_for_compare(stored),
                         ds.normalize_body_for_compare(generated))
        # and the prose between the two code spans must survive intact
        self.assertIn("door je realm", ds.normalize_body_for_compare(stored))

    def test_autolink_that_rewrites_the_url_inside_code_compares_equal(self):
        """The collapse-self-links rule only fires when href == link text.  Zammad's
        autolinker also *rewrites* hrefs (it prefixes a scheme, strips a trailing
        '.', forces rel/target), and then href != text and the article would be
        re-PATCHed forever.  Inside <code> we never emit anchors at all, so every
        anchor tag in a code span is dropped before comparing."""
        stored = '<p><code><a href="http://www.example.com" rel="nofollow">www.example.com</a></code></p>'
        self.assertEqual(ds.normalize_body_for_compare(stored),
                         ds.normalize_body_for_compare("<p><code>www.example.com</code></p>"))

    def test_table_alignment_survives_zammads_style_rewrite(self):
        """Zammad's clear_style re-serialises text-align:left as 'text-align:left;'
        (verified live against zammad 7.0.0's HtmlSanitizer).  Without normalising
        style attributes that article differs every night and is re-written
        forever -- the exact churn class this run already fixed once."""
        generated = ds.markdown_to_html(DOCS, "| A | B |\n| :--- | ---: |\n| 1 | 2 |\n")
        sanitized = generated.replace("text-align:left;", "text-align:left ;").replace(
            "text-align:right;", "text-align: right"
        )
        self.assertEqual(ds.normalize_body_for_compare(sanitized),
                         ds.normalize_body_for_compare(generated))

    def test_a_different_alignment_is_still_detected(self):
        left = ds.markdown_to_html(DOCS, "| A |\n| :--- |\n| 1 |\n")
        right = ds.markdown_to_html(DOCS, "| A |\n| ---: |\n| 1 |\n")
        self.assertNotEqual(ds.normalize_body_for_compare(left),
                            ds.normalize_body_for_compare(right))

    def test_changed_code_content_is_still_detected(self):
        """Stripping anchors inside <code> must not blind the comparison."""
        self.assertNotEqual(
            ds.normalize_body_for_compare("<p><code>https://app.prudai.com</code></p>"),
            ds.normalize_body_for_compare("<p><code>https://leo.prudai.com</code></p>"))


class TableTests(unittest.TestCase):
    """20 of 48 live pages rendered their tables as a row of vertical bars."""

    TABLE_MD = (
        "| Keuze | Wanneer |\n"
        "| --- | --- |\n"
        "| **LEO** | brede juridische bronnen |\n"
        "| **VERA** | omgevingsrecht |\n"
    )

    def test_table_becomes_a_real_table(self):
        out = ds.markdown_to_html(DOCS, self.TABLE_MD)
        self.assertIn("<table", out)
        self.assertIn("<thead><tr><th>Keuze</th><th>Wanneer</th></tr></thead>", out)
        self.assertIn("<td><strong>LEO</strong></td><td>brede juridische bronnen</td>", out)
        self.assertEqual(out.count("<tr>"), 3)

    def test_no_pipe_soup_survives(self):
        """The regression itself: no rendered text node may still contain a pipe."""
        out = ds.markdown_to_html(DOCS, self.TABLE_MD)
        self.assertNotRegex(out, r"<(p|li)>[^<]*\|")
        self.assertNotIn("| --- |", out)

    def test_alignment_row_is_consumed_and_applied(self):
        out = ds.markdown_to_html(DOCS, "| A | B | C |\n| :--- | :---: | ---: |\n| 1 | 2 | 3 |\n")
        # Trailing semicolon matches how Zammad re-serialises the declaration.
        self.assertIn('<th style="text-align:left;">A</th>', out)
        self.assertIn('<th style="text-align:center;">B</th>', out)
        self.assertIn('<th style="text-align:right;">C</th>', out)
        # The delimiter row must never surface as a data row.
        self.assertNotIn("---", out)

    def test_short_alignment_markers_are_recognised(self):
        out = ds.markdown_to_html(DOCS, "| A | B |\n|:-:|-:|\n| 1 | 2 |\n")
        self.assertIn('<th style="text-align:center;">A</th>', out)
        self.assertIn('<th style="text-align:right;">B</th>', out)
        self.assertNotRegex(out, r"<(p|li)>[^<]*\|")

    def test_a_row_of_single_dashes_is_not_a_delimiter(self):
        """'| - | - |' is a data row, not an alignment row."""
        self.assertFalse(ds.is_table_delimiter("| - | - |"))

    def test_table_carries_the_only_class_zammad_keeps(self):
        """Zammad's KB sanitizer allows exactly js-signatureMarker/yahoo_quoted/
        zammad-table; without it the table renders borderless in the portal."""
        self.assertIn('<table class="zammad-table">', ds.markdown_to_html(DOCS, self.TABLE_MD))

    def test_bare_dashes_are_a_rule_not_a_table(self):
        out = ds.markdown_to_html(DOCS, "Tekst\n\n---\n\nMeer tekst\n")
        self.assertIn("<hr>", out)
        self.assertNotIn("<table", out)

    def test_escaped_pipe_stays_inside_its_cell(self):
        out = ds.markdown_to_html(DOCS, "| A | B |\n| --- | --- |\n| x \\| y | z |\n")
        self.assertIn("<td>x | y</td><td>z</td>", out)


class ImageTests(unittest.TestCase):
    """22 of 48 live pages showed a loose '!' where a screenshot belongs."""

    IMAGE_MD = "![De afgeronde onboarding-tour](/assets/screenshots/leo/tour_completed.png)\n"

    def test_no_stray_exclamation_mark(self):
        out = ds.markdown_to_html(DOCS, self.IMAGE_MD)
        self.assertNotIn("!", out)
        self.assertNotIn("![", out)

    def test_relative_path_becomes_an_absolute_docs_url(self):
        out = ds.markdown_to_html(DOCS, self.IMAGE_MD)
        self.assertIn('href="https://docs.prudai.com/assets/screenshots/leo/tour_completed.png"', out)
        self.assertNotIn('href="/assets/', out)

    def test_alt_text_is_kept_as_the_label(self):
        self.assertIn(">De afgeronde onboarding-tour</a>", ds.markdown_to_html(DOCS, self.IMAGE_MD))

    def test_never_emits_a_hotlinked_img_tag(self):
        """Zammad's sanitizer DELETES any element whose src starts with http/ftp/
        '//' (scrubber/wipe.rb#remove_unsafe_src), so an <img src="https://..">
        would vanish along with its alt text.  Emitting one is the bug."""
        out = ds.markdown_to_html(DOCS, self.IMAGE_MD)
        self.assertNotRegex(out, r'<img[^>]+src="(https?:|//|ftp)')

    def test_image_inside_a_sentence_and_a_list_item(self):
        out = ds.markdown_to_html(DOCS, "- zie ![alt tekst](/a/b.png) hierboven\n")
        self.assertIn("<li>zie <a href=", out)
        self.assertIn(">alt tekst</a> hierboven</li>", out)
        self.assertNotIn("!", out)

    def test_plain_link_is_not_mistaken_for_an_image(self):
        out = ds.markdown_to_html(DOCS, "[Snelstart](/getting-started)\n")
        self.assertIn(">Snelstart</a>", out)
        self.assertNotIn("<img", out)


class BlockquoteTests(unittest.TestCase):
    """12 of 48 live pages leaked the '>' marker as literal text."""

    def test_quote_becomes_a_blockquote(self):
        out = ds.markdown_to_html(DOCS, "> **Binnenkort**: Excel en Outlook.\n")
        self.assertIn("<blockquote>", out)
        self.assertIn("<strong>Binnenkort</strong>", out)

    def test_marker_does_not_leak_as_text(self):
        out = ds.markdown_to_html(DOCS, "> Let op: dit geldt alleen binnen LEO.\n")
        self.assertNotRegex(out, r"<(p|li)>\s*&gt;")
        self.assertNotIn("&gt; Let op", out)

    def test_multiline_quote_is_one_block(self):
        out = ds.markdown_to_html(DOCS, "> regel een\n> regel twee\n")
        self.assertEqual(out.count("<blockquote>"), 1)
        self.assertIn("regel een regel twee", out)

    def test_heading_after_quote_is_not_swallowed(self):
        out = ds.markdown_to_html(DOCS, "> citaat\n## Kop\n")
        self.assertIn("<h2>Kop</h2>", out)
        self.assertNotIn("<h2>", out.split("</blockquote>")[0])

    def test_list_inside_quote_is_rendered(self):
        out = ds.markdown_to_html(DOCS, "> - een\n> - twee\n")
        self.assertIn("<blockquote><ul><li>een</li><li>twee</li></ul></blockquote>", out)


class NestedListTests(unittest.TestCase):
    """The old renderer ignored indentation, so a sub-list closed its parent
    <ol> and the next top-level step restarted numbering at 1."""

    NESTED_MD = (
        "1. Open de webapp-URL.\n"
        "2. Kies je inlogmethode:\n"
        "   - Microsoft / Entra ID;\n"
        "   - e-mail + wachtwoord.\n"
        "3. Rond het SSO-proces af.\n"
    )

    def test_sub_list_nests_inside_its_parent_item(self):
        out = ds.markdown_to_html(DOCS, self.NESTED_MD)
        self.assertIn("<li>Kies je inlogmethode:<ul>", out)
        self.assertIn("</ul></li>", out)

    def test_ordered_numbering_is_not_restarted(self):
        """One <ol> for the three steps -- two would renumber step 3 as '1'."""
        out = ds.markdown_to_html(DOCS, self.NESTED_MD)
        self.assertEqual(out.count("<ol>"), 1)
        self.assertEqual(out.count("</ol>"), 1)

    def test_tags_are_balanced(self):
        out = ds.markdown_to_html(DOCS, self.NESTED_MD)
        for tag in ("ol", "ul", "li"):
            self.assertEqual(out.count(f"<{tag}>"), out.count(f"</{tag}>"), tag)

    def test_lazy_continuation_stays_in_the_same_item(self):
        """The docs put an italic metadata line under each source entry."""
        out = ds.markdown_to_html(DOCS, "- **Wetten.nl** — wettenbank\n  *wetgeving · NL*\n- **EUR-Lex**\n")
        self.assertEqual(out.count("<ul>"), 1)
        self.assertIn("<em>wetgeving · NL</em></li>", out)
        self.assertNotIn("<p>", out)

    def test_separate_top_level_lists_still_switch_type(self):
        out = ds.markdown_to_html(DOCS, "- een\n- twee\n\n1. drie\n")
        self.assertIn("<ul><li>een</li><li>twee</li></ul>", out)
        self.assertIn("<ol><li>drie</li></ol>", out)


class CodeBlockTests(unittest.TestCase):
    def test_fenced_block_is_preserved_verbatim(self):
        out = ds.markdown_to_html(DOCS, "```bash\ncurl -s https://api.example.com\n```\n")
        self.assertIn("<pre><code>curl -s https://api.example.com</code></pre>", out)

    def test_markdown_inside_a_code_block_is_not_rendered(self):
        out = ds.markdown_to_html(DOCS, "```\n| a | b |\n| --- | --- |\n- **niet vet**\n```\n")
        self.assertNotIn("<table", out)
        self.assertNotIn("<strong>", out)
        self.assertNotIn("<li>", out)
        self.assertIn("| a | b |", out)

    def test_html_in_a_code_block_is_escaped(self):
        out = ds.markdown_to_html(DOCS, "```\n<script>alert(1)</script>\n```\n")
        self.assertIn("&lt;script&gt;", out)
        self.assertNotIn("<script>", out)

    def test_inline_code_is_escaped_and_wrapped(self):
        self.assertIn("<code>&lt;realm&gt;</code>", ds.markdown_to_html(DOCS, "Vervang `<realm>` hier.\n"))


class SanitizerContractTests(unittest.TestCase):
    """Everything emitted must survive Zammad's KB allowlist unchanged."""

    SAMPLE = (
        "# Kop\n\nTekst met **vet**, *cursief* en `code`.\n\n"
        "> Een citaat\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n\n"
        "- een\n  - genest\n\n![alt](/a/b.png)\n\n---\n\n```\ncode\n```\n"
    )
    # Tags Zammad keeps for KB answers; <span> is deliberately absent because
    # RemoveLineBreaks unwraps every span in KB content.
    ALLOWED = {
        "h1", "h2", "h3", "h4", "h5", "h6", "p", "a", "strong", "em", "code", "pre",
        "blockquote", "table", "thead", "tbody", "tr", "th", "td", "ul", "ol", "li", "hr", "br",
    }

    def test_only_allowlisted_tags_are_emitted(self):
        out = ds.markdown_to_html(DOCS, self.SAMPLE)
        emitted = set(re.findall(r"</?([a-z0-9]+)", out))
        self.assertEqual(emitted - self.ALLOWED, set(), f"niet-toegestane tags: {emitted - self.ALLOWED}")

    def test_no_span_or_div_or_id_or_foreign_class(self):
        out = ds.markdown_to_html(DOCS, self.SAMPLE)
        for forbidden in ("<span", "<div", " id=", "<img"):
            self.assertNotIn(forbidden, out)
        for klass in re.findall(r'class="([^"]+)"', out):
            self.assertEqual(klass, "zammad-table")


class _Response:
    def __init__(self, status=200, text="", headers=None):
        self.status_code = status
        self.text = text
        self.headers = headers if headers is not None else {"Content-Type": "text/markdown"}


class _StubSession:
    """Stands in for requests.Session inside fetch_docs_tree."""

    def __init__(self, router):
        self.headers = {}
        self._router = router
        self.requested = []

    def get(self, url, timeout=None, allow_redirects=True, headers=None):
        self.requested.append(url)
        return self._router(url)


class _RecordingClient:
    """Stands in for ZammadClient; records calls instead of making them."""

    def __init__(self):
        self.calls = []

    def request(self, method, path, **kwargs):
        self.calls.append((method, path))
        return {}

    def deletes(self):
        return [path for method, path in self.calls if method == "DELETE"]


def _answer(answer_id, slug, language="nl", managed=True):
    return ds.AnswerState(
        id=answer_id, title=f"Titel {slug}", category_id=1, translation_id=answer_id,
        content_id=answer_id, body="", tags=[], published=True, slug=slug,
        language=language, source_url=None, managed=managed,
    )


class BearerSkipTests(unittest.TestCase):
    """A configured-but-rejected bearer must skip the page, not kill the run.

    These assert behaviour.  An earlier version grepped the source for the line
    that implements the rule, which passed happily when the rule was removed.
    """

    def setUp(self):
        for key in ("DOCS_KC_BOT_CLIENT_ID", "DOCS_KC_BOT_CLIENT_SECRET", "DOCS_KC_ISSUER"):
            os.environ.pop(key, None)
        self._session = ds.requests.Session
        self._post = ds.requests.post
        # These tests are about the RUNTIME gate (a 401/302/HTML-200 answer on a
        # page the sync did try to read), not about the gated-pages list.  Pin
        # that list to a slug this fixture does not contain, so 'knowledge' here
        # keeps exercising the runtime path even though the real
        # gated-pages.json lists it (GatedPagesTests covers that separately).
        self._tmp = tempfile.mkdtemp()
        list_path = os.path.join(self._tmp, "gated-pages.json")
        with open(list_path, "w", encoding="utf-8") as handle:
            handle.write('{"slugs": ["niet-in-deze-fixture"]}')
        os.environ[ds.GATED_PAGES_FILE_ENV] = list_path

    def tearDown(self):
        ds.requests.Session = self._session
        ds.requests.post = self._post
        for key in ("DOCS_KC_BOT_CLIENT_ID", "DOCS_KC_BOT_CLIENT_SECRET", "DOCS_KC_ISSUER"):
            os.environ.pop(key, None)
        os.environ.pop(ds.GATED_PAGES_FILE_ENV, None)
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_no_credentials_means_no_bearer(self):
        self.assertIsNone(ds.maybe_docs_bearer())

    def test_unreachable_keycloak_degrades_to_none(self):
        """WITH credentials configured: minting must fail soft, not abort the run."""
        os.environ["DOCS_KC_BOT_CLIENT_ID"] = "prudai-docs-bot"
        os.environ["DOCS_KC_BOT_CLIENT_SECRET"] = "geheim"

        def explode(*args, **kwargs):
            raise ds.requests.RequestException("keycloak onbereikbaar")

        ds.requests.post = explode
        self.assertIsNone(ds.maybe_docs_bearer())

    def test_token_response_without_access_token_degrades_to_none(self):
        os.environ["DOCS_KC_BOT_CLIENT_ID"] = "prudai-docs-bot"
        os.environ["DOCS_KC_BOT_CLIENT_SECRET"] = "geheim"

        class _TokenResponse:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                return {"error": "invalid_client"}

        ds.requests.post = lambda *a, **k: _TokenResponse()
        self.assertIsNone(ds.maybe_docs_bearer())

    def _gated_tree(self):
        def router(url):
            if url.endswith("/"):
                return _Response(200, SIDEBAR_HTML, {"Content-Type": "text/html"})
            if url.endswith("/knowledge.md"):
                return _Response(401, "", {"Content-Type": "text/html"})
            return _Response(200, "# Kop\n\nTekst.\n")

        session = _StubSession(router)
        ds.requests.Session = lambda: session
        return ds.fetch_docs_tree("https://docs.prudai.com", "nl")

    def test_a_401_page_is_skipped_and_the_run_continues(self):
        categories, pages, markdown, skipped = self._gated_tree()
        # The skip set is seeded from the gated-page list (pinned here to a slug
        # this fixture does not contain), so assert the runtime-skipped page was
        # *added* to it rather than that it is the only member.
        self.assertIn("knowledge", skipped)
        self.assertNotIn("knowledge", {page.slug for page in pages})
        self.assertNotIn("knowledge", markdown)
        # the other three pages still came through
        self.assertEqual({page.slug for page in pages},
                         {"README", "getting-started", "authentication"})

    def test_a_skipped_page_is_never_pruned(self):
        """The invariant that matters: unreadable != removed from the docs.

        Deliberately does NOT put the skipped slug into desired_slugs -- if the
        test builds the keep-set itself it passes even when the production code
        stops building it, which is exactly how this test was vacuous before.
        Here the skipped-set is the only thing standing between the article and
        a DELETE.
        """
        _, pages, _, skipped = self._gated_tree()
        readable_only = {page.slug for page in pages}
        self.assertNotIn("knowledge", readable_only)

        client = _RecordingClient()
        ds.delete_stale_answers(client, 1, "nl", readable_only, {7: _answer(7, "knowledge")}, skipped)
        self.assertEqual(client.deletes(), [], "een onleesbare pagina mag niet verwijderd worden")

    def test_a_genuinely_removed_page_is_still_pruned(self):
        """Counterpart, so the test above cannot pass by never deleting anything."""
        client = _RecordingClient()
        ds.delete_stale_answers(client, 1, "nl", {"README"}, {7: _answer(7, "weg-uit-de-docs")}, set())
        self.assertEqual(client.deletes(), ["/api/v1/knowledge_bases/1/answers/7"])

    def test_a_redirected_page_is_skipped_not_followed(self):
        def router(url):
            if url.endswith("/"):
                return _Response(200, SIDEBAR_HTML, {"Content-Type": "text/html"})
            if url.endswith("/knowledge.md"):
                return _Response(302, "", {"Location": "https://login.prudai.com/"})
            return _Response(200, "# Kop\n\nTekst.\n")

        ds.requests.Session = lambda: _StubSession(router)
        _, pages, _, skipped = ds.fetch_docs_tree("https://docs.prudai.com", "nl")
        self.assertIn("knowledge", skipped)
        self.assertNotIn("knowledge", {page.slug for page in pages})

    def test_an_html_login_page_served_as_200_is_refused(self):
        """A gate that answers 200 with HTML must not be published as an article."""
        def router(url):
            if url.endswith("/"):
                return _Response(200, SIDEBAR_HTML, {"Content-Type": "text/html"})
            if url.endswith("/knowledge.md"):
                return _Response(200, "<html><body>Log in</body></html>", {"Content-Type": "text/html"})
            return _Response(200, "# Kop\n\nTekst.\n")

        ds.requests.Session = lambda: _StubSession(router)
        with self.assertRaises(ds.DocsIndexError) as caught:
            ds.fetch_docs_tree("https://docs.prudai.com", "nl")
        self.assertIn("in plaats van markdown", str(caught.exception))


class GatedPagesTests(unittest.TestCase):
    """The docs SSO gate must be honoured by the sync, from one source of truth.

    The Zammad knowledge base is anonymously readable, so a gated docs page that
    reaches it undoes the gate entirely (measured 2026-09-09: the knowledge-model
    article answered HTTP 200 to an anonymous request).
    """

    REAL_LIST = "/root/marketing/docs/gated-pages.json"

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._session = ds.requests.Session
        os.environ.pop(ds.GATED_PAGES_FILE_ENV, None)

    def tearDown(self):
        ds.requests.Session = self._session
        os.environ.pop(ds.GATED_PAGES_FILE_ENV, None)
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _write_list(self, content: str) -> str:
        path = os.path.join(self._tmp, "gated-pages.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.environ[ds.GATED_PAGES_FILE_ENV] = path
        return path

    # --- the list itself -------------------------------------------------

    def test_default_path_points_at_the_docs_repo(self):
        """One source of truth: the file the docs site itself is built from."""
        self.assertEqual(ds.DEFAULT_GATED_PAGES_FILE, self.REAL_LIST)

    def test_reads_the_real_list_from_the_docs_repo(self):
        if not os.path.exists(self.REAL_LIST):
            self.skipTest("docs-repo niet aanwezig op deze host")
        slugs = ds.load_gated_slugs()
        self.assertIn("knowledge-model", slugs)
        self.assertIn("changelog", slugs)

    def test_missing_list_fails_closed(self):
        os.environ[ds.GATED_PAGES_FILE_ENV] = os.path.join(self._tmp, "bestaat-niet.json")
        with self.assertRaises(ds.GatedPagesError) as caught:
            ds.load_gated_slugs()
        self.assertIn("ontbreekt", str(caught.exception))

    def test_unreadable_json_fails_closed(self):
        self._write_list("{ dit is geen json")
        with self.assertRaises(ds.GatedPagesError):
            ds.load_gated_slugs()

    def test_empty_list_fails_closed(self):
        """Empty must mean 'broken file', never 'nothing is secret'."""
        self._write_list('{"slugs": []}')
        with self.assertRaises(ds.GatedPagesError) as caught:
            ds.load_gated_slugs()
        self.assertIn("lege lijst", str(caught.exception))

    def test_wrong_shape_fails_closed(self):
        self._write_list('{"pages": ["knowledge"]}')
        with self.assertRaises(ds.GatedPagesError):
            ds.load_gated_slugs()

    def test_fetch_docs_tree_aborts_when_the_list_is_unreadable(self):
        """Fail-closed reaches all the way up: no crawl, no publish."""
        os.environ[ds.GATED_PAGES_FILE_ENV] = os.path.join(self._tmp, "weg.json")
        session = _StubSession(lambda url: _Response(200, GATED_SIDEBAR_HTML, {"Content-Type": "text/html"}))
        ds.requests.Session = lambda: session
        with self.assertRaises(ds.GatedPagesError):
            ds.fetch_docs_tree("https://docs.prudai.com", "nl")
        self.assertEqual(session.requested, [], "er mag niets zijn opgehaald")

    # --- path shapes -----------------------------------------------------

    def test_every_path_shape_reduces_to_the_base_slug(self):
        for route in ("/knowledge", "/knowledge/", "/knowledge.md", "/knowledge/index.html",
                      "/en/knowledge", "/en/knowledge/", "/en/knowledge.md",
                      "/en/knowledge/index.html", "/knowledge/?x=1", "/knowledge#kop"):
            self.assertEqual(ds.route_base_slug(route), "knowledge", route)

    def test_a_public_page_is_not_reduced_to_a_gated_slug(self):
        for route in ("/getting-started/", "/en/getting-started/", "/knowledge-base/"):
            self.assertNotIn(ds.route_base_slug(route), {"knowledge", "research"})

    # --- discovery -------------------------------------------------------

    def _tree(self, language):
        self._write_list('{"slugs": ["knowledge-model", "knowledge", "citations", "research", "changelog"]}')
        sidebar = GATED_SIDEBAR_HTML_EN if language == "en" else GATED_SIDEBAR_HTML

        def router(url):
            if url.endswith("/") or url.endswith("/en"):
                return _Response(200, sidebar, {"Content-Type": "text/html"})
            return _Response(200, "# Kop\n\nTekst.\n")

        session = _StubSession(router)
        ds.requests.Session = lambda: session
        return session, ds.fetch_docs_tree("https://docs.prudai.com", language)

    def test_gated_slugs_are_skipped_in_dutch(self):
        session, (_, pages, markdown, skipped) = self._tree("nl")
        self.assertEqual({page.slug for page in pages}, {"README", "getting-started"})
        for slug in ("knowledge", "knowledge-model", "citations", "research", "changelog"):
            self.assertNotIn(slug, markdown, f"{slug} mag niet opgehaald zijn")
            self.assertIn(slug, skipped)

    def test_gated_slugs_are_skipped_in_english(self):
        session, (_, pages, markdown, skipped) = self._tree("en")
        self.assertEqual({page.slug for page in pages}, {"README", "getting-started"})
        for slug in ("knowledge", "knowledge-model", "citations", "research", "changelog"):
            self.assertNotIn(slug, markdown)
            self.assertIn(slug, skipped)

    def test_gated_pages_are_never_fetched(self):
        """Skipping at write time would still mint a bearer and pull the content."""
        session, _ = self._tree("nl")
        for url in session.requested:
            for slug in ("knowledge", "knowledge-model", "citations", "research", "changelog"):
                self.assertNotIn(f"/{slug}.md", url, f"{url} had niet opgehaald mogen worden")

    def test_a_public_page_is_still_published(self):
        """Counterpart: the skip must not swallow the rest of the docs."""
        _, (_, pages, markdown, _) = self._tree("nl")
        self.assertIn("getting-started", markdown)
        self.assertIn("getting-started", {page.slug for page in pages})
        self.assertTrue(markdown["getting-started"].strip())

    def test_an_existing_gated_article_is_not_deleted(self):
        """Withdrawing published articles is Beau's call, not the sync's."""
        _, (_, pages, _, skipped) = self._tree("nl")
        client = _RecordingClient()
        ds.delete_stale_answers(
            client, 1, "nl", {page.slug for page in pages},
            {7: _answer(7, "knowledge-model")}, skipped,
        )
        self.assertEqual(client.deletes(), [])


class GatedSubtreeTests(unittest.TestCase):
    """Everything BELOW a gated slug is gated too (gated-pages.json, ``_README``).

    Measured 2026-12-15: ``maia`` is on the list, but the sync compared the
    whole page slug with the list, so ``maia/afletteren`` and six siblings were
    fetched with the bot bearer and published into the anonymous NL knowledge
    base (HTTP 200 for an anonymous visitor).  The English run then asked for
    ``/en/maia/afletteren.md``, which the docs site answers with 404 because a
    gated page gets no English fallback copy -- and the nightly unit has been
    red since 13-12.
    """

    SIDEBAR_NL = """
    <ul class="top-level">
      <li><details open><summary><span class="group-label"><span>Basis</span></span></summary>
        <ul>
          <li><a href="/"><span>Home</span></a></li>
          <li><a href="/getting-started/"><span>Snelstart</span></a></li>
          <li><a href="/maia/"><span>MAIA</span></a></li>
          <li><a href="/maia/afletteren/"><span>Afletteren</span></a></li>
          <li><a href="/maia/begrippen"><span>Begrippen</span></a></li>
          <li><a href="/maia-extra/"><span>Lijkt op maia, is publiek</span></a></li>
        </ul></details></li>
    </ul>
    """
    SIDEBAR_EN = SIDEBAR_NL.replace('href="/', 'href="/en/')

    def setUp(self):
        self._session = ds.requests.Session
        self._tmp = tempfile.mkdtemp()
        path = os.path.join(self._tmp, "gated-pages.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write('{"slugs": ["maia", "knowledge"]}')
        os.environ[ds.GATED_PAGES_FILE_ENV] = path
        self.gated = ds.load_gated_slugs()

    def tearDown(self):
        ds.requests.Session = self._session
        os.environ.pop(ds.GATED_PAGES_FILE_ENV, None)
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _tree(self, language):
        def router(url):
            if url.endswith("/") or url.endswith("/en"):
                sidebar = self.SIDEBAR_EN if language == "en" else self.SIDEBAR_NL
                return _Response(200, sidebar, {"Content-Type": "text/html"})
            # The docs site as it behaves for the bot: gated NL pages answer 200,
            # a gated page has no English fallback copy and answers 404.
            if language == "en" and "/en/maia/" in url:
                return _Response(404, "Not Found", {"Content-Type": "text/plain"})
            return _Response(200, "# Kop\n\nTekst.\n")

        session = _StubSession(router)
        ds.requests.Session = lambda: session
        return session, ds.fetch_docs_tree("https://docs.prudai.com", language)

    def test_a_route_below_a_gated_slug_is_gated(self):
        for route in ("/maia/afletteren/", "/en/maia/afletteren/", "/maia/afletteren.md",
                      "/en/maia/afletteren.md", "/maia/a/b/c/", "/maia/begrippen"):
            self.assertTrue(ds.is_gated_route(route, self.gated), route)

    def test_a_lookalike_prefix_is_not_gated(self):
        for route in ("/maia-extra/", "/en/maia-extra/", "/maiasoft/afletteren/", "/knowledge-base/x/"):
            self.assertFalse(ds.is_gated_route(route, self.gated), route)

    def test_the_match_ignores_case_like_the_docs_gate(self):
        """gate-path.mjs lowercases every segment; a mixed-case route must not slip past (audit A2)."""
        for route in ("/MAIA/x/", "/en/Maia/Afletteren/", "/Maia"):
            self.assertTrue(ds.is_gated_route(route, self.gated), route)
        self.assertTrue(ds.slug_is_gated("Maia/afletteren", self.gated))

    def test_slug_is_gated_matches_slugs_the_same_way(self):
        self.assertTrue(ds.slug_is_gated("maia", self.gated))
        self.assertTrue(ds.slug_is_gated("maia/afletteren", self.gated))
        self.assertFalse(ds.slug_is_gated("maia-extra", self.gated))
        self.assertFalse(ds.slug_is_gated("getting-started", self.gated))

    def test_gated_subpages_are_not_fetched_and_not_published(self):
        for language in ("nl", "en"):
            session, (_, pages, markdown, _) = self._tree(language)
            self.assertEqual({page.slug for page in pages}, {"README", "getting-started", "maia-extra"}, language)
            self.assertFalse([key for key in markdown if key.startswith("maia/")], language)
            for url in session.requested:
                self.assertNotRegex(url, r"/maia(/|\.md)", f"{language}: {url} had niet opgehaald mogen worden")

    def test_the_english_run_survives_an_untranslated_gated_subpage(self):
        """The 13-12 failure: HTTP 404 on /en/maia/afletteren.md killed the whole unit."""
        _, (_, pages, _, _) = self._tree("en")
        self.assertIn("getting-started", {page.slug for page in pages})

    def test_the_lookalike_public_page_is_still_published(self):
        _, (_, pages, markdown, _) = self._tree("nl")
        self.assertIn("maia-extra", markdown)

    def test_existing_subpage_articles_are_protected_from_pruning(self):
        """Withdrawing published articles is Beau's call, not a side effect of this fix."""
        _, (_, pages, _, skipped) = self._tree("nl")
        existing = {
            1: _answer(1, "maia/afletteren"),
            2: _answer(2, "maia/diep/in/de/boom"),
            3: _answer(3, "maia-extra"),
            4: _answer(4, "getting-started"),
        }
        protected = ds.protected_answer_slugs(skipped, existing, self.gated)
        self.assertEqual(protected - set(skipped), {"maia/afletteren", "maia/diep/in/de/boom"})
        client = _RecordingClient()
        ds.delete_stale_answers(
            client, 1, "nl", {page.slug for page in pages} | protected, existing, protected,
        )
        self.assertEqual(client.deletes(), [], "geen enkel bestaand artikel mag verdwijnen")

    def test_a_genuinely_removed_page_is_still_pruned(self):
        """Counterpart: protecting the subtree must not switch pruning off."""
        _, (_, pages, _, skipped) = self._tree("nl")
        existing = {1: _answer(1, "maia/afletteren"), 9: _answer(9, "echt-verwijderd")}
        protected = ds.protected_answer_slugs(skipped, existing, self.gated)
        client = _RecordingClient()
        ds.delete_stale_answers(
            client, 1, "nl", {page.slug for page in pages} | protected, existing, protected,
        )
        self.assertEqual(client.deletes(), ["/api/v1/knowledge_bases/1/answers/9"])

    def test_the_dry_run_flags_a_fetched_gated_subpage(self):
        """The dry run is the proof that nothing gated is fetched; it must see subpages."""
        saved = ds.fetch_docs_tree
        ds.fetch_docs_tree = lambda base, language: ({}, [], {"maia/afletteren": "# x"}, set())
        stderr = io.StringIO()
        old_stdout, old_stderr = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = io.StringIO(), stderr
        try:
            code = ds.dry_run("https://docs.prudai.com")
        finally:
            sys.stdout, sys.stderr = old_stdout, old_stderr
            ds.fetch_docs_tree = saved
        self.assertEqual(code, 1)
        self.assertIn("maia/afletteren", stderr.getvalue())


class SyncLanguageWiringTests(unittest.TestCase):
    """sync_language must hand the prefix-expanded protection to BOTH prune steps.

    The helpers are unit-tested above; this guards the call site: with the old
    ``set(skipped_slugs)`` there the suite stayed green while the next nightly
    run would have deleted the published articles below a gated slug (audit A1).
    """

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        path = os.path.join(self._tmp, "gated-pages.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write('{"slugs": ["maia"]}')
        os.environ[ds.GATED_PAGES_FILE_ENV] = path
        names = ("fetch_docs_tree", "get_kb_snapshot", "get_kb_locale_id", "ensure_categories",
                 "build_category_state", "build_answer_state", "delete_stale_answers",
                 "delete_stale_categories", "reorder_categories", "reorder_answers")
        self._orig = {name: getattr(ds, name) for name in names}
        self.answers = {1: _answer(1, "maia/afletteren"), 2: _answer(2, "maia")}
        self.seen = {}
        ds.fetch_docs_tree = lambda base, language: ({}, [], {}, {"maia"})
        ds.get_kb_snapshot = lambda client, kb_id: {}
        ds.get_kb_locale_id = lambda assets, kb_id: 1
        ds.ensure_categories = lambda *a, **k: {}
        ds.build_category_state = lambda assets, locale, kb_id: ({}, {})
        ds.build_answer_state = lambda assets, locale, allowed_category_ids=None: (self.answers, {})
        ds.delete_stale_answers = lambda client, kb, lang, desired, answers, protected: self.seen.update(answers=set(protected))
        ds.delete_stale_categories = lambda client, kb, desired, locale, protected: self.seen.update(categories=set(protected))
        ds.reorder_categories = lambda *a, **k: None
        ds.reorder_answers = lambda *a, **k: None

    def tearDown(self):
        for name, value in self._orig.items():
            setattr(ds, name, value)
        os.environ.pop(ds.GATED_PAGES_FILE_ENV, None)
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_both_prune_steps_get_the_subtree_protection(self):
        ds.sync_language(object(), 1, "nl", "https://docs.prudai.com")
        self.assertIn("maia/afletteren", self.seen["answers"])
        self.assertIn("maia/afletteren", self.seen["categories"])


class GatedReportSubtreeTests(unittest.TestCase):
    """The withdrawal report must find the articles the sync published below a gated slug."""

    def setUp(self):
        base = GatedReportLocaleTests.ASSETS
        self.assets = {key: {k: dict(v) for k, v in table.items()} for key, table in base.items()}
        self.assets["KnowledgeBaseAnswer"]["7"]["tags"] = [
            "managed-by-docs-sync", "docs-lang-nl", f"{ds.DOCS_MARKER_PREFIX}maia/afletteren",
        ]
        self.report = load_report_module()
        self.report.ds.get_kb_snapshot = lambda client, kb_id: self.assets
        self.report.anonymous_status = lambda url: 200

    def test_a_subpage_article_is_reported(self):
        rows = self.report.collect(
            object(), "https://support.prudai.com", 1, "nl", frozenset({"maia"}),
        )
        self.assertEqual([row["slug"] for row in rows], ["maia/afletteren"])

    def test_a_lookalike_article_is_not_reported(self):
        self.assets["KnowledgeBaseAnswer"]["7"]["tags"][-1] = f"{ds.DOCS_MARKER_PREFIX}maia-extra"
        rows = self.report.collect(
            object(), "https://support.prudai.com", 1, "nl", frozenset({"maia"}),
        )
        self.assertEqual(rows, [])


class GatedReportLocaleTests(unittest.TestCase):
    """The report measures a URL; the URL must be the one Zammad actually serves.

    Zammad's /knowledge_bases/init payload keys the KB locales as
    "KnowledgeBaseLocale".  The report asked asset_table() for
    "KnowledgeBase::Locale"/"knowledge_base_locale" only, got {} back, and fell
    through to a hardcoded language segment -- so it would report a URL that
    does not exist (404) and conclude the article is not exposed, which is the
    single thing this report is for.
    """

    ASSETS = {
        "KnowledgeBaseLocale": {
            "3": {"id": 3, "knowledge_base_id": 1, "primary": True, "system_locale_id": 9},
        },
        "Locale": {"9": {"id": 9, "locale": "nl-informal"}},
        "KnowledgeBaseCategory": {"5": {"id": 5, "knowledge_base_id": 1, "parent_id": None}},
        "KnowledgeBaseCategoryTranslation": {
            "11": {"id": 11, "category_id": 5, "kb_locale_id": 3, "title": "Basis"},
        },
        "KnowledgeBaseAnswer": {
            "7": {"id": 7, "category_id": 5, "published_at": "2026-09-01T00:00:00Z",
                  "tags": ["managed-by-docs-sync", "docs-lang-nl"]},
        },
        "KnowledgeBaseAnswerTranslation": {
            "13": {"id": 13, "answer_id": 7, "kb_locale_id": 3, "title": "Kennis", "content_id": 21},
        },
        "KnowledgeBaseAnswerTranslationContent": {"21": {"id": 21, "body": "<p>x</p>"}},
    }

    def setUp(self):
        self.ASSETS["KnowledgeBaseAnswer"]["7"]["tags"] = [
            "managed-by-docs-sync", "docs-lang-nl", f"{ds.DOCS_MARKER_PREFIX}knowledge",
        ]
        self.report = load_report_module()
        self.report.ds.get_kb_snapshot = lambda client, kb_id: self.ASSETS
        self.report.anonymous_status = lambda url: 200

    def test_the_locale_key_list_matches_docs_sync(self):
        """One canonical name list, not two that drift."""
        source = open(REPORT_PATH, encoding="utf-8").read()
        self.assertIn('ds.asset_table(assets, "KnowledgeBaseLocale", "KnowledgeBase::Locale")', source)

    def test_the_reported_url_uses_the_locale_zammad_actually_has(self):
        rows = self.report.collect(
            object(), "https://support.prudai.com", 1, "nl", frozenset({"knowledge"}),
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(
            rows[0]["publieke_url"], "https://support.prudai.com/help/nl-informal/5/7",
        )

    def test_a_public_article_is_not_reported(self):
        rows = self.report.collect(
            object(), "https://support.prudai.com", 1, "nl", frozenset({"iets-anders"}),
        )
        self.assertEqual(rows, [])


class SkipSetComesFromTheListTests(unittest.TestCase):
    """Protection of published articles must not depend on the public navigation.

    ``skipped_slugs`` is what keeps an already-published gated article out of
    delete_stale_answers.  Seeding it from what the sidebar showed this run tied
    that protection to the docs site's menu: the day docs.prudai.com stops
    linking its gated pages publicly -- the obvious next step for pages that are
    secret anyway -- the slug would vanish from the skip set and the live KB
    article would be pruned as "removed from the docs".
    """

    # A navigation with no gated entry at all: only public pages.
    PUBLIC_ONLY_SIDEBAR = """
    <ul class="top-level">
      <li><details open><summary><span class="group-label"><span>Basis</span></span></summary>
        <ul>
          <li><a href="/"><span>Home</span></a></li>
          <li><a href="/getting-started/"><span>Snelstart</span></a></li>
        </ul></details></li>
    </ul>
    """

    def setUp(self):
        self._session = ds.requests.Session
        self._tmp = tempfile.mkdtemp()
        path = os.path.join(self._tmp, "gated-pages.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write('{"slugs": ["knowledge-model", "knowledge", "citations", "research", "changelog"]}')
        os.environ[ds.GATED_PAGES_FILE_ENV] = path

    def tearDown(self):
        ds.requests.Session = self._session
        os.environ.pop(ds.GATED_PAGES_FILE_ENV, None)
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _tree_without_gated_nav(self):
        def router(url):
            if url.endswith("/") or url.endswith("/en"):
                return _Response(200, self.PUBLIC_ONLY_SIDEBAR, {"Content-Type": "text/html"})
            return _Response(200, "# Kop\n\nTekst.\n")

        ds.requests.Session = lambda: _StubSession(router)
        return ds.fetch_docs_tree("https://docs.prudai.com", "nl")

    def test_skipped_slugs_hold_the_whole_list_even_with_an_empty_navigation(self):
        _, pages, _, skipped = self._tree_without_gated_nav()
        self.assertEqual({page.slug for page in pages}, {"README", "getting-started"})
        for slug in ("knowledge", "knowledge-model", "citations", "research", "changelog"):
            self.assertIn(slug, skipped, f"{slug} staat op de lijst en hoort in de skip-set")

    def test_existing_gated_articles_survive_a_navigation_without_them(self):
        """The point of the whole thing: nothing is deleted."""
        _, pages, _, skipped = self._tree_without_gated_nav()
        client = _RecordingClient()
        existing = {
            index: _answer(index, slug)
            for index, slug in enumerate(
                ("knowledge", "knowledge-model", "citations", "research", "changelog"), start=1
            )
        }
        existing[99] = _answer(99, "getting-started")
        ds.delete_stale_answers(
            client, 1, "nl", {page.slug for page in pages} | skipped, existing, skipped,
        )
        self.assertEqual(client.deletes(), [], "geen enkel bestaand artikel mag verdwijnen")

    def test_a_genuinely_removed_public_page_is_still_pruned(self):
        """Counterpart: the widened skip set must not disable pruning entirely."""
        _, pages, _, skipped = self._tree_without_gated_nav()
        client = _RecordingClient()
        ds.delete_stale_answers(
            client, 1, "nl", {page.slug for page in pages} | skipped,
            {4: _answer(4, "echt-verwijderd")}, skipped,
        )
        self.assertEqual(client.deletes(), ["/api/v1/knowledge_bases/1/answers/4"])


class ArgumentValidationTests(unittest.TestCase):
    """`--dryrun` must not run a live sync against production.

    main() used to test for the exact string "--dry-run" and treat everything
    else -- including a typo one character away from it -- as "no flag given",
    i.e. the full write path against the production knowledge bases.
    """

    def setUp(self):
        self._env = {}
        for key in ("ZAMMAD_BASE_URL", "ZAMMAD_DOCS_BASE_URL", "ZAMMAD_DOCS_SYNC_TOKEN",
                    "ZAMMAD_DOCS_KB_NL_ID", "ZAMMAD_DOCS_KB_EN_ID", "DOCS_SYNC_DRY_RUN"):
            self._env[key] = os.environ.get(key)
        os.environ.update({
            "ZAMMAD_BASE_URL": "https://support.example",
            "ZAMMAD_DOCS_BASE_URL": "https://docs.example",
            "ZAMMAD_DOCS_SYNC_TOKEN": "x" * 8,
            "ZAMMAD_DOCS_KB_NL_ID": "1",
            "ZAMMAD_DOCS_KB_EN_ID": "2",
        })
        os.environ.pop("DOCS_SYNC_DRY_RUN", None)
        # Everything main() could reach that writes or talks to the network.
        self.synced = []
        self.dry_runs = []
        self._sync, self._dry, self._client = ds.sync_language, ds.dry_run, ds.ZammadClient
        ds.sync_language = lambda *a, **k: self.synced.append(a)
        ds.dry_run = lambda *a, **k: (self.dry_runs.append(a), 0)[1]
        ds.ZammadClient = lambda *a, **k: object()

    def tearDown(self):
        ds.sync_language, ds.dry_run, ds.ZammadClient = self._sync, self._dry, self._client
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def _run(self, argv):
        stderr, stdout = sys.stderr, sys.stdout
        sys.stderr, sys.stdout = io.StringIO(), io.StringIO()
        try:
            return ds.main(argv), sys.stderr.getvalue(), sys.stdout.getvalue()
        finally:
            sys.stderr, sys.stdout = stderr, stdout

    def test_a_typo_aborts_instead_of_syncing(self):
        code, err, _ = self._run(["--dryrun"])
        self.assertEqual(code, 2)
        self.assertEqual(self.synced, [], "een typefout mag geen live-sync starten")
        self.assertEqual(self.dry_runs, [])
        self.assertIn("--dryrun", err)

    def test_the_message_names_what_is_allowed(self):
        _, err, _ = self._run(["--dryrun"])
        self.assertIn("Onbekende optie", err)
        self.assertIn("--dry-run", err)

    def test_an_unknown_flag_next_to_a_valid_one_also_aborts(self):
        code, _, _ = self._run(["--dry-run", "--force"])
        self.assertEqual(code, 2)
        self.assertEqual(self.dry_runs, [], "de droogloop mag niet doorlopen op een halve regel")

    def test_the_real_flag_still_reaches_the_dry_run(self):
        code, _, _ = self._run(["--dry-run"])
        self.assertEqual(code, 0)
        self.assertEqual(len(self.dry_runs), 1)
        self.assertEqual(self.synced, [])

    def test_no_flag_still_runs_the_sync(self):
        """The abort must not swallow the normal nightly invocation."""
        code, _, _ = self._run([])
        self.assertEqual(code, 0)
        self.assertEqual(len(self.synced), 2, "nl + en")

    def test_help_explains_and_exits_zero(self):
        code, _, out = self._run(["--help"])
        self.assertEqual(code, 0)
        self.assertIn("--dry-run", out)
        self.assertEqual(self.synced, [])


class GatedListIsNotCopiedTests(unittest.TestCase):
    """No second copy of the gated-page list anywhere in this repo.

    The list was enumerated in four places ("the 4 SSO-gated pages (knowledge,
    knowledge-model, citations, research)") and every one of them was already
    wrong the day 'changelog' was added -- including one that provisioning
    rewrites, so the stale text came back after every provisioning run.  Prose
    must point at gated-pages.json, not restate it.
    """

    BIN = os.path.dirname(os.path.abspath(MODULE_PATH))
    ROOT = os.path.dirname(BIN)
    # Every file that talks about the gated pages but is not the list itself.
    FILES = ("docs-sync.env", "bin/run-docs-sync.sh", "bin/provision-zammad.sh", "bin/docs-sync.py")
    SLUGS = ("knowledge-model", "knowledge", "citations", "research", "changelog")
    WINDOW = 240

    def _slug_hits(self, text):
        """Positions of each gated slug; 'knowledge' does not match inside 'knowledge-model'."""
        hits = []
        for slug in self.SLUGS:
            for match in re.finditer(rf"(?<![\w-]){re.escape(slug)}(?![\w-])", text):
                hits.append((match.start(), slug))
        return sorted(hits)

    def test_no_file_restates_the_gated_list(self):
        for relative in self.FILES:
            path = os.path.join(self.ROOT, relative)
            if not os.path.exists(path):
                self.skipTest(f"{relative} niet aanwezig")
            hits = self._slug_hits(open(path, encoding="utf-8").read())
            for index, (start, _) in enumerate(hits):
                nearby = {slug for position, slug in hits[index:] if position - start <= self.WINDOW}
                self.assertLess(
                    len(nearby), 3,
                    f"{relative} somt de afgeschermde slugs weer op ({sorted(nearby)}) rond "
                    f"positie {start} -- verwijs naar gated-pages.json in plaats van te kopieren",
                )

    def test_the_detector_would_catch_the_text_it_replaced(self):
        """Non-vacuity: the exact comment that was there until this change."""
        stale = ("# Keycloak service-account for the 4 SSO-gated docs pages (knowledge,\n"
                 "# knowledge-model, citations, research).  Do NOT set the credentials here:")
        hits = self._slug_hits(stale)
        nearby = {slug for position, slug in hits if position - hits[0][0] <= self.WINDOW}
        self.assertGreaterEqual(len(nearby), 3)

    def test_provisioning_and_the_checked_in_env_stay_in_step(self):
        """provision-zammad.sh rewrites docs-sync.env wholesale.

        If the two drift, the next provisioning run silently reintroduces the
        text this change removed.
        """
        provision = os.path.join(self.BIN, "provision-zammad.sh")
        env_file = os.path.join(self.ROOT, "docs-sync.env")
        if not (os.path.exists(provision) and os.path.exists(env_file)):
            self.skipTest("provisioning of docs-sync.env niet aanwezig")
        written = re.findall(r'^\s*"(#[^"]*)",\s*$', open(provision, encoding="utf-8").read(), re.M)
        self.assertTrue(written, "geen commentaarregels gevonden in provision-zammad.sh")
        env_text = open(env_file, encoding="utf-8").read()
        for line in written:
            self.assertIn(line, env_text,
                          "docs-sync.env loopt achter op wat provision-zammad.sh erin schrijft")


class ParserInvariantTests(unittest.TestCase):
    def test_every_block_branch_consumes_a_line(self):
        """A branch that consumes nothing would hang the nightly sync forever."""
        sample = (
            "# Kop\n\ntekst\n\n> citaat\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n\n"
            "- een\n  - genest\n\n```\ncode\n```\n\n---\n\n![alt](/a.png)\n"
        )
        self.assertTrue(ds.markdown_to_html(DOCS, sample))  # must return, not hang

    def test_list_continuation_does_not_swallow_a_heading(self):
        out = ds.markdown_to_html(DOCS, "- item\n  ## Kop\n")
        self.assertIn("<h2>Kop</h2>", out)
        self.assertNotIn("## Kop", out)

    def test_list_continuation_does_not_swallow_a_code_fence(self):
        out = ds.markdown_to_html(DOCS, "- item\n  ```\n  code\n  ```\n")
        self.assertIn("<pre><code>", out)

    def test_list_continuation_does_not_swallow_a_table(self):
        out = ds.markdown_to_html(DOCS, "- item\n  | A | B |\n  | --- | --- |\n  | 1 | 2 |\n")
        self.assertIn("<table", out)
        self.assertNotRegex(out, r"<li>[^<]*\|")



class ProtectedCategoryTests(unittest.TestCase):
    """A category that still holds a protected article is not a deletion candidate.

    A gated slug is never fetched, so its article is never re-filed into a new
    category: it stays where it was published.  The moment docs.prudai.com drops
    that grouping from its navigation -- which is what happened to
    "Research (alleen LEO)" -- the category becomes orphaned while still holding
    the very article the SSO fix exists to protect.

    Zammad refuses to destroy a category that still has answers
    (``dependent: :restrict_with_exception``), so aiming at it does not quietly
    delete the article: it returns non-200, docs-sync raises, and the whole
    nightly run dies before the English knowledge base is synced at all.  Either
    way the category must not be targeted.
    """

    @staticmethod
    def _category(category_id, title, parent_id=None):
        return ds.CategoryState(
            id=category_id, title=title, parent_id=parent_id, translation_id=category_id
        )

    def _install(self, categories, answers):
        self._snapshot = ds.get_kb_snapshot
        self._cats = ds.build_category_state
        self._answers = ds.build_answer_state
        ds.get_kb_snapshot = lambda client, kb_id: {}
        ds.build_category_state = lambda assets, locale, kb_id: (categories, {})
        ds.build_answer_state = lambda assets, locale, allowed_category_ids=None: (answers, {})

    def tearDown(self):
        if hasattr(self, "_snapshot"):
            ds.get_kb_snapshot = self._snapshot
            ds.build_category_state = self._cats
            ds.build_answer_state = self._answers

    def _run(self, protected):
        # 3 categories: one desired, one orphan+empty, one orphan holding the
        # protected article.  Allowance for 3 categories is the floor, 2.
        categories = {
            1: self._category(1, "Basis"),
            2: self._category(2, "Dashboards"),
            3: self._category(3, "Research (alleen LEO)"),
        }
        research = ds.AnswerState(
            id=21, title="Research", category_id=3, translation_id=21, content_id=21,
            body="", tags=[], published=True, slug="research", language="nl",
            source_url=None, managed=True,
        )
        self._install(categories, {21: research})
        client = _RecordingClient()
        ds.delete_stale_categories(client, 1, {("Basis",)}, 7, protected)
        return client.deletes()

    def test_the_category_of_a_protected_article_survives(self):
        self.assertEqual(
            self._run(frozenset({"research"})),
            ["/api/v1/knowledge_bases/1/categories/2"],
            "alleen de lege weescategorie mag weg, niet die met het afgeschermde artikel",
        )

    def test_without_the_protection_that_same_category_is_targeted(self):
        """Counterpart, so the test above cannot pass by never deleting anything."""
        self.assertIn(
            "/api/v1/knowledge_bases/1/categories/3",
            self._run(frozenset()),
            "zonder bescherming mikt de opruiming wél op de categorie van het gated artikel",
        )

    def test_an_ancestor_of_a_protected_article_is_protected_too(self):
        """Deleting a parent takes the subtree, so parents count as protected."""
        categories = {
            1: self._category(1, "Basis"),
            2: self._category(2, "Archief"),
            3: self._category(3, "Research (alleen LEO)", parent_id=2),
        }
        research = ds.AnswerState(
            id=21, title="Research", category_id=3, translation_id=21, content_id=21,
            body="", tags=[], published=True, slug="research", language="nl",
            source_url=None, managed=True,
        )
        self._install(categories, {21: research})
        client = _RecordingClient()
        ds.delete_stale_categories(client, 1, {("Basis",)}, 7, frozenset({"research"}))
        self.assertEqual(client.deletes(), [], "noch de ouder noch het kind mag weg")

    def test_a_protected_category_does_not_eat_the_deletion_allowance(self):
        """It is not a candidate, so it must not push a legitimate cleanup over the guard."""
        categories = {index: self._category(index, f"Wees {index}") for index in range(1, 4)}
        categories[4] = self._category(4, "Research (alleen LEO)")
        categories[5] = self._category(5, "Basis")
        research = ds.AnswerState(
            id=21, title="Research", category_id=4, translation_id=21, content_id=21,
            body="", tags=[], published=True, slug="research", language="nl",
            source_url=None, managed=True,
        )
        self._install(categories, {21: research})
        client = _RecordingClient()
        # 3 real orphans against an allowance of max(2, int(5 * 0.10)) = 2 -> the
        # guard fires on the genuine backlog, and the protected one is not in it.
        with self.assertRaises(ds.DocsIndexError) as caught:
            ds.delete_stale_categories(client, 1, {("Basis",)}, 7, frozenset({"research"}))
        self.assertIn("3 van 5", str(caught.exception))
        self.assertNotIn("Research (alleen LEO)", str(caught.exception))
        self.assertEqual(client.deletes(), [], "de guard breekt af vóór elke DELETE")


class IndexFetchTests(unittest.TestCase):
    """Sinds 24-10-2026 geeft docs.prudai.com Markdown bij een Accept-header die daar de
    voorkeur aan geeft; de sessie van de sync doet dat voor losse pagina's. De index moet
    HTML blijven, anders ontbreekt de Starlight-sidebar en faalt de hele sync."""

    def test_index_wordt_als_html_opgehaald(self):
        bron = open(MODULE_PATH, encoding="utf-8").read()
        self.assertRegex(bron, r'session\.get\(index_url, timeout=30, headers=\{"Accept": "text/html"\}\)')


if __name__ == "__main__":
    unittest.main(verbosity=2)


class ReorderSortingModeTests(unittest.TestCase):
    """Zammad 7.2.3 refuses a reorder without `sorting_mode` (422, CATO 6d9622e5)."""

    def setUp(self):
        self._orig = {name: getattr(ds, name) for name in (
            "get_kb_snapshot", "get_kb_locale_id", "build_category_state", "build_answer_state")}
        ds.get_kb_snapshot = lambda client, kb_id: {}
        ds.get_kb_locale_id = lambda assets, kb_id: 1
        ds.build_category_state = lambda assets, locale_id, kb_id: (
            {7: ds.CategoryState(id=7, title="Cat", parent_id=None, translation_id=7)}, {})
        answers = {11: _answer(11, "b"), 10: _answer(10, "a")}
        for answer in answers.values():
            answer.category_id = 7
        ds.build_answer_state = lambda assets, locale_id, allowed_category_ids=None: (answers, {})

    def tearDown(self):
        for name, value in self._orig.items():
            setattr(ds, name, value)

    def test_reorder_answers_sends_manual_sorting_mode(self):
        bodies = []

        class Client:
            def request(self, method, path, **kwargs):
                bodies.append((method, path, kwargs.get("json_body")))
                return {}

        pages = [
            ds.PageDef(language="nl", title="A", slug="a", markdown_path="a.md", page_url="u",
                       category_path=("Cat",), order=1),
            ds.PageDef(language="nl", title="B", slug="b", markdown_path="b.md", page_url="u",
                       category_path=("Cat",), order=2),
        ]
        answers_by_slug = {"a": _answer(10, "a"), "b": _answer(11, "b")}
        ds.reorder_answers(Client(), 1, pages, {("Cat",): 7}, answers_by_slug)
        self.assertEqual(len(bodies), 1)
        method, path, body = bodies[0]
        self.assertEqual(method, "PATCH")
        self.assertTrue(path.endswith("/categories/7/reorder_answers"))
        self.assertEqual(body, {"sorting_mode": "manual", "ordered_ids": [10, 11]})

    def test_every_reorder_call_in_source_sends_sorting_mode(self):
        with open(MODULE_PATH, encoding="utf-8") as handle:
            source = handle.read()
        bodies = re.findall(r'json_body=\{[^}]*"ordered_ids"[^}]*\}', source)
        self.assertEqual(len(bodies), 3)
        for body in bodies:
            self.assertIn('"sorting_mode": "manual"', body)
