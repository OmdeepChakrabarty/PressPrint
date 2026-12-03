import { describe, expect, it } from 'vitest';
import {
  addedLinesFromPatch,
  matchesAuthor,
  parseOwnerRepo,
} from '../src/github';

describe('parseOwnerRepo', () => {
  it('accepts owner/repo shorthand', () => {
    expect(parseOwnerRepo('pallets/click')).toBe('pallets/click');
  });

  it('accepts full GitHub URLs and .git suffixes', () => {
    expect(parseOwnerRepo('https://github.com/pallets/click')).toBe('pallets/click');
    expect(parseOwnerRepo('https://github.com/pallets/click.git')).toBe('pallets/click');
    expect(parseOwnerRepo('https://github.com/pallets/click/pulls')).toBe('pallets/click');
  });

  it('rejects junk and non-GitHub hosts', () => {
    expect(parseOwnerRepo('')).toBeNull();
    expect(parseOwnerRepo('justname')).toBeNull();
    expect(parseOwnerRepo('https://gitlab.com/a/b')).toBeNull();
    expect(parseOwnerRepo('owner/repo/extra/deep/x')).toBeNull();
  });
});

describe('addedLinesFromPatch', () => {
  it('keeps added lines and drops context, removals and headers', () => {
    const patch = [
      '--- a/src/app.py',
      '+++ b/src/app.py',
      '@@ -1,3 +1,4 @@',
      ' context line',
      '-removed line',
      '+added line 1',
      '+added line 2',
    ].join('\n');
    expect(addedLinesFromPatch(patch)).toEqual(['added line 1', 'added line 2']);
  });

  it('treats +++ lines as headers only right after a --- header (difftools parity)', () => {
    const patch = [
      '@@ -1,2 +1,3 @@',
      '+added line 1',
      '+++ not really a header but a plus-plus-plus',
    ].join('\n');
    // Without a preceding "--- ", the +++ line is added content whose text
    // starts with "++" — exactly how pressprint/difftools.py parses it.
    expect(addedLinesFromPatch(patch)).toEqual([
      'added line 1',
      '++ not really a header but a plus-plus-plus',
    ]);
  });
});

describe('matchesAuthor', () => {
  const item = {
    sha: 'abc',
    author: { login: 'octocat' },
    commit: { author: { name: 'The Octocat', email: 'octo@example.com' } },
  };

  it('matches login, name or email substrings case-insensitively', () => {
    expect(matchesAuthor(item, 'octocat')).toBe(true);
    expect(matchesAuthor(item, 'Octo')).toBe(true);
    expect(matchesAuthor(item, 'example.com')).toBe(true);
    expect(matchesAuthor(item, 'nobody')).toBe(false);
    expect(matchesAuthor(item, '')).toBe(false);
  });
});
