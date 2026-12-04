/**
 * PressPrint Web UI. All user-supplied text (pasted, uploaded, or fetched
 * from GitHub) is untrusted: it is only ever rendered with textContent /
 * createElement, and every input is capped before it reaches the engine.
 */

import './style.css';
import { DEMOS, type DemoScenario } from './demos';
import {
  MAX_COMMITS_LISTED,
  RateLimitError,
  fetchAuthorCommits,
  parseOwnerRepo,
} from './github';
import {
  MAX_INPUT_BYTES,
  type ScoreResult,
} from './engine/scoring';
import type { BaselineReport, WorkerRequest, WorkerResponse } from './worker/engine.worker';
import { MIN_SIGNAL_BYTES } from './engine/preprocess';

// ---------------------------------------------------------------------------
// Worker bridge
// ---------------------------------------------------------------------------

const worker = new Worker(new URL('./worker/engine.worker.ts', import.meta.url), {
  type: 'module',
});

let nextRequestId = 1;
const pending = new Map<
  number,
  { resolve: (value: WorkerResponse) => void; reject: (reason: Error) => void }
>();

worker.onmessage = (event: MessageEvent<WorkerResponse>) => {
  const res = event.data;
  const id = res.id;
  const entry = id === null ? undefined : pending.get(id);
  if (res.kind === 'error') {
    if (entry && id !== null) {
      pending.delete(id);
      entry.reject(new Error(res.message));
    }
    return;
  }
  if (entry) {
    pending.delete(res.id);
    entry.resolve(res);
  }
};

worker.onerror = () => {
  for (const [, entry] of pending) entry.reject(new Error('Engine worker crashed.'));
  pending.clear();
};

function post(request: WorkerRequest): Promise<WorkerResponse> {
  const id = nextRequestId++;
  const withId = { ...request, id } as WorkerRequest;
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    worker.postMessage(withId);
  });
}

// ---------------------------------------------------------------------------
// Small DOM helpers (textContent everywhere — no innerHTML with user data)
// ---------------------------------------------------------------------------

const $ = <T extends HTMLElement>(id: string): T => {
  // Call sites use both `#id` and bare `id`; accept either form.
  const bare = id.startsWith('#') ? id.slice(1) : id;
  const el = document.getElementById(bare);
  if (el === null) throw new Error(`missing #${bare}`);
  return el as T;
};

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/** Shrink text for display without breaking words mid-codepoint. */
const MAX_INPUT_CHARS = 2 * 1024 * 1024;

// ---------------------------------------------------------------------------
// Accessible tabs
// ---------------------------------------------------------------------------

const TAB_IDS = ['paste', 'demos', 'github'] as const;
type TabId = (typeof TAB_IDS)[number];

function selectTab(selected: TabId): void {
  for (const id of TAB_IDS) {
    const tab = $(`tab-${id}`);
    const panel = $(`panel-${id}`);
    const active = id === selected;
    tab.setAttribute('aria-selected', String(active));
    tab.tabIndex = active ? 0 : -1;
    panel.hidden = !active;
  }
}

function initTabs(): void {
  const tabs = TAB_IDS.map((id) => $(`tab-${id}`));
  tabs.forEach((tab, index) => {
    tab.addEventListener('click', () => selectTab(TAB_IDS[index]!));
    tab.addEventListener('keydown', (event) => {
      const arrow = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
      if (arrow === 0) return;
      event.preventDefault();
      const next = (index + arrow + TAB_IDS.length) % TAB_IDS.length;
      selectTab(TAB_IDS[next]!);
      tabs[next]!.focus();
    });
  });
  selectTab('paste');
}

// ---------------------------------------------------------------------------
// Sample lists (Mode A)
// ---------------------------------------------------------------------------

interface SampleStore {
  container: HTMLElement;
  add: (text?: string, name?: string) => HTMLElement;
  texts: () => string[];
  count: () => number;
}

function makeSampleStore(containerId: string, singular: string): SampleStore {
  const container = $(containerId);
  const store: SampleStore = {
    container,
    add(text?: string, name?: string): HTMLElement {
      const index = container.childElementCount + 1;
      const card = el('div', 'sample-card');
      const head = el('div', 'sample-head');
      const title = el('span', undefined, `${singular} ${index}${name ? ` — ${name}` : ''}`);
      const remove = el('button', 'remove-btn', 'Remove');
      remove.type = 'button';
      remove.setAttribute('aria-label', `Remove ${singular.toLowerCase()} ${index}`);
      remove.addEventListener('click', () => {
        card.remove();
        renumber();
      });
      head.append(title, remove);
      const textarea = document.createElement('textarea');
      textarea.rows = 6;
      textarea.spellcheck = false;
      textarea.setAttribute('aria-label', `${singular} ${index} text`);
      textarea.placeholder = `Paste ${singular.toLowerCase()} ${index} here…`;
      if (text !== undefined) textarea.value = text;
      textarea.addEventListener('input', updateBuildButton);
      card.append(head, textarea);
      container.append(card);
      return card;
    },
    texts(): string[] {
      return Array.from(container.querySelectorAll('textarea'))
        .map((t) => t.value)
        .filter((t) => t.trim() !== '');
    },
    count(): number {
      return store.texts().length;
    },
  };
  const renumber = () => {
    Array.from(container.querySelectorAll('.sample-card')).forEach((card, i) => {
      const title = card.querySelector('.sample-head span');
      const area = card.querySelector('textarea');
      if (title instanceof HTMLElement) title.textContent = `${singular} ${i + 1}`;
      if (area !== null) area.setAttribute('aria-label', `${singular} ${i + 1} text`);
    });
  };
  return store;
}

const authorStore = makeSampleStore('author-samples', 'Sample');
const comparisonStore = makeSampleStore('comparison-samples', 'Comparison sample');

function initSampleControls(): void {
  authorStore.add();
  authorStore.add();
  $('#add-sample').addEventListener('click', () => {
    const card = authorStore.add();
    const area = card.querySelector('textarea');
    if (area !== null) area.focus();
  });
  $('#add-comparison').addEventListener('click', () => {
    const card = comparisonStore.add();
    const area = card.querySelector('textarea');
    if (area !== null) area.focus();
  });
}

// ---------------------------------------------------------------------------
// File reading (uploads + drag-drop)
// ---------------------------------------------------------------------------

const encoder = new TextEncoder();

async function readFilesAsSamples(files: FileList | File[], into: SampleStore): Promise<void> {
  for (const file of files) {
    if (file.size > MAX_INPUT_CHARS) {
      setStatus('build-status', `Skipped "${file.name}" — over the 2 MB cap.`, true);
      continue;
    }
    const name = file.name;
    const dot = name.toLowerCase().lastIndexOf('.');
    if (dot >= 0 && /\.(png|jpe?g|gif|webp|ico|pdf|zip|gz|zst|7z|tar|whl|jar|woff2?|ttf|otf|mp3|mp4|mov|avi|wav|flac|ogg|webm|so|dll|exe|o|a|class|pyc|bin|dat|sqlite|db|wasm)$/.test(name)) {
      setStatus('build-status', `Skipped "${name}" — binary files carry no style signal.`, true);
      continue;
    }
    const text = await file.text();
    if (text.includes('\u0000')) {
      setStatus('build-status', `Skipped "${name}" — looks binary.`, true);
      continue;
    }
    into.add(text, name);
  }
  updateBuildButton();
}

function initDragDrop(): void {
  const target = $('#panel-paste');
  const hint = $('#author-drop-hint');
  let depth = 0;
  target.addEventListener('dragenter', (event) => {
    event.preventDefault();
    depth++;
    target.classList.add('drop-active');
  });
  target.addEventListener('dragover', (event) => event.preventDefault());
  target.addEventListener('dragleave', () => {
    depth = Math.max(0, depth - 1);
    if (depth === 0) target.classList.remove('drop-active');
  });
  target.addEventListener('drop', (event) => {
    event.preventDefault();
    depth = 0;
    target.classList.remove('drop-active');
    hint.textContent = 'Files added as samples (one file = one sample).';
    const files = event.dataTransfer?.files;
    if (files !== undefined && files.length > 0) void readFilesAsSamples(files, authorStore);
  });
  $('#author-files').addEventListener('change', (event) => {
    const files = (event.target as HTMLInputElement).files;
    if (files !== null && files.length > 0) void readFilesAsSamples(files, authorStore);
    (event.target as HTMLInputElement).value = '';
  });
}

// ---------------------------------------------------------------------------
// Status helpers
// ---------------------------------------------------------------------------

function setStatus(id: string, message: string, isError = false): void {
  const node = $(id);
  node.textContent = message;
  node.classList.toggle('error', isError);
}

function setBusy(id: string, button: HTMLButtonElement, busy: boolean, label: string): void {
  button.disabled = busy;
  if (busy) setStatus(id, label);
}

// ---------------------------------------------------------------------------
// Baseline building (Mode A)
// ---------------------------------------------------------------------------

let baselineReady = false;
let baselineReport: BaselineReport | null = null;

function updateBuildButton(): void {
  const btn = $('#build-btn') as HTMLButtonElement;
  btn.disabled = authorStore.count() < 2;
  if (authorStore.count() < 2) {
    setStatus('build-status', `Add at least 2 author samples (${authorStore.count()} so far).`);
  }
}

async function buildFromSamples(
  authorSamples: string[],
  comparisonSamples: string[] | undefined,
  authorLabel: string,
  comparisonLabel?: string,
): Promise<BaselineReport> {
  const res = await post({
    kind: 'build',
    id: 0,
    authorSamples,
    comparisonSamples,
    authorLabel,
    comparisonLabel,
  });
  if (res.kind !== 'baseline') throw new Error('Unexpected worker response.');
  baselineReady = true;
  baselineReport = res.report;
  ($('#check-btn') as HTMLButtonElement).disabled = false;
  return res.report;
}

async function onBuildClick(): Promise<void> {
  const button = $('#build-btn') as HTMLButtonElement;
  setBusy('build-status', button, true, 'Compressing samples in WebAssembly…');
  try {
    const report = await buildFromSamples(
      authorStore.texts(),
      comparisonStore.texts().length > 0 ? comparisonStore.texts() : undefined,
      'your samples',
      comparisonStore.texts().length > 0 ? 'comparison samples' : undefined,
    );
    const droppedNote = report.dropped.length > 0
      ? ` ${report.dropped.length} sample(s) were skipped for carrying too little signal.`
      : '';
    setStatus(
      'build-status',
      `Baseline ready: ${report.signalSampleCount} author sample(s) with signal, ` +
        `${report.stats.count} leave-one-out scores, ${report.mode} mode.${droppedNote} Now check a new sample below.`,
    );
  } catch (error) {
    setStatus('build-status', error instanceof Error ? error.message : String(error), true);
  } finally {
    button.disabled = authorStore.count() < 2;
  }
}

// ---------------------------------------------------------------------------
// Mode B — demos
// ---------------------------------------------------------------------------

function initDemos(): void {
  const list = $('#demo-list');
  for (const demo of DEMOS) {
    const card = el('div', 'demo-card');
    const title = el('h3', undefined, demo.title);
    const desc = el('p', 'hint', demo.description);
    const expected = el('p', 'expected', demo.expected);
    const button = el('button', 'primary', 'Run demo');
    button.type = 'button';
    button.addEventListener('click', () => void runDemo(demo, button));
    card.append(title, desc, expected, button);
    list.append(card);
  }
}

async function runDemo(demo: DemoScenario, button: HTMLButtonElement): Promise<void> {
  button.disabled = true;
  const original = button.textContent;
  button.textContent = 'Running…';
  showCheckStatus('Building demo baseline…');
  try {
    await buildFromSamples(
      demo.authorSamples,
      demo.comparisonSamples,
      demo.authorLabel,
      demo.comparisonLabel,
    );
    await onCheckClick(demo.newText, demo.title);
    showCheckStatus('');
    // Surface the baseline summary under the demo grid too.
    setStatus('build-status', `Demo baseline ready: ${baselineReport?.signalSampleCount ?? 0} samples with signal.`);
  } catch (error) {
    showCheckStatus(error instanceof Error ? error.message : String(error), true);
  } finally {
    button.disabled = false;
    button.textContent = original ?? 'Run demo';
  }
}

// ---------------------------------------------------------------------------
// Mode C — GitHub
// ---------------------------------------------------------------------------

interface HeldOutCommit {
  text: string;
  label: string;
}

let heldOut: HeldOutCommit | null = null;

function initGitHub(): void {
  $('#gh-fetch').addEventListener('click', () => void onGitHubFetch());
}

async function onGitHubFetch(): Promise<void> {
  const button = $('#gh-fetch') as HTMLButtonElement;
  const repo = ($('#gh-repo') as HTMLInputElement).value;
  const author = ($('#gh-author') as HTMLInputElement).value;
  const token = ($('#gh-token') as HTMLInputElement).value;
  const errorBox = $('#gh-error');
  errorBox.hidden = true;

  const parsed = parseOwnerRepo(repo);
  if (parsed === null) {
    errorBox.textContent = 'Enter a repository as owner/repo (or a github.com URL).';
    errorBox.hidden = false;
    return;
  }
  if (author.trim() === '') {
    errorBox.textContent = 'Enter an author name, login or email.';
    errorBox.hidden = false;
    return;
  }

  setBusy('gh-status', button, true, 'Fetching commits…');
  try {
    const fetched = await fetchAuthorCommits(parsed, author, token, (message) =>
      setStatus('gh-status', message),
    );
    if (fetched.authorSamples.length < 2) {
      throw new Error(
        `Only ${fetched.authorSamples.length} commit(s) by "${author.trim()}" carried usable added text; ` +
          'need at least 2 (and 5+ for a reliable z-score).',
      );
    }
    // Hold out the newest author commit so it can be scored honestly.
    heldOut = { text: fetched.authorSamples[0]!, label: `newest commit by ${author.trim()}` };
    const rest = fetched.authorSamples.slice(1);
    setBusy('gh-status', button, true, 'Building baseline in WebAssembly…');
    const report = await buildFromSamples(
      rest,
      fetched.comparisonSamples.length > 0 ? fetched.comparisonSamples : undefined,
      `${author.trim()} (earlier commits)`,
      `other authors in ${parsed}`,
    );
    setStatus(
      'gh-status',
      `Scanned ${Math.min(fetched.scannedCommitCount, MAX_COMMITS_LISTED)} recent commits: ` +
        `${fetched.authorCommitCount} by the author, ${fetched.comparisonCommitCount} comparison commits. ` +
        `Baseline: ${report.signalSampleCount} author sample(s), ${report.mode} mode.`,
    );
    if (fetched.authorCommitCount >= 3) {
      $('#gh-heldout-row').hidden = false;
    }
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    setStatus('gh-status', '');
    errorBox.textContent = message;
    errorBox.hidden = false;
    if (error instanceof RateLimitError) {
      (button.closest('.row')?.querySelector('#gh-token') as HTMLInputElement | null)?.focus();
    }
  } finally {
    button.disabled = false;
  }
}

async function onHeldOutClick(): Promise<void> {
  if (heldOut === null) return;
  showCheckStatus('Scoring the newest commit (held out of the baseline)…');
  try {
    await onCheckClick(heldOut.text, heldOut.label);
    showCheckStatus('');
  } catch (error) {
    showCheckStatus(error instanceof Error ? error.message : String(error), true);
  }
}

// ---------------------------------------------------------------------------
// Checking a new sample (shared by all modes)
// ---------------------------------------------------------------------------

function showCheckStatus(message: string, isError = false): void {
  setStatus('check-status', message, isError);
}

async function onCheckClick(textOverride?: string, labelOverride?: string): Promise<void> {
  if (!baselineReady) {
    showCheckStatus('Build a baseline first.', true);
    return;
  }
  const button = $('#check-btn') as HTMLButtonElement;
  const text = textOverride ?? ($('#new-text') as HTMLTextAreaElement).value;
  if (text.trim() === '') {
    showCheckStatus('Paste some text to check first.', true);
    return;
  }
  if (encoder.encode(text).length > MAX_INPUT_BYTES) {
    showCheckStatus(
      'Input is over the 2 MB cap; it will be truncated before scoring.',
      true,
    );
  }
  setBusy('check-status', button, true, 'Scoring in WebAssembly…');
  try {
    const res = await post({ kind: 'score', id: 0, text, label: labelOverride });
    if (res.kind !== 'result') throw new Error('Unexpected worker response.');
    renderResult(res.result);
    $('#results').hidden = false;
  } catch (error) {
    showCheckStatus(error instanceof Error ? error.message : String(error), true);
  } finally {
    button.disabled = false;
  }
}

// ---------------------------------------------------------------------------
// Rendering results (textContent only)
// ---------------------------------------------------------------------------

const BADGES: Record<ScoreResult['status'], { text: string; cls: string }> = {
  ok: { text: 'Consistent', cls: 'ok' },
  outlier: { text: 'Stylistic Drift', cls: 'bad' },
  insufficient_signal: { text: 'Insufficient Signal', cls: 'warn' },
  insufficient_history: { text: 'Insufficient History', cls: 'na' },
};

function renderResult(result: ScoreResult): void {
  const badge = $('#result-badge');
  const info = BADGES[result.status];
  badge.textContent = info.text;
  badge.className = `badge ${info.cls}`;

  $('#result-label').textContent = `${result.label} — ${result.bytes} bytes after preprocessing`;
  $('#result-message').textContent = result.message;

  const stats = $('#result-stats');
  stats.textContent = '';
  const addStat = (label: string, value: string, title?: string) => {
    const stat = el('div', 'stat');
    if (title) stat.title = title;
    const b = el('b', undefined, value);
    const small = el('small', undefined, label);
    stat.append(b, small);
    stats.append(stat);
  };
  addStat('advantage', result.advantage.toFixed(5), 'comparison ratio − author ratio (self-fit: −author ratio); negative = worse fit under the author dictionary');
  addStat('z-score', result.z_score === null ? '—' : result.z_score.toFixed(3), 'how many standard deviations below the author\u2019s own leave-one-out distribution; flag at ≤ −2.5');
  addStat('NCD (diagnostic)', result.ncd_author === null ? '—' : result.ncd_author.toFixed(3), 'normalized compression distance vs the author corpus; diagnostic only — it saturates for small texts');
  addStat('threshold', `≤ ${(-result.threshold).toFixed(1)}`, 'drift is flagged when the z-score reaches this value');

  renderBars(result);
  renderDrivers(result);
  renderMeta(result);
}

function renderBars(result: ScoreResult): void {
  const bars = $('#bars');
  bars.textContent = '';
  const entries: [string, number, string, string][] = [
    ['author dictionary', result.ratios['author'] ?? 0, 'author', "built from the author's own samples"],
    [
      baselineReport?.mode === 'self' ? 'comparison = author (self-fit)' : 'comparison baseline',
      result.ratios['comparison'] ?? 0,
      'comparison',
      baselineReport?.mode === 'self'
        ? 'no comparison samples were provided, so this equals the author dictionary'
        : 'built from the provided comparison samples (another author / rest of repo)',
    ],
    ['reference dictionary, illustrative', result.ratios['reference'] ?? 0, 'reference', 'small bundled illustrative corpus; not size-matched — never evidence of AI authorship'],
  ];
  const max = Math.max(...entries.map(([, v]) => v), 0.0001);
  for (const [label, value, cls, title] of entries) {
    const row = el('div', 'bar-row');
    const labelRow = el('div', 'bar-label');
    const nameSpan = el('span', undefined, label);
    nameSpan.title = title;
    const valueSpan = el('span', undefined, `${value.toFixed(5)} bytes/byte`);
    labelRow.append(nameSpan, valueSpan);
    const track = el('div', 'bar-track');
    const fill = el('div', `bar-fill ${cls}`);
    fill.style.width = `${Math.max(1.5, (value / max) * 100).toFixed(1)}%`;
    track.append(fill);
    row.append(labelRow, track);
    bars.append(row);
  }
  const note = $('#bars-note');
  note.textContent =
    'Bar widths are relative to the highest ratio shown. The reference dictionary comes from a small ' +
    'bundled corpus and is not size-matched with the other dictionaries, so that bar is illustrative ' +
    'only — it is not evidence of AI authorship.';
}

function renderDrivers(result: ScoreResult): void {
  const list = $('#drivers');
  list.textContent = '';
  const isSelf = result.mode === 'self';
  $('#drivers-title').textContent = isSelf
    ? 'Lines that compress worst under the author dictionary'
    : 'Lines that fit the author dictionary worst (vs the comparison)';
  $('#drivers-hint').textContent =
    `Each line below was compressed separately under the author dictionary. ` +
    (isSelf
      ? 'In self-fit mode there is no cross-dictionary delta, so lines are ranked by author ratio alone (higher = worse fit). '
      : 'delta = author ratio − comparison ratio; a large positive delta means the line fits the author\u2019s style worst. ') +
    'This list is a review prompt, not an accusation.';
  if (result.drivers.length === 0) {
    list.append(el('li', 'muted', 'No lines large enough to analyze (each needs ≥ 16 bytes).'));
    return;
  }
  for (const driver of result.drivers) {
    const li = document.createElement('li');
    const line = el('code', 'driver-line', driver.line);
    const meta = el('div', 'driver-meta');
    meta.textContent =
      `author ${driver.authorRatio.toFixed(4)}` +
      (driver.delta === null ? '' : ` · comparison ${driver.comparisonRatio.toFixed(4)} · delta +${driver.delta.toFixed(4)}`);
    li.append(line, meta);
    list.append(li);
  }
}

function renderMeta(result: ScoreResult): void {
  const body = $('#meta-body');
  body.textContent = '';
  const table = document.createElement('table');
  const rows: [string, string][] = [
    ['Status', BADGES[result.status].text],
    ['Metric mode', result.mode === 'advantage' ? 'comparison ratio − author ratio (leave-one-out z)' : 'self-fit: −author ratio (leave-one-out z)'],
    ['Lines', String(result.lines)],
    ['Input truncated', result.truncated ? 'yes (2 MB cap)' : 'no'],
    ['Trusted z-score', result.reliable ? `yes (n=${baselineReport?.stats.count ?? '?'} ≥ 5)` : `no (n=${baselineReport?.stats.count ?? '?'} < 5)`],
    ['Compression engine', baselineReport?.compressorName ?? 'unknown'],
    [
      'Dictionary sizes',
      baselineReport
        ? Object.entries(baselineReport.dictBytes)
            .map(([name, bytes]) => `${name} ${bytes} B`)
            .join(', ')
        : 'unknown',
    ],
    ['Dictionary method', 'raw-content (zstd trainer unavailable in-browser; same fallback as the CLI)'],
  ];
  if (baselineReport && baselineReport.dropped.length > 0) {
    rows.push(['Skipped samples', baselineReport.dropped.map((d) => `#${d.index + 1}: ${d.reason}`).join('; ')]);
  }
  if (result.dictionaryMode === 'raw-fallback') {
    rows.push(['Dictionary mode', 'raw compression fallback — dictionary compression failed in this build; ratios are still honest but the dictionaries add no advantage']);
  }
  for (const [k, v] of rows) {
    const tr = document.createElement('tr');
    const th = el('th', undefined, k);
    const td = el('td', undefined, v);
    tr.append(th, td);
    table.append(tr);
  }
  body.append(table);
}

// ---------------------------------------------------------------------------
// Wiring
// ---------------------------------------------------------------------------

function initCheckSection(): void {
  $('#check-btn').addEventListener('click', () => void onCheckClick());
  ($('#new-text') as HTMLTextAreaElement).addEventListener('paste', () => {
    // Hint once the paste lands (input event fires after paste).
    setTimeout(() => {
      const value = ($('#new-text') as HTMLTextAreaElement).value;
      if (encoder.encode(value).length < MIN_SIGNAL_BYTES && value.trim() !== '') {
        showCheckStatus(
          `Heads up: this text is under ${MIN_SIGNAL_BYTES} bytes after preprocessing — ` +
            'PressPrint will report "Insufficient Signal".',
        );
      }
    }, 0);
  });
  $('#heldout-btn').addEventListener('click', () => void onHeldOutClick());
}

function init(): void {
  initTabs();
  initSampleControls();
  initDragDrop();
  initDemos();
  initGitHub();
  initCheckSection();
  updateBuildButton();
  ($('#build-btn') as HTMLButtonElement).addEventListener('click', () => void onBuildClick());
  // Warm up the WASM engine as soon as the page is interactive.
  void post({ kind: 'init', id: 0 }).then((res) => {
    if (res.kind === 'ready') {
      setStatus(
        'build-status',
        `Engine ready: ${res.compressorName}.`,
      );
    }
  });
}

init();
