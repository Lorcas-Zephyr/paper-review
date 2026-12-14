"""Citation findings must reflect the paper, not an assumed IEEE template."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.semantic_check import CitationChecker
from core.rule_engine import RuleEngine


REFERENCES = """## REFERENCES

Alex Smith. Reliable test generation. Proceedings of Software Engineering, 2020.

Jane Doe. Evaluating code models. Journal of Software Research, 2021.

## A IMPLEMENTATION DETAILS

Additional experiments.
"""


def check(text, config=None):
    issues = []
    CitationChecker({} if config is None else config).check(text, {'elements': []}, issues)
    return issues


def test_default_citation_style_accepts_consistent_author_year_paper():
    issues = check('Prior work (Smith, 2020) supports this method.\n\n' + REFERENCES)
    assert not any(i['issue_type'] == 'Citation_Style_Mismatch' for i in issues)


def test_deployment_rules_do_not_assume_ieee_for_every_uploaded_paper():
    rules = RuleEngine().get_rule('citation_check')
    issues = check('Prior work (Smith, 2020) supports this method.\n\n' + REFERENCES, rules)
    assert not any(i['issue_type'] == 'Citation_Style_Mismatch' for i in issues)


def test_raw_markdown_author_year_bibliography_is_not_reported_missing():
    issues = check('Prior work (Smith, 2020) supports this method.\n\n' + REFERENCES, {'style': 'AUTO'})
    assert issues == []


def test_reference_title_alone_does_not_hide_a_genuinely_empty_list():
    issues = check('Prior work (Smith, 2020) supports this method.\n\n## REFERENCES\n\n## Appendix\nText.', {'style': 'AUTO'})
    assert any(i['issue_type'] == 'Reference_List_Missing' for i in issues)


def test_genuinely_missing_author_year_entry_remains_detectable():
    issues = check('Prior work (Missing, 2023) supports this method.\n\n' + REFERENCES, {'style': 'AUTO'})
    assert any(i['issue_type'] == 'Citation_Reference_Missing' and 'Missing' in i['evidence'] for i in issues)


def test_explicit_ieee_policy_is_still_enforced():
    issues = check('Prior work (Smith, 2020) supports this method.\n\n' + REFERENCES, {'style': 'IEEE'})
    assert any(i['issue_type'] == 'Citation_Style_Mismatch' for i in issues)


def test_bibliography_and_appendix_numbers_are_not_body_citation_styles():
    text = 'Prior work (Smith, 2020) supports this method.\n\n' + REFERENCES.replace(
        'Alex Smith.', '[1] Alex Smith.'
    ).replace('Additional experiments.', 'Code listing: array[1].')
    issues = check(text, {'style': 'AUTO'})
    assert not any(i['issue_type'] == 'Citation_Style_Inconsistent' for i in issues)


def test_plain_text_references_header_is_supported():
    text = 'Prior work (Smith, 2020) supports this method.\n\n' + REFERENCES.replace('## REFERENCES', 'References')
    assert check(text, {'style': 'AUTO'}) == []


def test_missing_entry_in_grouped_author_year_citation_is_checked():
    issues = check('Prior work (Smith, 2020; Missing, 2023) supports this method.\n\n' + REFERENCES, {'style': 'AUTO'})
    assert any(i['issue_type'] == 'Citation_Reference_Missing' and 'Missing' in i['evidence'] for i in issues)


def test_real_mixed_body_citation_styles_are_still_reported():
    issues = check('Prior work [1] and (Smith, 2020) supports this method.\n\n' + REFERENCES.replace('Alex Smith.', '[1] Alex Smith.'), {'style': 'AUTO'})
    assert any(i['issue_type'] == 'Citation_Style_Inconsistent' for i in issues)


def test_markdown_image_hash_with_digits_is_not_an_author_year_citation():
    text = 'Prior work (Smith, 2020) supports this method.\n\n![](images/a1234b5678c9012.jpg)\n\n' + REFERENCES
    assert check(text, {'style': 'AUTO'}) == []
