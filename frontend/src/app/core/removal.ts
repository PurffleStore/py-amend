import { PdfDocument, PdfElement } from './models';

export interface Removal {
  /** Elements that go together; a page element stands for its page. */
  ids: number[];
  /** Enlarged pages among them. */
  zoomPages: number[];
}

/** What goes when the user removes one element: a Zoom Button takes its enlarged page along, a page its Zoom Buttons and what they open.
 *  `gone`: elements that are being removed already. An enlarged page stays while another button opens it. */
export function removalOf(doc: PdfDocument, element: PdfElement, gone: ReadonlySet<number> = new Set()): Removal {
  const byId = new Map(doc.elements.map((e) => [e.id, e]));
  const pageElement = new Map(doc.elements.filter((e) => e.kind === 'page').map((e) => [e.page, e.id]));
  const ids = new Set([...gone, element.id]);
  const isPageGone = (page: number) => ids.has(pageElement.get(page) ?? -1);
  const isGone = (id: number) => ids.has(id) || isPageGone(byId.get(id)?.page ?? -1);
  const zooms = (doc.zooms ?? []).filter((z) => z.openers?.length && pageElement.has(z.page));
  for (let before = -1; before !== ids.size;) {
    before = ids.size;
    for (const zoom of zooms) {
      const openers = zoom.openers ?? [];
      if (openers.every(isGone)) ids.add(pageElement.get(zoom.page)!);
      if (isPageGone(zoom.page)) openers.filter((id) => !isGone(id)).forEach((id) => ids.add(id));
    }
  }
  const found = [...ids].filter((id) => id === element.id || !gone.has(id));
  return { ids: found, zoomPages: zooms.map((z) => z.page).filter((page) => page !== element.page && found.includes(pageElement.get(page)!)) };
}
