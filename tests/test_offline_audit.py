"""只核验统计行为，测试输入不读写真实电影目录。"""
from bs4 import BeautifulSoup

from scripts.audit_offline import FIELDS, coverage, repeated
from scripts.collect import parse_comments


def test_comment_uses_expanded_text_without_preview_or_button():
    page = BeautifulSoup("""
    <div class="comment-item" data-cid="42"><p class="comment-content">
    <span class="short">开头...</span><span class="full">开头与结尾</span>
    <span class="expand">展开</span></p></div>""", "html.parser")
    assert parse_comments(page) == [{"source_id": "42", "text": "开头与结尾"}]


def test_empty_full_comment_falls_back_to_visible_text():
    page = BeautifulSoup("""
    <div class="comment-item" data-cid="43"><p class="comment-content">
    <span class="short">正文...</span><span class="full"> </span></p></div>""", "html.parser")
    assert parse_comments(page) == [{"source_id": "43", "text": "正文..."}]


def test_missing_comment_id_does_not_count_as_full():
    fields = coverage({"comments": [{"text": "字段检查"}]})
    assert len(fields) == len(FIELDS) == 13
    assert fields["comments"] and not fields["comment_ids"]


def test_empty_comment_array_is_missing_both_fields():
    flags = coverage({"comments": []})
    assert not flags["comments"] and not flags["comment_ids"]


def test_duplicate_counts_are_excess_rows():
    counts = repeated(["A", "B", "A", "A", "B", "C"])
    assert counts == {"A": 3, "B": 2}
    assert sum(n - 1 for n in counts.values()) == 3


def test_empty_member_of_multi_valued_field():
    flags = coverage({"directors": ["甲", " "], "genres": ["甲", "乙"]})
    assert not flags["directors"] and flags["genres"]
