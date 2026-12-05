#!/usr/bin/env python3
"""Compile the Java code of a guide.json that is marked for compilation.

Usage: check_java.py GUIDE [--run]

That is every code block with "compile": true and the answerCode of every
exercise or exam problem with "answerCompile": true. Each one is compiled on
its own, in a file named after its public type. Without a working javac the
check is reported as skipped (exit 0); format or compile errors exit 1.

Nothing is executed unless two opt-ins agree: the exercise has "run": true
and the command has --run. Then its answerCode is compiled and run in a new
temporary folder, as the leader of a new session, with sampleInput on
stdin, a time limit, a size cap per output file, headless AWT and only a
few environment variables. Every line of sampleOutput must end a printed
line, in order. Afterwards the whole process group is killed, so children
it started die too, but a process that detaches itself (setsid, nohup) can
escape. This is not a sandbox: the program runs with the permissions of
whoever runs this script. "run": true is written by the model, so the real
gate is a person reading the code and saying yes before --run.
"""

import os
import re
import shutil
import signal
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

try:
    import resource
except ImportError:  # not POSIX: output is then capped only by the time limit
    resource = None

TIMEOUT_SECONDS = 60
RUN_TIMEOUT_SECONDS = 10
OUTPUT_LIMIT = 1_000_000
CLIP = 2_000
JAVA_FLAGS = (
    "-Xmx256m",
    "-XX:-UsePerfData",
    "-Djava.awt.headless=true",
    "-Dfile.encoding=UTF-8",
    "-Dstdout.encoding=UTF-8",
)
# What java and the common version managers need; secrets such as API keys stay out.
RUN_ENV = (
    "PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "JAVA_HOME", "JENV_ROOT", "JENV_VERSION",
    "SDKMAN_DIR", "TMPDIR", "TEMP", "TMP", "SYSTEMROOT",
)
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


class JavaUnavailable(RuntimeError):
    """There is no working java, so no program could be run."""


def all_exercises(guide: dict) -> list[tuple[str, dict]]:
    """(location, exercise) for the exercises of every module and the exam problems."""
    found = [
        (f"modules[{m}].exercises[{e}]", exercise)
        for m, module in enumerate(guide["modules"])
        for e, exercise in enumerate(module["exercises"])
    ]
    problems = guide["exam"].get("problems", [])
    return found + [(f"exam.problems[{p}]", problem) for p, problem in enumerate(problems)]


def answer_place(where: str, exercise: dict) -> str:
    return f"{where}.answerCode (exercise {exercise['id']})"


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
        (answer_place(where, exercise), exercise["answerCode"])
        for where, exercise in all_exercises(guide)
        if exercise.get("answerCompile")
    ]
    return blocks + answers


def run_targets(guide: dict) -> list[tuple[str, str, str, str]]:
    """(location, code, sampleInput, sampleOutput) of every answer marked run."""
    return [
        (answer_place(where, ex), ex["answerCode"], ex.get("sampleInput", ""), ex["sampleOutput"])
        for where, ex in all_exercises(guide)
        if ex.get("run")
    ]


def file_name(code: str) -> str:
    """Name the source file after the top-level public type, as javac requires."""
    bare = COMMENT_OR_LITERAL.sub(" ", code)
    for found in PUBLIC_TYPE.finditer(bare):
        before = bare[: found.start()]
        if before.count("{") == before.count("}"):
            return f"{found.group(1)}.java"
    return "Snippet.java"


def require_tool(name: str, unavailable: type) -> str:
    path = shutil.which(name)
    if not path:
        raise unavailable(f"{name} not found on PATH")
    # A version-manager shim can exist while no JDK is behind it.
    try:
        done = subprocess.run([path, "-version"], capture_output=True, timeout=TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise unavailable(f"{name} does not run: {error}") from error
    if done.returncode != 0:
        raise unavailable(f"{name} -version failed with exit {done.returncode}")
    return path


def require_javac() -> str:
    return require_tool("javac", JavacUnavailable)


def require_java() -> str:
    return require_tool("java", JavaUnavailable)


def compile_in(javac: str, folder: str, code: str) -> tuple[str, str | None]:
    """Write one source into `folder` and compile it. Return (file name, diagnostics)."""
    name = file_name(code)
    (Path(folder) / name).write_text(code, encoding="utf-8")
    command = [javac, "-encoding", "UTF-8", "-proc:none", "-cp", ".", "-d", ".", name]
    try:
        done = subprocess.run(command, cwd=folder, capture_output=True, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        return name, f"javac timed out after {TIMEOUT_SECONDS} s"
    if done.returncode == 0:
        return name, None
    output = (done.stderr + done.stdout).decode("utf-8", errors="replace").strip()
    return name, output or f"javac failed with exit {done.returncode}"


def compile_error(javac: str, code: str) -> str | None:
    """Compile one source in an empty folder. Return the diagnostics, if any."""
    with tempfile.TemporaryDirectory() as folder:
        return compile_in(javac, folder, code)[1]


# ── Running answers marked run ──────────────────────────────────────────────


def run_env() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if key in RUN_ENV}


def limit_output() -> None:
    """In the child, before java starts: no file it writes grows past OUTPUT_LIMIT."""
    resource.setrlimit(resource.RLIMIT_FSIZE, (OUTPUT_LIMIT, OUTPUT_LIMIT))


def clip(text: str) -> str:
    text = text.strip()
    return text if len(text) <= CLIP else text[:CLIP] + "\n[…]"


def read_text(path: Path) -> str:
    with path.open("rb") as stream:
        return stream.read(OUTPUT_LIMIT).decode("utf-8", errors="replace")


def kill_group(process: subprocess.Popen) -> None:
    """Stop the program and every process it started in its session."""
    if hasattr(os, "killpg"):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        process.kill()
    process.wait()


def run_group(command: list[str], folder: str, given: str, out, err, timeout: int) -> int | None:
    """Run `command` as the leader of a new session. Return its exit code, or None on timeout.

    The whole process group is killed afterwards, also after a normal exit, so a
    child it started does not outlive it. A process that leaves the group on
    purpose (setsid, nohup and the like) can still escape.
    """
    process = subprocess.Popen(
        command, cwd=folder, stdin=subprocess.PIPE, stdout=out, stderr=err, env=run_env(),
        preexec_fn=limit_output if resource else None, start_new_session=True,
    )
    try:
        process.communicate(given.encode("utf-8"), timeout=timeout)
        return process.returncode
    except subprocess.TimeoutExpired:
        return None
    finally:
        kill_group(process)


def capped(paths: tuple[Path, ...]) -> list[str]:
    # The JVM ignores SIGXFSZ: at the cap its writes fail quietly, so look at the sizes.
    return [path.name for path in paths if path.stat().st_size >= OUTPUT_LIMIT]


def execute(java: str, folder: str, main_class: str, given: str, timeout: int) -> tuple[str | None, str]:
    """Run a compiled class in `folder`. Return (problem or None, what it printed)."""
    out_path, err_path = Path(folder) / "stdout.txt", Path(folder) / "stderr.txt"
    command = [java, *JAVA_FLAGS, "-cp", ".", main_class]
    with out_path.open("wb") as out, err_path.open("wb") as err:
        code = run_group(command, folder, given, out, err, timeout)
    if code is None:
        return (
            f"did not finish in {timeout} s and was stopped; if it reads input, "
            "check that sampleInput has every line it reads"
        ), ""
    full = capped((out_path, err_path))
    if full:
        return f"wrote {OUTPUT_LIMIT} bytes or more to {', '.join(full)}, the cap per file, and was cut off", ""
    output = read_text(out_path)
    if code == 0:
        return None, output
    return f"exited with code {code}:\n{clip(read_text(err_path))}", output


def expected_lines(text: str) -> list[str]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return [line.rstrip() for line in lines if line.strip()]


def missing_line(expected: str, actual: str) -> str | None:
    """The first line of `expected` that `actual` lacks after the previous one, or None.

    A printed line matches when it ends with the expected line, so a prompt
    before it is allowed but more text after it is not.
    """
    output = "\n".join(line.rstrip() for line in actual.replace("\r\n", "\n").split("\n"))
    position = 0
    for line in expected_lines(expected):
        found = re.compile(re.escape(line) + r"(?=\n|$)").search(output, position)
        if not found:
            return line
        position = found.end()
    return None


def run_error(javac: str, java: str, target: tuple, timeout: int) -> str | None:
    _, code, given, expected = target
    with tempfile.TemporaryDirectory() as folder:
        name, problem = compile_in(javac, folder, code)
        if problem:
            return problem
        if name == "Snippet.java":
            return "to run it, the answer needs a public class with main"
        problem, output = execute(java, folder, name[: -len(".java")], given, timeout)
    if problem:
        return problem
    line = missing_line(expected, output)
    if line is None:
        return None
    return f"the output lacks the sampleOutput line {line!r}. It printed:\n{clip(output)}"


def run_check(guide: dict, timeout: int = RUN_TIMEOUT_SECONDS) -> list[str]:
    """Run every answer marked run and return one error per failure.

    Raises JavaUnavailable or JavacUnavailable when there is something to run
    and no working java or javac.
    """
    targets = run_targets(guide)
    if not targets:
        return []
    java = require_java()
    javac = require_javac()
    results = [(target[0], run_error(javac, java, target, timeout)) for target in targets]
    return [f"{where}: {problem}" for where, problem in results if problem]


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


def programs(targets: list) -> str:
    return f"{len(targets)} program{'' if len(targets) == 1 else 's'}"


def print_errors(errors: list[str]) -> bool:
    for error in errors:
        print(f"error: {error}", file=sys.stderr)
    return bool(errors)


def report_compile(guide: dict) -> bool:
    """Compile and print the result. Return True if something failed."""
    blocks = compile_blocks(guide)
    try:
        errors = check_java(guide)
    except JavacUnavailable as reason:
        print(f"SKIPPED: {reason}; {counted(blocks)} not compiled")
        return False
    if not errors:
        print(f"{counted(blocks)} compiled without errors")
    return print_errors(errors)


def report_run(guide: dict, run: bool) -> bool:
    """Run the answers marked run, only with --run. Return True if one failed."""
    targets = run_targets(guide)
    if not targets:
        return False
    if not run:
        verb = "was" if len(targets) == 1 else "were"
        print(f"note: {programs(targets)} marked run {verb} not run; read the code, then pass --run")
        return False
    try:
        errors = run_check(guide)
    except (JavaUnavailable, JavacUnavailable) as reason:
        print(f"SKIPPED: {reason}; {programs(targets)} not run")
        return False
    if not errors:
        print(f"{programs(targets)} ran and printed their sampleOutput")
        return False
    print_errors(errors)
    print(f"{len(errors)} of {programs(targets)} failed", file=sys.stderr)
    return True


def main(argv: list[str] | None = None) -> int:
    flags = {"--run": "also run each answer marked run, with its sampleInput; runs code on this machine"}
    guide, args = read_valid_guide(argv, "Compile the Java blocks of a guide.json.", flags)
    if guide is None:
        return 1
    try:
        compile_failed = report_compile(guide)
        run_failed = report_run(guide, args.run)
    except OSError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 1 if compile_failed or run_failed else 0


if __name__ == "__main__":
    sys.exit(main())
