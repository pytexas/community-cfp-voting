"""Tests for rendering talk descriptions."""

from cfp_voting.content.service import render_description


class TestRenderDescription:
    """Rendering a talk description from Markdown."""

    def test_raw_html_is_escaped(self) -> None:
        """Raw HTML in a description comes out as text."""
        html = render_description("Hello <script>alert(1)</script> and <b>bold</b>")

        assert "<script>" not in html
        assert "<b>" not in html
        assert "&lt;script&gt;" in html

    def test_image_does_not_produce_an_img_tag(self) -> None:
        """An image would call another site, so it never becomes an img tag."""
        html = render_description("![chart](https://example.com/chart.png)")

        assert "<img" not in html

    def test_links_open_safely_in_a_new_tab(self) -> None:
        """A link gets rel and target attributes, and the text and address survive."""
        html = render_description("See [the docs](https://example.com/docs) now.")

        assert 'href="https://example.com/docs"' in html
        assert 'rel="noopener noreferrer nofollow"' in html
        assert 'target="_blank"' in html
        assert ">the docs</a>" in html

    def test_javascript_link_is_not_a_link(self) -> None:
        """A javascript: address stays plain text."""
        html = render_description("[click](javascript:alert(1))")

        assert "<a" not in html
        assert "href" not in html

    def test_markdown_formatting_renders(self) -> None:
        """Ordinary Markdown still renders."""
        html = render_description("A **bold** claim\n\n- one\n- two")

        assert "<strong>bold</strong>" in html
        assert "<li>one</li>" in html
