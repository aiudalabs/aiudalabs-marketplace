# `guide.json` format

One UTF-8 JSON file. `scripts/validate.py` enforces the schema below, and both outputs read the same file.

## General rules

- Unknown keys are errors, so a misspelled key never gets dropped silently.
- An optional key is either present with a valid value or absent. `null` is allowed only in `meta.student` and `meta.examDate`, and both keys must be present.
- Every string must be non-empty (not only spaces).
- Strings are plain text. No HTML and no Markdown, except that `backticks` mark inline code. `code` and `answerCode` are shown literally.

## Schema

Keys without `?` are required. `[1+]` means a list with at least one item.

```
guide     {meta, modules: [1+ module], exam: {questions: [1+ question]}}
meta      {id, title, subject, student: string|null, examDate: "YYYY-MM-DD"|null, color: "#RRGGBB"}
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
exercise  {id, num, title, prompt, code?, steps: [string], answer,
           answerCode?, answerCompile?, added?}
question  {text, code?, options: [2+ option], added?}
option    {label, correct, feedback}
```

| Field | Rule |
| --- | --- |
| `meta.id`, `exercise.id` | Match `^[a-z0-9-]+$` |
| `meta.examDate` | A real date written as `YYYY-MM-DD` |
| `meta.color` | `#RRGGBB` |
| `module.num`, `exercise.num` | Positive integer. `module.num` is unique. Number modules 1, 2, 3 in list order. |
| `exercise.id` | Unique across the whole guide, for example `m2-e1` |
| `source.pages` | A positive integer, or a string such as `"3-7"` |
| `exercises`, `steps` | The key is required; the list may be empty |
| `options` | At least 2, exactly one with `"correct": true` |
| `correct`, `added`, `compile`, `answerCompile` | `true` or `false` |
| `compile` | Only on `code` blocks |
| `answerCompile` | `true` requires `answerCode` |
| `added` | Only on blocks, exercises, questions (quiz and mock exam) and `preQuestion`. Not on modules, lessons or options. |

## Fields

- `meta.id` names the HTML progress storage and the guias-app route. Make it specific to the subject and exam, and do not change it once the student has progress.
- `meta.color` is the course color. Pick a **medium tone**: it carries text on buttons and tints text and borders on both light and dark backgrounds, so pale and very dark colors lose contrast.
- `title` plus the optional `titleItalic` form the module heading; the italic part follows the title. `lead` is one or two sentences under it. `label` is a short name for the module, used in lists.
- `preQuestion.question` is asked before the lessons, and `reveal` is shown on request.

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

## Content rules

**Source.** The content comes from the course files. List in each module's `sources` every file and page it draws on, with the file's original name. A mock exam question covers what some module teaches.

**Added content.** `"added": true` marks only content or knowledge that is absent from the source pages: a concept, rule, API, fact or explanation the files do not give. A summary or a rewording is course material. So are practice exercises and questions built from source content, even with new values, code or scenarios: their module cites the pages. If an item needs knowledge the pages do not have, set the flag on that block, exercise, question or `preQuestion`. If a whole lesson is added, mark each of its blocks. Do not put an added fact inside an unmarked item, including its options and feedback.

**Errors in the material.** Check what the files claim and what their code does. For each error:

- tell the user, with file and page;
- where the student will meet it, add a `warn` callout marked `added` that says what the material states and what is correct;
- never copy it into an answer, a correct option, feedback or `answerCode`;
- if you cannot settle which version is right, say so, build no graded item on it and suggest asking the teacher.

## Writing exercises

An exercise shows the prompt and optional `code`. The student thinks, asks for the solution, waits 2 seconds and opens the steps, the answer and optional `answerCode`. The page has no way to run Java or any other code, and it does not grade exercises, so write ones the student can solve on paper or in their own editor and then compare:

- **Predict the output.** Give code, ask what it prints. The steps explain it line by line.
- **Find the bug.** Give code with one fault. Say in the steps what fails and when (compiling or running), and give the fix in `answerCode`.
- **Trace.** Ask for the values of the variables after each step of a loop or a call.
- **Write, then reveal.** State input, output and constraints precisely enough that the student can judge their own attempt, then show one solution in `answerCode`.

Mix the kinds and follow the style of past exams. Keep `answer` short, because it is displayed large; put the reasoning in `steps`, one idea each. In the HTML output, line breaks are kept in prompts, steps, answers, paragraphs and feedback, which suits a multi-line output.

## Writing quizzes and the mock exam

- Option order is shuffled on screen. Never write "option A", "the previous one" or "all of the above".
- Wrong options come from real confusions. Every option has `feedback` that says why it is right or wrong.
- A quiz passes at 70 %, and so does the mock exam.
- Weight the mock exam by what past exams emphasize.

## Java code

Mark every Java string that is a **complete compilation unit**: `"compile": true` on a `code` block, `"answerCompile": true` on an exercise. Prefer writing Java `answerCode` as a complete unit, so that it gets compiled. Mark nothing else. Each one is compiled alone, in a file named after its public type, so a bare statement or a reference to a class defined in another block fails. Leave unmarked: fragments, and code that is wrong on purpose. Other languages are not compiled.

## Extra limits for output B

`validate.py` does not check these. `build_guiasapp.py` refuses the first three:

- Modules are numbered 1 to N in list order.
- `meta.id` is not the beginning of a route folder of the checkout passed with `--app`. Without `--app` this is not checked, and `STEPS.md` says how to check it by hand.
- `meta.title` and `meta.subject` contain no NUL character.

The fourth is silent: guias-app takes plain strings for the course title and `subject`, module `title`, `titleItalic`, `lead` and `label`, `preQuestion.question`, callout labels, exercise titles and prompts, question text, option labels and feedback. Backticks are removed there. Do not rely on line breaks in any text field of output B. Put anything that needs code formatting or line breaks in a `code` field.
