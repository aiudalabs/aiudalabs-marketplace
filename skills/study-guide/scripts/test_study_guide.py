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
from check_java import JavacUnavailable, check_java, file_name, require_javac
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


class ValidateTest(unittest.TestCase):
    def assert_error_at(self, guide, location):
        errors = validate(guide)
        self.assertTrue(
            any(error.startswith(f"{location}:") for error in errors),
            f"no error at {location}: {errors}",
        )

    def test_valid_fixture_has_no_errors(self):
        self.assertEqual(validate(fixture()), [])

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

    def run_cli(self, script, content, env=None):
        path = self.dir / "guide.json"
        path.write_text(content, encoding="utf-8")
        return subprocess.run(
            [sys.executable, "-I", "-B", str(SCRIPTS / script), str(path)],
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
    """The fixture with untrusted-looking text in every field that reaches TSX."""
    guide = fixture()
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
    exercise = first["exercises"][0]
    exercise.update(title=rich, prompt=rich, steps=[rich], answer=rich)
    exercise.update(code=HOSTILE, answerCode=HOSTILE)
    exam = guide["exam"]["questions"][0]
    exam.update(text=rich, code=HOSTILE)
    return guide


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
        guide = fixture()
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
        guide = fixture()
        guide["meta"]["subject"] = "a\x00b"

        with self.assertRaisesRegex(ValueError, "meta.subject"):
            build_guiasapp(guide, self.out)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_module_count_matches(self):
        guide = fixture()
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
        files = self.build(fixture())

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
        files = self.build(fixture())

        exam = files["demo-guia/simulacro/page.tsx"]
        self.assertNotIn("ModuleLayout", exam)
        self.assertIn("moduleNum={0}", exam)
        self.assertIn("courseId={COURSE_ID}", exam)
        self.assertIn('<CodeBlock label={"Pregunta 1 · código"}>{"print(1);"}</CodeBlock>', exam)
        self.assertIn('"/simulacro"', files["demo-guia/modulo-2/page.tsx"])

    def test_added_items_are_marked(self):
        guide = fixture()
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
        entry = self.build(fixture())["courses-entry.ts"]

        self.assertIn('"demo-guia": {', entry)
        self.assertIn('es: { label: "Guía" }', entry)
        self.assertIn('en: { label: "Guía" }', entry)
        self.assertIn('PROTECTED_PREFIX = "/demo-guia"', entry)

    def test_steps_cover_manual_work_and_warnings(self):
        steps = self.build(fixture())["STEPS.md"]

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

    def test_sql_asks_to_check_for_production_first(self):
        sql = self.build(fixture())["course.sql"]

        self.assertIn("Check whether this database is production", sql)
        self.assertIn("confirm with the owner before running", sql)


class BuildGuiasAppRefusalTest(BuildGuiasAppTestCase):
    def test_refuses_module_numbers_that_are_not_1_to_n(self):
        for nums in ((1, 3), (2, 1)):
            guide = fixture()
            for module, num in zip(guide["modules"], nums):
                module["num"] = num
            with self.subTest(nums=nums), self.assertRaisesRegex(ValueError, "1..2"):
                build_guiasapp(guide, self.out)

    def test_refuses_existing_course_folder(self):
        (self.out / "demo-guia" / "modulo-7").mkdir(parents=True)

        with self.assertRaisesRegex(ValueError, "demo-guia"):
            build_guiasapp(fixture(), self.out)
        self.assertFalse((self.out / "course.sql").exists())

    def test_refuses_target_outside_out(self):
        elsewhere = self.dir / "elsewhere.ts"
        (self.out / "courses-entry.ts").symlink_to(elsewhere)

        with self.assertRaisesRegex(ValueError, "courses-entry.ts"):
            build_guiasapp(fixture(), self.out)
        self.assertFalse(elsewhere.exists())

    def test_rejects_invalid_guide(self):
        guide = fixture()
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
        guide = fixture()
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
            build_guiasapp(fixture(), self.out, app=empty)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_steps_say_whether_the_route_was_checked(self):
        checked = " ".join(self.build(fixture(), app=self.app)["STEPS.md"].split())
        self.assertIn(f"Se comprobó contra las carpetas de rutas de `{self.app}`", checked)

        (self.out / "demo-guia").rename(self.dir / "first")
        unchecked = " ".join(self.build(fixture())["STEPS.md"].split())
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
        guide.write_text(json.dumps(fixture()), encoding="utf-8")

        done = self.run_cli(guide, self.out)

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((self.out / "demo-guia" / "modulo-2" / "page.tsx").is_file())
        self.assertIn("STEPS.md", done.stdout)
        self.assertIn("--app", done.stdout, "without --app the route check is left to the user")

    def test_cli_checks_routes_with_app(self):
        guide = self.dir / "guide.json"
        guide.write_text(json.dumps(fixture()), encoding="utf-8")
        app = make_app(self.dir / "checkout", "[locale]/(grupo)/demo-guia-pro")

        self.assert_fails(self.run_cli(guide, self.out, "--app", app), "demo")
        self.assertEqual(list(self.out.iterdir()), [])

        free = make_app(self.dir / "free", "[locale]/(grupo)/otra")
        done = self.run_cli(guide, self.out, "--app", free)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("--app", done.stdout)

    def test_cli_rejects_invalid_guide_without_writing(self):
        guide = self.dir / "guide.json"
        broken = fixture()
        broken["modules"][0]["quiz"] = []
        guide.write_text(json.dumps(broken), encoding="utf-8")

        self.assert_fails(self.run_cli(guide, self.out), "modules[0].quiz")
        self.assertEqual(list(self.out.iterdir()), [])

    def test_cli_never_overwrites_the_guide(self):
        guide = self.out / "course.sql"
        guide.write_text(json.dumps(fixture()), encoding="utf-8")

        self.assert_fails(self.run_cli(guide, self.out), "course.sql")
        self.assertEqual(json.loads(guide.read_text(encoding="utf-8")), fixture())
        self.assertFalse((self.out / "demo-guia").exists())

    def test_cli_reports_missing_out_folder(self):
        guide = self.dir / "guide.json"
        guide.write_text(json.dumps(fixture()), encoding="utf-8")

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
