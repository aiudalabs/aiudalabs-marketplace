# Output B: guias-app

guias-app is a separate web app with logins. This output needs the user's own checkout of it and the right to change its database and deploy it. Without them, offer output A.

## 1. Locate the checkout

Ask for the path every time; do not guess or search the disk for it. Check that it holds `src/middleware.ts`, `src/content/courses.ts` and `src/app/[locale]/(app)/`. If it does not, stop and tell the user.

## 2. Generate

```bash
python3 -I "<this skill's folder>/scripts/build_guiasapp.py" "WORK/guide.json" --out "DIR" --app "CHECKOUT"
```

Put the real path in place of `<this skill's folder>`, and do not `cd` into the skill. `WORK` is the absolute path of the work folder next to the course files. `CHECKOUT` is the checkout from step 1; the script only reads its route folders. `DIR` must exist; use a new empty folder outside the checkout, because the files at its root are overwritten. The script validates first and refuses, writing nothing, when:

- the guide is invalid, or modules are not numbered 1 to N in order;
- `meta.level` or `meta.tags` is missing;
- `CHECKOUT` has no `src/app`, or `meta.id` is the name or the beginning of a route folder there (route groups `(x)` and params `[x]` are looked through);
- `DIR/<id>` already exists.

`--app` is optional. Without it nothing checks the route, the script prints a note, and `STEPS.md` tells the user to check it by hand. Folders do not show locale codes or ids that exist only in the database, so `STEPS.md` asks to check those by hand in both cases.

It writes:

| File | What it is |
| --- | --- |
| `<id>/page.tsx` | Course index: progress bar, a "start" or "continue" button, how to study each module, and the modules with the completed ones marked |
| `<id>/modulo-N/page.tsx` | One page per module |
| `<id>/simulacro/page.tsx` | Mock exam, which does not count as a module: instructions, the questions and, when the guide has them, the writing problems with their AI review |
| `courses-entry.ts` | Snippets to paste into the registry (with `completeOnQuiz` and `privateCard`), the labels and the protected routes. Not a page. |
| `course.sql` | One catalog row with `level`, `tags`, `status='draft'` and `visible=false` |
| `STEPS.md` | The manual steps, in order, in Spanish |

These pages have no study plan, and do not show the student's name or the exam date.

### What the pages use from the checkout

The generated code relies on this contract. `npx tsc --noEmit` in the checkout fails when a piece is missing; then tell the user, and do not change the app's components without them.

| From | Used |
| --- | --- |
| `@/components/course/quiz` | `Quiz` with `moduleNum`, `courseId`, `color`, `nextHref`, `nextLabel`, `heading`, and questions `{text, code?, options}` |
| `@/components/course/exercise` | `Exercise` with `id`, `num`, `title`, `prompt`, `steps`, `answer`, `color` |
| `@/components/course/ai-feedback` | `AiFeedback` with `course`, `module`, `exerciseId`, `mode="java"`, `title`, `placeholder`, `context`, `rubric`, `locale` |
| `@/components/course/diagrams` | `Diagram`, `Uml`, `Tree`, `Cells`, `Grid`, `Refs`, `Steps`, `Branch`, `Note` |
| `@/components/course/module-layout`, `pre-question`, `callout`, `pm-blocks` | `ModuleLayout`, `PreQuestion`, `Callout`, `CodeBlock` |
| `@/lib/progress-keys` | `isUnitKey`, so the index counts modules only |
| `@/content/courses` | `CourseContent` with `basePath`, `moduleLabels`, `completeOnQuiz` and `privateCard` (`title`, `subtitle`, `color`, `level`, `tags`) |

## 3. Follow `STEPS.md`

Read the generated file in full and follow it. It does not describe how the user's checkout behaves: it says what to check there.

Before editing, check the checkout's own instructions and its working tree, and work on a branch. Do the local steps (route check, copy, registry, label, protected route, type check, lint and build) and report their results. Do not leave `courses-entry.ts` in the repository. Commit only with the user's approval.

Never generate over a course folder that is already in the checkout: copying would replace any change made by hand there. Generate into a new folder and compare.

Before the deploy, `STEPS.md` asks for a walk through the course as a student: pass a module's quiz and see the index change, then open the mock exam and check that it says what to do, also at 360 px.

## 4. Check the checkout

Before the database and the deploy, look in the user's checkout (its code and configuration, not assumptions) and report to the user:

- **Does a draft course open by its direct URL?** Look for anything between the course URL and these pages that checks the row's `status` or `visible`. If a draft can be opened and the content must not be seen yet, do not deploy.
- **What does completing the course unlock?** For example certificates or charges, and who can reach that while the course is a draft, including whoever tests it.
- **Is the database production?** Find out which database the checkout uses before running anything.

## 5. Gate: the database

Before running `course.sql`, present:

- the SQL itself and which database it writes to;
- that it is a plain insert: it fails and changes nothing if the id already exists;
- the three answers from section 4.

**Wait for an explicit confirmation.** Approving the topic map or choosing mode B is not that confirmation.

## 6. Gate: the deploy

Find out how the checkout deploys: a push to `main` may go straight to production. Before deploying, present the three answers from section 4 again, in the user's language.

**Wait for an explicit confirmation of the deploy**, separate from the one for the database.

## 7. Publishing

Publishing the course is not part of the deploy. It makes available whatever completing the course unlocks, so it needs the owner's **explicit decision**: publish with that, keep it as a draft, or change guias-app first.

After publishing, keep the course id and the module numbers: saved progress is keyed on them.
