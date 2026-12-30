"""Does the application learn WHAT was marked, not only where? Train on one document, judge on an unseen one.

The unseen document has other wording, names, fonts, sizes and positions, and contains lookalikes that must be left
alone. The expected places are known because the test writes the documents; they never come from the application.

Usage: python -m tests.patterns [dev|held_out|final|fresh] [name-part ...]
`held_out` was written together with `dev`, but is not used while the engine is being developed.
"""
import os
import re
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import pymupdf

YELLOW = (1, 0.9, 0.2)


@dataclass(frozen=True)
class Look:
    body: str = "helv"
    bold: str = "hebo"
    size: float = 11
    head: float = 15
    title: float = 22
    left: float = 60
    width: float = 470
    page: tuple = (595, 842)
    color: tuple = (0, 0, 0)
    gap: float = 16


LOOKS = [Look(), Look("tiro", "tibo", 12.5, 18, 27, 85, 440, (612, 792), (0.1, 0.2, 0.5), 22), Look("helv", "hebo", 9.5, 12, 17, 45, 400, (595, 842), (0.45, 0.1, 0.1), 11)]


def build(path, content, look: Look, edits: bool) -> list[tuple]:
    """Write the document. `*x*` is a target; the edit belonging to it is made when `edits`. Returns the target boxes.

    Items: (kind, text[, edit]) with kind title | head | body | line | page. Edits: hl | check | box | None."""
    targets = []
    with pymupdf.open() as doc:
        page, y = None, 0.0

        def new_page():
            nonlocal page, y
            page, y = doc.new_page(width=look.page[0], height=look.page[1]), 70.0

        new_page()
        for kind, text, *edit in content:
            edit = edit[0] if edit else None
            if kind == "page":
                new_page()
                continue
            if y > look.page[1] - 110:
                new_page()
            font = pymupdf.Font(look.bold if kind in ("title", "head") else look.body)
            name = look.bold if kind in ("title", "head") else look.body
            size = {"title": look.title, "head": look.head}.get(kind, look.size)
            color = look.color if kind in ("title", "head") else (0, 0, 0)
            y += {"title": 0, "head": look.gap}.get(kind, 0)
            if kind == "line":                                     # a label followed by a line to write on
                page.insert_text((look.left, y + size), text, fontname=name, fontsize=size)
                x0 = look.left + max(font.text_length(text, size) + 8, 0.28 * look.width)
                x1 = look.left + look.width * 0.9
                page.draw_line((x0, y + size + 2), (x1, y + size + 2), color=(0.3, 0.3, 0.3), width=0.7)
                if edit:
                    r = pymupdf.Rect(x0, y - 3, x1, y + size + 2)
                    targets.append((len(doc) - 1, "field", tuple(r)))
                    if edits:
                        _widget(page, r, pymupdf.PDF_WIDGET_TYPE_TEXT, len(targets))
                y += size * 2.3
                continue
            x, base, marked, spans = look.left, y + size, False, []
            for word in text.split():
                starts, ends = word.startswith("*"), bool(re.search(r"\*[.,;:?]?$", word)) and len(word) > 1
                marked = marked or starts
                tail = word[word.rindex("*") + 1:] if ends else ""
                clean = word.strip(".,;:?").strip("*") if ends else word.lstrip("*")
                w, whole = font.text_length(clean, size), font.text_length(clean + tail, size)
                if x + whole > look.left + look.width:
                    x, base = look.left, base + size * 1.4
                page.insert_text((x, base), clean + tail, fontname=name, fontsize=size, color=color)
                if marked:
                    box = (x, base - size * 0.85, x + w, base + size * 0.22)
                    if starts or not spans or abs(spans[-1][3] - box[3]) > 1:
                        spans.append(box) if not starts else spans.append((*box, "new"))
                    else:
                        spans[-1] = (spans[-1][0], spans[-1][1], box[2], box[3], *spans[-1][4:])
                marked = marked and not ends
                x += whole + font.text_length(" ", size)
            phrases = []
            for s in spans:
                (phrases.append([s[:4]]) if len(s) == 5 else phrases[-1].append(s))
            for quads in phrases:
                targets += [(len(doc) - 1, "highlight", q) for q in quads]
                if edits:
                    annot = page.add_highlight_annot(quads=[pymupdf.Rect(q).quad for q in quads])
                    annot.set_colors(stroke=YELLOW)
                    annot.update()
            if edit:
                x1 = x - font.text_length(" ", size)
                side = 13.0
                middle = base - size * 0.32
                r = pymupdf.Rect(x1 + 10, middle - side / 2, x1 + 10 + (side if edit == "check" else 130), middle + side / 2)
                targets.append((len(doc) - 1, "field", tuple(r)))
                if edits:
                    _widget(page, r, pymupdf.PDF_WIDGET_TYPE_CHECKBOX if edit == "check" else pymupdf.PDF_WIDGET_TYPE_TEXT, len(targets))
            y = base + size * 0.9
        doc.save(path)
    return targets


def _widget(page, rect, kind, number) -> None:
    w = pymupdf.Widget()
    w.field_type, w.field_name, w.rect = kind, f"f{number}", rect
    w.border_color, w.border_width = (0.2, 0.4, 0.8), 1
    if kind == pymupdf.PDF_WIDGET_TYPE_TEXT:
        w.fill_color, w.text_fontsize = (0.93, 0.96, 1), 11
    page.add_widget(w)


SCHOOLS_A = [
    ("title", "Regional sports day"), ("head", "Teams"),
    ("body", "The first match was won by *Lincoln High School* against *Riverside Academy* on Monday. Maria Lopez scored twice, and the referee came from Denver."),
    ("body", "Pupils from *Oakwood Primary School* travelled by bus with Northern Coach Lines and arrived in Boulder before noon."),
    ("head", "Results"),
    ("body", "The relay was won by *St. Mary's College* while *Jefferson Middle School* came second. The City Hospital sent two nurses, and David Brown took photographs."),
    ("body", "Lunch was provided by Green Valley Foods. The prizes were paid for by the First National Bank."),
]
SCHOOLS_B = [
    ("title", "Science fair report"), ("head", "Visitors"),
    ("body", "Peter Johnson opened the fair in Portland on Friday. The best robot was built by *Greenfield Secondary School* and the best rocket by *Westlake Academy*."),
    ("head", "Awards"),
    ("body", "Central Hospital gave a prize for health research to *Roosevelt Elementary School* after a long discussion with Anna Schmidt."),
    ("body", "The company Silver Lake Industries donated tablets. In the evening *Trinity College* played music in Market Square."), ("page",) + ("",),
    ("head", "Next year"),
    ("body", "The fair moves to Seattle, where *Hillcrest High School* is the host. Tickets are sold by Union Bank."),
]
DATES_A = [
    ("title", "Course information"), ("head", "Important days"),
    ("body", "The course starts on *12 March 2025* in room 204 and costs 350 dollars. Hand in the essay before *4 April 2025* at the front desk."),
    ("body", "There are 28 places. The oral exam is on *19 May 2025* and takes 40 minutes."),
    ("head", "Contact"), ("body", "Call 555 0134 or write to the office. The office is closed from *23 June 2025* for 6 weeks."),
]
DATES_B = [
    ("title", "Summer camp"), ("head", "Arrival"),
    ("body", "Bring 2 towels and 15 dollars. The bus leaves on *7 July 2026* from platform 9."), ("head", "Program"),
    ("body", "The hike of 12 kilometres is on *11 July 2026* and the concert with 80 guests on *13 July 2026* in hall 3."),
    ("body", "Parents are welcome on *16 July 2026* from 14 to 18."),
]
QUESTIONS_A = [
    ("title", "The water cycle"), ("body", "Water moves between the sea, the air and the land all the time."), ("body", "*Why does water evaporate faster on a warm day?*"),
    ("body", "Clouds form when the air cools down."), ("body", "*What happens when the drops in a cloud become heavy?*"), ("body", "Rivers carry the water back to the sea."),
    ("body", "*Where does the water in a river come from?*"),
]
QUESTIONS_B = [
    ("title", "Volcanoes"), ("body", "*How is a volcano formed?*"), ("body", "Lava is molten rock that has reached the surface."), ("body", "Some volcanoes sleep for centuries."),
    ("body", "*Which gases come out of a volcano?*"), ("body", "Ash can travel a long way with the wind."), ("body", "*Why do people live near volcanoes?*"),
]


def headings(edit):
    a = [("title", "Healthy food"), ("body", "This booklet is about food at school."), ("head", "Why food matters", edit), ("body", "Food gives the body energy to learn and play during the day."),
         ("head", "What to choose", edit), ("body", "An apple or a banana is a good snack between two lessons."), ("head", "Planning a lunch", edit), ("body", "Ask an adult to help you with the planning.")]
    b = [("title", "Travelling by train"), ("head", "Before the journey", edit), ("body", "Buy the tickets early because the price rises. Check the timetable once more on the evening before you leave home."),
         ("body", "Pack light."), ("head", "On the platform", edit), ("body", "Stand behind the yellow line until the train has stopped."), ("page", ""), ("head", "During the ride", edit),
         ("body", "Use headphones and speak softly."), ("head", "Arriving", edit), ("body", "Gather your things ten minutes before the arrival.")]
    return a, b


FORM_A = [
    ("title", "Registration"), ("line", "Full name", "box"), ("line", "Date of birth", "box"), ("line", "Home address", "box"), ("line", "Phone number", "box"),
    ("line", "Office use only"), ("line", "E-mail", "box"), ("line", "Checked by staff"),
]
FORM_B = [
    ("title", "Library card"), ("line", "For library staff only"), ("line", "First name", "box"), ("line", "Surname", "box"), ("line", "Street and city", "box"),
    ("line", "Mobile phone", "box"), ("line", "Approved by office"),
]
ALL_LINES_A = [("title", "Reading questions"), ("line", "Who is the hero?", "box"), ("line", "Where does it happen?", "box"), ("line", "How does it end?", "box"), ("body", "Read the story again.")]
ALL_LINES_B = [("title", "Animals"), ("body", "Write complete sentences."), ("line", "What do cows eat?", "box"), ("line", "Where do owls live?", "box"), ("body", "Now turn the page."), ("page", ""),
               ("line", "Which animal is fastest?", "box"), ("line", "How long do turtles live?", "box")]
TASKS_A = [
    ("title", "Worksheet 1"), ("body", "Exercise 1. Draw a map of your street.", "check"), ("body", "Many people walk to work in the city."), ("body", "Exercise 2. Write five words about traffic.", "check"),
    ("body", "Buses are often faster than cars."), ("body", "Exercise 3. Interview a neighbour.", "check"), ("body", "Bicycles need little space."),
]
TASKS_B = [
    ("title", "Worksheet 7"), ("body", "The forest is home to thousands of species."), ("body", "Exercise 1. Collect three leaves.", "check"), ("body", "Mushrooms help trees to find water."),
    ("body", "Exercise 2. Describe the smell of the forest.", "check"), ("body", "Exercise 3. Paint a tree in autumn.", "check"), ("body", "Old trees store a lot of carbon."),
]

DEV = {
    "highlight_school_names": (SCHOOLS_A, SCHOOLS_B), "highlight_dates": (DATES_A, DATES_B), "highlight_questions": (QUESTIONS_A, QUESTIONS_B),
    "checkbox_beside_headings": headings("check"), "textbox_beside_headings": headings("box"), "textbox_on_every_line": (ALL_LINES_A, ALL_LINES_B),
    "textbox_on_some_lines": (FORM_A, FORM_B), "checkbox_beside_tasks": (TASKS_A, TASKS_B),
}

# ---------------------------------------------------------------------------
# Kept aside: written before the engine was changed, run only to judge the finished work
# ---------------------------------------------------------------------------

SCHOOLS_C = [
    ("title", "Town newsletter"), ("head", "Education"),
    ("body", "This spring *Maple Grove School* celebrates its anniversary. Mayor Susan Clark will speak, and Baker Street Bakery brings a cake."),
    ("body", "The library in Springfield lends books to *Eastside High School* and to *Newton Academy* every week."),
    ("head", "Health"), ("body", "The new clinic of Memorial Hospital opens in June. Doctor Alan Reed used to teach at *Kingston University* for many years."),
    ("head", "Business"), ("body", "Harbor Trading Company hires drivers, and Pacific Savings Bank has moved to Main Street."),
]
SCHOOLS_D = [
    ("title", "Volunteers wanted"), ("body", "Sunrise Hotel offers rooms to helpers from Chicago and Boston."), ("head", "Reading help"),
    ("body", "Helpers are needed at *Franklin Primary School* on Tuesdays. Contact Laura Bennett at the desk of *Cedar Hill Academy* in the afternoon."),
    ("head", "Garden"), ("body", "The garden of *Bishop Moore College* needs care. Tools are lent by Miller Hardware Store."), ("page", ""),
    ("head", "Thanks"), ("body", "We thank *Northgate Middle School* and Lakeside Hospital for their help, and Robert King for the photographs."),
]
ANIMALS_A = [
    ("title", "A walk in the park"), ("body", "In the morning a *squirrel* ran across the path and a *fox* slept under a bench."), ("body", "Children played football near the fountain, and a *duck* swam on the pond."),
    ("body", "An old man read his newspaper while a *pigeon* waited for bread."), ("body", "The gardener cut the grass and painted the fence."),
]
ANIMALS_B = [
    ("title", "On the farm"), ("body", "The farmer drove the tractor to the field and a *horse* looked over the gate."), ("body", "In the kitchen a *cat* watched the milk on the table."),
    ("body", "Behind the barn a *goat* ate the roses, and the neighbour repaired the roof."),
]
CONTRACT_A = [
    ("title", "Rental agreement"), ("head", "The apartment"), ("body", "The apartment has three rooms and a balcony."), ("line", "Signature of the tenant", "box"), ("line", "Internal reference"),
    ("head", "Payment"), ("body", "The rent is paid on the first day of the month."), ("line", "Place and date", "box"), ("line", "Signature of the landlord", "box"), ("line", "Processed by administration"),
]
CONTRACT_B = [
    ("title", "Employment contract"), ("line", "Reserved for administration"), ("head", "The position"), ("body", "The employee works in the kitchen."), ("line", "Signature of the employee", "box"),
    ("line", "Date and place", "box"), ("head", "Salary"), ("body", "The salary is paid at the end of the month."), ("line", "Signature of the employer", "box"), ("line", "Internal number"),
]
HEAD_C = [("title", "Fire safety"), ("head", "Alarm", "check"), ("body", "Test the alarm every month."), ("head", "Escape routes", "check"), ("body", "Keep the stairs free of boxes and bicycles at all times."),
          ("body", "Fire doors stay closed."), ("head", "Extinguishers", "check"), ("body", "Every floor has two of them."), ("head", "Meeting point", "check"), ("body", "Meet at the car park.")]
HEAD_D = [("title", "Office move"), ("body", "The move takes place in autumn."), ("body", "Please read all sections."), ("head", "Packing", "check"), ("body", "Boxes are in the hall. Label every box with your name and room number so that it arrives in the right place."),
          ("page", ""), ("head", "Computers and phones", "check"), ("body", "The IT department moves them."), ("head", "Keys", "check"), ("body", "Return the old keys.")]
WARN_A = [
    ("title", "Using the oven"), ("body", "Place the tray in the middle of the oven."), ("body", "*Danger: the door becomes very hot and can burn your skin.*"), ("body", "Set the clock before the first use."),
    ("body", "*Warning: never leave children alone near the oven.*"), ("body", "Clean the glass with a soft cloth."), ("body", "*Caution: pull out the plug before you change the lamp.*"),
]
WARN_B = [
    ("title", "Using the lawn mower"), ("body", "Fill the tank outdoors."), ("body", "*Warning: keep hands and feet away from the blade.*"), ("body", "Empty the bag when it is full."), ("body", "Store the machine in a dry room."),
    ("body", "*Danger: petrol fumes can explode.*"), ("body", "Sharpen the blade once a year."),
]
HELD_OUT = {
    "schools": (SCHOOLS_C, SCHOOLS_D), "schools_across_sets": (SCHOOLS_A, SCHOOLS_D), "animals": (ANIMALS_A, ANIMALS_B), "warnings": (WARN_A, WARN_B),
    "contract_lines": (CONTRACT_A, CONTRACT_B), "checkbox_headings": (HEAD_C, HEAD_D),
}

# ---------------------------------------------------------------------------
# Written after the engine was finished (and after a defect found with `held_out` was repaired); run once for the final figures
# ---------------------------------------------------------------------------

SCHOOLS_E = [
    ("title", "Music festival"), ("head", "Saturday"),
    ("body", "The choir of *Brookfield High School* sings first. After the break the orchestra of *Harrison Academy* plays, led by Emma Watts."),
    ("body", "Food is sold by Golden Bakery, and Riverside Hospital runs the first aid tent."), ("head", "Sunday"),
    ("body", "Dancers from *Pine Valley Elementary School* open the day in Victoria Park. *Queen Anne College* ends the festival with jazz."),
]
SCHOOLS_F = [
    ("title", "Road works in July"), ("body", "Bridge Street is closed near *Meadow Lane Primary School* for two weeks. City Transport Company adds buses."), ("head", "Detours"),
    ("body", "Drivers to Mercy Hospital use Station Road. Parents of *Stonebridge Academy* park behind the Grand Theatre."), ("page", ""), ("head", "Questions"),
    ("body", "Ask Daniel Moore at the town hall. Exams at *Lakewood High School* are not affected."),
]
MONEY_A = [
    ("title", "Club budget"), ("body", "The hall costs *250 dollars* for 3 evenings. We bought 12 chairs for *480 dollars* in 2024."), ("body", "Our 45 members paid *900 dollars* in total. The next meeting is on 8 May in room 14."),
    ("body", "Printing 200 flyers costs *35 dollars* at the shop."),
]
MONEY_B = [
    ("title", "School trip"), ("body", "The train for 28 pupils costs *560 dollars* and leaves at 8 from platform 4."), ("body", "We visit 2 museums. The tickets cost *140 dollars* for 28 pupils."), ("body", "Lunch for 5 days costs *700 dollars* in 2026."),
]
ORDER_A = [
    ("title", "Repair order"), ("line", "Name of customer", "box"), ("line", "Telephone", "box"), ("line", "To be filled in by the workshop"), ("line", "Description of the damage", "box"), ("line", "Workshop number"), ("line", "Postal address", "box"),
]
ORDER_B = [
    ("title", "Guest registration"), ("line", "Name of guest", "box"), ("line", "Address", "box"), ("line", "Filled in by the hotel"), ("line", "Telephone number", "box"), ("line", "Hotel booking number"),
]
HEAD_E = [("title", "Garden guide"), ("body", "A short guide for new gardeners."), ("head", "Spring", "box"), ("body", "Sow the seeds indoors."), ("body", "Water them every day but do not drown them, and keep them near a bright window."), ("head", "Summer", "box"),
          ("body", "Harvest in the morning."), ("head", "Autumn", "box"), ("body", "Collect the leaves.")]
HEAD_F = [("title", "Swimming rules"), ("head", "Before you swim", "box"), ("body", "Take a shower."), ("head", "In the water", "box"), ("body", "Do not push others. Swim on the right side of the lane and let faster swimmers pass you."), ("page", ""),
          ("head", "Lost property", "box"), ("body", "Ask at the desk.")]
FINAL = {"schools": (SCHOOLS_E, SCHOOLS_F), "schools_from_dev": (SCHOOLS_A, SCHOOLS_F), "amounts": (MONEY_A, MONEY_B), "order_lines": (ORDER_A, ORDER_B), "textbox_headings": (HEAD_E, HEAD_F)}

# ---------------------------------------------------------------------------
# `final` showed that one odd counter-example could decide too much. After that was repaired, this set was written and run once.
# A third entry is a second example pair to learn from.
# ---------------------------------------------------------------------------

SCHOOLS_G = [
    ("title", "Chess tournament"), ("body", "Players from *Willow Creek School* and *Preston Academy* met on Saturday. The rooms were lent by Royal Garden Hotel."), ("head", "Winners"),
    ("body", "First prize went to Oliver Grant of *Fairview High School*. The cup was paid for by Northern Savings Bank."), ("body", "The final was shown at the Riverside Cinema, and *Ashford College* gave the clocks."),
]
SCHOOLS_H = [
    ("title", "Recycling week"), ("head", "Collection points"), ("body", "Bring old paper to *Sunnyside Elementary School* or to the car park of Central Market. Batteries go to Turner Electronics."),
    ("body", "Glass is collected at *Milton Academy* by volunteers from Green Planet Society."), ("page", ""), ("head", "Results"), ("body", "The most paper came from *Highland Middle School*, said Helen Price of the Water Department."),
]
HEAD_G = [("title", "Camping for beginners"), ("body", "Read this before you leave."), ("head", "The tent", "check"), ("body", "Practise at home first."), ("head", "The fire", "check"), ("body", "Never leave a fire alone, and keep a bucket of water beside it until the ashes are completely cold."),
          ("head", "The food", "check"), ("body", "Hang it in a tree.")]
HEAD_H = [("title", "Moving to university"), ("head", "Money", "check"), ("body", "Make a budget for every month."), ("body", "Compare prices."), ("page", ""), ("head", "Finding a room", "check"),
          ("body", "Start early, because good rooms near the campus are taken quickly once the summer begins."), ("head", "Making friends", "check"), ("body", "Join a club.")]
VISIT_A = [("title", "Visitor form"), ("line", "Visitor name", "box"), ("line", "Company", "box"), ("line", "For reception only"), ("line", "Purpose of the visit", "box"), ("line", "Badge returned to reception"), ("line", "Car registration", "box")]
VISIT_B = [("title", "Dentist form"), ("line", "Patient name", "box"), ("line", "For the dentist only"), ("line", "Reason for the visit", "box"), ("line", "Insurance company", "box"), ("line", "File returned to reception")]
TASK_C = [("title", "Physics 3"), ("body", "Light travels faster than sound."), ("body", "Task 1. Measure the length of the room.", "box"), ("body", "Sound needs air to travel."), ("body", "Task 2. Drop a ball and count the seconds.", "box"),
          ("body", "Heavy things do not fall faster."), ("body", "Task 3. Draw the path of the ball.", "box")]
TASK_D = [("title", "History 5"), ("body", "Task 1. Find Rome on the map.", "box"), ("body", "The Romans built long straight roads."), ("body", "Many roads are still used."), ("body", "Task 2. Explain why roads were important.", "box"), ("body", "Task 3. Name three Roman emperors.", "box")]
FRESH = {"schools": (SCHOOLS_G, SCHOOLS_H), "schools_two_samples": (SCHOOLS_G, SCHOOLS_H, SCHOOLS_E), "headings": (HEAD_G, HEAD_H), "headings_two_samples": (HEAD_G, HEAD_H, headings("check")[0]),
         "visit_lines": (VISIT_A, VISIT_B), "visit_lines_two_samples": (VISIT_A, VISIT_B, ORDER_A), "tasks": (TASK_C, TASK_D)}
SETS = {"dev": DEV, "held_out": HELD_OUT, "final": FINAL, "fresh": FRESH}


def found_in(path) -> list[tuple]:
    result = []
    with pymupdf.open(path) as doc:
        for page in doc:
            for annot in page.annots(types=[pymupdf.PDF_ANNOT_HIGHLIGHT]):
                v = annot.vertices
                result += [(page.number, "highlight", tuple(pymupdf.Quad(v[i:i + 4]).rect)) for i in range(0, len(v), 4)]
            result += [(page.number, "field", tuple(w.rect)) for w in page.widgets()]
    return result


def overlap(a, b) -> float:
    r, s = pymupdf.Rect(a), pymupdf.Rect(b)
    shared = pymupdf.Rect(max(r.x0, s.x0), max(r.y0, s.y0), min(r.x1, s.x1), min(r.y1, s.y1))
    inter = max(0, shared.x1 - shared.x0) * max(0, shared.y1 - shared.y0)
    return inter / max(0.1, r.width * r.height + s.width * s.height - inter)


def score(want: list, got: list, least: float = 0.45) -> tuple[int, int, int]:
    """(right, wrong, missed); a place counts when it covers the expected one."""
    left, right = list(want), 0
    for page, kind, box in got:
        best = max((w for w in left if w[0] == page and w[1] == kind), key=lambda w: overlap(w[2], box), default=None)
        if best and overlap(best[2], box) >= least:
            left.remove(best)
            right += 1
    return right, len(got) - right, len(left)


def run(which: str, name: str) -> list[dict]:
    """One training, judged on the unseen document in every look."""
    from engine.execute import execute
    from engine.extract import extract
    from engine.learn import analyse, learn
    from engine.plan import make_plan
    from engine.verify import example_texts, replay
    a, b, *more = SETS[which][name]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        f = lambda n: Path(folder) / f"{n}.pdf"
        build(f("a"), a, LOOKS[0], False)
        build(f("a_edited"), a, LOOKS[0], True)
        started = time.time()
        d = analyse(f("a"), f("a_edited"))
        diffs = [d]
        for k, content in enumerate(more):
            build(f(f"more{k}"), content, LOOKS[k + 1], False)
            build(f(f"more{k}_edited"), content, LOOKS[k + 1], True)
            diffs.append(analyse(f(f"more{k}"), f(f"more{k}_edited")))
        model = learn(diffs, Path(folder) / "assets")
        trained = time.time() - started
        back, results = replay(d, model, Path(folder) / "assets", f("again")), []
        for number, look in enumerate(LOOKS):
            want = build(f(f"b{number}"), b, look, False)
            started = time.time()
            scene = extract(f(f"b{number}"))
            plan = make_plan(scene, model, example_texts(model))
            notes = execute(scene, plan, f(f"out{number}"), Path(folder) / "assets")
            applied = time.time() - started
            right, wrong, missed = score(want, found_in(f(f"out{number}")))
            unsure = [(u.element, u.probability) for u in plan.unsure]
            results.append({"right": right, "wrong": wrong, "missed": missed, "train": trained, "apply": applied, "replay": f"{back['reproduced']}/{back['total']}", "unsure": unsure, "notes": notes,
                "rules": [(r["type"], r["enabled"], r["confidence"], r["where"], r["what"], r["warning"]) for r in model["rules"]]})
        return results


def main(args: list[str]) -> int:
    which = args.pop(0) if args and args[0] in SETS else "dev"
    names = [n for n in SETS[which] if not args or any(a in n for a in args)]
    totals, failed = [0, 0, 0], 0
    os.environ["OPENBLAS_NUM_THREADS"] = "1"                     # the scenarios already run side by side
    with ProcessPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        for name, look, future in [(n, k, future) for n, future in [(n, pool.submit(run, which, n)) for n in names] for k in range(len(LOOKS))]:
            try:
                r = future.result()[look]
            except Exception as error:          # one crash must not hide the other results; everything expected there is missed
                r = {"right": 0, "wrong": 0, "missed": sum(1 for *_, e in SETS[which][name][1] if e in ("check", "box")) or sum(t.count("*") // 2 for _, t, *_ in SETS[which][name][1]),
                     "replay": f"CRASH {error!r}"[:150], "train": 0, "apply": 0, "unsure": [], "rules": [], "notes": []}
            good = not r["wrong"] and not r["missed"]
            failed += not good
            totals = [t + r[k] for t, k in zip(totals, ("right", "wrong", "missed"))]
            print(f"{'PASS' if good else 'DIFF'} {name} look {look}: {r['right']} right, {r['wrong']} wrong, {r['missed']} missed; replay {r['replay']}; "
                  f"train {r['train']:.1f}s, apply {r['apply']:.1f}s" + (f"; unsure {r['unsure']}" if r["unsure"] else ""))
            if args or not good and look == 0:
                for rule in r["rules"]:
                    print("    rule", *rule)
                for n in r["notes"][:4]:
                    print("    note:", n[:200])
    right, wrong, missed = totals
    print(f"{which}: precision {right / max(1, right + wrong):.0%}, recall {right / max(1, right + missed):.0%} ({right} right, {wrong} wrong, {missed} missed); {failed} of {len(names) * len(LOOKS)} runs differ")
    return failed


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf8")
    sys.exit(bool(main(sys.argv[1:])))
