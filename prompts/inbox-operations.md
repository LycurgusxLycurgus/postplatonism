# Inbox operations for this checkout

The editorial rules live in `prompts/inbox.md`. This file records the local paths and the mechanical workflow so a fresh thread can act without guessing.

## Local layout

- Repository checkout: `C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism` (publishes `HEAD` to `main`)
- External inbox: `C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism-inbox\incoming`
- Retained originals: `C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism-inbox\originals`
- Batch journal and lock: `C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism-inbox\batch-journal.json` and `.lock`

The external inbox and originals are outside the Git checkout. Do not add raw drops to the repository. Organized quotations committed to the public repository are public; repository visibility changes do not recall prior copies.

The same checkout is shared with the implementation/build thread. Run intake only when that thread is idle; the checkout must start clean. Do not edit map.html, check.py, inbox.py, tests, or prompts during intake.

## Batch mechanics

Start a batch after the new files are in `incoming`:

```text
python C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism\inbox.py begin --repo C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism --inbox C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism-inbox --branch main
```

Read the snapshot paths printed by `begin`, write the notes and `records/<hash>.json` receipts in the checkout, then publish with the exact organized paths:

```text
python C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism\inbox.py publish --repo C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism --inbox C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism-inbox --batch <batch-id> --message "notes: <short description>" --paths <path> --paths <path>
```

Repeat `--paths` for every organized file in the batch, including each changed `branches/<branch>.md` file and each new receipt. Unrelated changed or staged files stay untouched. As an alternative, stage exactly those paths yourself and omit `--paths`.

If a run is interrupted:

```text
python C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism\inbox.py recover --inbox C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism-inbox
```

Check without publishing:

```text
python C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism\check.py batch --repo C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism --originals C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism-inbox\originals
```

`inbox.py publish` stages only the explicit selection, refuses code changes, checks the receipts and quotations against the retained originals, pushes without force, verifies the fetched remote, and only then moves verified snapshot files out of `incoming`. Do not bypass it with a blanket `git add`.

## Privacy and omissions

Do not publish unrelated chat chatter, contact metadata, credentials, or entire unfiltered conversations. An omission receipt needs a reason, and a substantive idea may be omitted only after an explicit author decision. Uncertainty goes to `notes/unplaced.md` and is linked from the `INDEX.md` introduction; it does not become a finished theory or a sixth section.

## Prompts

- `prompts/inbox-batch.txt` is the reusable prompt for every batch.

## Reporting

Report what changed, where to read it, whether the branch primitive or overall architecture changed, and one short batch of genuine questions with concrete alternatives.
