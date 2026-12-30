import * as pdfjs from 'pdfjs-dist';

import { Box } from './models';

pdfjs.GlobalWorkerOptions.workerSrc = 'pdfjs/pdf.worker.min.js';

export interface ButtonTarget { page: number; box: Box; target: number }

/** `unreadable`: pages (from 1) whose buttons could not be read. */
export interface Targets { targets: ButtonTarget[]; unreadable: number[] }

/** Where the buttons and links of a PDF lead, read from the file itself. */
export async function readTargets(url: string): Promise<Targets> {
  const response = await fetch(url, { cache: 'no-store', credentials: 'include' });
  if (!response.ok) {
    throw new Error('The PDF could not be read.');
  }
  const task = pdfjs.getDocument({ data: await response.arrayBuffer(), isEvalSupported: false });  // never run code from a PDF
  try {
    const doc = await task.promise;
    const targets: ButtonTarget[] = [];
    const unreadable: number[] = [];
    for (let n = 0; n < doc.numPages; n++) {
      // A page that was copied within the file can be shown, but some readers refuse to open it a second time.
      const page = await doc.getPage(n + 1).catch(() => null);
      if (!page) {
        unreadable.push(n + 1);
        continue;
      }
      const viewport = page.getViewport({ scale: 1, rotation: 0 });
      for (const annotation of await page.getAnnotations()) {
        const dest = typeof annotation.dest === 'string' ? await doc.getDestination(annotation.dest) : annotation.dest;
        if (!Array.isArray(dest) || dest[0] == null) {
          continue;
        }
        // The page a button opened may have been deleted since; that button then leads nowhere.
        const target = typeof dest[0] === 'number' ? dest[0] : await doc.getPageIndex(dest[0]).catch(() => null);
        if (target === null) {
          continue;
        }
        const [ax, ay, bx, by] = viewport.convertToViewportRectangle(annotation.rect);
        targets.push({ page: n, box: [Math.min(ax, bx), Math.min(ay, by), Math.max(ax, bx), Math.max(ay, by)], target });
      }
    }
    return { targets, unreadable };
  } finally {
    await task.destroy();
  }
}

const SAME_PLACE_PT = 3;

export function targetAt(targets: ButtonTarget[], page: number, box: Box): number | null {
  return targets.find((t) => t.page === page && t.box.every((v, i) => Math.abs(v - box[i]) < SAME_PLACE_PT))?.target ?? null;
}
