"""Label the issues a push to `dev` fixes with `on dev`.

    python3 scripts/label_on_dev.py BEFORE AFTER [--dry-run]

GitHub closes an issue for `Closes #12` only once that text reaches the
default branch, `main`: in a PR into `dev` it does nothing. So on every push to
`dev`, .github/workflows/on-dev-label.yml runs this over the new commits
(BEFORE..AFTER). The issues that their messages, or the descriptions of the PRs
they merge (stacked ones too), say they close get the label `on dev`: fixed,
waiting for a release. scripts/release-pr.sh then writes `Closes #N` for every
open issue with the label into the release PR, which does go into `main`. When
an issue closes or is reopened, the workflow takes the label off.

Needs `gh`. The repository is the checkout's, or $GH_REPO.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess

LABEL = 'on dev'

#: GitHub's closing keywords, each before one issue of this repository.
CLOSES = re.compile(r'\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?\s+#(\d+)\b', re.IGNORECASE)
MERGED_PR = re.compile(r'^Merge pull request #(\d+) from ', re.MULTILINE)
#: Where GitHub does not act on a keyword: code and comments.
IGNORED = re.compile(r'```.*?```|`[^`\n]*`|<!--.*?-->', re.DOTALL)


def closed_by(text: str | None) -> set[int]:
    """The issue numbers *text* says it closes."""
    return {int(n) for n in CLOSES.findall(IGNORED.sub('', text or ''))}


def gh_api(*args: str) -> dict | list | None:
    """`gh api`, parsed; None when GitHub has no such thing."""
    done = subprocess.run(['gh', 'api', *args], capture_output=True, text=True)
    if done.returncode:
        if 'HTTP 404' in done.stderr:
            return None
        raise RuntimeError(f"gh api {' '.join(args)}: {done.stderr.strip()}")
    return json.loads(done.stdout)


def commit_messages(before: str, after: str) -> str:
    return subprocess.run(['git', 'log', '--format=%B', f'{before}..{after}'],
                          capture_output=True, text=True, check=True).stdout


def label_fixed(messages: str, *, dry_run: bool = False) -> list[int]:
    """Label the open issues that these commits fix; returns the newly labeled ones."""
    fixed = closed_by(messages)
    for pr in sorted({int(n) for n in MERGED_PR.findall(messages)}):
        fixed |= closed_by((gh_api(f'repos/{{owner}}/{{repo}}/pulls/{pr}') or {}).get('body'))
    labeled = []
    for n in sorted(fixed):
        issue = gh_api(f'repos/{{owner}}/{{repo}}/issues/{n}')
        if issue is None or 'pull_request' in issue:
            print(f'#{n}: not an issue')
        elif issue['state'] != 'open':
            print(f"#{n}: already closed ({issue['title']})")
        elif LABEL in {label['name'] for label in issue['labels']}:
            print(f"#{n}: has the label ({issue['title']})")
        else:
            if not dry_run:
                gh_api('-X', 'POST', f'repos/{{owner}}/{{repo}}/issues/{n}/labels', '-f', f'labels[]={LABEL}')
            print(f"#{n}: {'would label' if dry_run else 'labeled'} ({issue['title']})")
            labeled.append(n)
    return labeled


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description='Label the issues a push to dev fixes with `on dev`.')
    p.add_argument('before', help='the tip of dev before the push')
    p.add_argument('after', help='the tip of dev after it')
    p.add_argument('--dry-run', action='store_true', help='print, and change nothing')
    args = p.parse_args(argv)
    done = label_fixed(commit_messages(args.before, args.after), dry_run=args.dry_run)
    print(f"{len(done)} issue(s) {'to label' if args.dry_run else 'labeled'}")


if __name__ == '__main__':
    main()
