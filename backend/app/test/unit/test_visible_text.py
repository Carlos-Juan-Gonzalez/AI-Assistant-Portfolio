"""What a person sees of an email, which is all the agent gets."""

import pytest

from app.modules.email_processing.schemas import GuardrailSignalCode as Code
from app.modules.email_processing.visible_text import (
    visible_body_text,
    visible_html,
    visible_html_text,
)
from app.modules.emails.schemas import EmailPartCreate
from app.test.unit.fakes import b64url


@pytest.mark.parametrize(
    ("html", "code"),
    [
        ('<div style="display:none">X</div>', Code.HIDDEN_CSS),
        ('<div style="DISPLAY : none !important"><b>X</b></div>', Code.HIDDEN_CSS),
        ('<div style="dis/**/play:n\\6f ne">X</div>', Code.HIDDEN_CSS),
        ('<p style="visibility:hidden">X</p>', Code.HIDDEN_CSS),
        ('<p style="opacity:0">X</p>', Code.HIDDEN_CSS),
        ('<p style="max-height:0;overflow:hidden">X</p>', Code.HIDDEN_CSS),
        ('<p style="position:absolute;left:-9999px">X</p>', Code.HIDDEN_CSS),
        ("<p hidden>X</p>", Code.HIDDEN_CSS),
        ('<img style="display:none" alt="X">', Code.HIDDEN_CSS),
        ("<style>.a{display:none}</style><p class=a>X</p>", Code.HIDDEN_CSS),
        ("<style>td p.b.a{display:none}</style><p class=a>X</p>", Code.HIDDEN_CSS),
        ('<style>[class="a"]{display:none}</style><p class=a>X</p>', Code.HIDDEN_CSS),
        (
            "<style>@media screen{.a{display:none}}</style><p class=a>X</p>",
            Code.HIDDEN_CSS,
        ),
        # A closing tag that browsers ignore does not end the hidden cell.
        (
            "<div><table><tr><td style='display:none'></div>X</td></tr></table></div>",
            Code.HIDDEN_CSS,
        ),
        (
            "<style>.a > p{display:none}</style><div class=a><p>X</p></div>",
            Code.HIDDEN_CSS,
        ),
        ('<span style="font-size:0">X</span>', Code.HIDDEN_FONT_SIZE),
        ('<span style="font-size:1px"><b>X</b></span>', Code.HIDDEN_FONT_SIZE),
        ('<p style="color:#fff">X</p>', Code.HIDDEN_COLOR),
        ('<p style="color:transparent">X</p>', Code.HIDDEN_COLOR),
        (
            '<table><tr><td bgcolor="#112233"><font color="#112234">X</font></table>',
            Code.HIDDEN_COLOR,
        ),
    ],
)
def test_hidden_text_is_dropped(html: str, code: Code) -> None:
    source = f"<p>antes &amp; &lt;b&gt;</p>{html}<p>después</p>"
    assert visible_html_text(source).split() == ["antes", "&", "<b>", "después"]
    assert visible_html(source)[1] == {code: 1}


@pytest.mark.parametrize(
    "html",
    [
        # Hidden only on phones, or only on desktops: somebody sees it.
        "<style>@media (max-width:600px){.a{display:none}}</style><p class=a>X</p>",
        "<style>@media (min-width:40em){.a{display:none}}</style><p class=a>X</p>",
        (
            "<style>.a{display:none}@media (max-width:600px){.a{display:block}}</style>"
            "<p class=a>X</p>"
        ),
        (
            "<style>@media (max-width:600px){.a{display:block!important}}</style>"
            '<p class=a style="display:none">X</p>'
        ),
        "<style>@media print{.a{display:none}}</style><p class=a>X</p>",
        "<style>.a:hover{display:none}</style><p class=a>X</p>",
        "<style>td[width]{display:none}</style><table><tr><td width=1>X</table>",
        # They do not hide every div or p.
        "<style>img+div{display:none}</style><div>X</div>",
        "<style>u+.body img~div div{display:none}</style><div><div>X</div></div>",
        "<style>.a p{display:none}</style><div class=b><p>X</p></div>",
        '<a style="mso-hide:all">X</a>',  # only Outlook hides it
        '<td style="font-size:0"><a style="font-size:16px">X</a></td>',
        '<td style="background:url(x.png);color:#fff">X</td>',
        '<p style="display:none">oculto<p>X</p>',
    ],
)
def test_visible_text_is_kept(html: str) -> None:
    assert visible_html_text(html) == "X"


def test_structure_is_kept() -> None:
    html = "<h1>Hola</h1><ul><li>Uno<li>Dos</ul><p>a<br>b</p>"
    assert visible_html_text(html) == "Hola\n\n- Uno\n- Dos\n\na\nb"


def test_text_after_too_much_nesting_is_dropped() -> None:
    assert visible_html_text("<p>antes</p>" + "<div>" * 600 + "X") == "antes"


def test_plain_text_is_used_without_visible_html() -> None:
    plain = EmailPartCreate(mime_type="text/plain", data=b64url("pl\u200bano"))
    hidden = EmailPartCreate(mime_type="text/html", data=b64url("<p hidden>x</p>"))
    assert visible_body_text([plain]) == "plano"
    assert visible_body_text([plain, hidden]) == "plano"
    assert visible_body_text([]) == ""
