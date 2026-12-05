#!/usr/bin/env python3
"""Check that a guide.json follows the study-guide format.

Usage: validate.py GUIDE

Prints one "location: problem" line per error and exits 1 if there is any.

A check is a function (value, where) -> list of errors. The format below is
built from a few such functions, so a wrong type always becomes an error.
"""

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

if sys.version_info < (3, 10):
    found = "{}.{}".format(*sys.version_info[:2])
    sys.exit(f"error: study-guide needs Python 3.10 or later (this is {found})")

ID = re.compile(r"[a-z0-9-]+")
COLOR = re.compile(r"#[0-9A-Fa-f]{6}")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
SURROGATE = re.compile("[\ud800-\udfff]")
CALLOUTS = ("why", "tip", "warn", "success")


def text(value, where):
    if not isinstance(value, str) or not value.strip():
        return [f"{where}: must be a non-empty string"]
    if SURROGATE.search(value):
        return [f"{where}: contains an unpaired surrogate character"]
    return []


def boolean(value, where):
    return [] if isinstance(value, bool) else [f"{where}: must be true or false"]


def is_positive_int(value):
    # bool is a subclass of int, and true is not a number here.
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def number(value, where):
    return [] if is_positive_int(value) else [f"{where}: must be a positive integer"]


def pages(value, where):
    if is_positive_int(value):
        return []
    if isinstance(value, str) and value.strip():
        # Same checks as any other text, so an unpaired surrogate is caught here.
        return text(value, where)
    return [f'{where}: must be a page number or a string such as "3-7"']


def matching(pattern, expected):
    def check(value, where):
        if isinstance(value, str) and pattern.fullmatch(value):
            return []
        return [f"{where}: {value!r} must {expected}"]

    return check


identifier = matching(ID, f"match ^{ID.pattern}$")
color = matching(COLOR, "be a color written as #RRGGBB")


def exam_date(value, where):
    problem = [f"{where}: {value!r} must be null or a real date written as YYYY-MM-DD"]
    # fromisoformat alone also accepts forms such as 20261220.
    if not isinstance(value, str) or not DATE.fullmatch(value):
        return problem
    try:
        date.fromisoformat(value)
    except ValueError:
        return problem
    return []


def nullable(check):
    return lambda value, where: [] if value is None else check(value, where)


def array(item, minimum=0):
    def check(value, where):
        if not isinstance(value, list):
            return [f"{where}: must be a list"]
        if len(value) < minimum:
            return [f"{where}: needs at least {minimum} item(s), found {len(value)}"]
        return [
            error
            for index, entry in enumerate(value)
            for error in item(entry, f"{where}[{index}]")
        ]

    return check


def key_errors(value, key, check, required, where):
    path = f"{where}.{key}" if where else key
    if key in value:
        return check(value[key], path)
    return [f"{path}: is missing"] if key in required else []


def record(required, optional=None):
    """An object with exactly these keys. The top level has an empty location."""
    checks = {**required, **(optional or {})}

    def check(value, where):
        if not isinstance(value, dict):
            return [f"{where or 'guide'}: must be an object"]
        prefix = f"{where}." if where else ""
        errors = [f"{prefix}{key}: unknown key" for key in value if key not in checks]
        for key, item in checks.items():
            errors += key_errors(value, key, item, required, where)
        return errors

    return check


def block_record(required, optional=None):
    return record({"t": text, **required}, {"added": boolean, **(optional or {})})


def callout_type(value, where):
    if value in CALLOUTS:
        return []
    return [f"{where}: {value!r} must be one of {', '.join(CALLOUTS)}"]


BLOCKS = {
    "p": block_record({"text": text}),
    "list": block_record({"items": array(text, 1)}),
    "code": block_record({"code": text}, {"compile": boolean}),
    "callout": block_record({"type": callout_type, "label": text, "text": text}),
}


def block(value, where):
    if not isinstance(value, dict):
        return [f"{where}: must be an object"]
    kind = value.get("t")
    if not isinstance(kind, str) or kind not in BLOCKS:
        return [f"{where}.t: {kind!r} must be one of {', '.join(BLOCKS)}"]
    return BLOCKS[kind](value, where)


option = record({"label": text, "correct": boolean, "feedback": text})


def options(value, where):
    errors = array(option, 2)(value, where)
    if not isinstance(value, list):
        return errors
    correct = sum(isinstance(o, dict) and o.get("correct") is True for o in value)
    if correct != 1:
        errors.append(f"{where}: needs exactly one correct option, found {correct}")
    return errors


question = record({"text": text, "options": options}, {"code": text, "added": boolean})

exercise_record = record(
    {
        "id": identifier,
        "num": number,
        "title": text,
        "prompt": text,
        "steps": array(text),
        "answer": text,
    },
    {"code": text, "answerCode": text, "answerCompile": boolean, "added": boolean},
)


def exercise(value, where):
    errors = exercise_record(value, where)
    if not isinstance(value, dict):
        return errors
    if value.get("answerCompile") is True and "answerCode" not in value:
        errors.append(f"{where}.answerCode: is required when answerCompile is true")
    return errors


module = record(
    {
        "num": number,
        "title": text,
        "lead": text,
        "label": text,
        "sources": array(record({"file": text, "pages": pages}), 1),
        "preQuestion": record({"question": text, "reveal": text}, {"added": boolean}),
        "lessons": array(record({"title": text, "blocks": array(block, 1)}), 1),
        "exercises": array(exercise),
        "quiz": array(question, 1),
    },
    {"titleItalic": text},
)

GUIDE = record(
    {
        "meta": record(
            {
                "id": identifier,
                "title": text,
                "subject": text,
                "student": nullable(text),
                "examDate": nullable(exam_date),
                "color": color,
            }
        ),
        "modules": array(module, 1),
        "exam": record({"questions": array(question, 1)}),
    }
)


def objects(value, where):
    """Yield (object, location) for the objects of a list, skipping anything else."""
    if not isinstance(value, list):
        return
    for index, entry in enumerate(value):
        if isinstance(entry, dict):
            yield entry, f"{where}[{index}]"


def repeated(entries, key):
    """Report values of `key` already used by an earlier (object, location) entry."""
    seen = {}
    errors = []
    for entry, where in entries:
        value = entry.get(key)
        if not isinstance(value, (str, int)):
            continue
        if value in seen:
            errors.append(f"{where}.{key}: {value!r} is already used by {seen[value]}")
        seen.setdefault(value, where)
    return errors


def duplicate_errors(guide):
    if not isinstance(guide, dict):
        return []
    modules = list(objects(guide.get("modules"), "modules"))
    exercises = [
        found
        for entry, where in modules
        for found in objects(entry.get("exercises"), f"{where}.exercises")
    ]
    # Exercise ids key the saved progress, so they are unique across the guide.
    return repeated(modules, "num") + repeated(exercises, "id")


def validate(guide: dict) -> list[str]:
    """Return the errors of a parsed guide. An empty list means it is valid."""
    return GUIDE(guide, "") + duplicate_errors(guide)


def load_guide(path: Path):
    """Parse a guide file. Raises ValueError or OSError with a readable message."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except UnicodeDecodeError as error:
        raise ValueError(f"{path} is not valid UTF-8: {error}") from error
    except json.JSONDecodeError as error:
        raise ValueError(f"{path} is not valid JSON: {error}") from error
    except RecursionError as error:
        raise ValueError(f"{path} is nested too deeply to read") from error


def read_valid_guide(argv, description):
    """Parse the GUIDE argument. Return the guide, or None after printing errors."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("guide", type=Path, help="path to guide.json")
    try:
        args = parser.parse_args(argv)
        guide = load_guide(args.guide)
    except SystemExit as stop:
        # argparse exits 2 on bad usage; every error of these CLIs exits 1.
        if not stop.code:
            raise
        return None
    except (ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return None
    errors = validate(guide)
    for error in errors:
        print(f"error: {error}", file=sys.stderr)
    return None if errors else guide


def main(argv: list[str] | None = None) -> int:
    if read_valid_guide(argv, "Check the format of a guide.json.") is None:
        return 1
    print("guide is valid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
