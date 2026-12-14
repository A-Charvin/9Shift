# Troubleshooting

## "Required NENA fields have no mapping: X"

The field has a row but nothing is actually set: a copy row with no source
chosen, or a Set a value row with an empty value. Fill it, or remove the row.
Continue is disabled until every required field is satisfied.

## "Source column 'X' for 'Y' is not in the incoming table"

A mapping points at a column that is not in the loaded source - usually
because the source changed since the mapping was set. Re-read the fields on
step 2; mappings pointing at columns that no longer exist are dropped
automatically. If it persists, remove the row and map it again.

## "N of M sampled values won't fit X"

The chosen source contains values that cannot go into the target (too long,
wrong type, outside the range or code list). Pick another field, fix the
values in the convert panel, or change the policy for invalid codes. The
message lists the first offending values.

## A required field is flagged "schema-nullable"

The delivered data contains NULLs in a field the model marks NOT NULL. The
writer cannot enforce NOT NULL over existing NULLs, so it keeps the field
nullable and the validator reports it. Fix the source rows (or map a more
complete field / add a fallback) and re-run.

## Validation says "domain: X values outside the Y domain"

The field contains values that are not in the NENA code list (for example
`Ontario` instead of `ON`, or an unknown street type). Known spellings are
converted automatically during transform; anything else is listed in the
report and can be exported with **Export flagged features** for source
cleanup.

## The app cannot delete or overwrite an output

On Windows a file still open in another program (or in this app) is locked.
Close the other program, or validate/package a different file. Restarting
the app releases anything it still holds.

## A large layer takes a long time

Very large layers (tens of thousands of rows with dozens of fields) take
minutes to read from a live service and to write. The write path is fast;
most of the time is the live source read. Let it finish - the status line
shows `running`.

## Nothing appears in the file picker

Check that the folder exists and that you have permission to read it. Type
the folder into the path bar and press Enter to go there directly. `.gdb`
folders appear as selectable "geodatabase" entries.

## The wizard lost my state

The wizard state lives in the app session; reloading the page or restarting
the app starts over. Saved profiles (Save profile) and the delivery list are
kept in local storage.
