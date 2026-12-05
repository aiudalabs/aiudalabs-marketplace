# `guide.json` format

One UTF-8 JSON file. `scripts/validate.py` enforces the schema below, and both outputs read the same file.

## General rules

- Unknown keys are errors, so a misspelled key never gets dropped silently.
- An optional key is either present with a valid value or absent. `null` is allowed only in `meta.student` and `meta.examDate`, and both keys must be present.
- Every string must be non-empty (not only spaces).
- Strings are plain text. No HTML and no Markdown, except that `backticks` mark inline code. `code`, `answerCode`, `sampleInput`, `sampleOutput` and the text of diagrams are shown literally.
- Every field added after the first version is optional, so an older `guide.json` stays valid. Output B needs `meta.level` and `meta.tags`.

## Schema

Keys without `?` are required. `[1+]` means a list with at least one item.

```
guide     {meta, modules: [1+ module], exam: {questions: [1+ question], problems?: [1+ problem]}}
meta      {id, title, subject, student: string|null, examDate: "YYYY-MM-DD"|null, color: "#RRGGBB",
           level?, tags?: [1+ tag]}
module    {num, title, titleItalic?, lead, label,
           sources: [1+ source], preQuestion, lessons: [1+ lesson],
           exercises: [exercise], quiz: [1+ question]}
source    {file, pages}
preQuestion {question, reveal, added?}
lesson    {title, blocks: [1+ block]}
block     {t: "p", text, added?}
        | {t: "list", items: [1+ string], added?}
        | {t: "code", code, compile?, added?}
        | {t: "callout", type: "why"|"tip"|"warn"|"success", label, text, added?}
        | {t: "diagram", title, parts: [1+ part], added?}
exercise  {id, num, title, prompt, code?, steps: [string], answer,
           answerCode?, answerCompile?, rubric?: [1+ string],
           sampleInput?, sampleOutput?, run?, added?}
problem   exercise, with rubric and sampleOutput required
question  {text, code?, options: [2+ option], added?}
option    {label, correct, feedback}
part      {t: "classes", items: [1+ uml]}
        | {t: "tree", parent: uml, kids: [1+ uml], label?}
        | {t: "cells", values: [1+ value], name?, mark?: [index], index?}
        | {t: "grid", rows: [1+ [1+ value]], mark?: [[row, column]], head?: [string], side?: [string]}
        | {t: "refs", items: [1+ {from, to?}]}
        | {t: "steps", items: [1+ string]}
        | {t: "branch", test, paths: [1+ {label, steps: [1+ string]}]}
        | {t: "note", text}
uml       {name, tag?, attrs?: [string], methods?: [string]}
```

| Field | Rule |
| --- | --- |
| `meta.id`, `exercise.id`, `meta.level`, each tag | Match `^[a-z0-9-]+$` |
| `meta.tags` | At least one, no repeats |
| `meta.examDate` | A real date written as `YYYY-MM-DD` |
| `meta.color` | `#RRGGBB` |
| `module.num`, `exercise.num` | Positive integer. `module.num` is unique. Number modules 1, 2, 3 in list order. |
| `exercise.id` | Unique across the whole guide, exam problems included, for example `m2-e1` or `sim-p1` |
| `source.pages` | A positive integer, or a string such as `"3-7"` |
| `exercises`, `steps` | The key is required; the list may be empty |
| `options` | At least 2, exactly one with `"correct": true` |
| `correct`, `added`, `compile`, `answerCompile`, `run`, `index` | `true` or `false` |
| `compile` | Only on `code` blocks |
| `answerCompile` | `true` requires `answerCode` |
| `run` | `true` requires `answerCompile: true` and `sampleOutput` |
| `exam.problems` | Optional; when present, at least one, each with `rubric` and `sampleOutput` |
| `value` in cells and grids | Text or a whole number. Write a decimal as text, such as `"10.0"`: a JSON `10.0` shows as `10` |
| Grid `rows`, `head`, `side` | Every row the same length; `head` has one label per column, `side` one per row |
| `mark` | Cell positions from 0, inside the row or grid |
| `methods` | A method per row, without `=`: formulas and results go in a `note` part |
| `attrs`, `methods`, refs `from`, branch `label` | No repeats within the same list |
| `added` | Only on blocks, exercises, questions (quiz and mock exam) and `preQuestion`. Not on modules, lessons or options. |

## Fields

- `meta.id` names the HTML progress storage and the guias-app route. Make it specific to the subject and exam, and do not change it once the student has progress.
- `meta.color` is the course color. Pick a **medium tone**: it carries text on buttons and tints text and borders on both light and dark backgrounds, so pale and very dark colors lose contrast.
- `title` plus the optional `titleItalic` form the module heading; the italic part follows the title. `lead` is one or two sentences under it. `label` is a short name for the module, used in lists.
- `preQuestion.question` is asked before the lessons, and `reveal` is shown on request.
- `meta.level` and `meta.tags` are catalog data for output B: the course level and the tags it is filed under. Ask the user for both; take the values the user's checkout already uses for other courses.
- `rubric` lists what a grader checks, one criterion per item, with its weight if the course gives one. `sampleInput` is what the student types, line by line, and `sampleOutput` what the program then prints.

## Example

```json
{
  "meta": {
    "id": "algebra-parcial-1",
    "title": "Álgebra: primer parcial",
    "subject": "Álgebra",
    "student": null,
    "examDate": null,
    "color": "#2F6FB0"
  },
  "modules": [
    {
      "num": 1,
      "title": "Ecuaciones",
      "titleItalic": "de primer grado",
      "lead": "Cómo despejar una incógnita sin romper la igualdad.",
      "label": "Ecuaciones",
      "sources": [{ "file": "clase-1.pdf", "pages": "2-4" }],
      "preQuestion": {
        "question": "¿Qué pasa con la igualdad si sumas 3 en un solo lado?",
        "reveal": "Se rompe: la operación va en los dos lados."
      },
      "lessons": [
        {
          "title": "La regla",
          "blocks": [
            { "t": "p", "text": "Toda operación se aplica en los dos lados de la igualdad." },
            { "t": "callout", "type": "tip", "label": "Comprueba", "text": "Sustituye el resultado en la ecuación original.", "added": true }
          ]
        }
      ],
      "exercises": [
        {
          "id": "m1-e1",
          "num": 1,
          "title": "Encuentra el error",
          "prompt": "Alguien resolvió `x + 3 = 5` y obtuvo `x = 8`. ¿Qué hizo mal?",
          "steps": ["Para quitar el `+ 3` hay que restar 3 en los dos lados.", "Sumó 3 a la derecha en lugar de restarlo."],
          "answer": "`x = 2`"
        }
      ],
      "quiz": [
        {
          "text": "Si `x - 4 = 1`, ¿cuánto vale `x`?",
          "options": [
            { "label": "5", "correct": true, "feedback": "Correcto: sumas 4 en los dos lados." },
            { "label": "-3", "correct": false, "feedback": "Restaste 4 en lugar de sumarlo." }
          ]
        }
      ]
    }
  ],
  "exam": {
    "questions": [
      {
        "text": "¿Dónde se aplica una operación al despejar?",
        "options": [
          { "label": "En los dos lados", "correct": true, "feedback": "Así se conserva la igualdad." },
          { "label": "Solo donde está la incógnita", "correct": false, "feedback": "La igualdad dejaría de cumplirse." }
        ]
      }
    ]
  }
}
```

## Diagrams

Add a `diagram` block to every lesson that deals with classes, arrays, matrices, references or inheritance. A diagram shows structure; the explanation stays in the paragraphs around it.

| Part | Draws | Use it for |
| --- | --- | --- |
| `classes` | UML class boxes side by side: `name`, an optional `tag` above it, then `attrs` and `methods` rows | A class diagram, or two classes to compare |
| `tree` | `parent` on top, its `kids` below, joined by `label` (default `extends`) | Inheritance |
| `cells` | One row of numbered cells; `mark` highlights positions; `index: false` hides the numbers | A one-dimensional array, or the same array after each step |
| `grid` | A table with row and column numbers, or the `side` and `head` labels; `mark` highlights `[row, column]` cells | A matrix, or any small two-way table |
| `refs` | A variable and an arrow to the object it points to; without `to` the variable holds `null` | Objects in memory, references, an array of objects |
| `steps` | Boxes one under the other, with arrows | A sequence: a call, a loop, an algorithm |
| `branch` | A test and one column of steps per path | `if`, `switch`, overloading |
| `note` | A short centered line | Formulas, results, what the diagram shows |

- Write every value as the program shows it: `"10.0"`, not `10.0`.
- A method row is a signature such as `+ area()`. A formula or result such as `area() = 12.5` goes in a `note`.
- Diagram text is shown as written, so line breaks work in `refs`, `steps` and `branch` and backticks are not code marks.
- A diagram the source does not contain is course material when it only draws what the pages say. Mark it `added` when it adds a fact.

```json
{
  "t": "diagram",
  "title": "Arreglo de 3 libros",
  "parts": [
    { "t": "classes", "items": [{ "name": "Libro", "attrs": ["- titulo: String", "- paginas: int"], "methods": ["+ leer()"] }] },
    { "t": "cells", "name": "p", "values": ["obj", "obj", "null"], "mark": [2] },
    { "t": "refs", "items": [{ "from": "p[0]", "to": "Libro\npaginas = 120" }, { "from": "p[2]" }] },
    { "t": "note", "text": "p[2] todavía no apunta a ningún Libro" }
  ]
}
```

## Content rules

**Source.** The content comes from the course files. List in each module's `sources` every file and page it draws on, with the file's original name. A mock exam question covers what some module teaches.

**Added content.** `"added": true` marks only content or knowledge that is absent from the source pages: a concept, rule, API, fact or explanation the files do not give. A summary or a rewording is course material. So are practice exercises and questions built from source content, even with new values, code or scenarios: their module cites the pages. If an item needs knowledge the pages do not have, set the flag on that block, exercise, question or `preQuestion`. If a whole lesson is added, mark each of its blocks. Do not put an added fact inside an unmarked item, including its options and feedback.

**Errors in the material.** Check what the files claim and what their code does. For each error:

- tell the user, with file and page;
- where the student will meet it, add a short `warn` callout marked `added`, two or three sentences: the teacher's words as the material has them, what is correct, and what to answer in the exam;
- never copy it into an answer, a correct option, feedback or `answerCode`;
- if you cannot settle which version is right, say so, build no graded item on it and suggest asking the teacher.

**Teaching order.** Write as if the student reads the modules in order:

- A solution, `answerCode` or correct option uses only what has been taught up to its module, and follows the course's own rules. If the course says the design class neither reads nor prints, no solution of yours reads or prints in that class.
- A concept used before the module that teaches it gets a one- or two-sentence explanation where it first appears.
- A callout, tip or example placed before an exercise does not give away that exercise's answer.
- Mention only methods, pages, files and code the student can see: in the guide itself or in the course files they have.

## Writing exercises

An exercise shows the prompt and optional `code`. The student thinks, asks for the solution, waits 2 seconds and opens the steps, the answer and optional `answerCode`. The page has no way to run Java or any other code, and it does not grade exercises, so write ones the student can solve on paper or in their own editor and then compare:

- **Predict the output.** Give code, ask what it prints. The steps explain it line by line.
- **Find the bug.** Give code with one fault. Say in the steps what fails and when (compiling or running), and give the fix in `answerCode`.
- **Trace.** Ask for the values of the variables after each step of a loop or a call.
- **Write, then reveal.** State input, output and constraints precisely enough that the student can judge their own attempt, then show one solution in `answerCode`.

Mix the kinds and follow the style of past exams. Keep `answer` short, because it is displayed large; put the reasoning in `steps`, one idea each. In the HTML output, line breaks are kept in prompts, steps, answers, paragraphs and feedback, which suits a multi-line output.

**Writing problems.** If the exam asks students to write programs or other answers, the guide must make them write too, not only choose options:

- Give such modules at least one "write" exercise, and the mock exam `problems` like the exam's.
- State input, output and constraints in `prompt`. Put the example in `sampleInput` and `sampleOutput`, never in `prompt`: output B loses line breaks in prompts.
- `rubric` lists what is graded, with the course's own weights when it has them. In output B it also turns on an AI review of the student's answer, in Java mode when `answerCompile` is `true`. In output A the student compares with the rubric and the solution.
- The solution in `answerCode` respects the rules under "Teaching order". Mark it `run` when it is a complete Java program that reads `sampleInput` (see "Java code").

## Writing quizzes and the mock exam

- Code that a question refers to goes in its `code`, not in the text.
- Option order is shuffled on screen. Never write "option A", "the previous one" or "all of the above".
- Wrong options come from real confusions. Every option has `feedback` that says why it is right or wrong.
- A quiz passes at 70 %, and so does the mock exam.
- Weight the mock exam by what past exams emphasize.

## Java code

Mark every Java string that is a **complete compilation unit**: `"compile": true` on a `code` block, `"answerCompile": true` on an exercise or problem. Prefer writing Java `answerCode` as a complete unit, so that it gets compiled. Mark nothing else. Each one is compiled alone, in a file named after its public type, so a bare statement or a reference to a class defined in another block fails. Leave unmarked: fragments, and code that is wrong on purpose. Other languages are not compiled.

Also mark `"run": true` on an exercise whose `answerCode` is a full program with `public class` holding `main` and that prints `sampleOutput` when given `sampleInput`. `check_java.py --run` then runs it; the run passes when every non-blank line of `sampleOutput` ends a printed line, in order. A prompt such as `Nombre: ` may come before it on the same line, but nothing after it, so `Suma: 5` does not match `Suma: 50`. Give `sampleInput` every line the program reads: a program that keeps asking after the input ends is stopped after 10 s.

## Extra limits for output B

`validate.py` does not check these. `build_guiasapp.py` refuses the first four:

- Modules are numbered 1 to N in list order.
- `meta.id` is not the beginning of a route folder of the checkout passed with `--app`. Without `--app` this is not checked, and `STEPS.md` says how to check it by hand.
- `meta.title` and `meta.subject` contain no NUL character.
- `meta.level` and `meta.tags` are present.

The fifth is silent: guias-app takes plain strings for the course title and `subject`, module `title`, `titleItalic`, `lead` and `label`, `preQuestion.question`, callout labels, exercise titles and prompts, question text, option labels, feedback and rubric items sent to the review. Backticks are removed there. Do not rely on line breaks in any text field of output B. Put anything that needs code formatting or line breaks in a `code`, `answerCode`, `sampleInput` or `sampleOutput` field.
