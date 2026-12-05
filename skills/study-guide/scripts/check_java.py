#!/usr/bin/env python3
"""Compile the Java code of a guide.json that is marked for compilation.

Usage: check_java.py GUIDE

That is every code block with "compile": true and the answerCode of every
exercise with "answerCompile": true. Each one is compiled on its own, in a
file named after its public type. Nothing is executed. Without a working
javac the check is reported as skipped (exit 0); format or compile errors
exit 1.
"""

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

if sys.version_info < (3, 10):
    found = "{}.{}".format(*sys.version_info[:2])
    sys.exit(f"error: study-guide needs Python 3.10 or later (this is {found})")

# python3 -I leaves the script folder off sys.path. Importing a sibling must
# also not drop a __pycache__ folder into the skill.
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True

from validate import read_valid_guide

TIMEOUT_SECONDS = 60
COMMENT_OR_LITERAL = re.compile(
    r'"""(?:\\.|[^\\])*?"""|//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'',
    re.DOTALL,
)
PUBLIC_TYPE = re.compile(
    r"\bpublic\s+(?:(?:abstract|final|sealed|non-sealed|strictfp|static)\s+)*"
    r"(?:class|interface|enum|record|@\s*interface)\s+([\w$]+)"
)


class JavacUnavailable(RuntimeError):
    """There is no working javac, so nothing could be checked."""


def compile_blocks(guide: dict) -> list[tuple[str, str]]:
    """Return (location, code) for all code marked for compilation."""
    blocks = [
        (f"modules[{m}].lessons[{n}].blocks[{b}]", block["code"])
        for m, module in enumerate(guide["modules"])
        for n, lesson in enumerate(module["lessons"])
        for b, block in enumerate(lesson["blocks"])
        if block.get("compile")
    ]
    answers = [
        (
            f"modules[{m}].exercises[{e}].answerCode (exercise {exercise['id']})",
            exercise["answerCode"],
        )
        for m, module in enumerate(guide["modules"])
        for e, exercise in enumerate(module["exercises"])
        if exercise.get("answerCompile")
    ]
    return blocks + answers


def file_name(code: str) -> str:
    """Name the source file after the top-level public type, as javac requires."""
    bare = COMMENT_OR_LITERAL.sub(" ", code)
    for found in PUBLIC_TYPE.finditer(bare):
        before = bare[: found.start()]
        if before.count("{") == before.count("}"):
            return f"{found.group(1)}.java"
    return "Snippet.java"


def require_javac() -> str:
    javac = shutil.which("javac")
    if not javac:
        raise JavacUnavailable("javac not found on PATH")
    # A version-manager shim can exist while no JDK is behind it.
    try:
        done = subprocess.run(
            [javac, "-version"], capture_output=True, timeout=TIMEOUT_SECONDS
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise JavacUnavailable(f"javac does not run: {error}") from error
    if done.returncode != 0:
        raise JavacUnavailable(f"javac -version failed with exit {done.returncode}")
    return javac


def compile_error(javac: str, code: str) -> str | None:
    """Compile one source in an empty folder. Return the diagnostics, if any."""
    with tempfile.TemporaryDirectory() as folder:
        name = file_name(code)
        (Path(folder) / name).write_text(code, encoding="utf-8")
        command = [javac, "-encoding", "UTF-8", "-proc:none", "-cp", ".", "-d", ".", name]
        try:
            done = subprocess.run(
                command, cwd=folder, capture_output=True, timeout=TIMEOUT_SECONDS
            )
        except subprocess.TimeoutExpired:
            return f"javac timed out after {TIMEOUT_SECONDS} s"
    if done.returncode == 0:
        return None
    output = (done.stderr + done.stdout).decode("utf-8", errors="replace").strip()
    return output or f"javac failed with exit {done.returncode}"


def check_java(guide: dict) -> list[str]:
    """Return one error per block of a valid guide that does not compile.

    Raises JavacUnavailable when there are blocks to compile and no javac, so
    that an empty list always means "everything compiled".
    """
    blocks = compile_blocks(guide)
    if not blocks:
        return []
    javac = require_javac()
    results = [(where, compile_error(javac, code)) for where, code in blocks]
    return [f"{where}: {problem}" for where, problem in results if problem]


def counted(blocks: list) -> str:
    return f"{len(blocks)} block{'' if len(blocks) == 1 else 's'}"


def main(argv: list[str] | None = None) -> int:
    guide = read_valid_guide(argv, "Compile the Java blocks of a guide.json.")
    if guide is None:
        return 1
    blocks = compile_blocks(guide)
    try:
        errors = check_java(guide)
    except JavacUnavailable as reason:
        print(f"SKIPPED: {reason}; {counted(blocks)} not compiled")
        return 0
    except OSError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    for error in errors:
        print(f"error: {error}", file=sys.stderr)
    if errors:
        return 1
    print(f"{counted(blocks)} compiled without errors")
    return 0


if __name__ == "__main__":
    sys.exit(main())
