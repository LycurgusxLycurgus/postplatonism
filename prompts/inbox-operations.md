# Local inbox setup and operation

Use Git, Python 3.11 or newer, and an OpenCode session with a model for the editorial work. Publishing requires Git push access to the configured origin. The Python scripts use the standard library.

From the folder where you want the project, run the first two commands once. If you already have a checkout, open its root and start with the Python command. The command safely reuses an existing inbox.

```text
git clone https://github.com/LycurgusxLycurgus/postplatonism.git
cd postplatonism
python -c "from pathlib import Path; Path('../postplatonism-inbox/incoming').mkdir(parents=True, exist_ok=True)"
python check.py repo
```

Drop a UTF-8 .txt or .md file into the sibling folder `../postplatonism-inbox/incoming`. In an OpenCode session opened at the repository root, say: **Read prompts/inbox-batch.txt and process my inbox.** The first batch creates the retained-originals directory and journal automatically. To reuse an inbox elsewhere, give the agent its root path; the CLI appends `incoming` itself. Use one clean checkout for intake, or wait until the implementation thread has finished editing it.

## Batch mechanics

Start a batch after the new files are in `incoming`:

```text
python inbox.py begin --repo . --inbox ../postplatonism-inbox --branch main
```

Read the snapshot paths printed by `begin`, write the notes and `records/<hash>.json` receipts in the checkout, then publish with the exact organized paths:

```text
python inbox.py publish --repo . --inbox ../postplatonism-inbox --batch <batch-id> --message "notes: <short description>" --paths <path> --paths <path>
```

Repeat `--paths` for every organized file in the batch, including each changed `branches/<branch>.md` file and each new receipt. Unrelated changed or staged files stay untouched. As an alternative, stage exactly those paths yourself and omit `--paths`.

If a run is interrupted:

```text
python inbox.py recover --inbox ../postplatonism-inbox
```

Check without publishing:

```text
python check.py batch --repo . --originals ../postplatonism-inbox/originals
```

`inbox.py publish` stages only the explicit selection, refuses code changes, checks the receipts and quotations against the retained originals, pushes without force, verifies the fetched remote, and only then moves verified snapshot files out of `incoming`. Do not bypass it with a blanket `git add`.

## Privacy and omissions

Do not publish unrelated chat chatter, contact metadata, credentials, or entire unfiltered conversations. An omission receipt needs a reason, and a substantive idea may be omitted only after an explicit author decision. Uncertainty goes to `notes/unplaced.md` and is linked from the `INDEX.md` introduction; it does not become a finished theory or a sixth section.

## Prompts

- `prompts/inbox-batch.txt` is the reusable prompt for every batch.

## Reporting

Report what changed, where to read it, whether the branch primitive or overall architecture changed, and one short batch of genuine questions with concrete alternatives.
