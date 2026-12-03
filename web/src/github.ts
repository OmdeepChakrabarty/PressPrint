/**
 * Public GitHub repo quick-check (Mode C) — best-effort, client-side.
 *
 * Uses the GitHub REST API directly from the browser (no server). Everything
 * returned is untrusted input: parsed defensively, size-capped, and only ever
 * rendered via textContent. An optional personal access token is kept ONLY in
 * browser memory (never localStorage, never sent anywhere except
 * api.github.com as a Bearer header).
 */

import { shouldSkipFile } from './engine/preprocess';

export const API_ORIGIN = 'https://api.github.com';
/** Hard caps so one huge repo cannot freeze the tab. */
export const MAX_COMMITS_LISTED = 300;
export const MAX_AUTHOR_COMMITS = 40;
export const MAX_PATCH_BYTES_PER_FILE = 32 * 1024;

export class RateLimitError extends Error {
  readonly resetAt: Date | null;
  constructor(message: string, resetAt: Date | null) {
    super(message);
    this.name = 'RateLimitError';
    this.resetAt = resetAt;
  }
}

/** Accepts "owner/repo" or a github.com URL; returns "owner/repo". */
export function parseOwnerRepo(input: string): string | null {
  const trimmed = input.trim();
  if (trimmed === '') return null;
  let path = trimmed;
  let isUrl = false;
  try {
    const url = new URL(trimmed);
    if (url.hostname !== 'github.com' && url.hostname !== 'www.github.com') return null;
    path = url.pathname;
    isUrl = true;
  } catch {
    // Not a URL; treat as owner/repo text.
  }
  if (isUrl) {
    // Take the first two path segments of a GitHub URL.
    const segments = path.split('/').filter((s) => s !== '');
    const owner = segments[0];
    const repo = segments[1]?.replace(/\.git$/, '');
    if (!owner || !repo) return null;
    return `${owner}/${repo}`;
  }
  const match = /^\/?([\w.-]+)\/([\w.-]+?)(?:\.git)?\/?$/.exec(path);
  if (!match) return null;
  return `${match[1]}/${match[2]}`;
}

/**
 * Extract the added lines from one unified-diff patch.
 *
 * Mirrors difftools.py: a "+++ " line is a file header only when it directly
 * follows a "--- " header; any other "+"-prefixed line is added content.
 */
export function addedLinesFromPatch(patch: string): string[] {
  const out: string[] = [];
  let expectNewHeader = false;
  for (const line of patch.split('\n')) {
    if (line.startsWith('--- ')) {
      expectNewHeader = true;
      continue;
    }
    if (line.startsWith('+++ ') && expectNewHeader) {
      expectNewHeader = false;
      continue;
    }
    if (line.startsWith('+')) out.push(line.slice(1));
  }
  return out;
}

interface ApiCommitListItem {
  sha?: unknown;
  author?: { login?: unknown } | null;
  commit?: { author?: { name?: unknown; email?: unknown } | null } | null;
}

interface ApiCommitDetail {
  files?: {
    filename?: unknown;
    patch?: unknown;
  }[] | null;
}

function asString(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

/** Mirrors baseline._matches_author: substring match on name/login/email. */
export function matchesAuthor(
  item: ApiCommitListItem,
  needle: string,
): boolean {
  const n = needle.trim().toLowerCase();
  if (n === '') return false;
  const login = asString(item.author?.login).toLowerCase();
  const name = asString(item.commit?.author?.name).toLowerCase();
  const email = asString(item.commit?.author?.email).toLowerCase();
  return login.includes(n) || name.includes(n) || email.includes(n);
}

export interface FetchedCommits {
  authorSamples: string[];
  comparisonSamples: string[];
  authorCommitCount: number;
  comparisonCommitCount: number;
  scannedCommitCount: number;
}

function headers(token: string | undefined): HeadersInit {
  const base: Record<string, string> = { Accept: 'application/vnd.github+json' };
  const t = (token ?? '').trim();
  if (t !== '') base['Authorization'] = `Bearer ${t}`;
  return base;
}

async function checkResponse(res: Response, what: string): Promise<void> {
  if (res.ok) return;
  const remaining = res.headers.get('x-ratelimit-remaining');
  const resetHeader = res.headers.get('x-ratelimit-reset');
  if ((res.status === 403 || res.status === 429) && remaining === '0') {
    const resetAt = resetHeader ? new Date(Number(resetHeader) * 1000) : null;
    const when = resetAt && !Number.isNaN(resetAt.getTime())
      ? ` The limit resets at ${resetAt.toLocaleTimeString()}.`
      : '';
    throw new RateLimitError(
      `GitHub API rate limit reached (${what}). Unauthenticated requests are limited to 60/hour per IP.` +
        `${when} You can retry later, or paste a personal access token below — it stays in this browser tab's memory only.`,
      resetAt,
    );
  }
  if (res.status === 404) {
    throw new Error(`Not found: ${what}. Check that the repository exists and is public.`);
  }
  if (res.status === 401) {
    throw new Error('GitHub rejected the token (401). Check the token value and its scopes.');
  }
  throw new Error(`GitHub request failed (${res.status}) for ${what}.`);
}

/**
 * Fetch recent public commits for owner/repo and build per-commit added-text
 * samples for the author and (optionally) for other authors. Skips generated,
 * vendored, lockfile and binary paths using the shared preprocessing rules.
 */
export async function fetchAuthorCommits(
  ownerRepo: string,
  author: string,
  token: string = '',
  onProgress: (message: string) => void = () => {},
): Promise<FetchedCommits> {
  const parsed = parseOwnerRepo(ownerRepo);
  if (!parsed) throw new Error('Enter a repository as owner/repo (or a github.com URL).');
  if (author.trim() === '') throw new Error('Enter an author name, login or email.');

  const list: ApiCommitListItem[] = [];
  for (let page = 1; page <= 3; page++) {
    onProgress(`Listing commits (page ${page}/3)...`);
    const res = await fetch(
      `${API_ORIGIN}/repos/${parsed}/commits?per_page=100&page=${page}`,
      { headers: headers(token) },
    );
    await checkResponse(res, 'commit list');
    const batch = (await res.json()) as unknown;
    if (!Array.isArray(batch)) break;
    list.push(...(batch as ApiCommitListItem[]));
    if (batch.length < 100) break;
  }
  if (list.length === 0) {
    throw new Error('No commits found (the repository may be empty).');
  }

  const authorItems = list.filter((c) => matchesAuthor(c, author)).slice(0, MAX_AUTHOR_COMMITS);
  if (authorItems.length === 0) {
    throw new Error(
      `No commits by "${author.trim()}" in the ${Math.min(list.length, MAX_COMMITS_LISTED)} most recent commits. ` +
        'Try the login shown on github.com.',
    );
  }

  const authorSamples: string[] = [];
  const comparisonSamples: string[] = [];
  for (let i = 0; i < authorItems.length; i++) {
    const sha = asString(authorItems[i]?.sha);
    if (sha === '') continue;
    onProgress(`Reading author commit ${i + 1}/${authorItems.length}...`);
    const samples = await fetchCommitSamples(parsed, sha, token);
    if (samples !== null) authorSamples.push(samples);
  }

  // Comparison baseline: recent commits by other authors, same repo.
  const comparisonItems = list.filter((c) => !matchesAuthor(c, author));
  for (const item of comparisonItems) {
    if (comparisonSamples.length >= Math.min(10, MAX_AUTHOR_COMMITS)) break;
    const sha = asString(item.sha);
    if (sha === '') continue;
    onProgress(`Reading comparison commits (${comparisonSamples.length + 1})...`);
    const samples = await fetchCommitSamples(parsed, sha, token);
    if (samples !== null) comparisonSamples.push(samples);
  }

  return {
    authorSamples,
    comparisonSamples,
    authorCommitCount: authorSamples.length,
    comparisonCommitCount: comparisonSamples.length,
    scannedCommitCount: list.length,
  };
}

async function fetchCommitSamples(
  ownerRepo: string,
  sha: string,
  token: string,
): Promise<string | null> {
  const res = await fetch(`${API_ORIGIN}/repos/${ownerRepo}/commits/${sha}`, {
    headers: headers(token),
  });
  await checkResponse(res, `commit ${sha.slice(0, 10)}`);
  const detail = (await res.json()) as ApiCommitDetail;
  if (!Array.isArray(detail.files)) return null;
  const parts: string[] = [];
  let total = 0;
  for (const file of detail.files) {
    const path = asString(file.filename);
    const patch = asString(file.patch);
    if (patch === '') continue; // Too large for the API to include a patch.
    const added = addedLinesFromPatch(patch).join('\n');
    if (added === '') continue;
    if (shouldSkipFile(path, added)) continue;
    const capped = added.length > MAX_PATCH_BYTES_PER_FILE
      ? added.slice(0, MAX_PATCH_BYTES_PER_FILE)
      : added;
    parts.push(capped);
    total += capped.length;
    if (total > 96 * 1024) break;
  }
  if (parts.length === 0) return null;
  return parts.join('\n');
}
