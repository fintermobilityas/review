"""Run the instruction check on fixture repositories (company ADR-0005, checks C1 to C5)."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import instruction_check  # noqa: E402

RETIRED = ROOT / 'instruction-check/retired.txt'
WORKFLOW = ROOT / '.github/workflows/instruction-check.yml'
REPO = 'fixture/product'

# A stand-in for scripts/products.py of company: --check-block exits 1 with a
# diff when the block differs from the block in docs/expected-block.md.
FAKE_PRODUCTS = '''\
import argparse, difflib, re, sys
from pathlib import Path
parser = argparse.ArgumentParser()
parser.add_argument("--check-block")
parser.add_argument("--repo")
args = parser.parse_args()
root = Path(__file__).resolve().parent.parent
expected = (root / "docs" / "expected-block.md").read_text()
text = Path(args.check_block).read_text()
found = re.search(r"<!-- company-products:begin -->.*?<!-- company-products:end -->\\n", text, re.S)
actual = found.group(0) if found else ""
if actual != expected:
    sys.stdout.writelines(difflib.unified_diff(actual.splitlines(True), expected.splitlines(True)))
    sys.exit(1)
print("ok: block of " + args.repo)
'''
BLOCK = ('<!-- company-products:begin -->\n## Company and products\n\n'
         '`product` is one of Finter AS\'s repositories. See `../company/docs/products.md`.\n'
         '<!-- company-products:end -->\n')


class Fixture:
    def __init__(self, directory):
        self.root = Path(directory) / 'repo'
        self.root.mkdir()
        self.git('init', '-q')

    def git(self, *args):
        subprocess.run(['git', '-C', str(self.root), *args], check=True, capture_output=True,
                       env=os.environ | {'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_SYSTEM': os.devnull})

    def write(self, name, text, track=True):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text))
        if track:
            self.git('add', '-f', name)

    def remove(self, name):
        self.git('rm', '-q', '--cached', name)
        (self.root / name).unlink()

    def run(self, products_dir=None, retired=RETIRED, repo=REPO):
        out = io.StringIO()
        env = {k: v for k, v in os.environ.items() if k != 'GITHUB_STEP_SUMMARY'}
        old = os.environ.copy()
        os.environ.clear()
        os.environ.update(env)
        try:
            code = instruction_check.run(self.root, retired, products_dir, repo, out=out)
        finally:
            os.environ.clear()
            os.environ.update(old)
        return code, out.getvalue()


def errors(output):
    return [line for line in output.splitlines() if line.startswith('::error ')]


class InstructionCheckTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='instruction-check-')
        self.repo = Fixture(self.temp.name)
        self.repo.write('docs/build.md', '# Build\n')
        self.repo.write('scripts/check.sh', 'echo ok\n')
        self.repo.write('AGENTS.md', '''\
            # Product

            - Build: [the build page](docs/build.md), then run `scripts/check.sh`.
            - Records are in `docs/`.
            ''')

    def tearDown(self):
        self.temp.cleanup()

    def assertPasses(self, **kwargs):
        code, output = self.repo.run(**kwargs)
        self.assertEqual(code, 0, output)
        self.assertEqual(errors(output), [])
        self.assertIn('Result: pass.', output)
        return output

    def assertFails(self, check, **kwargs):
        code, output = self.repo.run(**kwargs)
        self.assertEqual(code, 1, output)
        self.assertIn('Result: fail.', output)
        found = [line for line in errors(output) if f'title=Instruction check%3A {check}::' in line]
        self.assertTrue(found, output)
        return found

    # 0005 C1
    def test_c0005_c1_missing_path_fails_and_names_file_line_and_path(self):
        self.assertPasses()
        self.repo.write('AGENTS.md', '''\
            # Product

            - Build: [the build page](docs/build.md), then run `scripts/check.sh`.
            - The gate is `scripts/gate.sh`, and the guide is [the guide](docs/guide.md#start).
            ''')
        found = self.assertFails('path')
        self.assertEqual(len(found), 2, found)
        self.assertTrue(all('file=AGENTS.md,line=4,' in line for line in found), found)
        self.assertTrue(any('The path `scripts/gate.sh` does not exist' in line for line in found), found)
        self.assertTrue(any('The path `docs/guide.md` does not exist' in line for line in found), found)

    def test_c0005_c1_renamed_file_fails_in_a_nested_agents_file_and_a_skill(self):
        self.repo.write('src/app/AGENTS.md', 'Run [the tool](tool.py) and read `../../docs/build.md`.\n')
        self.repo.write('src/app/tool.py', 'print()\n')
        self.repo.write('skills/deploy/SKILL.md', 'Follow [the steps](references/steps.md).\n')
        self.repo.write('skills/deploy/references/steps.md', 'Run `scripts/check.sh`.\n')
        self.assertPasses()
        self.repo.git('mv', 'scripts/check.sh', 'scripts/verify.sh')
        self.repo.remove('src/app/tool.py')
        found = self.assertFails('path')
        files = sorted(line.split(',')[0] for line in found)
        self.assertEqual(files, ['::error file=AGENTS.md', '::error file=skills/deploy/references/steps.md',
                                 '::error file=src/app/AGENTS.md'], found)

    # 0005 C2
    def test_c0005_c2_ignored_placeholder_and_parent_paths_pass(self):
        self.repo.write('.gitignore', 'target/\nbuild-output/\n')
        self.repo.write('AGENTS.md', '''\
            # Product

            - Build output is in `target/release/notes.txt` and [the log](build-output/log.txt).
            - Name each record `docs/adr/<number>-<name>.md`; screenshots match `docs/*.png`.
            - Shared rules: [company](../company/AGENTS.md) and `../company/docs/products.md`.
            - Home files: `~/.config/app/settings.json`.
            ''')
        self.assertPasses()

    def test_paths_that_are_not_paths_pass(self):
        self.repo.write('src/nativesdk/DnnEngine/DnnEngine.cpp', '\n')
        self.repo.write('AGENTS.md', '''\
            # Product

            - See https://example.com/docs/x.md, [a site](https://example.com/a.md) and [mail](mailto:a@b.c).
            - Jump to [the top](#product). Branch `feature/new-thing`, image `ghcr.io/fixture/app`.
            - The engine is `DnnEngine/DnnEngine.cpp`; logs go to `/var/log/app.log`.
            - The policy is `docs/pull-requests.md` of `fixture/company`.
            - Run `scripts/x.sh` in `../tools` first.
            - Ship with `npm/run` and `fixture/other-repo`.

            ```sh
            ./scripts/old-name.sh
            cat docs/missing.md
            ```

            Inline example: `[x](missing.md)`.
            ''')
        self.assertPasses()

    def test_line_that_names_a_sibling_repository_is_not_checked(self):
        # The names come from the products block of the repository itself, so no
        # token and no --products-dir is needed (a fork or Dependabot PR).
        block = ('<!-- company-products:begin -->\n'
                 '- Uses: `youpayv2` (prices); `docs` (overview); `fixture/review`.\n'
                 '<!-- company-products:end -->\n')
        self.repo.write('AGENTS.md', block + '- In youpayv2, run `tools/price-gate.py`.\n')
        self.assertPasses()
        self.repo.write('AGENTS.md', block + '- Run `tools/price-gate.py` in the `youpayv2` repository.\n')
        self.assertPasses()
        self.repo.write('AGENTS.md', '- In youpayv2, run `tools/price-gate.py`.\n')
        self.assertFails('path')
        # A repository name that is also a folder here says nothing about the line.
        self.repo.write('AGENTS.md', block + '- The docs are in `docs/missing.md`.\n')
        self.assertFails('path')

    def test_sibling_names_come_from_a_tracked_products_map(self):
        self.repo.write('docs/products.json', json.dumps({'repos': [{'id': 'fixture/youpayv2'}, {'id': REPO}]}))
        self.repo.write('AGENTS.md', '- In youpayv2, run `tools/price-gate.py`.\n')
        self.assertPasses()

    def test_plain_word_that_is_a_repository_name_does_not_hide_the_line(self):
        block = ('<!-- company-products:begin -->\n- Uses: `review`.\n<!-- company-products:end -->\n')
        self.repo.write('AGENTS.md', block + '- Before review, run `scripts/gone.sh`.\n')
        found = self.assertFails('path')
        self.assertIn('The path `scripts/gone.sh` does not exist', found[0])
        # Another sentence of the line that names the repository does not hide it either.
        self.repo.write('AGENTS.md', block + '- In review, run `tools/x.py`. Then run `scripts/gone.sh`.\n')
        found = self.assertFails('path')
        self.assertEqual(len(found), 1, found)
        self.assertIn('`scripts/gone.sh`', found[0])

    def test_parent_path_inside_the_repository_does_not_hide_the_line(self):
        self.repo.write('README.md', '# Readme\n')
        self.repo.write('scripts/AGENTS.md', 'See [the readme](../README.md) and run `scripts/gone.sh`.\n')
        found = self.assertFails('path')
        self.assertIn('file=scripts/AGENTS.md,', found[0])
        self.assertIn('`scripts/gone.sh`', found[0])
        # From the root the same parent path leads to a sibling checkout.
        self.repo.remove('scripts/AGENTS.md')
        self.repo.write('AGENTS.md', 'See [the tools](../tools/README.md) and run `scripts/gone.sh`.\n')
        self.assertPasses()

    def test_footnote_is_not_a_link_definition(self):
        self.repo.write('AGENTS.md', '# Product\n\nA rule.[^1]\n\n[^1]: The policy is in the handbook.\n')
        self.assertPasses()
        self.repo.write('AGENTS.md', '# Product\n\n[build]: docs/missing.md\n')
        self.assertFails('path')

    def test_short_fence_does_not_close_a_longer_one(self):
        self.repo.write('AGENTS.md', '''\
            # Product

            ````markdown
            ```sh
            ./scripts/old-name.sh
            ```
            See [the guide](docs/not-a-real-file.md).
            ````

            ~~~
            ~~~ not a close
            [x](docs/also-missing.md)
            ~~~
            ''')
        self.assertPasses()
        self.repo.write('AGENTS.md', '````\nexample\n````\n\nSee [the guide](docs/not-a-real-file.md).\n')
        self.assertFails('path')

    def test_links_inside_code_spans_with_spaces_or_double_backticks_are_not_checked(self):
        self.repo.write('AGENTS.md', '''\
            # Product

            - Write `example [link](docs/not-a-real-file.md)` in the page.
            - Or ``a `tick` and [x](docs/other-missing.md)``.
            ''')
        self.assertPasses()

    def test_explicit_dot_slash_path_does_not_match_the_end_of_another_path(self):
        self.repo.write('examples/scripts/run.sh', 'echo\n')
        self.repo.write('AGENTS.md', '- Run `./scripts/check.sh` and `./scripts/run.sh`.\n')
        found = self.assertFails('path')
        self.assertEqual(len(found), 1, found)
        self.assertIn('The path `scripts/run.sh` does not exist', found[0])
        # Without ./ the end of a tracked path is still accepted.
        self.repo.write('AGENTS.md', '- Run `scripts/run.sh`.\n')
        self.assertPasses()

    def test_unreadable_instruction_file_is_an_environment_error(self):
        os.symlink('gone.md', self.repo.root / 'docs/AGENTS.md')
        self.repo.git('add', 'docs/AGENTS.md')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = instruction_check.main(['--root', str(self.repo.root), '--retired', str(RETIRED)])
        self.assertEqual(code, 2, out.getvalue())
        self.assertIn('::error title=Instruction check::Cannot read the tracked file docs/AGENTS.md', out.getvalue())

    # 0005 C3
    def test_c0005_c3_stale_products_block_fails(self):
        products = Path(self.temp.name) / 'company'
        (products / 'scripts').mkdir(parents=True)
        (products / 'docs').mkdir()
        (products / 'scripts/products.py').write_text(FAKE_PRODUCTS)
        (products / 'docs/expected-block.md').write_text(BLOCK)
        (products / 'docs/products.json').write_text('{"repos": []}')
        self.repo.write('AGENTS.md', '# Product\n\nIntro.\n\n' + BLOCK)
        self.assertPasses(products_dir=products)
        self.repo.write('AGENTS.md', '# Product\n\nIntro.\n\n' + BLOCK.replace('Finter AS', 'Finter Mobility'))
        found = self.assertFails('products', products_dir=products)
        self.assertIn('file=AGENTS.md,line=5,', found[0])
        code, output = self.repo.run(products_dir=products)
        self.assertIn('::group::Output of scripts/products.py --check-block', output)
        self.assertIn("+`product` is one of Finter AS's repositories.", output)

    def test_products_script_that_does_not_run_fails_with_its_own_message(self):
        products = Path(self.temp.name) / 'company'
        (products / 'scripts').mkdir(parents=True)
        (products / 'docs').mkdir()
        (products / 'scripts/products.py').write_text('import sys\nprint("unrecognized arguments: --check-block")\nsys.exit(2)\n')
        self.repo.write('AGENTS.md', '# Product\n\n' + BLOCK)
        found = self.assertFails('products', products_dir=products)
        self.assertIn('Cannot check the products block', found[0])
        self.assertIn('exited with 2', found[0])

    def test_no_block_or_unknown_repository_is_a_notice(self):
        products = Path(self.temp.name) / 'company'
        (products / 'scripts').mkdir(parents=True)
        (products / 'docs').mkdir()
        for code, text in [(3, 'AGENTS.md has no products block.'), (4, 'the repository is not in docs/products.json')]:
            (products / 'scripts/products.py').write_text(f'import sys\nsys.exit({code})\n')
            output = self.assertPasses(products_dir=products)
            self.assertIn('::notice title=Instruction check::Products block not checked: ' + text, output)
            self.assertIn('- Stale products block: skipped', output)

    def test_products_block_is_skipped_with_a_notice_without_a_token(self):
        self.repo.write('AGENTS.md', '# Product\n\n' + BLOCK.replace('Finter AS', 'Finter Mobility'))
        output = self.assertPasses()
        self.assertIn('::notice title=Instruction check::Products block not checked', output)
        self.assertIn('- Stale products block: skipped', output)

    # 0005 C4
    def test_c0005_c4_retired_sentence_fails_and_names_it(self):
        self.repo.write('AGENTS.md', '''\
            # Product

            - Keep `CLAUDE.md` as the single import `@AGENTS.md`.
            - The agent may add the label, Up to five
              completed rounds, and stops at the five-round cap.
            ''')
        found = self.assertFails('retired')
        self.assertEqual(len(found), 3, found)
        self.assertIn('line=3,', found[0])
        self.assertIn('Retired shared sentence: "Keep `CLAUDE.md` as the single import `@AGENTS.md`".', found[0])
        self.assertIn('line=4,', found[1])
        self.assertIn('Up to five%0A  completed rounds', found[1])
        self.assertIn('ten rounds', found[1])
        self.assertIn('"five-round cap"', found[2])

    def test_retired_regex_entry_and_skill_files(self):
        retired = Path(self.temp.name) / 'retired.txt'
        retired.write_text('# Header.\n\n# Why.\nre:\\bfive (review )?rounds\\b\n')
        self.repo.write('skills/review/SKILL.md', 'Allow five review rounds.\n')
        found = self.assertFails('retired', retired=retired)
        self.assertIn('file=skills/review/SKILL.md,line=1,', found[0])
        self.assertTrue(found[0].endswith('"five review rounds". Why.'), found[0])

    def test_seeded_retired_list_has_a_reason_for_each_entry(self):
        entries = instruction_check.load_retired(RETIRED)
        self.assertEqual([entry for entry, _, _ in entries], [
            'Keep `CLAUDE.md` as the single import `@AGENTS.md`', 'up to five completed rounds', 'five-round cap'])
        self.assertTrue(all(reason for _, _, reason in entries))

    # 0005 C5
    def test_c0005_c5_claude_md_at_any_level_fails_and_names_it(self):
        self.repo.write('src/app/CLAUDE.md', '@AGENTS.md\n')
        found = self.assertFails('claude-md')
        self.assertIn('file=src/app/CLAUDE.md,line=1,', found[0])
        self.repo.remove('src/app/CLAUDE.md')
        self.repo.write('CLAUDE.md', '# Own content\n')
        found = self.assertFails('claude-md')
        self.assertIn('file=CLAUDE.md,line=1,', found[0])

    def test_untracked_claude_md_is_not_reported(self):
        self.repo.write('CLAUDE.md', '# Local notes\n', track=False)
        self.assertPasses()

    def test_no_git_repository_is_an_environment_error(self):
        empty = Path(self.temp.name) / 'empty'
        empty.mkdir()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = instruction_check.main(['--root', str(empty), '--retired', str(RETIRED)])
        self.assertEqual(code, 2)
        self.assertIn('::error title=Instruction check::git ls-files failed', out.getvalue())


class WorkflowTests(unittest.TestCase):
    def test_workflow_runs_the_script_of_this_repository_at_its_own_commit(self):
        text = WORKFLOW.read_text()
        self.assertIn('\non:\n  workflow_call:\n', text)
        self.assertIn('          repository: fintermobilityas/review\n'
                      '          ref: ${{ steps.self.outputs.ref }}\n', text)
        self.assertIn('python3 -I checker/scripts/instruction_check.py', text)
        self.assertIn('--root caller --retired checker/instruction-check/retired.txt', text)

    def test_caller_and_check_are_sibling_checkouts(self):
        # A caller that tracks a folder with the name of the check folder keeps
        # its files: the check is never checked out inside the caller.
        text = WORKFLOW.read_text()
        paths = [line.strip().split(':', 1)[1].strip() for line in text.splitlines()
                 if line.strip().startswith('path:')]
        self.assertEqual(paths, ['caller', 'checker'])
        self.assertNotIn('.instruction-check', text)

    def test_commit_of_the_workflow_comes_from_the_caller_file(self):
        lines = WORKFLOW.read_text().splitlines()
        start = next(i for i, line in enumerate(lines) if line.strip() == '- name: Find the commit of this workflow')
        run = next(i for i in range(start, len(lines)) if lines[i].strip() == 'run: |')
        body = []
        for line in lines[run + 1:]:
            if line.strip() and not line.startswith('          '):
                break
            body.append(line)
        script = textwrap.dedent('\n'.join(body))
        sha = 'c' * 40
        with tempfile.TemporaryDirectory() as directory:
            caller = Path(directory) / 'caller/.github/workflows/instruction-check.yml'
            caller.parent.mkdir(parents=True)
            caller.write_text(f'jobs:\n  check:\n    uses: fintermobilityas/review/.github/workflows/instruction-check.yml@{sha}\n')
            output = Path(directory) / 'output'
            env = os.environ | {'GITHUB_OUTPUT': str(output), 'CALLER_REPOSITORY': REPO,
                                'CALLER_REF': f'{REPO}/.github/workflows/instruction-check.yml@refs/pull/1/merge'}
            other = 'd' * 40
            for context, expected in [
                    ('{}', sha),
                    (json.dumps({'workflow_sha': other, 'workflow_repository': REPO}), sha),
                    (json.dumps({'workflow_sha': other, 'workflow_repository': 'fintermobilityas/review'}), other)]:
                output.write_text('')
                result = subprocess.run(['bash', '--noprofile', '--norc', '-e', '-o', 'pipefail', '-c', script],
                                        cwd=directory, env=env | {'JOB_CONTEXT': context}, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(output.read_text(), f'ref={expected}\n')
            # A commented old pin above the active call is not the active value.
            old = 'e' * 40
            caller.write_text('jobs:\n  check:\n'
                              f'    # uses: fintermobilityas/review/.github/workflows/instruction-check.yml@{old}\n'
                              f'    uses: "fintermobilityas/review/.github/workflows/instruction-check.yml@{sha}" # v1\n')
            output.write_text('')
            result = subprocess.run(['bash', '--noprofile', '--norc', '-e', '-o', 'pipefail', '-c', script],
                                    cwd=directory, env=env | {'JOB_CONTEXT': '{}'}, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(output.read_text(), f'ref={sha}\n')
            caller.write_text(f'jobs: {{}}\n# uses: fintermobilityas/review/.github/workflows/instruction-check.yml@{old}\n')
            result = subprocess.run(['bash', '--noprofile', '--norc', '-e', '-o', 'pipefail', '-c', script],
                                    cwd=directory, env=env | {'JOB_CONTEXT': '{}'}, text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
