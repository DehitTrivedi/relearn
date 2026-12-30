import pytest

from relearn.links import extract_links


@pytest.mark.parametrize(
    ("text", "kind", "url"),
    [
        ("[p](https://arxiv.org/pdf/1706.03762v5.pdf)", "arxiv", "https://arxiv.org/abs/1706.03762"),
        ("http://www.arxiv.org/abs/1706.03762.", "arxiv", "https://arxiv.org/abs/1706.03762"),
        ("https://arxiv.org/abs/math.GT/0309136", "arxiv", "https://arxiv.org/abs/math.GT/0309136"),
        ("https://openreview.net/pdf?id=aB_1-c", "openreview", "https://openreview.net/forum?id=aB_1-c"),
        ("<https://youtu.be/dQw4w9WgXcQ?t=4>", "youtube", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
        (
            '<a href="https://www.youtube.com/watch?list=PL1&amp;v=abc">',
            "youtube",
            "https://www.youtube.com/watch?v=abc",
        ),
        ("https://youtube.com/playlist?list=PL1", "youtube", "https://www.youtube.com/playlist?list=PL1"),
        (
            "https://www.youtube.com/embed/videoseries?list=PL1",
            "youtube",
            "https://www.youtube.com/playlist?list=PL1",
        ),
        ("https://www.youtube.com/@3blue1brown/videos", "youtube", "https://www.youtube.com/@3blue1brown"),
        (
            "https://ocw.mit.edu/courses/18-06-linear-algebra/",
            "mit_ocw",
            "https://ocw.mit.edu/courses/18-06-linear-algebra",
        ),
        (
            "**https://www.coursera.org/learn/machine-learning?ref=x**",
            "coursera",
            "https://www.coursera.org/learn/machine-learning",
        ),
    ],
)
def test_known_links_are_tidied(text, kind, url):
    assert [(link.kind, link.url) for link in extract_links(text)] == [(kind, url)]


@pytest.mark.parametrize(
    "text",
    [
        "no links here",
        "https://example.com/arxiv.org/abs/1706.03762",
        "https://notarxiv.org/abs/1706.03762",
        "https://arxiv.org.evil.example/abs/1706.03762",
        "https://img.youtube.com/vi/abc/0.jpg",
        "https://arxiv.org/list/cs.LG/recent https://www.youtube.com https://www.coursera.org/",
        "https://[broken/abs/1706.03762",
        "https://arxiv.org:port/abs/x",
    ],
)
def test_other_links_are_left_out(text):
    assert extract_links(text) == []


def test_repeats_are_removed_and_order_kept():
    text = "https://youtu.be/abc https://arxiv.org/abs/1706.03762 https://arxiv.org/pdf/1706.03762"
    assert [link.kind for link in extract_links(text)] == ["youtube", "arxiv"]
