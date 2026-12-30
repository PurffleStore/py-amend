# Is this an AI application? Assessment and what was changed

## Before (measured, not assumed)

| Question | Answer before | Now |
|---|---|---|
| Finds changes between original and processed PDF? | Yes | Yes |
| Learns with machine learning? | No. It searched rules over hand-written measures | Yes, for highlights/underlines and form fields; formatting still uses rule search |
| Understands how a change relates to the elements? | Partly: position and style, not meaning | Position, look, neural layout class and meaning |
| Finds equivalent elements in a new PDF? | Partly: by style only | By style and by meaning |
| Predicts text boxes, check boxes, highlights? | Beside headings and on every line: yes. By meaning: no. Two cases crashed | Yes, with a probability |
| Genuine AI prediction? | No (the only AI was the optional chat) | Yes, within the limits below |

## How it learns now

1. PyMuPDF reads both files; the existing comparison finds what was added.
2. Every phrase, sentence, text or writing line is described by numbers: its meaning (`engine/language.py`, the neural
   language model all-MiniLM-L6-v2), its look relative to the document, the class given by PyMuPDF's neural layout network, and its surroundings.
   Boxes to write in are found with computer vision (`engine/places.py`).
3. `engine/recognise.py` trains a logistic regression on what was edited against what was left alone. Cross-validation
   chooses how much look and meaning count, and calibrates the probabilities.
4. In a new PDF: from 60 % it edits, from 25 % it asks, below that it leaves the place alone.

Not machine learning: formatting changes (size, colour, spacing, pages) use the earlier rule search, and the position of a new
field relative to its text is the median of the examples. A cluster with a single added field also uses the earlier rules.

## Measured on unseen PDFs

`python -m tests.patterns dev|held_out|final|fresh`: one sample (two where stated), judged on a document with other content in three layouts.

| Set | Precision | Recall | Note |
|---|---|---|---|
| dev, before | 68 % | 53 % | |
| dev, now | 100 % | 96 % | used while developing, so optimistic |
| held_out, before | 80 % | 21 % | |
| held_out, first run | 93 % | 74 % | then a label defect was repaired |
| final, first run | 78 % | 80 % | then a weakness in weighing the evidence was repaired |
| fresh, only run | 100 % | 100 % | 63 edits, written after the last change to the engine |

These are small PDFs written for the test, not real workbooks. Expect lower figures on real ones; 78 % to 100 % is the honest range seen on first runs.

## Text box beside every subtitle, same layout (24 December 2026)

Tested with `01_original_reference.pdf`, `02_processed_reference.pdf` and `03_new_pdf_for_prediction.pdf`.
Before the repair 2 of 6 subtitles got a box, because a box far from its subtitle was learned as a fixed place on the page.
Now 6 of 6. `tests/test_subtitles.py` checks other wording, other numbers of subtitles, other positions and long subtitles.
The subtitle is recognised by its style compared with the document, learned by logistic regression; the language model is not used where style is enough.

## Known limits

- Few examples leave things open: after one sample "City Transport Company" was highlighted as a school. More pairs and more counter-examples help.
- Single everyday words (animals in a story) are recognised poorly: 1 of 3 found, the others asked about.
- Lines meant for staff ("Hotel booking number") can get a text box when the sample has only one or two such lines.
- The language model is made for English. Other languages are untested.
- Scanned pages have no text elements; there is no OCR.
