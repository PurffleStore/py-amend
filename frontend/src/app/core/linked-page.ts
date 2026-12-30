import { isButton } from './looks';
import { Box, PdfDocument, PdfElement, Zoom } from './models';

/** The page that belongs to what the user is working on, and what a change here means for it. */
export interface LinkedPage {
  page: number;
  title: string;
  text: string;
  /** The part of that page the current one was enlarged from. */
  area: Box | null;
  /** The relation is not certain, so that page is not updated by itself. */
  isUnclear: boolean;
}

const areaOf = ([x0, y0, x1, y1]: Box) => (x1 - x0) * (y1 - y0);
const covers = (area: Box, [x0, y0, x1, y1]: Box) => {
  const x = (x0 + x1) / 2, y = (y0 + y1) / 2;
  return area[0] <= x && x <= area[2] && area[1] <= y && y <= area[3];
};

/** `target`: the page the selected button opens, null for anything else. */
export function linkedPage(doc: PdfDocument, page: number, selected: PdfElement | null, target: number | null): LinkedPage | null {
  const { zooms: all = [], unclear: open = [] } = doc;
  const source = all.find((z) => z.page === page);
  if (source) {
    return { page: source.source, title: `Enlarged from page ${source.source + 1}`, area: source.area, isUnclear: false,
             text: `This page shows the marked part of page ${source.source + 1}. New words, fonts and colours are changed on both pages; place and size only here.` };
  }
  if (!selected || selected.page !== page) return null;
  const unclear = open.find((u) => u.button === selected.id);
  if (unclear) {
    return { page: unclear.target, title: `Page ${unclear.target + 1}, link not certain`, area: null, isUnclear: true,
             text: `This button opens page ${unclear.target + 1}, but it is not certain that the page shows what the button covers. It is not updated by itself: please check it after a change.` };
  }
  const zooms = all.filter((z) => z.source === page);
  const shown = (z: Zoom, text: string): LinkedPage => ({ page: z.page, title: `Enlarged page ${z.page + 1}`, area: null, isUnclear: false, text });
  const own = zooms.find((z) => z.button === selected.id);
  if (own?.is_arranged) return shown(own, `Page ${own.page + 1} was arranged by hand. Changed words and colours reach it, but moving this button does not.`);
  if (own) return shown(own, `Page ${own.page + 1} shows what this button covers. Move or resize the button and click “Apply All Changes”: the page is then cropped again.`);
  if (isButton(selected)) {
    const opened = zooms.find((z) => z.page === target);
    if (opened) return shown(opened, `This button only opens page ${opened.page + 1}. ${opened.button === null ? 'The page shows content beside the button' : 'Another button decides what it shows'}, so moving this one does not change it.`);
  }
  const around = zooms.filter((z) => covers(z.area, selected.box)).sort((a, b) => areaOf(a.area) - areaOf(b.area))[0];
  return around ? shown(around, `This is also shown on page ${around.page + 1}. What you change here is changed there too.`) : null;
}

/** "Enlarged page 7 was updated too." */
export function updatedText(pages: number[] | undefined): string {
  if (!pages?.length) return '';
  const numbers = pages.map((p) => p + 1);
  return numbers.length === 1 ? `Enlarged page ${numbers[0]} was updated too.` : `Enlarged pages ${numbers.slice(0, -1).join(', ')} and ${numbers.at(-1)} were updated too.`;
}
