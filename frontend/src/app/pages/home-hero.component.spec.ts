import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { HomeHeroComponent } from './home-hero.component';

describe('Home hero', () => {
  function open() {
    TestBed.configureTestingModule({ imports: [HomeHeroComponent], providers: [provideRouter([])] });
    const fixture = TestBed.createComponent(HomeHeroComponent);
    fixture.componentInstance.isPaused.set(false);
    fixture.detectChanges();
    return { fixture, element: fixture.nativeElement as HTMLElement };
  }

  it('shows one headline and the scene of an original, its edited copy and three new pages', () => {
    const { element } = open();
    expect(element.querySelector('h1')?.textContent?.trim()).toBe('Finish one PDF by hand. Every one after it follows.');
    expect(element.querySelector('.scene')!.getAttribute('aria-label')).toContain('three new pages');
    expect(element.querySelector('.scene')!.getAttribute('aria-label')).toContain('compared with its edited copy');
    expect(element.querySelectorAll('[class*="diff"]').length).toBe(3);
    expect(element.querySelectorAll('[class*="done"]').length).toBe(3);
  });

  it('stops and continues the scene with its button', () => {
    const { fixture, element } = open();
    const press = (label: string) => { element.querySelector<HTMLButtonElement>(`[aria-label="${label}"]`)!.click(); fixture.detectChanges(); };
    press('Pause animation');
    expect(element.querySelector('.scene')!.classList).toContain('paused');
    press('Play animation');
    expect(element.querySelector('.scene')!.classList).not.toContain('paused');
  });
});
