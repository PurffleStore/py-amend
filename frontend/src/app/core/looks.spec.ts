import { isButton, lookColor } from './looks';
import { PdfElement } from './models';

const field = (names: string[]) => ({ kind: 'field', fields: names.map((name) => ({ name })) }) as unknown as PdfElement;

describe('button looks', () => {
  it('turns the colour under the mouse into a CSS colour', () => {
    expect(lookColor('#ffff00 at 20 %')).toBe('rgba(255, 255, 0, 0.2)');
  });
  it.each([null, '', 'none', 'red; background: url(x)'])('ignores %s', (value) => expect(lookColor(value)).toBeNull());
  it('tells buttons from text boxes', () => {
    expect(isButton(field(['hover']))).toBe(true);
    expect(isButton(field(['size']))).toBe(false);
  });
});
