"""Tests for the study-guide scripts. Run with: python3 -B -m unittest"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import re
import zipfile
from datetime import date, timedelta
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

from unittest import mock

import build_html as build_html_module
from build_guiasapp import build_guiasapp
from build_html import TEMPLATE, build_html, study_plan
from check_java import (
    JavaUnavailable, JavacUnavailable, check_java, compile_blocks, file_name, missing_line,
    require_java, require_javac, run_check,
)
from extract import extract
from validate import validate

A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
LONG = "this sentence is long enough to count as a page with text"


def make_pptx(path, slides):
    """slides: {slide number: text}. An empty text makes a blank slide."""
    with zipfile.ZipFile(path, "w") as archive:
        for number, text in slides.items():
            archive.writestr(
                f"ppt/slides/slide{number}.xml",
                f'<p:sld xmlns:p="{P_NS}" xmlns:a="{A_NS}">'
                f"<a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:sld>",
            )


def make_docx(path, body):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "word/document.xml",
            f'<w:document xmlns:w="{W_NS}" '
            'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
            f"<w:body>{body}</w:body></w:document>",
        )


def make_pdf(path, pages):
    """Minimal PDF. pages: list of str; an empty str makes a page without text."""
    count = len(pages)
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(count))
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {count} >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for index, text in enumerate(pages):
        stream = f"BT /F1 10 Tf 20 700 Td ({text}) Tj ET" if text else ""
        objects.append(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * index} 0 R >>"
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    data = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(data))
        data += f"{number} 0 obj\n{body}\nendobj\n".encode("ascii")
    xref = len(data)
    data += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii")
    data += "".join(f"{offset:010d} 00000 n \n" for offset in offsets).encode("ascii")
    data += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n"
    ).encode("ascii")
    path.write_bytes(data)


class ExtractTestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.out = self.dir / "out"

    def run_cli(self, *args, env=None):
        return subprocess.run(
            [sys.executable, "-I", "-B", str(SCRIPTS / "extract.py"), *map(str, args)],
            capture_output=True,
            text=True,
            env=env,
        )


class ExtractPptxTest(ExtractTestCase):
    def test_extract_pptx_orders_slides_numerically(self):
        deck = self.dir / "deck.pptx"
        make_pptx(deck, {10: f"TENTH {LONG}", 1: f"FIRST {LONG}", 2: f"SECOND {LONG}"})

        result = extract([deck], self.out)

        text = (self.out / "deck.txt").read_text(encoding="utf-8")
        self.assertLess(text.index("FIRST"), text.index("SECOND"))
        self.assertLess(text.index("SECOND"), text.index("TENTH"))
        self.assertEqual(result[0]["pages"], 3)
        self.assertIn("=== page 3 ===\nTENTH", text)

    def test_extract_reports_empty_pages(self):
        deck = self.dir / "deck.pptx"
        make_pptx(deck, {1: LONG, 2: "", 3: LONG})

        result = extract([deck], self.out)

        expected = [{"file": "deck.pptx", "kind": "pptx", "pages": 3, "empty_pages": [2]}]
        self.assertEqual(result, expected)
        index = json.loads((self.out / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(index, expected)
        self.assertIn("=== page 2 ===", (self.out / "deck.txt").read_text(encoding="utf-8"))

    def test_empty_threshold_is_40_non_space_characters(self):
        deck = self.dir / "deck.pptx"
        make_pptx(deck, {1: "x " * 39, 2: "x " * 40})

        self.assertEqual(extract([deck], self.out)[0]["empty_pages"], [1])


class ExtractOtherKindsTest(ExtractTestCase):
    def test_extract_docx_keeps_paragraphs_and_skips_fallback_copy(self):
        doc = self.dir / "notes.DOCX"
        make_docx(
            doc,
            f"<w:p><w:r><w:t>Alpha </w:t></w:r><w:r><w:t>{LONG}</w:t></w:r></w:p>"
            "<w:p><w:r><mc:AlternateContent>"
            "<mc:Choice><w:p><w:r><w:t>BOXED</w:t></w:r></w:p></mc:Choice>"
            "<mc:Fallback><w:p><w:r><w:t>BOXED</w:t></w:r></w:p></mc:Fallback>"
            "</mc:AlternateContent></w:r></w:p>",
        )

        result = extract([doc], self.out)

        text = (self.out / "notes.txt").read_text(encoding="utf-8")
        self.assertIn(f"Alpha {LONG}\n", text)
        self.assertEqual(text.count("BOXED"), 1)
        self.assertEqual((result[0]["kind"], result[0]["pages"]), ("docx", 1))

    def test_extract_txt_and_md_are_one_page(self):
        txt = self.dir / "a.txt"
        md = self.dir / "b.md"
        txt.write_text(f"Diseño {LONG}", encoding="utf-8")
        md.write_text("# short", encoding="utf-8")

        result = extract([txt, md], self.out)

        self.assertEqual([entry["kind"] for entry in result], ["txt", "md"])
        self.assertEqual([entry["empty_pages"] for entry in result], [[], [1]])
        self.assertIn("Diseño", (self.out / "a.txt").read_text(encoding="utf-8"))

    @unittest.skipUnless(
        shutil.which("pdftotext") and shutil.which("pdfinfo"), "poppler not installed"
    )
    def test_extract_pdf_reports_page_without_text(self):
        pdf = self.dir / "#1 DISEÑO.pdf"
        make_pdf(pdf, [LONG, ""])

        result = extract([pdf], self.out)

        self.assertEqual((result[0]["pages"], result[0]["empty_pages"]), (2, [2]))
        text = (self.out / "#1 DISEÑO.txt").read_text(encoding="utf-8")
        self.assertIn(LONG, text)
        self.assertIn("=== page 2 ===", text)


class ExtractErrorTest(ExtractTestCase):
    def test_extract_rejects_unknown_type(self):
        good = self.dir / "a.txt"
        bad = self.dir / "mystery.xyz"
        good.write_text(LONG, encoding="utf-8")
        bad.write_text(LONG, encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "mystery.xyz"):
            extract([good, bad], self.out)

        self.assertFalse(self.out.exists())

    def test_extract_rejects_corrupt_and_missing_files(self):
        corrupt = self.dir / "broken.pptx"
        corrupt.write_bytes(b"not a zip")

        with self.assertRaisesRegex(ValueError, "broken.pptx"):
            extract([corrupt], self.out)
        with self.assertRaisesRegex(ValueError, "absent.txt"):
            extract([self.dir / "absent.txt"], self.out)

    def test_extract_rejects_pptx_without_slides(self):
        deck = self.dir / "hollow.pptx"
        make_pptx(deck, {})

        with self.assertRaisesRegex(ValueError, "hollow.pptx"):
            extract([deck], self.out)

    def test_extract_rejects_non_utf8_text(self):
        latin = self.dir / "latin.txt"
        latin.write_bytes("Diseño".encode("latin-1"))

        with self.assertRaisesRegex(ValueError, "latin.txt"):
            extract([latin], self.out)

    def test_extract_rejects_files_sharing_an_output_name(self):
        txt = self.dir / "Tema.txt"
        deck = self.dir / "tema.pptx"
        txt.write_text(LONG, encoding="utf-8")
        make_pptx(deck, {1: LONG})

        with self.assertRaisesRegex(ValueError, "tema.pptx"):
            extract([txt, deck], self.out)

    def test_extract_never_overwrites_a_source_file(self):
        source = self.dir / "notes.txt"
        source.write_text(LONG, encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "notes.txt"):
            extract([source], self.dir)

        self.assertEqual(source.read_text(encoding="utf-8"), LONG)


class ExtractCliTest(ExtractTestCase):
    def test_cli_writes_output_and_reports_empty_pages(self):
        deck = self.dir / "deck.pptx"
        make_pptx(deck, {1: LONG, 2: ""})

        done = self.run_cli("--out", self.out, deck)

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("deck.pptx: 2 pages, empty: 2", done.stdout)
        self.assertTrue((self.out / "index.json").is_file())

    def test_cli_exits_1_with_message(self):
        done = self.run_cli("--out", self.out, self.dir / "mystery.xyz")

        self.assertEqual(done.returncode, 1)
        self.assertIn("error:", done.stderr)
        self.assertIn("mystery.xyz", done.stderr)
        self.assertNotIn("Traceback", done.stderr)

    def test_cli_usage_error_exits_1(self):
        done = self.run_cli("--out", self.out)

        self.assertEqual(done.returncode, 1)
        self.assertIn("error", done.stderr)

    def test_cli_names_missing_external_tool(self):
        pdf = self.dir / "a.pdf"
        make_pdf(pdf, [LONG])

        done = self.run_cli("--out", self.out, pdf, env={**os.environ, "PATH": str(self.dir)})

        self.assertEqual(done.returncode, 1)
        self.assertIn("pdfinfo not found on PATH", done.stderr)
        self.assertNotIn("Traceback", done.stderr)


def fixture():
    """A small valid guide covering every shape. Returns a new dict on each call."""

    def question(text, **extra):
        return {
            "text": text,
            "options": [
                {"label": "`int`", "correct": True, "feedback": "Yes."},
                {"label": "`String`", "correct": False, "feedback": "No, that is text."},
            ],
            **extra,
        }

    def module(num, **extra):
        return {
            "num": num,
            "title": f"Module {num}",
            "lead": "What this module covers.",
            "label": "Basics",
            "sources": [{"file": "deck.pptx", "pages": "1-3"}],
            "preQuestion": {"question": "What is a type?", "reveal": "A set of values."},
            "lessons": [{"title": "Types", "blocks": [{"t": "p", "text": "Java is typed."}]}],
            "exercises": [],
            "quiz": [question("Which type holds 5?")],
            **extra,
        }

    first = module(1, titleItalic="in Java")
    first["lessons"][0]["blocks"] += [
        {"t": "list", "items": ["`int`", "`double`"]},
        {
            "t": "code",
            "compile": True,
            "code": "// A \"public class Wrong\" in a comment\n"
            "public final class Café {\n    boolean ok(int a) { return a < 3 && a > 0; }\n}",
        },
        {"t": "code", "code": "int x = 5; // </script><b>", "added": True},
        *(
            {"t": "callout", "type": kind, "label": kind.title(), "text": "Note."}
            for kind in ("why", "tip", "warn", "success")
        ),
    ]
    first["exercises"] = [
        {
            "id": "m1-e1",
            "num": 1,
            "title": "Declare",
            "prompt": "Declare an integer.",
            "code": "// here",
            "steps": ["Pick the type.", "Name it."],
            "answer": "Use `int`.",
            "answerCode": "int x = 5;",
        }
    ]
    return {
        "meta": {
            "id": "demo-guia",
            "title": "Guía",
            "subject": "Materia Demo",
            "student": "Student",
            "examDate": "2026-12-20",
            "color": "#1A2b3C",
        },
        "modules": [first, module(2)],
        "exam": {"questions": [question("What does this print?", code="print(1);")]},
    }


DOUBLER = """import java.io.*;

class Doubler {
    private int n;
    public void set(int n) { this.n = n; }
    public int twice() { return n * 2; }
}

public class DoubleIt {
    public static void main(String[] args) throws IOException {
        BufferedReader in = new BufferedReader(new InputStreamReader(System.in));
        System.out.print("Number: ");
        Doubler d = new Doubler();
        d.set(Integer.parseInt(in.readLine().trim()));
        System.out.println("Double: " + d.twice());
    }
}
"""

SUM_TWO = """import java.io.*;

public class SumTwo {
    public static void main(String[] args) throws IOException {
        BufferedReader in = new BufferedReader(new InputStreamReader(System.in));
        int a = Integer.parseInt(in.readLine().trim());
        int b = Integer.parseInt(in.readLine().trim());
        System.out.println("Sum: " + (a + b));
    }
}
"""

DIAGRAM = {
    "t": "diagram",
    "title": "Objects in memory",
    "parts": [
        {"t": "classes", "items": [{"name": "Box", "tag": "class", "attrs": ["- size: int"], "methods": ["+ grow()"]}]},
        {"t": "tree", "parent": {"name": "Shape"}, "kids": [{"name": "Circle"}, {"name": "Square"}], "label": "extends"},
        {"t": "cells", "name": "v", "values": ["10.0", 3], "mark": [1], "index": True},
        {"t": "grid", "rows": [["1", "2"], ["3", "4"]], "mark": [[0, 1]], "head": ["a", "b"], "side": ["x", "y"]},
        {"t": "refs", "items": [{"from": "b1", "to": "Box\nsize = 2"}, {"from": "b2"}]},
        {"t": "steps", "items": ["read", "compute"]},
        {"t": "branch", "test": "n > 0", "paths": [
            {"label": "yes", "steps": ["print"]}, {"label": "no", "steps": ["stop"]},
        ]},
        {"t": "note", "text": "area() = 10.0"},
    ],
}


def full_fixture():
    """fixture() plus every optional field added later: catalog data, a
    diagram, a writing exercise with a rubric, sample I/O and a run, and a
    writing problem in the mock exam."""
    guide = fixture()
    guide["meta"].update(level="intro", tags=["programming", "java"])
    first = guide["modules"][0]
    first["lessons"][0]["blocks"].append(json.loads(json.dumps(DIAGRAM)))
    first["exercises"].append({
        "id": "m1-e2",
        "num": 2,
        "title": "Write: double a number",
        "prompt": "Read an integer and print its double.",
        "rubric": ["Uses the Doubler class (5 points)", "Prints the result (5 points)"],
        "sampleInput": "21\n",
        "sampleOutput": "Double: 42",
        "steps": ["Read the line.", "Call twice()."],
        "answer": "One possible solution.",
        "answerCode": DOUBLER,
        "answerCompile": True,
        "run": True,
    })
    guide["exam"]["problems"] = [{
        "id": "sim-p1",
        "num": 1,
        "title": "Write: add two numbers",
        "prompt": "Read two integers and print their sum.",
        "rubric": ["Reads both numbers (5 points)", "Prints the sum (5 points)"],
        "sampleInput": "2\n3\n",
        "sampleOutput": "Sum: 5",
        "steps": ["Read two lines.", "Add them."],
        "answer": "One possible solution.",
        "answerCode": SUM_TWO,
        "answerCompile": True,
        "run": True,
    }]
    return guide


def b_fixture():
    """fixture() with the catalog data that output B requires."""
    guide = fixture()
    guide["meta"].update(level="intro", tags=["programming"])
    return guide


class ValidateTest(unittest.TestCase):
    def assert_error_at(self, guide, location):
        errors = validate(guide)
        self.assertTrue(
            any(error.startswith(f"{location}:") for error in errors),
            f"no error at {location}: {errors}",
        )

    def test_valid_fixture_has_no_errors(self):
        self.assertEqual(validate(fixture()), [])

    def test_full_fixture_with_every_new_field_is_valid(self):
        self.assertEqual(validate(full_fixture()), [])

    def test_null_student_and_exam_date_are_valid(self):
        guide = fixture()
        guide["meta"].update(student=None, examDate=None)

        self.assertEqual(validate(guide), [])

    def test_quiz_needs_exactly_one_correct_option(self):
        for flags in ((False, False), (True, True)):
            guide = fixture()
            for option, flag in zip(guide["modules"][0]["quiz"][0]["options"], flags):
                option["correct"] = flag
            self.assert_error_at(guide, "modules[0].quiz[0].options")

    def test_exam_question_needs_exactly_one_correct_option(self):
        guide = fixture()
        guide["exam"]["questions"][0]["options"][0]["correct"] = False

        self.assert_error_at(guide, "exam.questions[0].options")

    def test_module_needs_sources(self):
        for sources in ([], None):
            guide = fixture()
            guide["modules"][1]["sources"] = sources
            self.assert_error_at(guide, "modules[1].sources")
        del guide["modules"][1]["sources"]
        self.assert_error_at(guide, "modules[1].sources")

    def test_source_pages_may_be_a_number_or_a_range(self):
        guide = fixture()
        guide["modules"][0]["sources"][0]["pages"] = 4
        self.assertEqual(validate(guide), [])
        for pages in (0, True, "", [1]):
            guide["modules"][0]["sources"][0]["pages"] = pages
            self.assert_error_at(guide, "modules[0].sources[0].pages")

    def test_duplicate_exercise_id_rejected(self):
        guide = fixture()
        guide["modules"][1]["exercises"] = [dict(guide["modules"][0]["exercises"][0])]

        self.assert_error_at(guide, "modules[1].exercises[0].id")
        self.assertIn("m1-e1", validate(guide)[0])

    def test_duplicate_module_num_rejected(self):
        guide = fixture()
        guide["modules"][1]["num"] = 1

        self.assert_error_at(guide, "modules[1].num")

    def test_bad_color_or_id_rejected(self):
        for color in ("red", "#12345", "#GGGGGG", "#123456\n"):
            guide = fixture()
            guide["meta"]["color"] = color
            self.assert_error_at(guide, "meta.color")
        for bad in ("Prog 2", "../x", "a_b", "", "abc\n"):
            guide = fixture()
            guide["meta"]["id"] = bad
            guide["modules"][0]["exercises"][0]["id"] = bad
            self.assert_error_at(guide, "meta.id")
            self.assert_error_at(guide, "modules[0].exercises[0].id")

    def test_bad_exam_date_rejected(self):
        for value in ("20261220", "2026-02-30", "20/12/2026", "", 5):
            guide = fixture()
            guide["meta"]["examDate"] = value
            self.assert_error_at(guide, "meta.examDate")

    def test_wrong_types_yield_errors_not_exceptions(self):
        block = "modules[0].lessons[0].blocks[0]"
        cases = [
            (("meta",), [], "meta"),
            (("meta", "student"), 3, "meta.student"),
            (("modules",), "x", "modules"),
            (("modules",), [], "modules"),
            (("modules", 0), None, "modules[0]"),
            (("modules", 0, "num"), True, "modules[0].num"),
            (("modules", 0, "titleItalic"), None, "modules[0].titleItalic"),
            (("modules", 0, "preQuestion"), "x", "modules[0].preQuestion"),
            (("modules", 0, "lessons", 0, "blocks", 0), [], block),
            (("modules", 0, "lessons", 0, "blocks", 0, "t"), ["p"], f"{block}.t"),
            (("modules", 0, "lessons", 0, "blocks", 0, "t"), "video", f"{block}.t"),
            (("modules", 0, "lessons", 0, "blocks", 0, "added"), "yes", f"{block}.added"),
            (("modules", 0, "lessons", 0, "blocks", 1, "items", 0), 1,
             "modules[0].lessons[0].blocks[1].items[0]"),
            (("modules", 0, "lessons", 0, "blocks", 2, "compile"), "true",
             "modules[0].lessons[0].blocks[2].compile"),
            (("modules", 0, "lessons", 0, "blocks", 4, "type"), {},
             "modules[0].lessons[0].blocks[4].type"),
            (("modules", 0, "exercises"), {}, "modules[0].exercises"),
            (("modules", 0, "exercises", 0, "id"), ["a"], "modules[0].exercises[0].id"),
            (("modules", 0, "exercises", 0, "steps"), "x", "modules[0].exercises[0].steps"),
            (("modules", 0, "quiz"), [], "modules[0].quiz"),
            (("modules", 0, "quiz", 0, "options"), [5, 6], "modules[0].quiz[0].options[0]"),
            (("modules", 0, "quiz", 0, "options", 0, "correct"), 1,
             "modules[0].quiz[0].options[0].correct"),
            (("exam",), None, "exam"),
            (("exam", "questions"), 7, "exam.questions"),
        ]
        for path, value, location in cases:
            with self.subTest(location=location, value=value):
                guide = fixture()
                target = guide
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = value
                self.assert_error_at(guide, location)
        self.assert_error_at([], "guide")

    def test_unknown_and_missing_keys_rejected(self):
        guide = fixture()
        exercise = guide["modules"][0]["exercises"][0]
        exercise["answer_code"] = exercise.pop("answerCode")
        del exercise["prompt"]

        self.assert_error_at(guide, "modules[0].exercises[0].answer_code")
        self.assert_error_at(guide, "modules[0].exercises[0].prompt")

    def test_unpaired_surrogate_rejected(self):
        guide = fixture()
        guide["meta"]["title"] = "bad \ud800"

        self.assert_error_at(guide, "meta.title")

    def test_unpaired_surrogate_in_pages_rejected(self):
        guide = fixture()
        guide["modules"][0]["sources"][0]["pages"] = "\ud800"

        self.assert_error_at(guide, "modules[0].sources[0].pages")


class NewFieldsValidateTest(unittest.TestCase):
    """Fields added after the first release: all optional, so old guides stay valid."""

    def errors_at(self, guide, location):
        return [error for error in validate(guide) if error.startswith(f"{location}:")]

    def assert_error_at(self, guide, location, words=""):
        found = self.errors_at(guide, location)
        self.assertTrue(found, f"no error at {location}: {validate(guide)}")
        self.assertIn(words, " ".join(found))

    def diagram_part(self, guide, index):
        return guide["modules"][0]["lessons"][0]["blocks"][-1]["parts"][index]

    def where(self, index):
        return f"modules[0].lessons[0].blocks[8].parts[{index}]"

    def test_level_and_tags(self):
        for level in ("Intro", "", 3):
            guide = full_fixture()
            guide["meta"]["level"] = level
            with self.subTest(level=level):
                self.assert_error_at(guide, "meta.level")
        for tags in ([], ["Two words"], "java", ["java", "java"]):
            guide = full_fixture()
            guide["meta"]["tags"] = tags
            with self.subTest(tags=tags):
                self.assertTrue([e for e in validate(guide) if e.startswith("meta.tags")], validate(guide))

    def test_unknown_diagram_part_rejected(self):
        guide = full_fixture()
        self.diagram_part(guide, 0)["t"] = "pie"

        self.assert_error_at(guide, self.where(0) + ".t", "classes")

    def test_cell_and_grid_values_are_text_or_integers(self):
        # JSON 10.0 is the number 10 for JavaScript: a decimal must be written as text.
        for bad in (10.0, True, None, [1]):
            guide = full_fixture()
            self.diagram_part(guide, 2)["values"] = ["a", bad]
            with self.subTest(value=bad):
                self.assert_error_at(guide, self.where(2) + ".values[1]", "text")
            guide = full_fixture()
            self.diagram_part(guide, 3)["rows"][1][0] = bad
            with self.subTest(cell=bad):
                self.assert_error_at(guide, self.where(3) + ".rows[1][0]", "text")

    def test_method_rows_hold_no_formulas_or_results(self):
        guide = full_fixture()
        self.diagram_part(guide, 0)["items"][0]["methods"] = ["area() = 12.5"]

        self.assert_error_at(guide, self.where(0) + ".items[0].methods[0]", "note")

    def test_values_used_as_keys_are_unique(self):
        cases = [
            (0, lambda p: p["items"][0].update(attrs=["- a", "- a"]), ".items[0].attrs"),
            (4, lambda p: p["items"][1].update({"from": "b1"}), ".items"),
            (6, lambda p: p["paths"][1].update(label="yes"), ".paths"),
        ]
        for index, change, suffix in cases:
            guide = full_fixture()
            change(self.diagram_part(guide, index))
            with self.subTest(part=index):
                self.assert_error_at(guide, self.where(index) + suffix, "already")

    def test_grid_shape_and_marks(self):
        changes = [
            (lambda p: p["rows"].append(["5"]), ".rows", "same length"),
            (lambda p: p.update(mark=[[2, 0]]), ".mark[0]", "outside"),
            (lambda p: p.update(mark=[[0]]), ".mark[0]", "[row, column]"),
            (lambda p: p.update(head=["a"]), ".head", "2"),
            (lambda p: p.update(side=["x", "y", "z"]), ".side", "2"),
        ]
        for change, suffix, words in changes:
            guide = full_fixture()
            change(self.diagram_part(guide, 3))
            with self.subTest(suffix=suffix, words=words):
                self.assert_error_at(guide, self.where(3) + suffix, words)

    def test_cells_mark_inside_the_row(self):
        guide = full_fixture()
        self.diagram_part(guide, 2)["mark"] = [2]

        self.assert_error_at(guide, self.where(2) + ".mark[0]", "outside")

    def test_null_is_still_rejected_in_a_reference(self):
        guide = full_fixture()
        self.diagram_part(guide, 4)["items"][1]["to"] = None

        self.assert_error_at(guide, self.where(4) + ".items[1].to")

    def test_run_needs_compiled_answer_and_sample_output(self):
        for key in ("answerCompile", "sampleOutput"):
            guide = full_fixture()
            del guide["modules"][0]["exercises"][1][key]
            with self.subTest(missing=key):
                self.assert_error_at(guide, f"modules[0].exercises[1].{key}", "run")

    def test_exam_problems_need_rubric_and_sample_output(self):
        for key in ("rubric", "sampleOutput"):
            guide = full_fixture()
            del guide["exam"]["problems"][0][key]
            with self.subTest(missing=key):
                self.assert_error_at(guide, f"exam.problems[0].{key}", "missing")
        guide = full_fixture()
        guide["exam"]["problems"] = []
        self.assert_error_at(guide, "exam.problems", "at least 1")

    def test_exercise_ids_are_unique_across_modules_and_exam_problems(self):
        guide = full_fixture()
        guide["exam"]["problems"][0]["id"] = "m1-e1"

        self.assert_error_at(guide, "exam.problems[0].id", "already")


def javac_works():
    # Being on PATH is not enough: a stub or a version-manager shim may not run.
    try:
        require_javac()
    except JavacUnavailable:
        return False
    return True


HAS_JAVAC = javac_works()


@unittest.skipUnless(HAS_JAVAC, "javac not installed")
class CheckJavaTest(unittest.TestCase):
    def with_blocks(self, *codes):
        guide = fixture()
        guide["modules"][1]["lessons"][0]["blocks"] = [
            {"t": "code", "compile": True, "code": code} for code in codes
        ]
        return guide

    def test_check_java_accepts_valid_fixture(self):
        self.assertEqual(check_java(fixture()), [])

    def test_check_java_reports_broken_block(self):
        errors = check_java(self.with_blocks("public class A { pivate int x; }"))

        self.assertEqual(len(errors), 1, errors)
        self.assertTrue(errors[0].startswith("modules[1].lessons[0].blocks[0]:"), errors[0])
        self.assertIn("A.java:1", errors[0])

    def test_check_java_names_file_after_public_type(self):
        guide = self.with_blocks(
            "/* public class Nope */ class Helper {}\npublic record Point(int x) {}",
            'class Other { static public class Inner {} String s = "public class No"; }',
            "public interface Shape {}",
            "class Main {}",
            "class Main {}",
        )

        self.assertEqual(check_java(guide), [])

    def test_check_java_ignores_blocks_without_compile(self):
        guide = fixture()
        guide["modules"][1]["lessons"][0]["blocks"] = [{"t": "code", "code": "not java"}]

        self.assertEqual(check_java(guide), [])


class FileNameTest(unittest.TestCase):
    def test_unterminated_text_block_with_backslashes_does_not_hang(self):
        self.assertEqual(file_name('"""' + "\\" * 40), "Snippet.java")


def java_works():
    try:
        require_java()
    except JavaUnavailable:
        return False
    return True


HAS_JAVA = HAS_JAVAC and java_works()


class RunTargetsTest(unittest.TestCase):
    def test_exam_problem_answers_are_compiled_too(self):
        places = [where for where, _ in compile_blocks(full_fixture())]

        self.assertIn("exam.problems[0].answerCode (exercise sim-p1)", places)

    def test_lines_of_sample_output_must_appear_in_order(self):
        self.assertIsNone(missing_line("Double: 42", "Number: Double: 42\n"))
        self.assertIsNone(missing_line("a  \r\nb\r\n\r\n", "x a\r\ny b  \r\n"))
        self.assertEqual(missing_line("b\na", "a\nb"), "a")
        self.assertEqual(missing_line("Sum: 5", "Sum: 6"), "Sum: 5")

    def test_an_expected_line_must_end_where_a_printed_line_ends(self):
        # Prompts before it are fine; more text after it on the same line is not.
        self.assertEqual(missing_line("Sum: 5", "Sum: 50\n"), "Sum: 5")
        self.assertIsNone(missing_line("Sum: 5", "Sum: 50\nTotal? Sum: 5  \n"))
        self.assertEqual(missing_line("a\nb", "a\nbc"), "b")

    def test_missing_java_runtime_is_reported_as_unavailable(self):
        real = shutil.which
        with mock.patch("check_java.shutil.which", side_effect=lambda name: None if name == "java" else real(name)):
            with self.assertRaises(JavaUnavailable):
                run_check(full_fixture())


@unittest.skipUnless(HAS_JAVA, "java or javac not installed")
class RunCheckTest(unittest.TestCase):
    def with_answer(self, code, output, sample_input=None):
        guide = full_fixture()
        exercise = guide["modules"][0]["exercises"][1]
        exercise.update(answerCode=code, sampleOutput=output)
        exercise.pop("sampleInput")
        if sample_input is not None:
            exercise["sampleInput"] = sample_input
        return guide

    def program(self, body):
        return "public class P {\n    public static void main(String[] args) throws Exception {\n" + body + "\n    }\n}\n"

    def test_programs_print_their_sample_output(self):
        self.assertEqual(run_check(full_fixture()), [])

    def test_wrong_output_is_reported(self):
        guide = full_fixture()
        guide["exam"]["problems"][0]["sampleOutput"] = "Sum: 6"

        errors = run_check(guide)

        self.assertEqual(len(errors), 1, errors)
        self.assertTrue(errors[0].startswith("exam.problems[0].answerCode (exercise sim-p1)"), errors[0])
        self.assertIn("Sum: 6", errors[0])
        self.assertIn("Sum: 5", errors[0])

    def test_a_program_that_never_ends_is_stopped(self):
        guide = self.with_answer(self.program("while (true) { }"), "x")

        errors = run_check(guide, timeout=2)

        self.assertEqual(len(errors), 1, errors)
        self.assertIn("2 s", errors[0])
        self.assertIn("sampleInput", errors[0])

    def test_a_crash_is_reported_with_its_exit_code(self):
        guide = self.with_answer(self.program('throw new IllegalStateException("boom");'), "x")

        errors = run_check(guide)

        self.assertEqual(len(errors), 1, errors)
        self.assertIn("exit", errors[0])
        self.assertIn("boom", errors[0])

    def sleepers(self, marker):
        found = subprocess.run(["pgrep", "-f", f"sleep {marker}"], capture_output=True, text=True)
        return found.stdout.split()

    @unittest.skipUnless(shutil.which("pgrep") and shutil.which("sleep"), "needs pgrep and sleep")
    def test_processes_the_program_starts_are_stopped(self):
        start = 'new ProcessBuilder("sleep", "{}").start(); System.out.println("started");'
        cases = [("4321", start.format("4321"), 10), ("4322", start.format("4322") + " while (true) { }", 2)]
        for marker, body, timeout in cases:
            with self.subTest(marker=marker):
                run_check(self.with_answer(self.program(body), "started"), timeout=timeout)
                self.assertEqual(self.sleepers(marker), [], "a child of the program survived")

    def test_output_over_the_cap_is_reported(self):
        body = 'for (int i = 0; i < 200000; i++) System.out.println("0123456789");'

        errors = run_check(self.with_answer(self.program(body), "0123456789"))

        self.assertEqual(len(errors), 1, errors)
        self.assertIn("stdout.txt", errors[0])
        self.assertIn("cap", errors[0])

    def test_program_needs_a_public_class(self):
        code = "class Hidden {\n    public static void main(String[] args) { System.out.println(1); }\n}\n"

        errors = run_check(self.with_answer(code, "1"))

        self.assertEqual(len(errors), 1, errors)
        self.assertIn("public class", errors[0])

    def test_secrets_in_the_environment_are_not_passed(self):
        body = 'System.out.println("secret: " + System.getenv("STUDY_GUIDE_TEST_SECRET"));'
        guide = self.with_answer(self.program(body), "secret: null")

        with mock.patch.dict(os.environ, {"STUDY_GUIDE_TEST_SECRET": "s3cret"}):
            self.assertEqual(run_check(guide), [])


class AddedAndAnswerCompileTest(unittest.TestCase):
    def targets(self, guide):
        module = guide["modules"][0]
        return {
            "modules[0].preQuestion": module["preQuestion"],
            "modules[0].exercises[0]": module["exercises"][0],
            "modules[0].quiz[0]": module["quiz"][0],
            "exam.questions[0]": guide["exam"]["questions"][0],
        }

    def test_added_is_allowed_beyond_blocks(self):
        guide = fixture()
        for target in self.targets(guide).values():
            target["added"] = True

        self.assertEqual(validate(guide), [])

    def test_added_must_be_boolean(self):
        guide = fixture()
        for target in self.targets(guide).values():
            target["added"] = "yes"

        errors = validate(guide)

        for where in self.targets(guide):
            self.assertIn(f"{where}.added: must be true or false", errors)

    def with_answer(self, code, **extra):
        guide = fixture()
        exercise = guide["modules"][0]["exercises"][0]
        exercise.update(answerCompile=True, **extra)
        exercise["answerCode"] = code
        return guide

    def test_answer_compile_requires_answer_code(self):
        guide = self.with_answer("public class B {}")
        self.assertEqual(validate(guide), [])
        del guide["modules"][0]["exercises"][0]["answerCode"]

        self.assertEqual(
            validate(guide),
            ["modules[0].exercises[0].answerCode: is required when answerCompile is true"],
        )
        guide["modules"][0]["exercises"][0]["answerCompile"] = False
        self.assertEqual(validate(guide), [])

    def test_answer_compile_must_be_boolean(self):
        guide = self.with_answer("public class B {}")
        guide["modules"][0]["exercises"][0]["answerCompile"] = 1

        self.assertEqual(
            validate(guide), ["modules[0].exercises[0].answerCompile: must be true or false"]
        )

    @unittest.skipUnless(HAS_JAVAC, "javac not installed")
    def test_check_java_compiles_marked_answer_code(self):
        self.assertEqual(check_java(self.with_answer("public class B {}")), [])

        errors = check_java(self.with_answer("public class B { pivate int x; }"))

        self.assertEqual(len(errors), 1, errors)
        self.assertTrue(
            errors[0].startswith("modules[0].exercises[0].answerCode (exercise m1-e1): "),
            errors[0],
        )
        self.assertIn("B.java:1", errors[0])


class GuideCliTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)

    def run_cli(self, script, content, env=None, extra=()):
        path = self.dir / "guide.json"
        path.write_text(content, encoding="utf-8")
        return subprocess.run(
            [sys.executable, "-I", "-B", str(SCRIPTS / script), str(path), *extra],
            capture_output=True,
            text=True,
            env=env,
        )

    def assert_fails(self, done, message):
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn(message, done.stderr)
        self.assertNotIn("Traceback", done.stderr)

    def test_validate_cli_accepts_fixture(self):
        done = self.run_cli("validate.py", json.dumps(fixture()))

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("valid", done.stdout)

    def test_clis_report_bad_input_without_traceback(self):
        broken = fixture()
        broken["modules"] = "x"
        for script in ("validate.py", "check_java.py"):
            with self.subTest(script=script):
                self.assert_fails(self.run_cli(script, json.dumps(broken)), "modules:")
                self.assert_fails(self.run_cli(script, "{nope"), "line 1")
                self.assert_fails(self.run_cli(script, "[]"), "guide:")
                self.assert_fails(self.run_cli(script, "[" * 100000), "guide.json")

    def test_cli_names_missing_file(self):
        done = subprocess.run(
            [sys.executable, "-I", "-B", str(SCRIPTS / "validate.py"), str(self.dir / "no.json")],
            capture_output=True,
            text=True,
        )

        self.assert_fails(done, "no.json")

    @unittest.skipUnless(HAS_JAVAC, "javac not installed")
    def test_check_java_cli_exit_codes(self):
        done = self.run_cli("check_java.py", json.dumps(fixture()))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("1 block compiled", done.stdout)

        guide = fixture()
        guide["modules"][0]["lessons"][0]["blocks"][2]["code"] = "public class A { pivate int x; }"
        self.assert_fails(self.run_cli("check_java.py", json.dumps(guide)), "blocks[2]")

    @unittest.skipUnless(HAS_JAVA, "java or javac not installed")
    def test_check_java_cli_runs_programs_only_with_run_flag(self):
        guide = full_fixture()
        guide["exam"]["problems"][0]["sampleOutput"] = "Sum: 6"
        content = json.dumps(guide)

        done = self.run_cli("check_java.py", content)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("2 programs marked run were not run", done.stdout)
        self.assertIn("--run", done.stdout)

        done = self.run_cli("check_java.py", content, extra=["--run"])
        self.assert_fails(done, "exam.problems[0]")
        self.assertIn("1 of 2 programs", done.stderr)

        done = self.run_cli("check_java.py", json.dumps(full_fixture()), extra=["--run"])
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("2 programs ran", done.stdout)

    def test_check_java_cli_says_skipped_without_javac(self):
        env = {**os.environ, "PATH": str(self.dir)}

        done = self.run_cli("check_java.py", json.dumps(fixture()), env=env)

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("SKIPPED", done.stdout)
        self.assertIn("1 block not compiled", done.stdout)
        self.assertNotIn("compiled without errors", done.stdout)

    def test_check_java_cli_skips_when_javac_does_not_run(self):
        fake = self.dir / "javac"
        fake.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        fake.chmod(0o755)
        env = {**os.environ, "PATH": str(self.dir)}

        done = self.run_cli("check_java.py", json.dumps(fixture()), env=env)

        self.assertIn("SKIPPED", done.stdout)
        self.assertNotIn("blocks[2]", done.stderr)


TODAY = date(2026, 12, 5)
DATA_SCRIPT = re.compile(
    r'<script type="application/json" id="guide-data">(.*?)</script>', re.DOTALL
)


def embedded(page):
    """The JSON payload a built page carries."""
    found = DATA_SCRIPT.search(page)
    if not found:
        raise AssertionError("no guide-data script in the page")
    return json.loads(found.group(1))


def modules_in(plan):
    return [item for entry in plan for item in entry["items"] if item.startswith("Módulo ")]


class StudyPlanTest(unittest.TestCase):
    def assert_ends_with_mock_exam(self, plan):
        self.assertTrue(any("Simulacro" in item for item in plan[-1]["items"]), plan[-1])

    def test_plan_without_date_uses_sessions(self):
        plan = study_plan([1, 2, 3], TODAY, None)

        for entry in plan:
            self.assertTrue(entry["when"].startswith("Sesión"), entry)
            self.assertIsNone(entry["date"])
            self.assertIsNone(entry["end"])
        self.assertEqual(modules_in(plan), ["Módulo 1", "Módulo 2", "Módulo 3"])
        self.assert_ends_with_mock_exam(plan)

    def test_plan_past_date_uses_sessions(self):
        for exam in (TODAY - timedelta(days=3), TODAY):
            with self.subTest(exam=exam):
                plan = study_plan([1, 2], TODAY, exam)

                self.assertTrue(all(e["when"].startswith("Sesión") for e in plan), plan)
                self.assertEqual(modules_in(plan), ["Módulo 1", "Módulo 2"])
                self.assert_ends_with_mock_exam(plan)

    def test_plan_fewer_days_keeps_every_module(self):
        exam = TODAY + timedelta(days=2)

        plan = study_plan([1, 2, 3, 4, 5, 6], TODAY, exam)

        self.assertEqual(modules_in(plan), [f"Módulo {n}" for n in range(1, 7)])
        self.assertEqual([e["date"] for e in plan], ["2026-12-05", "2026-12-06"])
        self.assert_ends_with_mock_exam(plan)

    def test_plan_one_day_puts_everything_on_it(self):
        plan = study_plan([1, 2, 3], TODAY, TODAY + timedelta(days=1))

        self.assertEqual(len(plan), 1)
        self.assertEqual(modules_in(plan), ["Módulo 1", "Módulo 2", "Módulo 3"])
        self.assert_ends_with_mock_exam(plan)

    def test_plan_spare_days_end_with_mock_exam_the_day_before(self):
        exam = TODAY + timedelta(days=10)

        plan = study_plan([1, 2, 3], TODAY, exam)

        self.assertEqual(modules_in(plan), ["Módulo 1", "Módulo 2", "Módulo 3"])
        self.assertEqual(plan[0]["date"], "2026-12-05")
        self.assertEqual(plan[-1]["date"], "2026-12-14")
        spare = plan[3]
        self.assertTrue(spare["when"].startswith("Del "), spare)
        self.assertEqual((spare["date"], spare["end"]), ("2026-12-08", "2026-12-13"))
        self.assertEqual(plan[0]["end"], "2026-12-05")
        self.assertTrue(all(e["date"] < "2026-12-15" for e in plan), plan)
        self.assert_ends_with_mock_exam(plan)

    def test_plan_exact_days_gives_one_module_per_day(self):
        plan = study_plan([1, 2], TODAY, TODAY + timedelta(days=3))

        self.assertEqual([e["items"][0] for e in plan[:2]], ["Módulo 1", "Módulo 2"])
        self.assertEqual(len(plan), 3)
        self.assert_ends_with_mock_exam(plan)

    def test_plan_names_days_in_spanish(self):
        plan = study_plan([1], TODAY, TODAY + timedelta(days=5))

        self.assertEqual(plan[0]["when"], "sábado 5 de diciembre")


class BuildHtmlTest(unittest.TestCase):
    def test_html_escapes_script_close(self):
        template = TEMPLATE.read_text(encoding="utf-8").lower()

        page = build_html(fixture(), TODAY)

        self.assertEqual(page.lower().count("</script"), template.count("</script"))
        self.assertNotIn("<b>", page)

    def test_html_data_round_trips(self):
        guide = fixture()

        data = embedded(build_html(guide, TODAY))

        self.assertEqual(data["guide"], guide)
        code = data["guide"]["modules"][0]["lessons"][0]["blocks"][3]["code"]
        self.assertEqual(code, "int x = 5; // </script><b>")

    def test_html_carries_and_renders_every_new_field(self):
        guide = full_fixture()

        page = build_html(guide, TODAY)

        self.assertEqual(embedded(page)["guide"], guide)
        # The page renders what it receives; these are the renderers it needs.
        template = TEMPLATE.read_text(encoding="utf-8")
        for needed in ('"diagram"', "classes", "tree", "cells", "grid", "refs", "steps", "branch",
                       "note", "rubric", "sampleInput", "sampleOutput", "problems"):
            self.assertIn(needed, template)

    def test_html_embeds_plan_with_links(self):
        data = embedded(build_html(fixture(), TODAY))

        hrefs = [item["href"] for entry in data["plan"] for item in entry["items"]]
        self.assertIn("#modulo-1", hrefs)
        self.assertIn("#modulo-2", hrefs)
        self.assertEqual(data["plan"][-1]["items"][-1]["href"], "#simulacro")
        self.assertEqual(data["builtOn"], "2026-12-05")

    def test_html_title_is_escaped_and_not_reinterpreted(self):
        guide = fixture()
        guide["meta"]["title"] = 'A <i> & "B" __GUIDE_DATA__'

        page = build_html(guide, TODAY)

        self.assertIn("<title>A &lt;i&gt; &amp; &quot;B&quot; __GUIDE_DATA__</title>", page)
        self.assertEqual(embedded(page)["guide"]["meta"]["title"], guide["meta"]["title"])

    def test_build_html_rejects_invalid_guide(self):
        guide = fixture()
        guide["modules"] = []

        with self.assertRaisesRegex(ValueError, "modules"):
            build_html(guide, TODAY)


class BuildHtmlCliTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.guide = self.dir / "guide.json"
        self.out = self.dir / "guide.html"

    def run_cli(self, guide, out):
        self.guide.write_text(json.dumps(guide), encoding="utf-8")
        return subprocess.run(
            [
                sys.executable, "-I", "-B", str(SCRIPTS / "build_html.py"),
                str(self.guide), "--out", str(out),
            ],
            capture_output=True,
            text=True,
        )

    def assert_fails(self, done, message):
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("error:", done.stderr)
        self.assertIn(message, done.stderr)
        self.assertNotIn("Traceback", done.stderr)

    def test_cli_writes_page(self):
        done = self.run_cli(fixture(), self.out)

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(embedded(self.out.read_text(encoding="utf-8"))["guide"], fixture())
        self.assertIn(str(self.out), done.stdout)

    def test_cli_rejects_invalid_guide_without_writing(self):
        guide = fixture()
        guide["modules"][0]["quiz"] = []

        self.assert_fails(self.run_cli(guide, self.out), "modules[0].quiz")
        self.assertFalse(self.out.exists())

    def test_cli_refuses_to_overwrite_the_guide(self):
        self.assert_fails(self.run_cli(fixture(), self.guide), "guide.json")
        self.assertEqual(json.loads(self.guide.read_text(encoding="utf-8")), fixture())

    def test_cli_refuses_another_name_for_the_guide(self):
        link = self.dir / "link.html"
        link.symlink_to(self.guide)
        self.assert_fails(self.run_cli(fixture(), link), "guide")
        # On a case-insensitive file system (macOS default) this is the guide too.
        self.run_cli(fixture(), self.dir / "GUIDE.json")

        self.assertEqual(json.loads(self.guide.read_text(encoding="utf-8")), fixture())

    def test_failed_render_keeps_existing_output(self):
        self.guide.write_text(json.dumps(fixture()), encoding="utf-8")
        self.out.write_text("previous page", encoding="utf-8")

        with mock.patch.object(build_html_module, "build_html", return_value="bad \ud800"):
            code = build_html_module.write_page(self.guide, self.out)

        self.assertEqual(code, 1)
        self.assertEqual(self.out.read_text(encoding="utf-8"), "previous page")

    def test_cli_reports_missing_output_folder(self):
        self.assert_fails(self.run_cli(fixture(), self.dir / "absent" / "g.html"), "absent")

    def test_cli_usage_error_exits_1(self):
        done = subprocess.run(
            [sys.executable, "-I", "-B", str(SCRIPTS / "build_html.py"), str(self.guide)],
            capture_output=True,
            text=True,
        )

        self.assertEqual(done.returncode, 1)
        self.assertIn("--out", done.stderr)


HOSTILE = 'ZQX"}{</b>*/\u2028\u2029${x}\\n\'; --'
HOSTILE_CODE = 'KZW"}{</script>*/'
JS_STRING = re.compile(r'"(?:[^"\\\n]|\\.)*"')


def hostile_guide():
    """The full fixture with untrusted-looking text in every field that reaches TSX."""
    guide = full_fixture()
    rich = f"{HOSTILE} `{HOSTILE_CODE}`"
    guide["meta"].update(title=rich, subject=rich)
    for module in guide["modules"]:
        module.update(title=rich, titleItalic=rich, lead=rich, label=rich)
        module["preQuestion"] = {"question": rich, "reveal": rich}
        module["sources"][0]["file"] = rich
        module["lessons"][0]["title"] = rich
        module["lessons"][0]["blocks"][0]["text"] = rich
        module["quiz"][0]["code"] = HOSTILE
        module["quiz"][0]["text"] = rich
        module["quiz"][0]["options"][0].update(label=rich, feedback=rich)
    first = guide["modules"][0]
    blocks = first["lessons"][0]["blocks"]
    blocks[1]["items"] = [rich]
    blocks[2]["code"] = HOSTILE
    blocks[4].update(label=rich, text=rich)
    blocks[-1] = hostile_diagram()
    exercise = first["exercises"][0]
    exercise.update(title=rich, prompt=rich, steps=[rich], answer=rich)
    exercise.update(code=HOSTILE, answerCode=HOSTILE)
    exam = guide["exam"]["questions"][0]
    exam.update(text=rich, code=HOSTILE)
    for writing in (first["exercises"][1], guide["exam"]["problems"][0]):
        writing.update(title=rich, prompt=rich, steps=[rich], answer=rich, rubric=[rich])
        writing.update(sampleInput=HOSTILE, sampleOutput=HOSTILE, answerCode=HOSTILE)
    return guide


def hostile_diagram():
    uml = {"name": HOSTILE, "tag": HOSTILE, "attrs": [HOSTILE], "methods": [HOSTILE]}
    return {"t": "diagram", "title": HOSTILE, "parts": [
        {"t": "classes", "items": [uml]},
        {"t": "tree", "parent": uml, "kids": [uml], "label": HOSTILE},
        {"t": "cells", "name": HOSTILE, "values": [HOSTILE]},
        {"t": "grid", "rows": [[HOSTILE]], "head": [HOSTILE], "side": [HOSTILE]},
        {"t": "refs", "items": [{"from": HOSTILE, "to": HOSTILE}, {"from": HOSTILE + "2"}]},
        {"t": "steps", "items": [HOSTILE]},
        {"t": "branch", "test": HOSTILE, "paths": [{"label": HOSTILE, "steps": [HOSTILE]}]},
        {"t": "note", "text": HOSTILE},
    ]}


def outside_literals(source):
    return JS_STRING.sub('""', source)


def make_app(root, *routes):
    """An invented app checkout: each route is a folder under src/app."""
    for route in routes:
        (root / "src" / "app" / route).mkdir(parents=True)
    return root


class BuildGuiasAppTestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.out = self.dir / "out"
        self.out.mkdir()

    def build(self, guide, app=None):
        paths = build_guiasapp(guide, self.out, app=app)
        return {path.relative_to(self.out).as_posix(): path.read_text(encoding="utf-8") for path in paths}


class BuildGuiasAppTest(BuildGuiasAppTestCase):
    def test_tsx_embeds_strings_as_json_literals(self):
        files = self.build(hostile_guide())

        tsx = {name: text for name, text in files.items() if name.endswith(".ts") or name.endswith(".tsx")}
        self.assertGreaterEqual(len(tsx), 5, list(files))
        for name, source in tsx.items():
            with self.subTest(file=name):
                rest = outside_literals(source)
                for marker in ("ZQX", "KZW", "${x}", "`"):
                    self.assertNotIn(marker, rest)
                for raw in ("\u2028", "\u2029", "</b>", "</script>"):
                    self.assertNotIn(raw, source)
                decoded = [json.loads(lit) for lit in JS_STRING.findall(source)]
                text = "\n".join(value for value in decoded if isinstance(value, str))
                self.assertIn(HOSTILE, text)
        module = tsx["demo-guia/modulo-1/page.tsx"]
        decoded = [json.loads(lit) for lit in JS_STRING.findall(module)]
        self.assertIn(HOSTILE_CODE, decoded, "backticks should become a <code> part")
        self.assertIn(f"{HOSTILE} {HOSTILE_CODE}", decoded, "string-only props drop backticks")

    def test_sql_is_draft_and_hidden_and_escapes_quotes(self):
        guide = b_fixture()
        guide["meta"]["title"] = "O'Brien's guide'); DROP TABLE courses; --"
        guide["meta"]["subject"] = "back\\slash ' \n new line"

        sql = self.build(guide)["course.sql"]

        self.assertIn("'O''Brien''s guide''); DROP TABLE courses; --'", sql)
        self.assertIn("'back\\slash '' \n new line'", sql)
        code = re.sub(r"'(?:[^']|'')*'", "''", sql)
        code = re.sub(r"--[^\n]*", "", code)
        self.assertNotIn("DROP", code)
        self.assertNotIn("E'", code)
        self.assertEqual(code.count(";"), 4, code)
        self.assertRegex(sql, r"'draft',\s*false,")
        self.assertIn("standard_conforming_strings = on", sql)
        self.assertNotIn("ON CONFLICT", sql.upper())
        self.assertIn("'demo-guia'", sql)
        self.assertIn("'interactive'", sql)

    def test_sql_refuses_nul_characters(self):
        guide = b_fixture()
        guide["meta"]["subject"] = "a\x00b"

        with self.assertRaisesRegex(ValueError, "meta.subject"):
            build_guiasapp(guide, self.out)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_module_count_matches(self):
        guide = b_fixture()
        third = json.loads(json.dumps(guide["modules"][1]))
        third["num"] = 3
        guide["modules"].append(third)

        files = self.build(guide)

        pages = sorted(name for name in files if re.fullmatch(r"demo-guia/modulo-\d+/page\.tsx", name))
        self.assertEqual(pages, [f"demo-guia/modulo-{n}/page.tsx" for n in (1, 2, 3)])
        for n in (1, 2, 3):
            page = files[f"demo-guia/modulo-{n}/page.tsx"]
            self.assertIn(f"module={{{n}}}", page)
            self.assertIn("totalModules={3}", page)
            self.assertEqual(page.count("<Quiz"), 1)
            self.assertIn(f"moduleNum={{{n}}}", page)
        self.assertRegex(files["course.sql"], r"false,\s*3,")
        self.assertEqual(files["courses-entry.ts"].count('"Basics"'), 3)
        self.assertIn("num: 3,", files["demo-guia/page.tsx"])

    def test_lessons_are_top_level_h2_and_unused_components_not_imported(self):
        files = self.build(b_fixture())

        first = files["demo-guia/modulo-1/page.tsx"]
        second = files["demo-guia/modulo-2/page.tsx"]
        self.assertIn('<h2>{"Types"}</h2>', first)
        self.assertIn("<Exercise", first)
        self.assertIn('from "@/components/course/exercise"', first)
        self.assertNotIn('from "@/components/course/exercise"', second)
        self.assertNotIn('from "@/components/course/callout"', second)
        self.assertIn('<CodeBlock label={"Ejercicio 1 · código"}>{"// here"}</CodeBlock>', first)
        answer = first[first.index("answer={"):]
        self.assertLess(answer.index('{"int x = 5;"}'), answer.index("/>"))
        self.assertIn('<code>{"int"}</code>', first)

    def test_exam_uses_quiz_outside_modules(self):
        files = self.build(b_fixture())

        exam = files["demo-guia/simulacro/page.tsx"]
        self.assertNotIn("ModuleLayout", exam)
        self.assertIn("moduleNum={0}", exam)
        self.assertIn("courseId={COURSE_ID}", exam)
        # The code of a question goes inside it, not in a block above the quiz.
        self.assertIn('{ text: "What does this print?", code: "print(1);", options: [', exam)
        self.assertNotIn("<CodeBlock", exam)
        self.assertNotIn("Pregunta 1 · código", exam)
        self.assertIn('"/simulacro"', files["demo-guia/modulo-2/page.tsx"])

    def test_added_items_are_marked(self):
        guide = b_fixture()
        module = guide["modules"][0]
        module["preQuestion"]["added"] = True
        module["exercises"][0]["added"] = True
        module["quiz"][0]["added"] = True

        files = self.build(guide)

        page = files["demo-guia/modulo-1/page.tsx"]
        # Chips: preQuestion, exercise and the code block the fixture marks.
        # Quiz takes only strings, so the question carries the mark in its text.
        self.assertEqual(page.count('"Añadido · no viene del material del curso"'), 3, page)
        self.assertIn('text: "Añadido · Which type holds 5?"', page)
        self.assertNotIn("Añadido", files["demo-guia/modulo-2/page.tsx"])

    def test_registry_entry_has_labels_in_both_locales(self):
        entry = self.build(b_fixture())["courses-entry.ts"]

        self.assertIn('"demo-guia": {', entry)
        self.assertIn('es: { label: "Guía" }', entry)
        self.assertIn('en: { label: "Guía" }', entry)
        self.assertIn('PROTECTED_PREFIX = "/demo-guia"', entry)

    def test_steps_cover_manual_work_and_warnings(self):
        steps = self.build(b_fixture())["STEPS.md"]

        for needed in ("src/content/courses.ts", "src/content/course-i18n.ts", "PROTECTED",
                       "middleware.ts", "course.sql", "status='draft'", "visible=false",
                       "total_units=2", "npx tsc --noEmit", "npm run lint", "npm run build"):
            self.assertIn(needed, steps)
        flat = " ".join(steps.split())
        # Three checks the user makes in their own checkout, before SQL and deploy.
        checks = [
            "¿Un curso en borrador se abre con su URL directa?",
            "¿Qué desbloquea completar el curso?",
            "¿La base de datos es la de producción?",
        ]
        for needed in checks:
            self.assertIn(needed, flat)
        self.assertIn("certificados o cobros", flat)
        sql_gate = flat.index("Confirma con el dueño antes de ejecutar `course.sql`")
        deploy_gate = flat.index("Confirma con el dueño antes de desplegar")
        self.assertLess(max(flat.index(c) for c in checks), sql_gate)
        self.assertLess(sql_gate, deploy_gate)
        self.assertIn("decisión explícita del dueño antes de publicar", flat)
        self.assertIn("no cambies el id del curso ni renumeres módulos", flat)

    def test_steps_name_the_checkout_contract_and_a_student_walkthrough(self):
        flat = " ".join(self.build(b_fixture())["STEPS.md"].split())

        for needed in ("completeOnQuiz", "privateCard", "`level`", "`tags`", "isUnitKey",
                       "src/components/course/diagrams.tsx", "`code`", "`heading`", "`mode`"):
            self.assertIn(needed, flat)
        walk = flat.index("Recorre el curso como estudiante")
        self.assertLess(walk, flat.index("Confirma con el dueño antes de desplegar"))
        for needed in ("Aprueba el quiz de un módulo", "índice", "Abre el simulacro", "360 px"):
            self.assertIn(needed, flat[walk:])
        self.assertNotIn("certificado", flat.replace("certificados o cobros", ""))

    def test_sql_asks_to_check_for_production_first(self):
        sql = self.build(b_fixture())["course.sql"]

        self.assertIn("Check whether this database is production", sql)
        self.assertIn("confirm with the owner before running", sql)


class BuildGuiasAppFeaturesTest(BuildGuiasAppTestCase):
    """What the hand-fixed reference course needed from the generator."""

    def setUp(self):
        super().setUp()
        full = self.dir / "full"
        full.mkdir()
        paths = build_guiasapp(full_fixture(), full)
        self.files = {path.relative_to(full).as_posix(): path.read_text(encoding="utf-8") for path in paths}
        self.module = self.files["demo-guia/modulo-1/page.tsx"]
        self.exam = self.files["demo-guia/simulacro/page.tsx"]
        self.index = self.files["demo-guia/page.tsx"]

    def test_module_quiz_code_goes_inside_its_question(self):
        guide = b_fixture()
        guide["modules"][1]["quiz"][0]["code"] = "int y = 2;"

        page = self.build(guide)["demo-guia/modulo-2/page.tsx"]

        self.assertIn('{ text: "Which type holds 5?", code: "int y = 2;", options: [', page)
        self.assertNotIn("<CodeBlock", page)

    def test_exam_has_its_own_heading_and_says_what_to_do(self):
        self.assertIn('heading={"1 pregunta"}', self.exam)
        self.assertNotIn("Módulo 0", self.exam)
        self.assertIn("No cuenta para el progreso del curso", self.exam)
        self.assertIn('"Parte 1: 1 pregunta."', self.exam)
        self.assertIn('"Parte 2: 1 programa."', self.exam)
        self.assertIn('href="#parte-2"', self.exam)
        self.assertIn('<section id="parte-2"', self.exam)
        self.assertLess(self.exam.index("<Quiz"), self.exam.index('<section id="parte-2"'))

    def test_exam_without_problems_has_no_second_part(self):
        exam = self.build(b_fixture())["demo-guia/simulacro/page.tsx"]

        self.assertIn('heading={"1 pregunta"}', exam)
        self.assertNotIn("parte-2", exam)
        self.assertNotIn("AiFeedback", exam)

    def test_writing_problem_has_sample_rubric_solution_and_java_review(self):
        exam = self.exam
        self.assertIn('import { AiFeedback } from "@/components/course/ai-feedback";', exam)
        self.assertIn('import { Exercise } from "@/components/course/exercise";', exam)
        self.assertIn('<CodeBlock label={"Problema 1 · ejemplo de entrada"}>{"2\\n3\\n"}</CodeBlock>', exam)
        self.assertIn('<CodeBlock label={"Problema 1 · ejemplo de salida"}>{"Sum: 5"}</CodeBlock>', exam)
        self.assertIn('<li>{"Reads both numbers (5 points)"}</li>', exam)
        review = exam[exam.index("<AiFeedback"):]
        review = review[:review.index("/>")]
        for needed in ("course={COURSE_ID}", "module={0}", 'exerciseId={"sim-p1"}', 'mode="java"',
                       'rubric={["Reads both numbers (5 points)", "Prints the sum (5 points)"]}',
                       "locale={locale}", 'title={"Revisión de tu código con IA"}'):
            self.assertIn(needed, review)
        self.assertIn("Read two integers and print their sum.", review)
        self.assertLess(exam.index('id={"sim-p1"}'), exam.index("<AiFeedback"))

    def test_review_without_compiled_java_answer_has_no_java_mode(self):
        guide = full_fixture()
        problem = guide["exam"]["problems"][0]
        for key in ("answerCompile", "run"):
            del problem[key]

        exam = self.build(guide)["demo-guia/simulacro/page.tsx"]

        self.assertIn("<AiFeedback", exam)
        self.assertNotIn("mode=", exam)
        self.assertIn('"Parte 2: 1 problema."', exam)

    def test_module_exercise_with_rubric_gets_a_review_for_its_module(self):
        review = self.module[self.module.index("<AiFeedback"):]
        self.assertIn("module={1}", review)
        self.assertIn('exerciseId={"m1-e2"}', review)
        self.assertIn('<CodeBlock label={"Ejercicio 2 · ejemplo de salida"}>{"Double: 42"}</CodeBlock>', self.module)
        self.assertEqual(self.module.count("<AiFeedback"), 1)

    def test_index_has_cta_progress_full_titles_and_unit_keys(self):
        index = self.index
        self.assertIn('import { isUnitKey } from "@/lib/progress-keys";', index)
        self.assertIn(".filter((p) => isUnitKey(p.item_key))", index)
        self.assertIn('title: "Module 1 in Java"', index)
        self.assertIn('title: "Module 2"', index)
        self.assertIn('"Continuar: módulo " + pending.num', index)
        self.assertIn('"Empezar: módulo 1"', index)
        self.assertIn('className="progress-track"', index)
        self.assertIn('"Cómo estudiar cada módulo"', index)
        self.assertIn('" · ✓ completado"', index)
        self.assertIn("1 problema", index)

    def test_registry_entry_completes_on_quiz_and_has_a_private_card(self):
        entry = self.files["courses-entry.ts"]

        self.assertIn("completeOnQuiz: true,", entry)
        self.assertIn(
            'privateCard: { title: "Guía", subtitle: "Materia Demo", color: "#1A2b3C", '
            'level: "intro", tags: ["programming", "java"] },',
            entry,
        )

    def test_sql_has_level_and_tags(self):
        sql = self.files["course.sql"]

        self.assertIn("(id, type, title, subtitle, color, level, tags, status, visible, total_units, content_ref)", sql)
        self.assertIn("'#1A2b3C', 'intro', ARRAY['programming', 'java'], 'draft', false, 2,", sql)

    def test_refuses_a_guide_without_level_or_tags(self):
        for key in ("level", "tags"):
            guide = full_fixture()
            del guide["meta"][key]
            with self.subTest(missing=key), self.assertRaisesRegex(ValueError, f"meta.{key}"):
                build_guiasapp(guide, self.out)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_diagram_uses_the_component_props(self):
        imports = 'import { Branch, Cells, Diagram, Grid, Note, Refs, Steps, Tree, Uml } from "@/components/course/diagrams";'
        self.assertIn(imports, self.module)
        self.assertNotIn("diagrams", self.files["demo-guia/modulo-2/page.tsx"])
        for needed in (
            '<Diagram title={"Objects in memory"}>',
            '<Uml name={"Box"} tag={"class"} attrs={["- size: int"]} methods={["+ grow()"]} />',
            '<Tree parent={{ name: "Shape" }} label={"extends"} kids={<><Uml name={"Circle"} /><Uml name={"Square"} /></>} />',
            '<Cells name={"v"} values={["10.0", 3]} mark={[1]} />',
            '<Grid rows={[["1", "2"], ["3", "4"]]} mark={["0,1"]} head={["a", "b"]} side={["x", "y"]} />',
            '<Refs items={[{ from: "b1", to: "Box\\nsize = 2" }, { from: "b2", to: null }]} />',
            '<Steps items={["read", "compute"]} />',
            '<Branch test={"n \\u003e 0"} paths={[{ label: "yes", steps: ["print"] }, { label: "no", steps: ["stop"] }]} />',
            '<Note>{"area() = 10.0"}</Note>',
            "</Diagram>",
        ):
            self.assertIn(needed, self.module)

    def test_long_words_wrap_on_narrow_screens(self):
        self.assertIn('lineHeight: 1.7, overflowWrap: "anywhere" }}>{"Material del curso: ', self.module)
        self.assertIn('<div style={{ overflowWrap: "anywhere" }}>\n    <Quiz', self.module)
        self.assertIn('margin: "0 0 16px", overflowWrap: "anywhere" }}>', self.module)
        self.assertIn('<div style={{ overflowWrap: "anywhere" }}>\n      <Quiz', self.exam)


class BuildGuiasAppRefusalTest(BuildGuiasAppTestCase):
    def test_refuses_module_numbers_that_are_not_1_to_n(self):
        for nums in ((1, 3), (2, 1)):
            guide = b_fixture()
            for module, num in zip(guide["modules"], nums):
                module["num"] = num
            with self.subTest(nums=nums), self.assertRaisesRegex(ValueError, "1..2"):
                build_guiasapp(guide, self.out)

    def test_refuses_existing_course_folder(self):
        (self.out / "demo-guia" / "modulo-7").mkdir(parents=True)

        with self.assertRaisesRegex(ValueError, "demo-guia"):
            build_guiasapp(b_fixture(), self.out)
        self.assertFalse((self.out / "course.sql").exists())

    def test_refuses_target_outside_out(self):
        elsewhere = self.dir / "elsewhere.ts"
        (self.out / "courses-entry.ts").symlink_to(elsewhere)

        with self.assertRaisesRegex(ValueError, "courses-entry.ts"):
            build_guiasapp(b_fixture(), self.out)
        self.assertFalse(elsewhere.exists())

    def test_rejects_invalid_guide(self):
        guide = b_fixture()
        guide["modules"] = []

        with self.assertRaisesRegex(ValueError, "modules"):
            build_guiasapp(guide, self.out)


class BuildGuiasAppRouteTest(BuildGuiasAppTestCase):
    """--app reads the route folders of the user's checkout; nothing is hard-coded."""

    def setUp(self):
        super().setUp()
        self.app = make_app(
            self.dir / "checkout",
            "api-x",
            "[locale]/(grupo)/alpha-curso/modulo-1",
            "[locale]/(otro)/entrar",
            "[locale]/beta/[slug]/gamma",
            "[locale]/_interno",
        )

    def with_id(self, course_id):
        guide = b_fixture()
        guide["meta"]["id"] = course_id
        return guide

    def test_refuses_id_equal_to_or_start_of_a_route_folder(self):
        for course_id in ("alpha-curso", "alp", "entrar", "api-x", "api", "beta", "b"):
            with self.subTest(id=course_id), self.assertRaisesRegex(ValueError, course_id):
                build_guiasapp(self.with_id(course_id), self.out, app=self.app)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_accepts_ids_that_are_not_the_start_of_a_route(self):
        # Extending a route is fine; groups, params, private and nested folders are not routes.
        for course_id in ("alpha-curso-2", "grupo", "locale", "slug", "gamma", "modulo-1", "interno"):
            with self.subTest(id=course_id):
                self.assertIn(f"{course_id}/page.tsx", self.build(self.with_id(course_id), app=self.app))

    def test_refuses_app_without_src_app(self):
        empty = self.dir / "empty"
        empty.mkdir()

        with self.assertRaisesRegex(ValueError, "src/app"):
            build_guiasapp(b_fixture(), self.out, app=empty)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_steps_say_whether_the_route_was_checked(self):
        checked = " ".join(self.build(b_fixture(), app=self.app)["STEPS.md"].split())
        self.assertIn(f"Se comprobó contra las carpetas de rutas de `{self.app}`", checked)

        (self.out / "demo-guia").rename(self.dir / "first")
        unchecked = " ".join(self.build(b_fixture())["STEPS.md"].split())
        self.assertIn("Se generó sin `--app`: comprueba la ruta a mano", unchecked)
        for steps in (checked, unchecked):
            self.assertIn("Ninguna carpeta de rutas puede llamarse `demo-guia` ni empezar por `demo-guia`", steps)
            self.assertIn("códigos de idioma", steps)
            self.assertIn("ids que solo existan en la tabla `courses`", steps)


class BuildGuiasAppCliTest(BuildGuiasAppTestCase):
    def run_cli(self, guide_path, out, *extra):
        return subprocess.run(
            [
                sys.executable, "-I", "-B", str(SCRIPTS / "build_guiasapp.py"),
                str(guide_path), "--out", str(out), *map(str, extra),
            ],
            capture_output=True,
            text=True,
        )

    def assert_fails(self, done, message):
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("error:", done.stderr)
        self.assertIn(message, done.stderr)
        self.assertNotIn("Traceback", done.stderr)

    def test_cli_writes_files(self):
        guide = self.dir / "guide.json"
        guide.write_text(json.dumps(b_fixture()), encoding="utf-8")

        done = self.run_cli(guide, self.out)

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((self.out / "demo-guia" / "modulo-2" / "page.tsx").is_file())
        self.assertIn("STEPS.md", done.stdout)
        self.assertIn("--app", done.stdout, "without --app the route check is left to the user")

    def test_cli_checks_routes_with_app(self):
        guide = self.dir / "guide.json"
        guide.write_text(json.dumps(b_fixture()), encoding="utf-8")
        app = make_app(self.dir / "checkout", "[locale]/(grupo)/demo-guia-pro")

        self.assert_fails(self.run_cli(guide, self.out, "--app", app), "demo")
        self.assertEqual(list(self.out.iterdir()), [])

        free = make_app(self.dir / "free", "[locale]/(grupo)/otra")
        done = self.run_cli(guide, self.out, "--app", free)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("--app", done.stdout)

    def test_cli_rejects_invalid_guide_without_writing(self):
        guide = self.dir / "guide.json"
        broken = b_fixture()
        broken["modules"][0]["quiz"] = []
        guide.write_text(json.dumps(broken), encoding="utf-8")

        self.assert_fails(self.run_cli(guide, self.out), "modules[0].quiz")
        self.assertEqual(list(self.out.iterdir()), [])

    def test_cli_never_overwrites_the_guide(self):
        guide = self.out / "course.sql"
        guide.write_text(json.dumps(b_fixture()), encoding="utf-8")

        self.assert_fails(self.run_cli(guide, self.out), "course.sql")
        self.assertEqual(json.loads(guide.read_text(encoding="utf-8")), b_fixture())
        self.assertFalse((self.out / "demo-guia").exists())

    def test_cli_reports_missing_out_folder(self):
        guide = self.dir / "guide.json"
        guide.write_text(json.dumps(b_fixture()), encoding="utf-8")

        self.assert_fails(self.run_cli(guide, self.dir / "absent"), "absent")

    def test_cli_usage_error_exits_1(self):
        done = subprocess.run(
            [sys.executable, "-I", "-B", str(SCRIPTS / "build_guiasapp.py")],
            capture_output=True,
            text=True,
        )

        self.assertEqual(done.returncode, 1)


class PythonVersionTest(unittest.TestCase):
    def test_old_python_gets_a_clear_message(self):
        code = (
            "import runpy, sys; path = sys.argv[1]; sys.argv = [path]; "
            "sys.version_info = (3, 9, 6); runpy.run_path(path, run_name='__main__')"
        )
        names = ("extract", "validate", "check_java", "build_html", "build_guiasapp")
        for name in names:
            with self.subTest(script=name):
                done = subprocess.run(
                    [sys.executable, "-I", "-B", "-c", code, str(SCRIPTS / f"{name}.py")],
                    capture_output=True,
                    text=True,
                )

                self.assertEqual(done.returncode, 1, done.stderr)
                self.assertIn("needs Python 3.10 or later", done.stderr)
                self.assertNotIn("Traceback", done.stderr)


if __name__ == "__main__":
    unittest.main()
