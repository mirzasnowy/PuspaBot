"""Safe markdown: formatting works, injection does not."""

from __future__ import annotations

import pytest

from puspa.rendering.markdown_safe import render_markdown_safe


def test_basic_formatting():
    html = render_markdown_safe("# Judul\n\nHalo **dunia** dan *miring* dan `kode`.")
    assert "<h1>Judul</h1>" in html
    assert "<strong>dunia</strong>" in html
    assert "<em>miring</em>" in html
    assert "<code>kode</code>" in html


def test_lists_quote_rule_and_table():
    html = render_markdown_safe("- satu\n- dua\n\n1. pertama\n2. kedua\n\n> kutip\n\n---")
    assert "<ul>" in html and "<li>satu</li>" in html
    assert "<ol>" in html and "<li>pertama</li>" in html
    assert "<blockquote>kutip</blockquote>" in html
    assert "<hr>" in html
    table = render_markdown_safe("| Nama | Harga |\n|---|---|\n| A | 100 |")
    assert "<th>Nama</th>" in table and "<td>100</td>" in table


def test_fenced_code_is_escaped_and_unformatted():
    html = render_markdown_safe("```python\n**bukan bold** <b>x</b>\n```")
    assert 'class="language-python"' in html
    assert "**bukan bold** &lt;b&gt;x&lt;/b&gt;" in html
    assert "<strong>" not in html


def test_raw_html_and_script_are_escaped():
    html = render_markdown_safe('<script>alert(1)</script> <img src=x onerror="alert(1)">')
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "onerror=&quot;" in html


def test_dangerous_link_schemes_render_as_text():
    for payload in (
        "[klik](javascript:alert(1))",
        "[klik](data:text/html;base64,PHNjcmlwdD4=)",
        "[klik](//evil.example/phish)",
        "[klik](vbscript:msgbox)",
    ):
        html = render_markdown_safe(payload)
        assert "<a " not in html, payload


def test_safe_links_get_rel_and_images_https_only():
    html = render_markdown_safe(
        "[situs](https://example.com/a?b=1) ![alt](https://example.com/i.png)"
    )
    assert (
        '<a href="https://example.com/a?b=1" rel="noopener noreferrer nofollow">situs</a>' in html
    )
    assert '<img src="https://example.com/i.png" alt="alt"' in html
    assert 'referrerpolicy="no-referrer"' in html
    http_image = render_markdown_safe("![alt](http://example.com/i.png)")
    assert "<img" not in http_image


def test_attribute_injection_through_link_target_fails():
    html = render_markdown_safe('[x](https://example.com/"onclick="alert(1))')
    assert "onclick" not in html or "&quot;onclick" in html
    assert '<a href="https://example.com/"' not in html


def test_code_span_content_not_formatted():
    html = render_markdown_safe("`**tetap**` dan **jadi**")
    assert "<code>**tetap**</code>" in html
    assert "<strong>jadi</strong>" in html


def test_input_validation():
    with pytest.raises(ValueError):
        render_markdown_safe(None)
    with pytest.raises(ValueError):
        render_markdown_safe("x" * 10, max_chars=5)
    assert render_markdown_safe("") == ""
