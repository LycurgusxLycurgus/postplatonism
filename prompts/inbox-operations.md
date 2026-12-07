# Inbox operations for this checkout

The editorial rules live in `prompts/inbox.md`. This file records the local paths and the mechanical workflow so a fresh thread can act without guessing.

## Local layout

- Inbox checkout: `C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism-inbox-thread` (local branch `inbox/work`, publishing `HEAD` to `main`)
- External inbox: `C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism-inbox\incoming`
- Retained originals: `C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism-inbox\originals`
- Batch journal and lock: `C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism-inbox\batch-journal.json` and `.lock`

The external inbox and originals are outside every Git checkout. Do not add raw drops to the repository. Organized quotations committed to the public repository are public; repository visibility changes do not recall prior copies.

## Batch mechanics

Start a batch after the new files are in `incoming`:

```text
python C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism-inbox-thread\inbox.py begin --repo C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism-inbox-thread --inbox C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism-inbox --branch main
```

Read the snapshot paths printed by `begin`, write the notes and `records/<hash>.json` receipts in the checkout, then publish:

```text
python C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism-inbox-thread\inbox.py publish --repo C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism-inbox-thread --inbox C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism-inbox --batch <batch-id> --message "notes: <short description>"
```

If a run is interrupted:

```text
python C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism-inbox-thread\inbox.py recover --inbox C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism-inbox
```

Check without publishing:

```text
python C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism-inbox-thread\check.py batch --repo C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism-inbox-thread --originals C:\Users\Baham\Documents\ironmole\postplatonic_index\postplatonism-inbox\originals
```

`inbox.py publish` stages exact paths only, refuses code changes, checks the receipts and quotations against the retained originals, pushes without force, verifies the fetched remote, and only then moves verified snapshot files out of `incoming`. Do not bypass it with a blanket `git add`.

## Privacy and omissions

Do not publish unrelated chat chatter, contact metadata, credentials, or entire unfiltered conversations. An omission receipt needs a reason, and a substantive idea may be omitted only after an explicit author decision. Uncertainty goes to `notes/unplaced.md` and is linked from `INDEX.md`; it does not become a finished theory.

## Prompts

- `prompts/inbox-batch.txt` is the reusable prompt for any batch.
- `prompts/first-inbox-batch.txt` is the first-run prompt; it adds the seed context for eu-reification and synoptic-reification.

## Reporting

Report what changed, where to read it, whether the branch primitive or overall architecture changed, and one short batch of genuine questions with concrete alternatives.
