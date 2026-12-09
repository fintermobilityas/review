#!/usr/bin/env python3
"""Check the agent instruction files of a repository. No model is used.

This is the shared CI step of ADR-0005, decision 4, of fintermobilityas/company.
Run it in the root of the checkout of the repository to check:

    python3 instruction_check.py --retired retired.txt [--products-dir DIR] [--repo OWNER/NAME]

Instruction files
-----------------
The tracked files (``git ls-files``) named ``AGENTS.md`` or ``CLAUDE.md`` in any
folder, ``.github/review-instructions.md``, and each Markdown file in a folder
that holds a ``SKILL.md`` or below it (a skill and its reference files).

Checks
------
1. Paths. A relative path that an instruction file names must exist.
   A path is one of these, outside fenced code blocks:

   - the target of a Markdown link or image, ``[text](target)``, or of a link
     definition, ``[id]: target``. The target is relative to the folder of the
     file; a target that starts with ``/`` is relative to the repository root,
     as on GitHub. ``#anchor`` and ``?query`` are removed first.
   - a code span with no spaces, such as ``docs/adr/0001-x.md``, that holds a
     ``/`` and either ends in a known file extension or starts with a folder or
     file that exists in the repository root or in the folder of the file. A
     trailing ``:12`` or ``#L12`` is removed first. The span exists when it is
     a path from the folder of the file or from the repository root, or when it
     is the end of the path of a tracked file or folder: the text often names
     a file from its project folder (``DnnEngine/DnnEngine.cpp`` for
     ``src/nativesdk/DnnEngine/DnnEngine.cpp``).

   A code span is not a path when it starts with ``/`` (an absolute path), or
   when its first part is a host name such as ``github.com``, the owner of the
   repository or the name of another repository. No code span of a line is
   checked when the line names another repository: ``OWNER/OTHER``, a sibling
   checkout ``../other``, or, when ``--products-dir`` is given, the name of a
   repository in ``docs/products.json`` of company that is not also a top-level
   file or folder here. So "``docs/x.md`` of fintermobilityas/company" and
   "In youpayv2, run ``tools/x.py``" are not checked. A bare file name without
   a ``/`` in a code span is not checked: the text often names a file of another
   repository or a file that must not exist (``CLAUDE.md``).

   No candidate is checked when it is a URL (it has a scheme, such as
   ``https:`` or ``mailto:``), when it is only an anchor, when it holds ``<``,
   ``>``, ``*``, ``{``, ``}``, ``$`` or ``...`` (a placeholder or pattern), when
   it starts with ``..`` or ``~`` (outside the repository), or when
   ``git check-ignore`` says the path is ignored (build output).

2. Products block. The block between ``<!-- company-products:begin -->`` and
   ``<!-- company-products:end -->`` of the root ``AGENTS.md`` must be the block
   that ``scripts/products.py`` of fintermobilityas/company writes. The step
   runs ``python3 scripts/products.py --check-block AGENTS.md --repo OWNER/NAME``
   from ``--products-dir``, which holds that script and ``docs/products.json``.
   Exits of that script: 0, the block is current; 1, the block is stale (a
   fault, and the difference goes to the log); 3, AGENTS.md has no block, and
   4, the repository is not in ``docs/products.json`` (both a notice: nothing
   to check; some repositories must never get a block). Exit 2 (a usage error)
   or any other exit fails the check with "Cannot check the products block".
   Without ``--products-dir`` the check is skipped with a notice.

3. Retired sentences. No instruction file holds an entry of the list of retired
   shared sentences (``--retired``). See that file for its format.

4. CLAUDE.md. The repository tracks no file named ``CLAUDE.md``.

Output: one GitHub annotation for each fault, a summary, and the summary in
``$GITHUB_STEP_SUMMARY`` when it is set. Exit 0 when each check passes, 1 when
a check fails, 2 when the step cannot run (for example, no git repository).
"""

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from urllib.parse import unquote

KNOWN_EXTENSIONS = frozenset("""
    md mdx txt rst adoc json jsonc yml yaml toml ini cfg conf env lock xml plist xcconfig
    py sh bash ps1 psm1 bat cmd rs go rb java kt kts gradle swift m mm c cc cpp cxx h hh hpp
    cs csproj fsproj vbproj sln slnx props targets nuspec ts tsx js jsx mjs cjs vue svelte
    html htm css scss sass less sql proto graphql cmake mk dockerfile tf bicep http
    png jpg jpeg gif svg webp ico pdf csv tsv
""".split())
HOSTS = frozenset({"github.com", "gitlab.com", "raw.githubusercontent.com", "ghcr.io", "docker.io"})
PLACEHOLDER = re.compile(r"[<>*{}$]|\.\.\.")
FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
INLINE_LINK = re.compile(r"\]\(\s*([^()\s]+)(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)")
LINK_DEFINITION = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*(\S+)")
CODE_SPAN = re.compile(r"(?<!`)`([^`\s]+)`(?!`)")
PATH_TOKEN = re.compile(r"^[A-Za-z0-9._@+\-/]+$")
LINE_SUFFIX = re.compile(r"(?::\d+(?:-\d+)?|#L\d+(?:-L?\d+)?)$")
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")
SIBLING_FOLDER = re.compile(r"(?<![\w./])\.\./[A-Za-z0-9_\-][A-Za-z0-9_.\-]*")
PRODUCTS_BEGIN = "<!-- company-products:begin"
# Exits of products.py --check-block that mean there is nothing to check.
SKIP_EXITS = {3: "AGENTS.md has no products block.",
              4: "the repository is not in docs/products.json of fintermobilityas/company."}


@dataclass(frozen=True)
class Fault:
    check: str
    file: str
    line: int
    message: str


def git(root, *args, stdin=None):
    return subprocess.run(["git", "-C", str(root), *args], input=stdin, text=True,
                          capture_output=True, check=False)


def tracked_files(root):
    result = git(root, "ls-files", "-z")
    if result.returncode != 0:
        raise RuntimeError(f"git ls-files failed: {result.stderr.strip()}")
    return sorted(name for name in result.stdout.split("\0") if name)


def instruction_files(files):
    """Return the instruction files among the tracked files, in order."""
    skill_dirs = {str(PurePosixPath(name).parent) for name in files
                  if PurePosixPath(name).name == "SKILL.md"}

    def in_skill(name):
        return any(parent in skill_dirs for parent in map(str, PurePosixPath(name).parents))

    return [name for name in files
            if PurePosixPath(name).name in ("AGENTS.md", "CLAUDE.md")
            or name == ".github/review-instructions.md"
            or (name.endswith(".md") and in_skill(name))]


def read_text(root, name):
    try:
        return (root / name).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def outside_fences(text):
    """Yield (line number, line) for each line outside fenced code blocks."""
    fence = None
    for number, line in enumerate(text.splitlines(), 1):
        match = FENCE.match(line)
        if fence is None and match:
            fence = match.group(1)[0] * 3
        elif fence is not None and match and match.group(1).startswith(fence):
            fence = None
        elif fence is None:
            yield number, line


def link_targets(line):
    targets = INLINE_LINK.findall(line)
    match = LINK_DEFINITION.match(line)
    if match:
        targets.append(match.group(1))
    return targets


class Context:
    """What the path check knows about the repository."""

    def __init__(self, root, files, repo=None, sibling_names=()):
        self.root = Path(root)
        self.owner, self.name = (repo.split("/", 1) if repo and "/" in repo else (None, None))
        self.files = files
        self._tails = None
        top = {name.split("/", 1)[0] for name in files}
        siblings = sorted(n for n in sibling_names if n and n != self.name and n not in top)
        self.sibling = (re.compile(r"(?<![\w.\-/])(?:" + "|".join(map(re.escape, siblings)) + r")(?![\w\-]|\.\w)",
                                   re.IGNORECASE) if siblings else None)
        self.siblings = {n.lower() for n in siblings}
        self.owner_repo = (re.compile(rf"(?<![\w.\-]){re.escape(self.owner)}/([A-Za-z0-9_.\-]+)")
                           if self.owner else None)

    def names_other_repository(self, line):
        """True when the line names another repository: OWNER/OTHER, ../OTHER or a sibling name."""
        if SIBLING_FOLDER.search(line):
            return True
        if self.owner_repo and any(found.rstrip(".") != self.name for found in self.owner_repo.findall(line)):
            return True
        return bool(self.sibling and self.sibling.search(line))

    @property
    def tails(self):
        """Each tracked file and folder, and each end of its path, so that a code
        span may name a path from a project folder ("DnnEngine/x.cpp")."""
        if self._tails is None:
            paths = set(self.files)
            for name in self.files:
                parent = PurePosixPath(name).parent
                while str(parent) != ".":
                    paths.add(str(parent))
                    parent = parent.parent
            self._tails = {"/".join(parts[start:]) for parts in (path.split("/") for path in paths)
                           for start in range(len(parts))}
        return self._tails

    def inside(self, path):
        try:
            (self.root / path).resolve(strict=False).relative_to(self.root.resolve())
        except ValueError:
            return False
        return True

    def exists(self, path):
        return os.path.lexists(self.root / path)


def candidates(context, name, text):
    """Yield (line, shown path, [paths relative to the root], tail allowed) for each path to check."""
    root = context.root
    folder = PurePosixPath(name).parent
    for number, line in outside_fences(text):
        for target in link_targets(CODE_SPAN.sub("", line)):
            target = unquote(target.split("#", 1)[0].split("?", 1)[0])
            if (not target or SCHEME.match(target) or target.startswith(("//", "..", "~"))
                    or PLACEHOLDER.search(target)):
                continue
            path = target.lstrip("/") if target.startswith("/") else str(folder / target)
            if path:
                yield number, target, [path], False
        if context.names_other_repository(line):
            continue
        for token in CODE_SPAN.findall(line):
            token = LINE_SUFFIX.sub("", token)
            if token.startswith("./"):
                token = token[2:]
            if (not PATH_TOKEN.match(token) or "/" not in token or token.startswith(("/", "..", "~"))
                    or "//" in token or PLACEHOLDER.search(token)):
                continue
            first = token.split("/", 1)[0]
            if first in HOSTS or first == context.owner or first.lower() in context.siblings:
                continue
            last = token.rstrip("/").rsplit("/", 1)[-1]
            extension = last.rsplit(".", 1)[-1].lower() if "." in last.strip(".") else ""
            known_start = os.path.lexists(root / first) or os.path.lexists(root / folder / first)
            if extension in KNOWN_EXTENSIONS or known_start:
                paths = [token] if folder == PurePosixPath(".") else [str(folder / token), token]
                yield number, token, paths, True


def check_paths(context, names):
    root = context.root
    missing = []
    for name in names:
        text = read_text(root, name)
        if text is None:
            continue
        for number, shown, paths, tail in candidates(context, name, text):
            inside = [path for path in paths if context.inside(path)]
            if not inside or any(context.exists(path) for path in inside):
                continue
            if tail and shown.rstrip("/") in context.tails:
                continue
            missing.append((name, number, shown, inside))
    if not missing:
        return []
    every = sorted({path for *_, paths in missing for path in paths})
    result = git(root, "check-ignore", "--stdin", stdin="\n".join(every) + "\n")
    if result.returncode not in (0, 1):
        raise RuntimeError(f"git check-ignore failed: {result.stderr.strip()}")
    ignored = set(result.stdout.splitlines())
    return [Fault("path", name, number, f"The path `{shown}` does not exist in the repository.")
            for name, number, shown, paths in missing if not ignored.intersection(paths)]


def load_retired(path):
    """Return [(entry, compiled pattern, reason)] from the list of retired sentences."""
    # The reason of an entry is the comment lines directly above it; a blank line
    # ends a comment that belongs to no entry, such as the header of the file.
    entries, reason = [], []
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            reason = []
            continue
        if line.startswith("#"):
            reason.append(line.lstrip("#").strip())
            continue
        if line.startswith("re:"):
            pattern = re.compile(line[3:].strip(), re.MULTILINE)
        else:
            pattern = re.compile(r"\s+".join(map(re.escape, line.split())), re.IGNORECASE)
        entries.append((line, pattern, " ".join(part for part in reason if part)))
        reason = []
    return entries


def check_retired(root, names, retired):
    faults = []
    for name in names:
        text = read_text(root, name)
        if text is None:
            continue
        for entry, pattern, reason in retired:
            for match in pattern.finditer(text):
                line = text.count("\n", 0, match.start()) + 1
                why = f" {reason}" if reason else ""
                faults.append(Fault("retired", name, line,
                                    f"Retired shared sentence: \"{match.group(0)}\".{why}"))
    return faults


def check_claude_md(files):
    return [Fault("claude-md", name, 1,
                  "Remove this CLAUDE.md and move its content into AGENTS.md (company ADR-0005, decision 2).")
            for name in files if PurePosixPath(name).name == "CLAUDE.md"]


def sibling_names(products_dir):
    """The names of the repositories in docs/products.json of company, when it is there."""
    if products_dir is None:
        return []
    try:
        data = json.loads((Path(products_dir) / "docs" / "products.json").read_text(encoding="utf-8"))
        return [str(repo.get("id", "")).rsplit("/", 1)[-1] for repo in data.get("repos", [])]
    except (OSError, ValueError, AttributeError):
        return []


def check_products(root, products_dir, repo):
    """Return (faults, notice, details)."""
    agents = root / "AGENTS.md"
    if products_dir is None:
        return [], "Products block not checked: no token for fintermobilityas/company was given.", ""
    if not agents.is_file():
        return [], "Products block not checked: the repository has no root AGENTS.md.", ""
    script = Path(products_dir) / "scripts" / "products.py"
    result = subprocess.run([sys.executable, "-I", str(script), "--check-block", str(agents), "--repo", repo],
                            text=True, capture_output=True, check=False, timeout=120)
    details = (result.stdout + result.stderr).strip()
    if result.returncode == 0:
        return [], None, details
    if result.returncode in SKIP_EXITS:
        return [], f"Products block not checked: {SKIP_EXITS[result.returncode]}", details
    text = read_text(root, "AGENTS.md") or ""
    line = next((n for n, value in enumerate(text.splitlines(), 1) if PRODUCTS_BEGIN in value), 1)
    if result.returncode != 1:
        # Exit 1 means a stale block. Exit 2 (a usage error) or any other exit
        # means the script did not run as expected.
        return [Fault("products", "AGENTS.md", line,
                      f"Cannot check the products block: scripts/products.py of fintermobilityas/company "
                      f"exited with {result.returncode}. See its output in the log.")], None, details
    return [Fault("products", "AGENTS.md", line,
                  "The products block differs from the block that scripts/products.py of "
                  "fintermobilityas/company writes. Write it again with --write-block of that script; "
                  "the log shows the difference and the command. Do not edit the block by hand.")
            ], None, details


def escape_data(value):
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def escape_property(value):
    return escape_data(value).replace(":", "%3A").replace(",", "%2C")


def run(root, retired_path, products_dir=None, repo=None, out=sys.stdout):
    root = Path(root)
    files = tracked_files(root)
    names = instruction_files(files)
    context = Context(root, files, repo, sibling_names(products_dir))
    faults = check_paths(context, names)
    product_faults, notice, details = check_products(root, products_dir, repo)
    faults += product_faults
    faults += check_retired(root, names, load_retired(retired_path))
    faults += check_claude_md(files)

    for fault in faults:
        print(f"::error file={escape_property(fault.file)},line={fault.line},"
              f"title={escape_property('Instruction check: ' + fault.check)}::{escape_data(fault.message)}", file=out)
    if notice:
        print(f"::notice title=Instruction check::{escape_data(notice)}", file=out)
    if details and product_faults:
        print("::group::Output of scripts/products.py --check-block", file=out)
        print(details, file=out)
        print("::endgroup::", file=out)

    counts = {check: sum(f.check == check for f in faults) for check in ("path", "products", "retired", "claude-md")}
    summary = ["## Instruction check", "",
               f"{len(names)} instruction files checked.", ""]
    labels = {"path": "Paths that do not exist", "products": "Stale products block",
              "retired": "Retired shared sentences", "claude-md": "CLAUDE.md files"}
    for check, label in labels.items():
        state = "skipped" if check == "products" and notice else (
            f"{counts[check]} fault(s)" if counts[check] else "pass")
        summary.append(f"- {label}: {state}")
    summary.append("")
    summary.append("Result: fail." if faults else "Result: pass.")
    if notice:
        summary += ["", notice]
    text = "\n".join(summary) + "\n"
    print(text, file=out, end="")
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        with open(step_summary, "a", encoding="utf-8") as handle:
            handle.write(text)
    return 1 if faults else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=".", help="the checkout to check (default: the current folder)")
    parser.add_argument("--retired", required=True, help="the list of retired shared sentences")
    parser.add_argument("--products-dir", help="a folder with scripts/products.py and docs/products.json of company")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"),
                        help="OWNER/NAME of the checked repository (default: $GITHUB_REPOSITORY)")
    args = parser.parse_args(argv)
    if args.products_dir and not args.repo:
        parser.error("--products-dir needs --repo or $GITHUB_REPOSITORY")
    try:
        return run(args.root, args.retired, args.products_dir, args.repo)
    except (RuntimeError, OSError, re.error) as error:
        print(f"::error title=Instruction check::{escape_data(str(error))}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
