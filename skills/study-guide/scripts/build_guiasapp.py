#!/usr/bin/env python3
"""Build guias-app pages (mode B) from a guide.json.

Usage: build_guiasapp.py GUIDE --out DIR [--app CHECKOUT]

The guide is validated first; any error is printed and the script exits 1
without writing. With --app, the course id is also checked against the route
folders of that guias-app checkout, which is only read. Everything is written
inside DIR (which must exist):

  <id>/page.tsx                 course index
  <id>/modulo-N/page.tsx        one ModuleLayout page per module
  <id>/simulacro/page.tsx       mock exam, outside the modules
  courses-entry.ts              registry, course-i18n and PROTECTED snippets
  course.sql                    catalog row, status='draft', visible=false
  STEPS.md                      the manual steps, in order

Nothing is written to a guias-app checkout or a database: STEPS.md says how.

Guide text is untrusted for code generation. It only ever appears in TSX as a
JSON string literal inside {...}, never in a comment, an attribute string or a
template literal, and in SQL as a quoted literal with quotes doubled.
"""

import argparse
import json
import re
import sys
from pathlib import Path

if sys.version_info < (3, 10):
    found = "{}.{}".format(*sys.version_info[:2])
    sys.exit(f"error: study-guide needs Python 3.10 or later (this is {found})")

# python3 -I leaves the script folder off sys.path. Importing a sibling must
# also not drop a __pycache__ folder into the skill.
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True

from validate import load_guide, validate

ADDED = "Añadido · no viene del material del curso"
ADDED_PREFIX = "Añadido · "
EXAM_TITLE = "Simulacro de examen"
# The exam reuses Quiz, which saves a pass as `quiz-<moduleNum>`. Module 0 never
# names a real module, so passing the exam can never unlock a module's gate.
EXAM_MODULE = 0
# Inside a JS string these are harmless, but escaping them keeps "</script>",
# HTML-looking text and the two JS line separators out of the file entirely.
JS_ESCAPES = str.maketrans({ch: "\\u%04x" % ord(ch) for ch in "<>&" + chr(0x2028) + chr(0x2029)})
COMPONENTS = {
    "ModuleLayout": "module-layout",
    "PreQuestion": "pre-question",
    "Callout": "callout",
    "Exercise": "exercise",
    "AiFeedback": "ai-feedback",
    "Quiz": "quiz",
    "CodeBlock": "pm-blocks",
}
# One module exports every diagram part; each page imports only the parts it uses.
DIAGRAMS = ("Branch", "Cells", "Diagram", "Grid", "Note", "Refs", "Steps", "Tree", "Uml")
PAGE_STYLE = (
    '{ "--course": COLOR, "--on-course": "#fff", maxWidth: "var(--max-content)", '
    'margin: "0 auto", padding: "0 0 56px" } as CSSProperties'
)
# overflowWrap keeps long file names, code and options inside a 360 px screen.
WRAP = '{{ overflowWrap: "anywhere" }}'
ADDED_STYLE = (
    '{{ borderLeft: "2px dashed var(--ink4)", paddingLeft: 14, margin: "0 0 16px", overflowWrap: "anywhere" }}'
)
MUTED = '{{ fontSize: "var(--fs-small)", color: "var(--ink3)", lineHeight: 1.7 }}'
SOURCES_STYLE = '{{ fontSize: "var(--fs-small)", color: "var(--ink3)", lineHeight: 1.7, overflowWrap: "anywhere" }}'
ROW_STYLE = '{{ display: "flex", flexWrap: "wrap", gap: 12, justifyContent: "center", width: "100%" }}'
CARD_STYLE = '{{ background: "var(--bg2)", padding: "18px 22px", marginTop: 14 }}'
LIST_STYLE = (
    '{{ margin: 0, paddingLeft: 18, listStyle: "LIST", fontSize: "var(--fs-small)", '
    'color: "var(--ink2)", lineHeight: 1.75 }}'
)
H1_STYLE = (
    '{{ fontSize: "var(--fs-h1)", fontWeight: 900, lineHeight: 1.08, '
    'letterSpacing: "-0.035em", margin: "16px 0 14px" }}'
)
H2_STYLE = '{{ fontSize: "var(--fs-h2)", fontWeight: 900, margin: "MARGIN" }}'
LEGEND_STYLE = '{{ fontSize: "var(--fs-small)", color: "var(--ink3)", lineHeight: 1.7, marginTop: 14 }}'
NOTE_STYLE = '{{ fontSize: "var(--fs-small)", color: "var(--ink3)", lineHeight: 1.7, margin: "10px 0 0" }}'
REVIEW_BUTTON = "Evaluar mi entregable"


# ── TSX pieces ──────────────────────────────────────────────────────────────


def lit(value) -> str:
    """A JS literal for a JSON value (string, number, bool)."""
    return json.dumps(value, ensure_ascii=False).translate(JS_ESCAPES)


def expr(value) -> str:
    return "{" + lit(value) + "}"


def plain(text: str) -> str:
    """For props typed as string: backticks cannot become <code> there."""
    return text.replace("`", "")


def code_parts(text: str) -> list[str]:
    """Odd positions are inline code. An unpaired backtick stays as is."""
    parts = text.split("`")
    if len(parts) % 2 == 0:
        last = parts.pop()
        parts[-1] += "`" + last
    return parts


def rich(text: str) -> str:
    """JSX children for text where `backticks` mark inline code."""
    out = []
    for index, part in enumerate(code_parts(text)):
        if not part:
            continue
        out.append(f"<code>{expr(part)}</code>" if index % 2 else expr(part))
    return "".join(out)


def node(text: str) -> str:
    return f"<>{rich(text)}</>"


def code_block(code: str, label: str | None = None) -> str:
    attribute = f" label={expr(label)}" if label else ""
    return f"<CodeBlock{attribute}>{expr(code)}</CodeBlock>"


def marked(lines: list[str], added: bool) -> list[str]:
    """Wrap an item the source files do not contain, with a visible chip."""
    if not added:
        return lines
    chip = f'<p className="eyebrow">{expr(ADDED)}</p>'
    return [f"<div style={ADDED_STYLE}>", chip, *lines, "</div>"]


def count(number: int, one: str, many: str) -> str:
    return f"{number} {one if number == 1 else many}"


def wrapped(tag: str, text: str) -> str:
    """Opening tag; inline code can be a long unbroken word, so it may wrap anywhere."""
    return f"<{tag} style={WRAP}>" if "`" in text else f"<{tag}>"


# ── Diagrams: guide text goes in only through lit(), as for every other prop ──


def uml_object(item: dict) -> str:
    keys = [key for key in ("name", "tag", "attrs", "methods") if item.get(key)]
    return "{ " + ", ".join(f"{key}: {lit(item[key])}" for key in keys) + " }"


def uml_tag(item: dict) -> str:
    keys = [key for key in ("name", "tag", "attrs", "methods") if item.get(key)]
    return "<Uml " + " ".join(f"{key}={{{lit(item[key])}}}" for key in keys) + " />"


def props(part: dict, keys: tuple) -> str:
    return " ".join(f"{key}={{{lit(part[key])}}}" for key in keys if key in part)


def tree_tag(part: dict) -> str:
    label = f" label={expr(part['label'])}" if "label" in part else ""
    kids = "".join(uml_tag(kid) for kid in part["kids"])
    return f"<Tree parent={{{uml_object(part['parent'])}}}{label} kids={{<>{kids}</>}} />"


def cells_tag(part: dict) -> str:
    index = " index={false}" if part.get("index") is False else ""
    return f"<Cells {props(part, ('name', 'values', 'mark'))}{index} />"


def grid_tag(part: dict) -> str:
    # The component marks a cell with the string "row,column".
    marks = [f"{row},{column}" for row, column in part.get("mark", [])]
    pieces = [f"rows={{{lit(part['rows'])}}}"]
    if marks:
        pieces.append(f"mark={{{lit(marks)}}}")
    labels = props(part, ("head", "side"))
    if labels:
        pieces.append(labels)
    return f"<Grid {' '.join(pieces)} />"


def refs_tag(part: dict) -> str:
    # A reference without `to` holds null: the component draws it dashed.
    items = ", ".join(
        f"{{ from: {lit(item['from'])}, to: {lit(item.get('to'))} }}" for item in part["items"]
    )
    return f"<Refs items={{[{items}]}} />"


def branch_tag(part: dict) -> str:
    paths = ", ".join(
        f"{{ label: {lit(path['label'])}, steps: {lit(path['steps'])} }}" for path in part["paths"]
    )
    return f"<Branch test={expr(part['test'])} paths={{[{paths}]}} />"


PART_TAGS = {
    "classes": lambda part: f"<div style={ROW_STYLE}>" + "".join(map(uml_tag, part["items"])) + "</div>",
    "tree": tree_tag,
    "cells": cells_tag,
    "grid": grid_tag,
    "refs": refs_tag,
    "steps": lambda part: f"<Steps items={{{lit(part['items'])}}} />",
    "branch": branch_tag,
    "note": lambda part: f"<Note>{expr(part['text'])}</Note>",
}


def diagram_lines(block: dict) -> list[str]:
    parts = ["  " + PART_TAGS[part["t"]](part) for part in block["parts"]]
    return [f"<Diagram title={expr(block['title'])}>", *parts, "</Diagram>"]


def block_lines(block: dict) -> list[str]:
    kind = block["t"]
    if kind == "p":
        lines = [f"{wrapped('p', block['text'])}{rich(block['text'])}</p>"]
    elif kind == "list":
        items = block["items"]
        lines = [wrapped("ul", "".join(items)), *(f"<li>{rich(item)}</li>" for item in items), "</ul>"]
    elif kind == "code":
        lines = [code_block(block["code"])]
    elif kind == "diagram":
        lines = diagram_lines(block)
    else:
        lines = [
            f"<Callout type={expr(block['type'])} label={expr(plain(block['label']))}>"
            f"{rich(block['text'])}</Callout>"
        ]
    return marked(lines, block.get("added", False))


def sample_lines(exercise: dict, prefix: str) -> list[str]:
    """Code, sample input and output and the rubric, above the exercise card."""
    lines = [code_block(exercise["code"], f"{prefix} · código")] if "code" in exercise else []
    for key, label in (("sampleInput", "ejemplo de entrada"), ("sampleOutput", "ejemplo de salida")):
        if key in exercise:
            lines.append(code_block(exercise[key], f"{prefix} · {label}"))
    if "rubric" not in exercise:
        return lines
    items = [f"<li>{rich(item)}</li>" for item in exercise["rubric"]]
    return lines + [f'<p className="eyebrow">{expr("Rúbrica")}</p>', "<ul>", *items, "</ul>"]


def is_java(exercise: dict) -> bool:
    """answerCompile marks a complete Java unit, so its review uses the Java mode."""
    return exercise.get("answerCompile") is True


def review_context(exercise: dict) -> str:
    """What the reviewer reads besides the rubric: the prompt and the sample."""
    parts = [plain(exercise["prompt"])]
    for key, label in (("sampleInput", "Ejemplo de entrada:"), ("sampleOutput", "Salida esperada en el ejemplo:")):
        if key in exercise:
            parts.append(label + "\n" + exercise[key])
    return "\n".join(parts)


def review_lines(exercise: dict, module_num: int) -> list[str]:
    """AI review of a writing exercise against its rubric. Only `rubric` turns it on."""
    if "rubric" not in exercise:
        return []
    java = is_java(exercise)
    title = "Revisión de tu código con IA" if java else "Revisión de tu solución con IA"
    placeholder = "Pega aquí tu programa Java completo…" if java else "Pega aquí tu solución completa…"
    return [
        "<AiFeedback",
        "  course={COURSE_ID}",
        f"  module={{{module_num}}}",
        f"  exerciseId={expr(exercise['id'])}",
        *(['  mode="java"'] if java else []),
        f"  title={expr(title)}",
        f"  placeholder={expr(placeholder)}",
        f"  context={expr(review_context(exercise))}",
        f"  rubric={{{lit([plain(item) for item in exercise['rubric']])}}}",
        "  locale={locale}",
        "/>",
    ]


def exercise_lines(exercise: dict, module_num: int, prefix: str = "Ejercicio") -> list[str]:
    lines = sample_lines(exercise, f"{prefix} {exercise['num']}")
    answer = rich(exercise["answer"])
    if "answerCode" in exercise:
        # The answer box centers bold white text; code reads better left-aligned.
        answer += (
            '<div style={{ textAlign: "left", fontSize: "var(--fs-body)", fontWeight: 400 }}>'
            + code_block(exercise["answerCode"], "Respuesta · código")
            + "</div>"
        )
    steps = ", ".join(f"{{ content: {node(step)} }}" for step in exercise["steps"])
    lines += [
        "<Exercise",
        f"  id={expr(exercise['id'])}",
        f"  num={{{exercise['num']}}}",
        f"  title={expr(plain(exercise['title']))}",
        f"  prompt={expr(plain(exercise['prompt']))}",
        f"  steps={{[{steps}]}}",
        f"  answer={{<>{answer}</>}}",
        "  color={COLOR}",
        "/>",
        *review_lines(exercise, module_num),
    ]
    return marked(lines, exercise.get("added", False))


def question_value(question: dict) -> str:
    text = plain(question["text"])
    if question.get("added"):
        text = ADDED_PREFIX + text
    code = f"code: {lit(question['code'])}, " if "code" in question else ""
    options = ", ".join(
        f"{{ label: {lit(plain(o['label']))}, correct: {lit(o['correct'])}, "
        f"feedback: {lit(plain(o['feedback']))} }}"
        for o in question["options"]
    )
    return f"{{ text: {lit(text)}, {code}options: [{options}] }}"


def quiz_lines(questions, module_num, next_href, next_label=None, heading=None) -> list[str]:
    """The quiz inside a wrapper that lets long options and code break on small screens."""
    label = [f"  nextLabel={expr(next_label)}"] if next_label else []
    title = [f"  heading={expr(heading)}"] if heading else []
    return [
        f"<div style={WRAP}>",
        "<Quiz",
        f"  moduleNum={{{module_num}}}",
        *title,
        "  courseId={COURSE_ID}",
        "  color={COLOR}",
        f"  nextHref={{{next_href}}}",
        *label,
        "  questions={[",
        *(f"    {question_value(q)}," for q in questions),
        "  ]}",
        "/>",
        "</div>",
    ]


def imports(body: str, extra: list[str]) -> list[str]:
    """Import only what the page uses: unused imports fail the repo's lint.

    Guide text never contains "<" here (lit() escapes it), so a tag is a tag.
    """
    lines = list(extra)
    for name, path in COMPONENTS.items():
        if re.search(rf"<{name}\b", body):
            lines.append(f'import {{ {name} }} from "@/components/course/{path}";')
    parts = [name for name in DIAGRAMS if re.search(rf"<{name}\b", body)]
    if parts:
        lines.append(f'import {{ {", ".join(parts)} }} from "@/components/course/diagrams";')
    return lines


def page(body_lines, extra_imports, head, function, setup=()) -> str:
    """A server page; `setup` lines run after reading the locale."""
    body = "\n".join("    " + line if line else "" for line in body_lines)
    return "\n".join([
        *imports(body, extra_imports),
        "",
        *head,
        "",
        f"export default async function {function}({{ params }}: {{ params: Promise<{{ locale: string }}> }}) {{",
        "  const { locale } = await params;",
        '  const base = "/" + locale + "/" + COURSE_ID;',
        *setup,
        "  return (",
        body,
        "  );",
        "}",
        "",
    ])


def constants(guide: dict) -> list[str]:
    meta = guide["meta"]
    return [f"const COURSE_ID = {lit(meta['id'])};", f"const COLOR = {lit(meta['color'])};"]


def sources_text(module: dict) -> str:
    found = "; ".join(f"{s['file']}, pág. {s['pages']}" for s in module["sources"])
    return "Material del curso: " + found


def module_page(guide: dict, module: dict) -> str:
    num, total = module["num"], len(guide["modules"])
    last = num == total
    prev_href = "base" if num == 1 else f'base + {lit(f"/modulo-{num - 1}")}'
    next_href = f'base + {lit("/simulacro" if last else f"/modulo-{num + 1}")}'
    next_label = EXAM_TITLE if last else None
    pre = module["preQuestion"]
    titled = [f"  titleItalic={expr(plain(module['titleItalic']))}"] if "titleItalic" in module else []
    body = [
        "<ModuleLayout",
        f"  module={{{num}}}",
        f"  totalModules={{{total}}}",
        f"  title={expr(plain(module['title']))}",
        *titled,
        f"  lead={expr(plain(module['lead']))}",
        "  color={COLOR}",
        "  courseId={COURSE_ID}",
        "  locale={locale}",
        f"  prevHref={{{prev_href}}}",
        f"  nextHref={{{next_href}}}",
        *([f"  nextLabel={expr(next_label)}"] if next_label else []),
        ">",
        # LessonPlayer splits the module on <h2> elements that are direct
        # children, so every section heading stays at this level.
        *marked([
            f"<PreQuestion question={expr(plain(pre['question']))} "
            f"reveal={{{node(pre['reveal'])}}} color={{COLOR}} />"
        ], pre.get("added", False)),
        f"<p style={SOURCES_STYLE}>{expr(sources_text(module))}</p>",
    ]
    for lesson in module["lessons"]:
        body.append(f"<h2>{rich(lesson['title'])}</h2>")
        for block in lesson["blocks"]:
            body += block_lines(block)
    if module["exercises"]:
        body.append(f"<h2>{expr('Ejercicios')}</h2>")
        for exercise in module["exercises"]:
            body += exercise_lines(exercise, num)
    body.append(f"<h2>{expr('Quiz del módulo')}</h2>")
    body += quiz_lines(module["quiz"], num, next_href, next_label)
    body.append("</ModuleLayout>")
    return page(body, [], constants(guide), "StudyGuideModule")


def has_added(value) -> bool:
    if isinstance(value, dict):
        return value.get("added") is True or any(has_added(v) for v in value.values())
    if isinstance(value, list):
        return any(has_added(v) for v in value)
    return False


def full_title(module: dict) -> str:
    """The course index has room for the whole heading: title and italic part."""
    italic = " " + plain(module["titleItalic"]) if "titleItalic" in module else ""
    return plain(module["title"]) + italic


def study_card(guide: dict) -> list[str]:
    total = len(guide["modules"])
    problems = guide["exam"].get("problems", [])
    finish = "Al terminar el módulo" if total == 1 else f"Al terminar los {total} módulos"
    finish += ", haz el simulacro de examen."
    if problems:
        finish += f" Incluye {count(len(problems), 'problema', 'problemas')} para escribir, con revisión de la IA."
    steps = (
        "Lee las lecciones en orden.",
        "Intenta cada ejercicio antes de abrir la solución.",
        "Responde el quiz: se aprueba con 70 % y puedes repetirlo.",
        "Al aprobar el quiz, el módulo queda completado y puedes pasar al siguiente.",
    )
    return [
        f'<div className="card" style={CARD_STYLE.replace("marginTop: 14", "marginTop: 22")}>',
        f'  <div className="eyebrow" style={{{{ marginBottom: 10 }}}}>{expr("Cómo estudiar cada módulo")}</div>',
        f"  <ol style={LIST_STYLE.replace('LIST', 'decimal')}>",
        *(f"    <li>{expr(step)}</li>" for step in steps),
        "  </ol>",
        f"  <p style={NOTE_STYLE}>{expr(finish)}</p>",
        "</div>",
    ]


def index_page(guide: dict) -> str:
    meta = guide["meta"]
    modules = [
        f"  {{ num: {m['num']}, title: {lit(full_title(m))}, lead: {lit(plain(m['lead']))} }},"
        for m in guide["modules"]
    ]
    legend = (
        f"Lo marcado «{ADDED_PREFIX.rstrip(' ·')}» no viene del material del curso: "
        "se agregó para ayudarte a estudiar."
    )
    body = [
        f"<div style={{{PAGE_STYLE}}}>",
        '  <header style={{ padding: "12px 0 30px" }}>',
        f'    <span className="eyebrow">{expr(plain(meta["subject"]))}</span>',
        f"    <h1 style={H1_STYLE}>{expr(plain(meta['title']))}</h1>",
        f"    <p style={MUTED}>{{done.size + \"/\" + MODULES.length + \" módulos completados\"}}</p>",
        '    <div className="progress-track" style={{ margin: "10px 0 20px" }}>',
        '      <div className="progress-fill" style={{ width: (done.size / MODULES.length) * 100 + "%" }} />',
        "    </div>",
        '    <Link href={ctaHref} className="btn btn-primary btn-lg">{ctaLabel}</Link>',
        *("    " + line for line in study_card(guide)),
        *([f"    <p style={LEGEND_STYLE}>{expr(legend)}</p>"] if has_added(guide) else []),
        "  </header>",
        '  <ol style={{ listStyle: "none", padding: 0, margin: "0 0 36px", display: "flex", '
        'flexDirection: "column", gap: 10 }}>',
        "    {MODULES.map((m) => (",
        "      <li key={m.num}>",
        '        <Link href={base + "/modulo-" + m.num} className="card card-hover" '
        'style={{ display: "block", padding: "16px 20px", textDecoration: "none", '
        'borderColor: done.has(m.num) ? "var(--success-line)" : undefined }}>',
        '          <span style={{ display: "block", fontFamily: "var(--mono)", fontSize: "var(--fs-micro)", '
        'color: "var(--ink4)", textTransform: "uppercase", letterSpacing: "0.08em" }}>'
        '{"Módulo " + m.num + (done.has(m.num) ? " · ✓ completado" : "")}</span>',
        '          <span style={{ display: "block", fontSize: "var(--fs-h3)", fontWeight: 800, '
        'color: "var(--ink)" }}>{m.title}</span>',
        '          <span style={{ display: "block", fontSize: "var(--fs-small)", color: "var(--ink3)", '
        'lineHeight: 1.6 }}>{m.lead}</span>',
        "        </Link>",
        "      </li>",
        "    ))}",
        "    <li>",
        f'      <Link href={{base + {lit("/simulacro")}}} className="card card-hover" '
        'style={{ display: "block", padding: "16px 20px", textDecoration: "none", fontWeight: 800 }}>'
        f"{expr(EXAM_TITLE)}</Link>",
        "    </li>",
        "  </ol>",
        "</div>",
    ]
    head = [
        *constants(guide),
        "const MODULES = [",
        *modules,
        "];",
    ]
    extra = [
        'import Link from "next/link";',
        'import { redirect } from "next/navigation";',
        'import type { CSSProperties } from "react";',
        'import { createClient } from "@/lib/supabase/server";',
        'import { isUnitKey } from "@/lib/progress-keys";',
    ]
    # Only module rows count: quiz and lesson rows share the table, so isUnitKey filters them.
    progress = [
        "  const supabase = await createClient();",
        "  const { data: { user } } = await supabase.auth.getUser();",
        '  if (!user) redirect("/" + locale + "/login");',
        "  const { data: progress } = await supabase",
        '    .from("course_item_progress").select("item_key").eq("user_id", user.id).eq("course", COURSE_ID);',
        "  const done = new Set((progress ?? []).filter((p) => isUnitKey(p.item_key))"
        ".map((p) => Number(p.item_key)).filter((n) => !Number.isNaN(n)));",
        "  const pending = MODULES.find((m) => !done.has(m.num));",
        "  const started = (progress ?? []).length > 0;",
        '  const ctaHref = pending ? base + "/modulo-" + pending.num : base + "/simulacro";',
        f"  let ctaLabel = {lit('Hacer el simulacro de examen')};",
        f'  if (pending) ctaLabel = started ? "Continuar: módulo " + pending.num : {lit("Empezar: módulo 1")};',
    ]
    return page(body, extra, head, "StudyGuideCourse", progress)


def writing_count(problems: list) -> str:
    if all(is_java(problem) for problem in problems):
        return count(len(problems), "programa", "programas")
    return count(len(problems), "problema", "problemas")


def exam_intro(questions: list, problems: list) -> list[str]:
    """What the mock exam asks the student to do, before the questions."""
    if not problems:
        intro = (
            "Es un ensayo del examen, con preguntas de todos los módulos. Elige una opción en cada "
            "una: al elegir ves si acertaste y por qué. No cuenta para el progreso del curso."
        )
        return [f"<p style={MUTED}>{expr(intro)}</p>"]
    intro = (
        "Es un ensayo del examen. Tiene dos partes y puedes hacerlas en el orden que quieras. "
        "No cuenta para el progreso del curso."
    )
    parts = [
        (f"Parte 1: {count(len(questions), 'pregunta', 'preguntas')}.",
         " Elige una opción en cada una. Al elegir ves si acertaste y por qué."),
        (f"Parte 2: {writing_count(problems)}.", " Escribes la solución y la IA te explica tus errores."),
    ]
    return [
        f"<p style={MUTED}>{expr(intro)}</p>",
        f'<div className="card" style={CARD_STYLE}>',
        f"  <ul style={LIST_STYLE.replace('LIST', 'disc')}>",
        *(f"    <li><strong>{expr(bold)}</strong>{expr(rest)}</li>" for bold, rest in parts),
        "  </ul>",
        '  <p style={{ margin: "12px 0 0" }}><a href="#parte-2" className="btn btn-outline btn-sm">'
        f"{expr('Ir a la parte 2')}</a></p>",
        "</div>",
        f"<h2 style={H2_STYLE.replace('MARGIN', '28px 0 0')}>{expr('Parte 1: preguntas')}</h2>",
    ]


def problems_section(problems: list) -> list[str]:
    """Part 2 of the mock exam: writing problems, each with its AI review."""
    if not problems:
        return []
    steps = (
        "Lee el enunciado y el ejemplo.",
        "Escribe tu solución completa por tu cuenta; si es un programa, pruébalo en tu computadora.",
        "Copia tu solución, pégala en la caja de revisión con IA que está debajo del problema "
        f"y pulsa «{REVIEW_BUTTON}».",
        "Corrige lo que te señale y vuelve a evaluar.",
        "Mira la solución solo después de intentarlo.",
    )
    note = "La IA lee tu solución, pero no la ejecuta. La rúbrica de cada problema dice qué se califica."
    body = [
        '<section id="parte-2" style={{ marginTop: 40 }}>',
        f"  <h2 style={H2_STYLE.replace('MARGIN', '0 0 10px')}>{expr('Parte 2: ' + writing_count(problems))}</h2>",
        f'  <div className="card" style={CARD_STYLE.replace("marginTop: 14", "marginBottom: 20")}>',
        '    <div className="eyebrow" style={{ marginBottom: 10 }}>'
        f'{expr("Qué tienes que hacer, en cada problema")}</div>',
        f"    <ol style={LIST_STYLE.replace('LIST', 'decimal')}>",
        *(f"      <li>{expr(step)}</li>" for step in steps),
        "    </ol>",
        f"    <p style={NOTE_STYLE}>{expr(note)}</p>",
        "  </div>",
    ]
    for problem in problems:
        body += ["  " + line for line in exercise_lines(problem, EXAM_MODULE, "Problema")]
    return body + ["</section>"]


def exam_page(guide: dict) -> str:
    title = plain(guide["meta"]["title"])
    questions = guide["exam"]["questions"]
    problems = guide["exam"].get("problems", [])
    heading = count(len(questions), "pregunta", "preguntas")
    body = [
        f"<div style={{{PAGE_STYLE}}}>",
        '  <nav aria-label="Breadcrumb" style={{ paddingTop: 16, fontFamily: "var(--mono)", '
        'fontSize: "var(--fs-caption)" }}>',
        f'    <Link href={{base}} className="text-[var(--ink4)] hover:text-[var(--ink)]">{expr(title)}</Link>',
        "  </nav>",
        '  <header style={{ padding: "34px 0 8px" }}>',
        f'    <span className="tag-course">{expr(EXAM_TITLE)}</span>',
        f"    <h1 style={H1_STYLE}>{expr(EXAM_TITLE)}</h1>",
        *("    " + line for line in exam_intro(questions, problems)),
        "  </header>",
        *("  " + line for line in quiz_lines(questions, EXAM_MODULE, "base", "Volver al curso", heading)),
        *("  " + line for line in problems_section(problems)),
        "</div>",
    ]
    extra = ['import Link from "next/link";', 'import type { CSSProperties } from "react";']
    return page(body, extra, constants(guide), "StudyGuideExam")


def courses_entry(guide: dict) -> str:
    meta = guide["meta"]
    course_id = lit(meta["id"])
    labels = ", ".join(lit(plain(m["label"])) for m in guide["modules"])
    label = lit(plain(meta["title"]))
    # privateCard mirrors the catalog row: same title, subtitle, color, level and tags.
    card = ", ".join([
        f"title: {label}",
        f"subtitle: {lit(plain(meta['subject']))}",
        f"color: {lit(meta['color'])}",
        f"level: {lit(meta['level'])}",
        f"tags: {lit(meta['tags'])}",
    ])
    return "\n".join([
        "// Generated by study-guide build_guiasapp.py. Not a page: paste each entry",
        "// where STEPS.md says, then delete this file from the checkout.",
        'import type { CourseContent } from "@/content/courses";',
        'import type { CourseLocaleMeta } from "@/content/course-i18n";',
        "",
        "// 1. src/content/courses.ts: add this entry inside COURSE_CONTENT.",
        "export const COURSE_CONTENT_ENTRY: Record<string, CourseContent> = {",
        f"  {course_id}: {{",
        f"    basePath: {course_id},",
        f"    moduleLabels: [{labels}],",
        "    completeOnQuiz: true,",
        f"    privateCard: {{ {card} }},",
        "  },",
        "};",
        "",
        "// 2. src/content/course-i18n.ts: add this entry inside COURSE_I18N.",
        "// Only the breadcrumb label: title and subtitle stay in the courses table.",
        'export const COURSE_I18N_ENTRY: Record<string, Partial<Record<"es" | "en", CourseLocaleMeta>>> = {',
        f"  {course_id}: {{",
        f"    es: {{ label: {label} }},",
        f"    en: {{ label: {label} }},",
        "  },",
        "};",
        "",
        "// 3. src/middleware.ts: append this prefix to PROTECTED.",
        f"export const PROTECTED_PREFIX = {lit('/' + meta['id'])};",
        "",
    ])


# ── SQL and steps ───────────────────────────────────────────────────────────


def sql_text(value: str) -> str:
    """A standard SQL string literal; course.sql turns standard strings on."""
    return "'" + value.replace("'", "''") + "'"


def course_sql(guide: dict) -> str:
    meta = guide["meta"]
    tags = "ARRAY[" + ", ".join(sql_text(tag) for tag in meta["tags"]) + "]"
    values = ", ".join([
        sql_text(meta["id"]),
        "'interactive'",
        sql_text(plain(meta["title"])),
        sql_text(plain(meta["subject"])),
        sql_text(meta["color"]),
        sql_text(meta["level"]),
        tags,
        "'draft'",
        "false",
        str(len(guide["modules"])),
        sql_text("registry:" + meta["id"]),
    ])
    return "\n".join([
        "-- Generated by study-guide build_guiasapp.py.",
        "-- Check whether this database is production, and confirm with the owner before running.",
        "-- A plain INSERT: if the id already exists it fails and changes nothing.",
        "BEGIN;",
        "SET LOCAL standard_conforming_strings = on;",
        "INSERT INTO courses (id, type, title, subtitle, color, level, tags, status, visible, total_units, content_ref)",
        f"VALUES ({values});",
        "COMMIT;",
        "",
    ])


STEPS = """# Llevar `{id}` a guias-app como borrador

Generado por `build_guiasapp.py`. Nada se ha aplicado todavía: cada paso es
manual, en una rama de guias-app, y los pasos 7 a 10 necesitan el visto bueno
del dueño.

Salida:

- `{id}/page.tsx`: índice del curso.
- `{id}/modulo-1/page.tsx` … `{id}/modulo-{total}/page.tsx`: un módulo por página, con `ModuleLayout`.
- `{id}/simulacro/page.tsx`: simulacro de examen, fuera de los módulos.
- `courses-entry.ts`: las entradas para el registry, `course-i18n.ts` y `PROTECTED`.
- `course.sql`: la fila del catálogo, con `status='draft'` y `visible=false`.

## 1. Comprueba que la ruta está libre

{route_check}

Ninguna carpeta de rutas puede llamarse `{id}` ni empezar por `{id}`:
`PROTECTED` compara con `startsWith`, así que el prefijo nuevo también
protegería esa ruta. Las carpetas no lo muestran todo: revisa también a mano
los códigos de idioma y los ids que solo existan en la tabla `courses`.

## 2. Copia las páginas

Copia la carpeta `{id}/` de esta salida a `src/app/[locale]/(app)/{id}/`.

## 3. Registry de contenido: `src/content/courses.ts`

Añade a `COURSE_CONTENT` la entrada de `COURSE_CONTENT_ENTRY` (en
`courses-entry.ts`). Lleva:

- las etiquetas de los módulos, en orden;
- `completeOnQuiz: true`: aprobar el quiz de un módulo lo completa, y así lo
  explican el índice y el botón «Continuar» del curso;
- `privateCard`: los datos de la tarjeta del curso (título, subtítulo, color,
  `level` y `tags`), los mismos de `course.sql`.

Si el tipo `CourseContent` de tu checkout no tiene `completeOnQuiz` o
`privateCard`, `npx tsc --noEmit` fallará: revísalo con el dueño antes de
quitar nada.

## 4. Etiqueta del curso: `src/content/course-i18n.ts`

Añade a `COURSE_I18N` la entrada de `COURSE_I18N_ENTRY`: es el nombre del
curso en la miga de pan de `ModuleLayout`. Solo lleva `label`; el título y el
subtítulo salen de la tabla `courses`.

## 5. Ruta protegida: `src/middleware.ts`

Añade `"/{id}"` (`PROTECTED_PREFIX`) al array `PROTECTED`.

## 6. Verifica

```
npx tsc --noEmit
npm run lint
npm run build
```

Las páginas usan esto del checkout, y `npx tsc --noEmit` falla si falta algo:
`isUnitKey` de `src/lib/progress-keys.ts`; `Quiz` con el prop `heading` y
preguntas con `code`; `AiFeedback` con `mode`, si la guía tiene problemas de
escritura; y `src/components/course/diagrams.tsx`, si tiene diagramas.

`npm run build` puede necesitar la configuración de entorno del checkout. No
dejes `courses-entry.ts` en el repo.

## 7. Comprueba tres cosas en tu checkout

Antes de la base de datos y del deploy, mira el código y la configuración de tu
propio checkout (no lo des por supuesto) y cuéntale al dueño lo que encuentres:

a. **¿Un curso en borrador se abre con su URL directa?** Mira si algo entre la
   URL `/<idioma>/{id}` y estas páginas comprueba `status` o `visible`. Si un
   borrador se puede abrir y el contenido aún no debe verse, no hagas deploy.
b. **¿Qué desbloquea completar el curso?** La fila lleva `total_units={total}`.
   Mira qué pasa cuando alguien completa todos los módulos (por ejemplo,
   certificados o cobros) y quién puede llegar ahí mientras el curso es
   borrador, también quien lo pruebe.
c. **¿La base de datos es la de producción?** Mira a qué base de datos apunta
   el checkout antes de ejecutar nada.

## 8. Base de datos

**Confirma con el dueño antes de ejecutar `course.sql`**, con las respuestas a
a, b y c delante. El archivo inserta una fila con `type='interactive'`,
`status='draft'`, `visible=false`, `total_units={total}`, `level` y `tags`. Es
un INSERT simple: si el id ya existe, falla y no cambia nada. `level` tiene que
ser un valor que la columna acepte: mira el de los cursos que ya existen.

## 9. Recorre el curso como estudiante

Antes del deploy, abre el curso con una cuenta de estudiante (en local con
`npm run dev`, o donde diga el dueño), también a 360 px de ancho:

- Aprueba el quiz de un módulo y vuelve al índice: ese módulo sale completado,
  la barra de progreso avanza y el botón dice «Continuar: módulo N».
- Abre el simulacro y comprueba que se entiende qué pide: el encabezado del
  quiz, las instrucciones y, si hay problemas de escritura, la parte 2 con su
  ejemplo, su rúbrica y la caja de revisión.
- Nada se sale de la pantalla, ni en la vista «Lecciones» ni en «Documento».

## 10. Deploy

**Confirma con el dueño antes de desplegar**, aunque ya haya confirmado el SQL.
Mira cómo despliega tu checkout: un push a `main` puede ir directo a
producción.

## Publicar

Publicar no es parte del deploy. Hace falta una **decisión explícita del dueño
antes de publicar**, con lo que encontraste en b. Si no la hay, el curso se
queda en borrador.

Tras publicar, no cambies el id del curso ni renumeres módulos: el progreso
guardado depende de ellos. El simulacro guarda su quiz como módulo 0 y no
cuenta como módulo.
"""
ROUTE_CHECKED = (
    "Se comprobó contra las carpetas de rutas de `{app}` al generar. Si ese "
    "checkout ha cambiado, o vas a copiar a otro, vuelve a generar con `--app`."
)
ROUTE_UNCHECKED = (
    "Se generó sin `--app`: comprueba la ruta a mano. Lo más fácil es volver a "
    "generar con `--app` y la ruta de tu checkout. Si no, en la raíz de guias-app "
    "lista las carpetas de `src/app`, entrando en las de tipo `[...]` y `(...)`:\n"
    "\n"
    "```\n"
    "find src/app -maxdepth 4 -type d | sort\n"
    "```"
)


# ── Checks and writing ──────────────────────────────────────────────────────


def route_folders(app: Path) -> list[str]:
    """The first static segment of every route under APP/src/app, read from disk.

    Route groups `(x)`, params `[x]` and slots `@x` add no segment of their own,
    so the walk goes through them. Private `_x` folders are not routes.
    """
    root = Path(app) / "src" / "app"
    if not root.is_dir():
        raise ValueError(f"--app {app} has no src/app folder; pass the root of the guias-app checkout")
    found, pending = set(), [root]
    while pending:
        for child in pending.pop().iterdir():
            if not child.is_dir() or child.name.startswith("_"):
                continue
            if child.name[0] in "([@":
                pending.append(child)
            else:
                found.add(child.name)
    return sorted(found)


def support_errors(guide: dict, routes: list[str] | None) -> list[str]:
    """What a valid guide can still get wrong for guias-app."""
    errors = []
    nums = [module["num"] for module in guide["modules"]]
    total = len(nums)
    if nums != list(range(1, total + 1)):
        errors.append(
            f"modules: guias-app needs modules numbered 1..{total} in order, found {nums}"
        )
    # PROTECTED matches with startsWith, so the id must not be the start of a route.
    course_id = guide["meta"]["id"]
    taken = [segment for segment in routes or () if segment.startswith(course_id)]
    if taken:
        errors.append(
            f"meta.id: {course_id!r} collides with route folder(s) {', '.join(taken)} of --app; "
            "choose an id that is not the start of an existing route"
        )
    for key in ("title", "subject"):
        if "\x00" in guide["meta"][key]:
            errors.append(f"meta.{key}: contains a NUL character, which PostgreSQL cannot store")
    for key in ("level", "tags"):
        if key not in guide["meta"]:
            errors.append(f"meta.{key}: output B needs it for the catalog row and the course card")
    return errors


def render(guide: dict, app: Path | None = None) -> dict[str, str]:
    """Relative path -> file content, all built before anything is written."""
    course_id = guide["meta"]["id"]
    files = {f"{course_id}/page.tsx": index_page(guide)}
    for module in guide["modules"]:
        files[f"{course_id}/modulo-{module['num']}/page.tsx"] = module_page(guide, module)
    files[f"{course_id}/simulacro/page.tsx"] = exam_page(guide)
    files["courses-entry.ts"] = courses_entry(guide)
    files["course.sql"] = course_sql(guide)
    route_check = ROUTE_UNCHECKED if app is None else ROUTE_CHECKED.format(app=app)
    files["STEPS.md"] = STEPS.format(id=course_id, total=len(guide["modules"]), route_check=route_check)
    return files


def is_same_file(path: Path, other: Path | None) -> bool:
    try:
        return other is not None and path.exists() and path.samefile(other)
    except OSError:
        return False


def target_errors(out: Path, course_id: str, names, keep: Path | None) -> list[str]:
    if not out.is_dir():
        return [f"--out {out} is not an existing folder"]
    course_dir = out / course_id
    if course_dir.exists() or course_dir.is_symlink():
        return [f"{course_dir} already exists; remove it or choose another --out"]
    root = out.resolve()
    errors = []
    for name in names:
        target = out / name
        if not target.resolve().is_relative_to(root):
            errors.append(f"{target} points outside {out}; remove it first")
        elif is_same_file(target, keep):
            errors.append(f"{target} is the guide itself ({keep}); choose another --out")
    return errors


def build_guiasapp(guide: dict, out: Path, keep: Path | None = None, app: Path | None = None) -> list[Path]:
    """Write the guias-app files for a guide into `out` and return their paths.

    Raises ValueError, before writing anything, if the guide is not valid, does
    not fit guias-app or the route folders of checkout `app`, or a target is
    unsafe. `keep` is a file never to replace. Without `app`, STEPS.md tells the
    user to check the route by hand.
    """
    out = Path(out)
    errors = validate(guide)
    if not errors:
        routes = None if app is None else route_folders(app)
        errors = support_errors(guide, routes)
    if errors:
        raise ValueError("cannot build guias-app pages:\n" + "\n".join(errors))
    files = render(guide, app)
    errors = target_errors(out, guide["meta"]["id"], files, keep)
    if errors:
        raise ValueError("\n".join(errors))
    written = []
    for name, content in files.items():
        path = out / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        written.append(path)
    return written


def fail(message) -> int:
    print(f"error: {message}", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build guias-app pages from a guide.json.")
    parser.add_argument("guide", type=Path, help="path to guide.json")
    parser.add_argument("--out", type=Path, required=True, help="existing folder to write into")
    parser.add_argument(
        "--app", type=Path,
        help="root of the guias-app checkout, only read: refuse an id that collides with its routes",
    )
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:
        # argparse exits 2 on bad usage; every error of these CLIs exits 1.
        if not stop.code:
            raise
        return 1
    try:
        guide = load_guide(args.guide)
        written = build_guiasapp(guide, args.out, keep=args.guide, app=args.app)
    except (ValueError, OSError) as error:
        return fail(error)
    for path in written:
        print(f"wrote {path}")
    if args.app is None:
        print("note: without --app the route was not checked; STEPS.md says how to check it")
    print(f"next: follow {args.out / 'STEPS.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
