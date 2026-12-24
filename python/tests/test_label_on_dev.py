"""scripts/label_on_dev.py: which issues a push to dev fixes, and which get the label."""
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'label_on_dev.py'
if not SCRIPT.exists():
    pytest.skip('needs the repository checkout', allow_module_level=True)
spec = importlib.util.spec_from_file_location('label_on_dev', SCRIPT)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


@pytest.mark.parametrize('text, issues', [
    ('Closes #435, closes #923, closes #203.', {435, 923, 203}),
    ('Fixes #836\nFixes #813', {836, 813}),
    ('with its catalog. Fixes #258.\n- resolved: #12', {258, 12}),
    ('For #835. This does not close it. See #11 and (#371).', set()),
    ('prefixes #5, fix 6, closes#7', set()),
    ('Write `Closes #1` in the PR\n```\nfixes #2\n```\n<!-- closes #3 -->', set()),
    (None, set()),
])
def test_closed_by_reads_githubs_keywords(text, issues):
    assert tool.closed_by(text) == issues


def test_labels_open_issues_of_commits_and_merged_prs(monkeypatch):
    issue = {'state': 'open', 'title': 't', 'labels': [{'name': 'bug'}]}
    github = {
        'pulls/90': {'body': 'Closes #1, closes #2'},
        'pulls/91': {'body': None},
        'issues/1': issue,
        'issues/2': {**issue, 'state': 'closed'},
        'issues/3': issue,
        'issues/4': {**issue, 'labels': [{'name': 'on dev'}]},
        'issues/90': {**issue, 'pull_request': {}},
    }
    posted = []

    def gh_api(*args):
        if args[0] == '-X':
            posted.append((args[2], args[-1]))
            return []
        return github.get(args[0].removeprefix('repos/{owner}/{repo}/'))

    monkeypatch.setattr(tool, 'gh_api', gh_api)
    messages = ('Merge pull request #90 from o/outer\n\nTitle\n'
                'Merge pull request #91 from o/stacked\n\n'
                'A fix\n\nFixes #3\nFixes #4\nFixes #90\nFixes #404\n')

    assert tool.label_fixed(messages, dry_run=True) == [1, 3]
    assert posted == []
    assert tool.label_fixed(messages) == [1, 3]
    assert posted == [(f'repos/{{owner}}/{{repo}}/issues/{n}/labels', 'labels[]=on dev') for n in (1, 3)]
