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


def tagged(kinds):
    """An object whose "t" picks one of the record checks in `kinds`."""

    def check(value, where):
        if not isinstance(value, dict):
            return [f"{where}: must be an object"]
        kind = value.get("t")
        if not isinstance(kind, str) or kind not in kinds:
            return [f"{where}.t: {kind!r} must be one of {', '.join(kinds)}"]
        return kinds[kind](value, where)

    return check


def repeated_values(values, where):
    """Values already used earlier in the same list: components key items on them."""
    seen, errors = set(), []
    for value in values:
        if value in seen:
            errors.append(f"{where}: {value!r} is already used in this list")
        seen.add(value)
    return errors


def distinct(check):
    """A list check whose items must also differ from each other."""
    return lambda value, where: check(value, where) or repeated_values(value, where)


def index_number(value, where):
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return []
    return [f"{where}: must be a whole number from 0"]


def cell_value(value, where):
    # A JSON 10.0 is the number 10 once on the page, so decimals go as text.
    if isinstance(value, int) and not isinstance(value, bool):
        return []
    if isinstance(value, str):
        return text(value, where)
    return [f'{where}: must be text or a whole number; write a decimal as text, such as "10.0"']


def method_row(value, where):
    errors = text(value, where)
    if errors or "=" not in value:
        return errors
    return [f"{where}: a method row names a method; put formulas and results in a note part"]


def pair(value, where):
    if isinstance(value, list) and len(value) == 2:
        return array(index_number)(value, where)
    return [f"{where}: must be [row, column]"]


def part(required, optional=None):
    return record({"t": text, **required}, optional)


uml = record(
    {"name": text},
    {"tag": text, "attrs": distinct(array(text)), "methods": distinct(array(method_row))},
)
cells_record = part(
    {"values": array(cell_value, 1)}, {"name": text, "mark": array(index_number), "index": boolean}
)
grid_record = part(
    {"rows": array(array(cell_value, 1), 1)},
    {"mark": array(pair), "head": array(text, 1), "side": array(text, 1)},
)
reference = record({"from": text}, {"to": text})
path = record({"label": text, "steps": array(text, 1)})


def cells(value, where):
    errors = cells_record(value, where)
    if errors:
        return errors
    size = len(value["values"])
    return [
        f"{where}.mark[{index}]: {mark} is outside the {size} cell(s)"
        for index, mark in enumerate(value.get("mark", []))
        if mark >= size
    ]


def grid_shape(value, where):
    rows = value["rows"]
    height, width = len(rows), len(rows[0])
    errors = []
    if any(len(row) != width for row in rows):
        errors.append(f"{where}.rows: every row must have the same length")
    errors += [
        f"{where}.mark[{index}]: {mark} is outside the {height}x{width} grid"
        for index, mark in enumerate(value.get("mark", []))
        if mark[0] >= height or mark[1] >= width
    ]
    for key, size in (("head", width), ("side", height)):
        if key in value and len(value[key]) != size:
            errors.append(f"{where}.{key}: needs {size} label(s), found {len(value[key])}")
    return errors


def grid(value, where):
    return grid_record(value, where) or grid_shape(value, where)


def keyed(item, key):
    """A list of objects whose `key` values must differ."""

    def check(value, where):
        errors = array(item, 1)(value, where)
        return errors or repeated_values([entry[key] for entry in value], where)

    return check


PARTS = {
    "classes": part({"items": array(uml, 1)}),
    "tree": part({"parent": uml, "kids": array(uml, 1)}, {"label": text}),
    "cells": cells,
    "grid": grid,
    "refs": part({"items": keyed(reference, "from")}),
    "steps": part({"items": array(text, 1)}),
    "branch": part({"test": text, "paths": keyed(path, "label")}),
    "note": part({"text": text}),
}

BLOCKS = {
    "p": block_record({"text": text}),
    "list": block_record({"items": array(text, 1)}),
    "code": block_record({"code": text}, {"compile": boolean}),
    "callout": block_record({"type": callout_type, "label": text, "text": text}),
    "diagram": block_record({"title": text, "parts": array(tagged(PARTS), 1)}),
}

block = tagged(BLOCKS)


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

EXERCISE = {
    "id": identifier,
    "num": number,
    "title": text,
    "prompt": text,
    "steps": array(text),
    "answer": text,
}
EXERCISE_OPTIONAL = {
    "code": text,
    "answerCode": text,
    "answerCompile": boolean,
    "rubric": array(text, 1),
    "sampleInput": text,
    "sampleOutput": text,
    "run": boolean,
    "added": boolean,
}


def exercise_rules(value, where):
    """Rules between fields of an exercise or a writing problem."""
    errors = []
    if value.get("answerCompile") is True and "answerCode" not in value:
        errors.append(f"{where}.answerCode: is required when answerCompile is true")
    if value.get("run") is not True:
        return errors
    needed = {"answerCompile": value.get("answerCompile") is True, "sampleOutput": "sampleOutput" in value}
    return errors + [f"{where}.{key}: is required when run is true" for key, ok in needed.items() if not ok]


def with_rules(record_check):
    def check(value, where):
        errors = record_check(value, where)
        if not isinstance(value, dict):
            return errors
        return errors + exercise_rules(value, where)

    return check


exercise = with_rules(record(EXERCISE, EXERCISE_OPTIONAL))
# A writing problem of the mock exam always shows a rubric and a sample output.
problem = with_rules(
    record({**EXERCISE, "rubric": array(text, 1), "sampleOutput": text}, EXERCISE_OPTIONAL)
)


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
            },
            {"level": identifier, "tags": distinct(array(identifier, 1))},
        ),
        "modules": array(module, 1),
        "exam": record({"questions": array(question, 1)}, {"problems": array(problem, 1)}),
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
    exam = guide.get("exam")
    problems = list(objects(exam.get("problems"), "exam.problems")) if isinstance(exam, dict) else []
    # Exercise ids key the saved progress, so they are unique across the guide.
    return repeated(modules, "num") + repeated(exercises + problems, "id")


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


def read_valid_guide(argv, description, flags=None):
    """Parse GUIDE and the optional on/off `flags` ({name: help}).

    Return (guide, args), with guide None after printing the errors.
    """
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("guide", type=Path, help="path to guide.json")
    for name, help_text in (flags or {}).items():
        parser.add_argument(name, action="store_true", help=help_text)
    try:
        args = parser.parse_args(argv)
        guide = load_guide(args.guide)
    except SystemExit as stop:
        # argparse exits 2 on bad usage; every error of these CLIs exits 1.
        if not stop.code:
            raise
        return None, None
    except (ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return None, None
    errors = validate(guide)
    for error in errors:
        print(f"error: {error}", file=sys.stderr)
    return (None if errors else guide), args


def main(argv: list[str] | None = None) -> int:
    guide, _ = read_valid_guide(argv, "Check the format of a guide.json.")
    if guide is None:
        return 1
    print("guide is valid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
