import { PdfDocument, PdfElement, Zoom } from './models';
import { removalOf } from './removal';

const element = (id: number, kind: string, page: number): PdfElement => ({ id, kind, page, box: [0, 0, 1, 1], label: '', fields: [] });
const zoom = (page: number, openers: number[]): Zoom => ({ page, source: 0, area: [0, 0, 1, 1], button: openers[0], openers });
/** Pages 0 and 1; enlarged pages 2 (opened by 10) and 3 (opened by 11 and 12). Page elements have the numbers 0 to 3. */
const doc: PdfDocument = { info: { id: 'd', name: '', created: '', version: 1 }, sizes: [[1, 1], [1, 1], [1, 1], [1, 1]], notes: [], unclear: [],
  elements: [...[0, 1, 2, 3].map((n) => element(n, 'page', n)), element(10, 'field', 0), element(11, 'field', 0), element(12, 'field', 1), element(13, 'text', 0)], zooms: [zoom(2, [10]), zoom(3, [11, 12])] };
const of = (id: number, gone: number[] = []) => { const r = removalOf(doc, doc.elements.find((e) => e.id === id)!, new Set(gone)); return [r.ids.sort((a, b) => a - b), r.zoomPages]; };

describe('What is removed together', () => {
  it('takes the enlarged page along with its button', () => expect(of(10)).toEqual([[2, 10], [2]]));
  it('keeps a page that another button still opens', () => {
    expect(of(11)).toEqual([[11], []]);
    expect(of(12, [11])).toEqual([[3, 12], [3]]);
  });
  it('takes the buttons along with an enlarged page', () => expect(of(3)).toEqual([[3, 11, 12], []]));
  it('takes along what only a removed page opens', () => expect(of(0)).toEqual([[0, 2], [2]]));
  it('leaves everything else alone', () => expect(of(13)).toEqual([[13], []]));
});
