/**
 * Bundled one-click demo scenarios (Mode B).
 *
 * All sample texts are original project-authored content (MIT-licensed with
 * the repository). They exist so a visitor can see the charts work without
 * typing anything. Each scenario names the expected outcome honestly — the
 * demos demonstrate the metric, they do not prove anything about real
 * authors.
 */

export interface DemoScenario {
  id: string;
  title: string;
  description: string;
  expected: string;
  authorLabel: string;
  comparisonLabel?: string;
  authorSamples: string[];
  comparisonSamples?: string[];
  newText: string;
}

const authorATooling: string[] = [
  `def add(pattern, root="."):
    db = open_db(root)
    key = slug(pattern)
    if key in db:
        return
    db[key] = pattern
    db.close()

def remove(key, root="."):
    db = open_db(root)
    if key not in db:
        raise SystemExit(f"no such key: {key}")
    del db[key]
    db.close()

# keep both sides in sync, cheap and boring
def sync(root="."):
    db = open_db(root)
    for key in sorted(db):
        write_marker(key, root)
    db.close()`,
  `def main(argv=None):
    args = parse_args(argv)
    if args.verbose:
        setup_logging("debug")
    for path in args.paths:
        try:
            run(path, args)
        except FileNotFoundError:
            # missing file is not fatal in batch mode
            continue
    return 0

def parse_args(argv):
    p = argparse.ArgumentParser()
    p.add_argument("paths", nargs="*")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    return p.parse_args(argv)`,
  `def write_marker(key, root):
    target = os.path.join(root, ".markers", key)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w") as fh:
        fh.write(key + "\\n")

def clear_markers(root):
    shutil.rmtree(os.path.join(root, ".markers"), ignore_errors=True)

# no clever tricks here; rmtree + makedirs is plenty
def reset(root="."):
    clear_markers(root)
    os.makedirs(os.path.join(root, ".markers"), exist_ok=True)`,
  `def iter_configs(root):
    for name in sorted(os.listdir(root)):
        if not name.endswith(".conf"):
            continue
        path = os.path.join(root, name)
        yield path

def load(path):
    out = {}
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out`,
  `def check(root):
    bad = []
    for path in iter_configs(root):
        cfg = load(path)
        if "name" not in cfg:
            bad.append(path)
    return bad

def fix(root, dry_run=False):
    for path in check(root):
        if dry_run:
            print("would add name:", path)
            continue
        with open(path, "a") as fh:
            fh.write("name=unnamed\\n")`,
  `def stat(root="."):
    db = open_db(root)
    sizes = {k: len(v) for k, v in db.items()}
    db.close()
    total = sum(sizes.values())
    return {"count": len(sizes), "total": total}

if __name__ == "__main__":
    sys.exit(main())`,
];

const authorBEnterprise: string[] = [
  `/**
 * Retrieves the configuration profile associated with the specified
 * identifier. When no matching profile can be located, a descriptive
 * exception is raised so that upstream callers are able to surface a
 * meaningful error message to the end user.
 */
public function resolveConfiguration(string $identifier): ConfigurationProfile
{
    $profile = $this->repository->findByIdentifier($identifier);

    if ($profile === null) {
        throw ConfigurationNotFoundException::forIdentifier($identifier);
    }

    return $this->decorator->decorate($profile);
}`,
  `/**
 * Processes the incoming payload in a resilient manner. Each individual
 * record is validated before it is forwarded to the persistence layer,
 * which ensures that a single malformed record is unable to interrupt
 * the processing of the remaining batch.
 */
public function processBatch(iterable $records): BatchResult
{
    $result = new BatchResult();

    foreach ($records as $record) {
        $violations = $this->validator->validate($record);

        if (count($violations) > 0) {
            $result->recordFailure($record, $violations);
            continue;
        }

        $this->persistence->persist($record);
        $result->recordSuccess($record);
    }

    return $result;
}`,
  `/**
 * Ensures that the cache Warmup process is executed exactly once per
 * deployment cycle, even in the presence of concurrent workers. A
 * distributed lock is acquired prior to execution and released in a
 * guaranteed fashion by wrapping the operation in a try/finally block.
 */
public function warmupCaches(): void
{
    $lock = $this->lockFactory->createLock('cache-warmup', 600.0);

    if (!$lock->acquire()) {
        $this->logger->notice('Cache warmup already in progress; skipping.');
        return;
    }

    try {
        $this->doWarmupCaches();
    } finally {
        $lock->release();
    }
}`,
];

const essayBaseline: string[] = [
  `I started running last spring mostly because my roommate bugged me about
it, and honestly at first I hated it. My legs hurt, my headphones kept
falling out, and I could not go more than ten minutes without stopping to
walk. But somewhere around week three it clicked. I stopped counting
minutes and started noticing the streets near my apartment, which I had
basically never looked at before even though I walked them every day.

Now I run the loop around the park maybe four times a week. It is not
impressive. My pace is slow and my splits are all over the place. But it
is the one part of my day where my phone stays in my pocket and my brain
shuts up for a while.`,
  `The group project taught me more about compromise than about code, which
I guess was the actual lesson. We spent the first two weekends arguing
about the tech stack, which in hindsight was our way of avoiding the hard
part. Once we picked something and started, the real work was boring and
slow: fixing merge conflicts, writing tests nobody wanted to write,
reminding each other to push.

If I did it again I would set up the repo skeleton on day one and make
everyone commit something, even if it was junk. The longer we waited to
touch the shared code, the scarier it felt, and by week six we were all
working on separate laptops and emailing zip files like it was 2003.`,
  `My grandmother kept a jar of buttons on top of the fridge for as long as
I can remember. Nobody in the family sews. The jar was not really about
buttons, it was about not throwing things away that might matter later.
When she moved into the care home, my mom and I split up the kitchen, and
I got the jar without asking for it.

I still cannot tell you why I keep it on my desk. Half the buttons do not
match anything I own. But whenever I lose one off a coat I go dig through
the jar, and nine times out of ten there is something close enough, and it
feels like she planned it forty years in advance.`,
  `We read that article for class about how cities are quietly replacing
crosswalk buttons with timers, and I cannot stop noticing it now. The
buttons are still there, they just do nothing, which the article says is
called a placebo button. My little brother refused to believe it and
pressed one maybe forty times while we waited for the light.

I think what bothers me is not the fake button. It is that somebody
decided keeping the illusion was easier than explaining the change. That
seems to be how a lot of things work, honestly. The manual says one thing,
the system does another, and everyone quietly agrees not to mention it.`,
  `Honestly the internship was nothing like the posting described. The
listing said "exposure to production systems" and what that meant was I
refreshed a dashboard twice a day and made coffee for sprint retros. Still
I learned a ton, mostly by sitting near Priya and watching how she handled
the on-call pager. She never panicked, she just wrote everything down and
worked the list.

I asked her about it once and she said the trick is assuming the outage is
boring until proven otherwise. Most alerts are a disk filling up or a cron
that fell over. Treat every page like that first and you stay calm, and
the genuinely weird stuff stands out immediately.`,
];

const essayDrifted: string = `QUARTERLY WELLNESS INITIATIVE: STATUS UPDATE

Structured aerobic activity was initiated in Q2, attributable to sustained
encouragement from a cohabiting stakeholder. Adoption barriers:

- musculoskeletal adaptation discomfort (transient);
- equipment instability (audio hardware);
- suboptimal cardiorespiratory baseline.

Notwithstanding the above, a sustainable behavioral cadence was
operationalized within three (3) weeks.

CURRENT-STATE SUMMARY: the author maintains a recurring locomotion
schedule across the adjacent municipal green space at a cadence of four
(4) sessions weekly. KPIs: adherence 83% (target 75%); pace below peer
benchmark (accepted); screen-free minutes approx. 30 per session.

OUTLOOK: while performance metrics remain suboptimal relative to
population benchmarks, the practice delivers measurable cognitive-rest
benefits and contributes positively to work-life integration outcomes
(Q3 targets: sustain cadence; mitigate variance; operationalize
learnings to unlock additional wellness value streams).`;

const authorANewSnippet: string = `def prune(root=".", older_than=30):
    cutoff = time.time() - older_than * 86400
    removed = 0
    for path in iter_markers(root):
        if os.path.getmtime(path) < cutoff:
            # stale markers are safe to drop
            os.remove(path)
            removed += 1
    return removed

def iter_markers(root):
    base = os.path.join(root, ".markers")
    if not os.path.isdir(base):
        return
    for name in sorted(os.listdir(base)):
        yield os.path.join(base, name)`;

const authorBNewSnippet: string = `/**
 * Removes configuration artifacts that have not been accessed within the
 * configured retention window. The operation is intentionally conservative:
 * each candidate is evaluated against the retention policy prior to
 * deletion, and a summary of the performed removals is returned so that
 * auditing systems are able to reconcile the filesystem state.
 */
public function pruneStaleArtifacts(RetentionPolicy $policy): PruneSummary
{
    $summary = new PruneSummary();

    foreach ($this->locator->locateAll() as $artifact) {
        if (!$policy->isEligibleForRemoval($artifact)) {
            $summary->recordRetained($artifact);
            continue;
        }

        $this->filesystem->remove($artifact->getPath());
        $summary->recordRemoved($artifact);
    }

    return $summary;
}`;

export const DEMOS: DemoScenario[] = [
  {
    id: 'code-two-authors',
    title: 'Same repo, different author (code)',
    description:
      'Six commits of a terse, argparse-style Python author form the baseline. Three commits of a verbose, docstring-heavy author form the comparison. The new snippet is by the second author.',
    expected: 'Expected result: Stylistic Drift (fits the comparison dictionary much better than the author dictionary).',
    authorLabel: 'author A (terse CLI style)',
    comparisonLabel: 'author B (verbose docstring style)',
    authorSamples: authorATooling,
    comparisonSamples: authorBEnterprise,
    newText: authorBNewSnippet,
  },
  {
    id: 'essay-drift',
    title: 'Consistent essays vs. drifted essay',
    description:
      'Five casual first-person essay samples by one student form the baseline. No comparison samples are provided, so the metric runs in self-fit mode: the new text is compared against how the author\u2019s own samples compress under their dictionary.',
    expected: 'Expected result: Stylistic Drift (compresses much worse under the author\u2019s dictionary than the author\u2019s own samples).',
    authorLabel: 'student essays (baseline)',
    authorSamples: essayBaseline,
    newText: essayDrifted,
  },
  {
    id: 'code-control',
    title: 'Consistent control (same author)',
    description:
      'The same terse Python author as the first demo, but the new snippet is genuinely theirs \u2014 an unseen function in the same style. This is the control case: the metric should not fire.',
    expected: 'Expected result: Consistent.',
    authorLabel: 'author A (terse CLI style)',
    comparisonLabel: 'author B (verbose docstring style)',
    authorSamples: authorATooling,
    comparisonSamples: authorBEnterprise,
    newText: authorANewSnippet,
  },
];
