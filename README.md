# Py-Amend

Learns formatting from an original PDF and the version a person processed, and applies it to new PDFs. Runs on this computer, or on a server: [DEPLOYMENT.md](DEPLOYMENT.md).

| Folder | Contents |
|---|---|
| `backend/app` | The web application: API, accounts, plans, chat. `db.py` is the database, `settings.py` what depends on where it runs |
| `backend/engine` | Reading, comparing, learning and editing PDFs |
| `backend/language_model` | The language model the engine uses |
| `backend/samples` | Three made-up PDFs to try it with; the tests use them |
| `frontend` | The interface (Angular) |

Made by building or running, and not in version control: `backend/web` (the finished interface), `backend/data` (accounts, models and PDFs of this computer), `backend/.env`.

Paths like `app/…` and `engine/…` below, and all Python commands, are meant from the folder `backend`.

Start it from PowerShell with `.\start.ps1`, then open http://127.0.0.1:8100 (stop with Ctrl+C). The first start installs the packages and
builds the interface; that needs Python 3.12 and Node.js. Afterwards it only does this:

    Set-Location backend
    .\.venv\Scripts\python.exe -m uvicorn app.server:app --host 127.0.0.1 --port 8100

## How it works

| Step | Module | What it does |
|---|---|---|
| Read | `engine/extract.py` | PDF → elements (text, pictures, shapes, links, fields, annotations, pages) with plain property values |
| Match | `engine/match.py` | Finds the same element in both files by content, looks and order, so re-wrapped pages still match |
| Compare | `engine/diff.py` | One comparison for every property; separates real changes from their consequences; reports unexplained pixels |
| Learn | `engine/learn.py`, `functions.py`, `roles.py` | Searches the function that explains the changes, and the role and circumstances they apply to |
| Derive | `engine/derive.py`, `segment.py` | Recognises pages made from parts of other pages; learns how pages are divided, how large parts are shown and which buttons link them |
| Plan | `engine/plan.py` | Finds the counterparts in a new PDF. Changes nothing |
| Execute | `engine/execute.py`, `layout.py`, `fonts.py` | The only part that edits PDFs. Knows nothing about learning |
| Recognise | `engine/recognise.py`, `language.py` | Machine learning: which phrases, texts and lines were edited, by meaning, look and layout; gives probabilities |
| Markings | `engine/marking.py` | Highlights and underlines on phrases and sentences |
| Text boxes | `engine/places.py`, `fields.py` | Finds writing lines and empty boxes; learns which of them get a form field, and its size, font, colour, alignment and letter limit |
| Forms | `engine/forms.py` | Reads and writes form fields and buttons, including their look under the mouse |
| Expand | `engine/expand.py` | Creates the larger pages, the enlarged parts and their links |
| Relations | `engine/zoomlinks.py` | Knows which area of which page an enlarged page shows, and which button decides on it: from a record in the page, or recognised by equal words and pictures. Says when it is not certain |
| Synchronise | `engine/zoomsync.py` | After an edit, crops and draws the enlarged pages again that are concerned, and keeps what was made by hand on them |
| Cut pictures | `engine/cutoff.py` | Finds pictures that an enlarged area shows only a piece of; they are left out of the enlarged page |
| Marks | `engine/marks.py` | Reads areas somebody marked (pen loops, drawn frames) and which elements belong to each. Whether marks decide what is enlarged is learned in `derive.py` |
| Scans | `engine/scans.py` | Reference PDFs that are scans: recognises which page a scan shows, however it lies, and finds the areas surrounded with a pen |
| Instruct | `engine/guidance.py` | Turns training instructions into settings, and says which sentences have no effect |
| Prove | `engine/verify.py` | Applies the model to the example, reads the file back and compares it with the human version |

`engine/properties.py` is the list of what can be *measured* on an element. It is a vocabulary, not a list of edits to look for.
A new measurable property is added there and in `extract.py` (and `execute.py` to reproduce it); comparing and learning need no change.

`AI_ASSESSMENT.md` says what is machine learning here, what is not, and how well it works.
The language model lies in `language_model/`.

## Tests

    .\.venv\Scripts\python.exe -m tests.patterns fresh       # learned by meaning: precision and recall on unseen PDFs
    .\.venv\Scripts\python.exe -m pytest -q tests/test_patterns.py tests/test_subtitles.py

    .\.venv\Scripts\python.exe -m tests.bench        # 33 kinds of edits: train on document A, judge on unseen document B
    .\.venv\Scripts\python.exe -m pytest -q tests/test_api.py tests/test_people.py tests/test_billing.py tests/test_developer.py tests/test_share.py tests/test_chat.py tests/test_guidance.py tests/test_changes.py tests/test_instructions.py tests/test_scans.py tests/test_zoom.py tests/test_cut_pictures.py tests/test_deployment.py
    .\.venv\Scripts\python.exe -m pytest -q tests/test_engine.py -k "not unseen"      # "unseen" repeats the benchmark

Build the interface first (`start.ps1` or `npm run build`); one test opens the front page. The tests use a SQLite file of their own. To run them on PostgreSQL, name an empty database **on this computer**; the tests empty it:

    $env:TEST_DATABASE_URL = "postgresql://postgres:PASSWORD@localhost/amend_test"

## Known limits

- Text written for one document (a summary, questions) is not invented for another: the application asks for it.
- One example is often ambiguous ("set to 16 pt" or "× 1.14"). Other readings are shown; a second pair with other sizes settles it.
- How a person divides a page into parts is partly taste. The model repeats the example's habits, not every single choice; more example pairs help.
- When the parts enlarged in the example are the ones marked in its original, only marked areas are enlarged in new PDFs, and nothing where nothing is marked. Only marks that are PDF annotations are seen, not ones printed into the page.
- Enlarged pages are linked with form buttons when the example used them, otherwise with links. A look under the mouse is learned when it is one colour (with opacity); pictures are not copied.
- Text boxes are learned where they lie on a writing line (drawn or typed) or in an empty box. A box on a free spot is learned only relative to the text or picture next to it.
- A PDF that already has enlarged, linked pages is not enlarged again; it gets the other learned changes on both the page and its enlarged copy.
- Not learned: other pages inserted in the middle, JavaScript, signatures, layers.
- In a scanned reference PDF only areas surrounded with a pen are read: no handwritten notes, highlights, underlines or crossed-out words. A pen line that surrounds nothing, and pages that are not in the PDF, are reported.
- Scanned pages have no text elements; there is no OCR. Gradients are kept but not compared one by one.
- Missing letters in an embedded font are written in an installed or standard font, and the result says so.

## Interface

The interface is made with Angular. Source: `frontend/`. The finished files are made in `backend/web/`;
the `Dockerfile` and `start.ps1` do that by themselves. After a change in `frontend/src`:

    Set-Location frontend
    npm ci                          # only once, or after package.json changed
    npm run build                   # replaces everything in backend/web/
    npm test -- --watch=false

`frontend/src/app/core/api.service.ts` is the only file that knows the backend's addresses. `config.js` says on which server it is. The Results list is kept in the browser (the newest 40).
Not taken over, because this backend has no such functions: projects (users are given models directly) and model versions.

## Chat and training instructions

The chat beside a PDF (`app/assistant.py`) carries out plain requests with the PDF tools; every change can be undone. `app/chat_request.py` understands
usual English wording by itself. Other wording, other languages and questions about the content go to the language model on this computer
(`app/local_ai.py`: Ollama with `qwen3.5:2b-q4_K_M`; `PATTERN_AI_URL` and `PATTERN_AI_MODEL` change that). Without Ollama the usual wording still works.
A guess of the language model never deletes anything the message did not ask to remove.

"Give instructions" on the Training page is stored with the model and used at every training. It understands fixed subjects only (space around enlarged
areas, equal button sizes within each page, arrows, marked areas, one sample, leaving something out) and shows which sentences have no effect.

## Instructions and reference PDF

Before a PDF is processed, “What should be done?” takes instructions for this one PDF and a reference PDF: a copy with the client’s markings and notes. Both are optional.
`engine/reference.py` finds the markings (annotations, and marks that are part of the page) by comparing the copy with the PDF; `app/instructions.py` turns them and the text into work.
Nothing is asked: markings without an explanation are enlarged, and what could not be done is told with the result. The uploaded file (`v0.pdf`) never changes.
“Buttons on the same page should have the same size” gives stacked buttons one width and left edge (`engine/even.py`); their heights follow the content, so that they do not cover one another.
“Enlarge the content as much as possible with balanced margins” centres what can be seen of every enlarged part and makes it as large as the page and its buttons allow (`engine/balance.py`).
Without instructions the model alone decides. With “Do only this” the model does nothing. Instructions that name areas to enlarge replace the areas the model would choose.

## Accounts

Everything except the front page needs an account (`app/accounts.py`, `app/auth.py`). “Sign up” registers a company and its first administrator, the
owner, who cannot be deleted or switched off; each company sees only its own models and PDFs. What was stored before accounts existed belongs to the first company that signs up. Accounts are kept in
`data/accounts.db`, or in PostgreSQL when `DATABASE_URL` is set; passwords only as scrypt hashes. A session lasts 12 hours; five wrong passwords lock an account for 5 minutes.

There is no e-mail for a forgotten password. Set a new one on the computer the application runs on:

    .\.venv\Scripts\python.exe -m app.set_password name@example.com

## The developer's admin account

Whoever runs this application can have one admin account of their own. It trains models and processes PDFs without any plan limit and never pays.
It has the role `developer`. That is not the role `admin`, which the administrators of a company have: they are customers, with a plan and its limits.

Create it once, on the computer the application runs on, from the project folder. Use an e-mail address that has no account here yet:

    .\.venv\Scripts\python.exe -m app.create_admin name@example.com

Or write `ADMIN_EMAIL` and `ADMIN_PASSWORD` in `.env` and restart the application: it makes the account when it starts, and says so in its window.
Then delete the `ADMIN_PASSWORD` line. Later changes to these lines do nothing; use `app.set_password` for a new password. Never put them in the code.

The command asks for a password twice (10 to 200 characters, not shown while typing) and stores only its scrypt hash. Then restart the
application and sign in on the usual sign-in page. A forgotten password is replaced with `app.set_password`, as above.

- The account has a company of its own. It does not see the models and PDFs of other companies, and they do not see it.
- The page “Plan” shows it all plans, without anything to buy or activate. The server refuses its payment requests too (403 `no_payment_needed`).
- The server decides by the stored role at every request. Sign-up, “People” and every other address can only make administrators and users.
- The rights belong to this one account. People it adds on “People” have the limits of the Free plan, and share its count of processed PDFs.
- The size limit of 100 MB for a file protects the server and applies to everybody.

## Administrators and users

| | Administrator | User |
|---|---|---|
| Models | trains, uses and deletes all | uses the models an administrator assigned, one per sign-in |
| PDFs | all of the company | only their own, made with the model they chose |
| Pages | Training, Process PDF, Results, People, Plan | Process PDF, Results |

Administrators add accounts and assign models on “People” (`app/people.py`). After signing in, a user chooses a model; it stays fixed until signing out.

A user can correct a result, or find it right as it is, and choose “Save and send for training”; an administrator chooses “Save and add to training”, which makes it a sample without a review (`app/corrections.py`). That stores a copy of the PDF, and the administrators are notified behind
the bell (`app/notices.py`). An administrator sees what was corrected and accepts it or not. An accepted PDF waits among the samples on the Training page; the model
changes only when an administrator trains it. If training fails, the model stays as it was and the PDF keeps waiting.

In `app/server.py`, addresses on the router `admin` are for administrators only, those on `api` also for users. The tests go through both lists.

## Use from other computers

The usual start command answers on this computer only. To let others on the same network in, stop the application and start it like this instead:

    .\.venv\Scripts\python.exe -m app.share

It prints the addresses. Other computers use `https://…:8443`; this computer keeps http://127.0.0.1:8100. This computer must stay on, with the window open.

- **Browser warning:** the certificate is made on this computer (`data/network`), so browsers warn on the first visit. Compare the certificate's SHA-256
  fingerprint with the one printed at the start before continuing, or install `amend-certificate.crt` on the other computer as a trusted root
  certificate. Never hand out `private-key.pem`. If this computer's network address changes, a new certificate is made and browsers ask again.
- **New companies** can only sign up on this computer, unless `ALLOW_PUBLIC_SIGNUP=true`. Administrators add everybody else on “People”.
- **Results list:** browsers keep it, so it does not follow a person to another computer.
- **Not for the internet:** do not forward this port in the router. That needs a proper server, domain name and certificate: [DEPLOYMENT.md](DEPLOYMENT.md).

## PDF tools

The tool bar beside every result edits it by hand: change or remove elements; pages (size, rotation, order, copy, delete, blank, append); add text, boxes, lines, pictures, highlights, links, text boxes to type in (font, size, colours, alignment, letter limit), buttons with a colour under the mouse, enlarged areas, page numbers, watermark and bookmarks. Every step can be undone.

Everything done with the tools and the properties is collected first, on all pages: moved, resized and removed elements, new elements, Zoom Views, removed and reordered pages. The Changes tab lists what is waiting. The PDF changes when “Apply All Changes” is clicked, in one step that one undo takes back (`app/changes.py`). While that runs, the page is covered with a message and cannot be edited. If one change fails, the message names it, the PDF stays as it was and all changes keep waiting. “Discard” drops them, and Undo takes back the last one. The chat still works at once, and asks to apply or discard open changes first.

When changes are applied, enlarged pages follow their original page:

- Moving or resizing the button that lies on an area crops its page again. Changing, adding or removing anything inside the area updates the enlarged page; text boxes get a place there that shares what is typed. One undo takes back the edit and what followed from it.
- Enlarged pages show whole pictures only. A picture that the area cuts through is left out, with the frame around it, and comes back when the area takes it whole. Backgrounds, and pictures running off the page itself, stay.
- On an enlarged page, new wording, font, bold, italic, colour and opacity also reach the original. Place, size, additions and removals stay on that page and survive later updates.
- Removing the button also removes its enlarged page, after a question; the page stays while another button still opens it. Further buttons to the same page only open it. A page arranged by hand in another order keeps that order: changed words, looks and removals are made there one by one, but it is not cropped again.
- When it is not certain that a page shows what its button covers, it is left alone and a note names the page.

## Plans and payment

A company is on the Free, Pro or Premium plan (`app/billing.py`). Only the developer's admin account has no plan and no limits. Paid plans are tiers of one Gumroad membership, activated with the license key of the purchase on the page “Plan”.
Limits always apply, also before the Gumroad product is configured; `BILLING_ENFORCE=false` in `.env` switches them off. [PAYMENT.md](PAYMENT.md) explains the set-up, the limits and how to test without paying.
