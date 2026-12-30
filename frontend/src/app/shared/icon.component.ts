import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

/** Line icons on a 24-unit grid, drawn with the text colour. */
const PATHS = {
  overview: 'M4 4h7v9H4zM13 4h7v5h-7zM13 11h7v9h-7zM4 15h7v5H4z',
  folder: 'M3 5h6l2 2h10v12H3z',
  people: 'M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM2.5 20c0-3.6 2.9-6 6.5-6s6.5 2.4 6.5 6M16 4.5a3.5 3.5 0 0 1 0 6.3M18 14.6c2.1.8 3.5 2.7 3.5 5.4',
  train: 'M12 4l9 4.5-9 4.5-9-4.5zM6.5 10.5V16c1.8 1.8 3.7 2.5 5.5 2.5s3.7-.7 5.5-2.5v-5.5M21 8.5V15',
  review: 'M8 4H5v17h14V4h-3M8 2.5h8V6H8zM8.5 13.5l2.5 2.5 4.5-5',
  process: 'M13 3H4v18h6M13 3l4 4v3M13 3v4h4M8 11h4M8 15h3M17.5 12.5l1.3 3.2 3.2 1.3-3.2 1.3-1.3 3.2-1.3-3.2L13 17l3.2-1.3z',
  results: 'M3 4h18v5H3zM5 9v11h14V9M9.5 13h5',
  bell: 'M6 17v-6a6 6 0 0 1 12 0v6l1.5 1.5h-15zM10 21h4',
  user: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4.5 21c0-4 3.3-6.5 7.5-6.5s7.5 2.5 7.5 6.5',
  exit: 'M14 4H5v16h9M10 12h11M17.5 8.5L21 12l-3.5 3.5',
  key: 'M8 20a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM11 13l9-9M16 8l3 3',
  plus: 'M12 5v14M5 12h14',
  close: 'M6 6l12 12M18 6L6 18',
  trash: 'M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5M14 11v5',
  edit: 'M4 20l1-4L16.5 4.5l3 3L8 19zM14 7l3 3',
  select: 'M5 3l14 8-6 1.8L10.5 19z',
  field: 'M3 7h18v10H3zM7 10v4M10 14h7',
  button: 'M3 6h18v9H3zM9 10.5h6M13 14l1.5 7 1.5-3 3-1z',
  zoom: 'M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5M9 9h6v6H9z',
  highlight: 'M5 17l9-12 5 4-9 11-5 .5zM3 21.5h18',
  download: 'M12 4v11M7.5 11l4.5 4.5 4.5-4.5M4 20h16',
  undo: 'M8 5L4 9l4 4M4 9h10a5.5 5.5 0 0 1 0 11H9',
  send: 'M4 12L20 4l-5 16-3.5-6.5z',
  chat: 'M4 4h16v12H11l-5 4v-4H4z',
  save: 'M4 4h13l3 3v13H4zM8 4v5h7V4M8 20v-6h8v6',
  layers: 'M12 3l9 5-9 5-9-5zM3 12.5l9 5 9-5M3 16.5l9 5 9-5',
  arrow: 'M4 12h16M14 6l6 6-6 6',
  check: 'M5 12.5l4.5 4.5L19 7',
  text: 'M5 6V4h14v2M12 4v16M9 20h6',
  box: 'M4 5h16v14H4z',
  line: 'M4 18L20 6',
  image: 'M3 5h18v14H3zM3 16l5-5 5 5 3-3 5 4M15.5 9.5h.01',
  link: 'M10 14a4 4 0 0 0 6 .4l3-3a4 4 0 0 0-5.700-5.700L12 7M14 10a4 4 0 0 0-6-.4l-3 3a4 4 0 0 0 5.700 5.700L12 17',
  numbers: 'M5 3h14v18H5zM12 14v4M10.500 15l1.500-1',
  watermark: 'M5 3h14v18H5zM8 16l8-8M8 11l3-3',
  blank: 'M5 3h14v18H5zM12 9v6M9 12h6',
  pages: 'M8 3h12v14H8zM4 7v14h12',
  append: 'M4 3h10v8H4zM10 21h10v-8H10zM17 4v5M14.500 6.500L17 9l2.500-2.500',
  bookmark: 'M6 3h12v18l-6-4-6 4z',
  size: 'M4 4h16v16H4zM8 16l8-8M12 8h4v4M12 16H8v-4',
  info: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 11v5M12 8h.01',
  open: 'M10 4H4v16h16v-6M14 4h6v6M20 4l-9 9',
} as const;

export type IconName = keyof typeof PATHS;

@Component({
  selector: 'app-icon',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<svg viewBox="0 0 24 24" [attr.width]="size()" [attr.height]="size()" aria-hidden="true"><path [attr.d]="path()" /></svg>`,
  styles: `
    :host { display: inline-flex; flex: none; }
    svg { fill: none; stroke: currentColor; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; }`,
})
export class IconComponent {
  readonly name = input.required<IconName>();
  readonly size = input(20);
  readonly path = computed(() => PATHS[this.name()]);
}
