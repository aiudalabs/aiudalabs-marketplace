#!/usr/bin/env python3
"""Build the standalone HTML study guide from a guide.json.

Usage: build_html.py GUIDE --out FILE

The guide is validated first; any error is printed and the script exits 1
without writing. The page is one file that opens with a double click: the
guide and its study plan are embedded as JSON and rendered by the page.
"""

import argparse
import html
import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path

if sys.version_info < (3, 10):
    found = "{}.{}".format(*sys.version_info[:2])
    sys.exit(f"error: study-guide needs Python 3.10 or later (this is {found})")

# python3 -I leaves the script folder off sys.path. Importing a sibling must
# also not drop a __pycache__ folder into the skill.
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True

from validate import load_guide, validate

TEMPLATE = Path(__file__).resolve().parent.parent / "assets" / "guide.html"
PLACEHOLDER = re.compile(r"__GUIDE_(TITLE|DATA)__")
WEEKDAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
MONTHS = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)
MOCK_EXAM = "Simulacro de examen"
FINAL_ITEMS = ("Repaso general", MOCK_EXAM)
SPARE_DAYS_ITEM = "Repaso: rehaz los quizzes que no llegaron al 70 %"
MODULE_ITEM = re.compile(r"Módulo (\d+)")
# Inside a <script> the JSON must never contain "</script" or "<!--".
JSON_ESCAPES = str.maketrans({"<": "\\u003c", ">": "\\u003e", "&": "\\u0026"})


def spanish_day(day: date) -> str:
    return f"{WEEKDAYS[day.weekday()]} {day.day} de {MONTHS[day.month - 1]}"


def module_item(num: int) -> str:
    return f"Módulo {num}"


def entry(when: str, day: date | None, items: list[str], end: date | None = None) -> dict:
    """A plan entry covering the days from `day` to `end` (default: just `day`)."""
    last = end or day
    return {
        "when": when,
        "date": day.isoformat() if day else None,
        "end": last.isoformat() if last else None,
        "items": items,
    }


def session_plan(nums: list[int]) -> list[dict]:
    plan = [entry(f"Sesión {i}", None, [module_item(n)]) for i, n in enumerate(nums, 1)]
    plan.append(entry(f"Sesión {len(nums) + 1}", None, list(FINAL_ITEMS)))
    return plan


def chunks(nums: list[int], parts: int) -> list[list[int]]:
    """Split nums into `parts` runs in order; the first runs take the remainder."""
    size, extra = divmod(len(nums), parts)
    runs, start = [], 0
    for index in range(parts):
        end = start + size + (1 if index < extra else 0)
        runs.append(nums[start:end])
        start = end
    return runs


def spare_entry(first: date, last: date) -> dict:
    when = spanish_day(first)
    if last > first:
        when = f"Del {when} al {spanish_day(last)}"
    return entry(when, first, [SPARE_DAYS_ITEM], end=last)


def dated_plan(nums: list[int], today: date, days: int) -> list[dict]:
    """days: study days before the exam, from today. The last one is the mock exam."""
    last_day = today + timedelta(days=days - 1)
    if days <= len(nums):
        runs = chunks(nums, days)
        plan = [
            entry(spanish_day(today + timedelta(days=i)), today + timedelta(days=i),
                  [module_item(n) for n in run])
            for i, run in enumerate(runs)
        ]
        plan[-1]["items"] += FINAL_ITEMS
        return plan
    plan = [
        entry(spanish_day(today + timedelta(days=i)), today + timedelta(days=i), [module_item(n)])
        for i, n in enumerate(nums)
    ]
    first_spare = today + timedelta(days=len(nums))
    if first_spare < last_day:
        plan.append(spare_entry(first_spare, last_day - timedelta(days=1)))
    plan.append(entry(spanish_day(last_day), last_day, list(FINAL_ITEMS)))
    return plan


def study_plan(nums: list[int], today: date, exam: date | None) -> list[dict]:
    """Spread the modules over the days before the exam, ending with a mock exam.

    Each entry is {when, date, end, items}: date and end are the first and
    last day it covers. Without an exam date, or with one that is today or
    past, the plan goes by numbered sessions and both are None.
    """
    if exam is None or exam <= today:
        return session_plan(nums)
    return dated_plan(nums, today, (exam - today).days)


def linked(item: str, titles: dict[int, str]) -> dict:
    found = MODULE_ITEM.fullmatch(item)
    if found:
        num = int(found.group(1))
        return {"text": f"{item}: {titles[num]}", "href": f"#modulo-{num}"}
    if item == MOCK_EXAM:
        return {"text": item, "href": "#simulacro"}
    return {"text": item, "href": None}


def page_plan(guide: dict, today: date) -> list[dict]:
    titles = {module["num"]: module["title"] for module in guide["modules"]}
    exam = guide["meta"]["examDate"]
    plan = study_plan(list(titles), today, date.fromisoformat(exam) if exam else None)
    for plan_entry in plan:
        plan_entry["items"] = [linked(item, titles) for item in plan_entry["items"]]
    return plan


def build_html(guide: dict, today: date) -> str:
    """Return the page for a guide. Raises ValueError if the guide is not valid."""
    errors = validate(guide)
    if errors:
        raise ValueError("invalid guide:\n" + "\n".join(errors))
    payload = {"guide": guide, "plan": page_plan(guide, today), "builtOn": today.isoformat()}
    values = {
        "TITLE": html.escape(guide["meta"]["title"].replace("`", "")),
        "DATA": json.dumps(payload, ensure_ascii=False).translate(JSON_ESCAPES),
    }
    template = TEMPLATE.read_text(encoding="utf-8")
    # One pass, so text inserted for one placeholder is never read as another.
    return PLACEHOLDER.sub(lambda found: values[found.group(1)], template)


def fail(message) -> int:
    print(f"error: {message}", file=sys.stderr)
    return 1


def is_same_file(out: Path, guide_path: Path) -> bool:
    # samefile also catches links and case-insensitive names such as GUIDE.json.
    try:
        return out.exists() and out.samefile(guide_path)
    except OSError:
        return False


def write_page(guide_path: Path, out: Path) -> int:
    if is_same_file(out, guide_path):
        return fail(f"--out {out} is the guide itself ({guide_path}); choose another file")
    try:
        guide = load_guide(guide_path)
    except (ValueError, OSError) as error:
        return fail(error)
    errors = validate(guide)
    for error in errors:
        fail(error)
    if errors:
        return 1
    try:
        # Encode before opening, so a failure never leaves the old page truncated.
        page = build_html(guide, date.today()).encode("utf-8")
        out.write_bytes(page)
    except (ValueError, OSError) as error:
        return fail(error)
    print(f"wrote {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the HTML study guide of a guide.json.")
    parser.add_argument("guide", type=Path, help="path to guide.json")
    parser.add_argument("--out", type=Path, required=True, help="HTML file to write")
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:
        # argparse exits 2 on bad usage; every error of these CLIs exits 1.
        if not stop.code:
            raise
        return 1
    return write_page(args.guide, args.out)


if __name__ == "__main__":
    sys.exit(main())
