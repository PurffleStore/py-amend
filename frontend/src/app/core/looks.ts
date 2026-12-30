import { PdfElement } from './models';

const LOOK = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2}) at (\d+) %$/i;

/** "#ffff00 at 20 %", as the backend writes the look of a button under the mouse, as a CSS colour. */
export function lookColor(look: unknown): string | null {
  const match = LOOK.exec(String(look ?? ''));
  if (!match) {
    return null;
  }
  const [r, g, b] = match.slice(1, 4).map((part) => parseInt(part, 16));
  return `rgba(${r}, ${g}, ${b}, ${Number(match[4]) / 100})`;
}

/** Buttons have a look under the mouse (or none yet); other form fields do not have the property at all. */
export function isButton(element: PdfElement): boolean {
  return element.kind === 'link' || (element.kind === 'field' && element.fields.some((f) => f.name === 'hover'));
}
