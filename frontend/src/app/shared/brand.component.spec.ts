import { TestBed } from '@angular/core/testing';

import { BrandStore } from '../core/brand.store';
import { BrandComponent } from './brand.component';

describe('Brand', () => {
  beforeEach(() => localStorage.clear());

  function shown(company?: string) {
    const fixture = TestBed.createComponent(BrandComponent);
    if (company) TestBed.inject(BrandStore).show(company);
    fixture.detectChanges();
    const element = fixture.nativeElement as HTMLElement;
    return [element.querySelector('.product')?.textContent, element.querySelector('.company')?.textContent, element.querySelector('img')?.getAttribute('src')];
  }

  it('is Pykara unless the server says otherwise', () => expect(shown()).toEqual(['Py-Amend', 'By Pykara', 'pykara-logo.png']));
  it('takes the company of the server, with its logo', () => expect(shown('Majema')).toEqual(['Py-Amend', 'By Majema', 'majema-logo.png']));
  it('shows no logo of another company', () => expect(shown('Acme')).toEqual(['Py-Amend', 'By Acme', undefined]));
  it('remembers the company for the next visit', () => {
    shown('Majema');
    TestBed.resetTestingModule();
    expect(shown()[1]).toBe('By Majema');
  });
});
