import { TestBed } from '@angular/core/testing';

import { PageArtComponent, PageArtScene } from './page-art.component';

function draw(scene?: PageArtScene): HTMLElement {
  TestBed.configureTestingModule({ imports: [PageArtComponent] });
  const fixture = TestBed.createComponent(PageArtComponent);
  if (scene) fixture.componentRef.setInput('scene', scene);
  fixture.detectChanges();
  return fixture.nativeElement as HTMLElement;
}

describe('Page illustration', () => {
  it('draws the finished pages and their report by default, for signing in', () => {
    const page = draw();
    expect(page.querySelector('svg[role="img"]')?.getAttribute('aria-label')).toBe('Finished pages with their quality report');
    expect(page.querySelectorAll('.person').length).toBe(0);
  });

  it('draws a different picture for signing up: the model reaching four team members', () => {
    const page = draw('sign-up');
    expect(page.querySelector('svg')?.getAttribute('aria-label')).toBe('One trained model shared with everyone on your team');
    expect(page.querySelectorAll('.person').length).toBe(4);
  });
});
