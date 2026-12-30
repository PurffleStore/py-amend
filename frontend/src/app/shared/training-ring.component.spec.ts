import { TestBed } from '@angular/core/testing';

import { TrainingRingComponent, shareDone } from './training-ring.component';

describe('Training ring', () => {
  it('moves within a step but never passes the next one, nor shows 100% too early', () => {
    expect(shareDone(0, 3, 0)).toBe(0);
    expect(shareDone(1, 3, 5000)).toBeGreaterThan(1 / 3);
    expect(shareDone(1, 3, 1e9)).toBeLessThan(2 / 3);
    expect(shareDone(3, 3, 1e9)).toBeLessThan(1);
  });

  it('shows the share of the steps that are done', () => {
    const fixture = TestBed.createComponent(TrainingRingComponent);
    fixture.componentRef.setInput('since', Date.now());
    fixture.detectChanges();
    const text = () => (fixture.nativeElement as HTMLElement).querySelector('strong')!.textContent;
    expect(text()).toBe('0%');
    fixture.componentRef.setInput('total', 4);
    fixture.componentRef.setInput('done', 2);
    fixture.detectChanges();
    expect(text()).toBe('50%');
  });
});
