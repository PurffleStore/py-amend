import { IconName } from '../shared/icon.component';

export interface ToolField { name: string; label: string; type: 'text' | 'lines' | 'number' | 'color' | 'check' | 'choice' | 'picture' | 'pdf'; value: string | number | boolean; choices?: string[] }
/** `draw`: the user first draws where it goes. The others work on whole pages. */
export interface Tool { kind: string; label: string; icon: IconName; hint: string; draw: boolean; primary: boolean; fields: ToolField[] }

const FONTS = ['Helvetica', 'Times', 'Courier', 'Arial', 'Calibri', 'Cambria', 'Georgia', 'Verdana'];
const FIELD_FONTS = ['Helvetica', 'Helvetica-Bold', 'Times-Roman', 'Courier'];
const color = (name: string, label: string, value: string): ToolField => ({ name, label, type: 'color', value });
const number = (name: string, label: string, value: number): ToolField => ({ name, label, type: 'number', value });
const HOVER = [color('hover_color', 'Colour under the mouse', '#ffff00'), number('hover_opacity', 'Opacity of that colour (%)', 20)];

/** Kinds and field names are those of the backend's insert tool. */
export const TOOLS: Tool[] = [
  { kind: 'field', label: 'Text box', icon: 'field', draw: true, primary: true, hint: 'Draw where the text box goes',
    fields: [{ name: 'field_font', label: 'Font', type: 'choice', value: 'Helvetica', choices: FIELD_FONTS }, number('size', 'Font size (0 fits the box)', 12), color('color', 'Text', '#000000'),
             color('fill', 'Background', '#ffffff'), color('stroke', 'Border', '#808080'), { name: 'align', label: 'Alignment', type: 'choice', value: 'left', choices: ['left', 'center', 'right'] },
             number('limit', 'Most letters (0: no limit)', 0)] },
  { kind: 'button', label: 'Button', icon: 'button', draw: true, primary: true, hint: 'Draw where the button goes', fields: [number('page', 'Opens page', 1), ...HOVER] },
  { kind: 'enlarge', label: 'Zoom view', icon: 'zoom', draw: true, primary: true, hint: 'Draw around the content to show large on a new last page', fields: HOVER },
  { kind: 'highlight', label: 'Highlight', icon: 'highlight', draw: true, primary: true, hint: 'Draw over the words to highlight', fields: [color('fill', 'Colour', '#ffff00')] },
  { kind: 'text', label: 'Text', icon: 'text', draw: true, primary: true, hint: 'Draw where the text goes',
    fields: [{ name: 'text', label: 'Text', type: 'lines', value: '' }, { name: 'font', label: 'Font', type: 'choice', value: 'Helvetica', choices: FONTS }, number('size', 'Font size (pt)', 12),
             color('color', 'Colour', '#000000'), { name: 'bold', label: 'Bold', type: 'check', value: false }, { name: 'italic', label: 'Italic', type: 'check', value: false }] },
  { kind: 'image', label: 'Picture', icon: 'image', draw: true, primary: false, hint: 'Draw where the picture goes; its width is used', fields: [{ name: 'picture', label: 'Picture file', type: 'picture', value: '' }] },
  { kind: 'box', label: 'Box', icon: 'box', draw: true, primary: false, hint: 'Draw the box', fields: [color('fill', 'Fill', '#fff2cc'), color('color', 'Border', '#000000')] },
  { kind: 'line', label: 'Line', icon: 'line', draw: true, primary: false, hint: 'Draw where the line goes; it runs along the top edge', fields: [color('color', 'Colour', '#000000')] },
  { kind: 'link', label: 'Web link', icon: 'link', draw: true, primary: false, hint: 'Draw over what should open a web address', fields: [{ name: 'target', label: 'Web address', type: 'text', value: 'https://' }] },
  { kind: 'numbers', label: 'Page numbers', icon: 'numbers', draw: false, primary: false, hint: 'From this page to the last one.', fields: [number('size', 'Font size (pt)', 10), color('color', 'Colour', '#000000')] },
  { kind: 'watermark', label: 'Watermark', icon: 'watermark', draw: false, primary: false, hint: 'On every page.', fields: [{ name: 'text', label: 'Text', type: 'text', value: '' }, color('color', 'Colour', '#808080')] },
  { kind: 'blank', label: 'Blank page', icon: 'blank', draw: false, primary: false, hint: 'After this page, in the same size.', fields: [] },
  { kind: 'order', label: 'Page order', icon: 'pages', draw: false, primary: false, hint: 'Leave a number out to delete that page; repeat it to copy the page.', fields: [{ name: 'order', label: 'Pages to keep, in order', type: 'text', value: '' }] },
  { kind: 'append', label: 'Append PDF', icon: 'append', draw: false, primary: false, hint: 'Its pages are added at the end.', fields: [{ name: 'append', label: 'PDF', type: 'pdf', value: '' }] },
  { kind: 'bookmarks', label: 'Bookmarks', icon: 'bookmark', draw: false, primary: false, hint: 'One per line: page number, space, title. They replace the existing bookmarks.', fields: [{ name: 'text', label: 'Bookmarks', type: 'lines', value: '' }] },
];
