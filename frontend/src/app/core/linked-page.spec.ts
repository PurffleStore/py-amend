import { linkedPage, updatedText } from './linked-page';
import { Box, PdfDocument, PdfElement } from './models';

const element = (id: number, kind: string, page: number, box: Box): PdfElement => ({ id, kind, page, box, label: '', fields: [] });
const BUTTON = element(1, 'link', 0, [0, 0, 100, 50]);
const SECOND = element(2, 'link', 0, [200, 200, 220, 220]);
const INSIDE = element(3, 'text', 0, [10, 10, 60, 20]);
const OUTSIDE = element(4, 'text', 0, [10, 300, 60, 320]);
const doc: PdfDocument = {
  info: { id: 'd', name: '', created: '', version: 1 }, sizes: [[400, 400], [400, 400], [400, 400]], elements: [BUTTON, SECOND, INSIDE, OUTSIDE], notes: [],
  zooms: [{ page: 1, source: 0, area: [0, 0, 100, 50], button: 1 }], unclear: [],
};

describe('The page that belongs to the selection', () => {
  it('is the enlarged one for the button that decides on it, and for everything in its area', () => {
    expect(linkedPage(doc, 0, BUTTON, 1)).toMatchObject({ page: 1, isUnclear: false });
    expect(linkedPage(doc, 0, BUTTON, 1)?.text).toContain('cropped again');
    expect(linkedPage(doc, 0, INSIDE, null)?.text).toContain('changed there too');
    expect(linkedPage(doc, 0, OUTSIDE, null)).toBeNull();
    expect(linkedPage(doc, 0, null, null)).toBeNull();
  });

  it('does not promise a new crop for a page arranged by hand', () => {
    const zooms = [{ page: 1, source: 0, area: [0, 0, 100, 50] as Box, button: 1, is_arranged: true }];
    expect(linkedPage({ ...doc, zooms }, 0, BUTTON, 1)?.text).toContain('arranged by hand');
  });

  it('is nothing while the server is an earlier version, which names no relations', () => {
    expect(linkedPage({ ...doc, zooms: undefined, unclear: undefined }, 0, BUTTON, 1)).toBeNull();
  });

  it('says when a button only opens the page', () => {
    expect(linkedPage(doc, 0, SECOND, 1)?.text).toContain('only opens page 2');
    expect(linkedPage(doc, 0, SECOND, 2)).toBeNull();
  });

  it('is the original with the marked area on an enlarged page, also without a selection', () => {
    expect(linkedPage(doc, 1, null, null)).toMatchObject({ page: 0, area: [0, 0, 100, 50] });
  });

  it('is the smallest area when several cover an element', () => {
    const wide = { page: 2, source: 0, area: [0, 0, 400, 100] as Box, button: 2 };
    expect(linkedPage({ ...doc, zooms: [wide, ...doc.zooms!] }, 0, INSIDE, null)?.page).toBe(1);
  });

  it('tells when the relation is not certain', () => {
    expect(linkedPage({ ...doc, zooms: [], unclear: [{ button: 1, target: 2 }] }, 0, BUTTON, 2)).toMatchObject({ page: 2, isUnclear: true });
  });
});

it('names the updated pages', () => {
  expect(updatedText([])).toBe('');
  expect(updatedText([6])).toBe('Enlarged page 7 was updated too.');
  expect(updatedText([1, 4, 6])).toBe('Enlarged pages 2, 5 and 7 were updated too.');
});
