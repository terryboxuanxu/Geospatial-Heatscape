# Field check of the shade model: how to observe

The model says, for any point on a sidewalk and any time, whether that point is in direct sun. This check compares those calls with what an observer sees on the street. It needs one person, a phone and about two hours per round.

## What a round is

`analysis/scripts/field_sample.py` picks the points and writes a folder such as `philadelphia-2027-03-19/`:

- `map.png`: the points, numbered in walking order (about 5–6 km of walking for 40 points).
- `points.csv`: for each point, where to stand ("west side of South 18th Street, 2 m south of Delancey Place"), its coordinates, and the model's call at each planned time.
- `sheet.csv`: the recording sheet, one row per point and planned time.

Do one round per planned time (11 AM and 2 PM by default). The exact time of each observation is recorded, and the comparison uses the model at that exact time, so a round can take as long as it takes.

## When to go

- **Clear sky only.** If the sun is behind a cloud you cannot tell sun from shade. Thin haze is fine as long as shadows have sharp edges. Write the sky in the `sky` column (clear, haze, broken cloud) and skip points while the sun is covered.
- **Leaf-off months (November to mid-April):** run the sample without `--trees`. Bare branches still cast faint, dappled shade: record it as `sun` with `shade_from = bare branches` and a note, so the analysis can treat it either way.
- **Leaf-on months (May to September):** make a new sample with `--trees` for the summer round. That round is what tests the tree crowns, the input that matters most (see `02_data_quality.ipynb`).
- Avoid the first and last hour of daylight: shadows are very long and move fast.

## At each point

1. Find the spot from `where_to_stand`, using the map. Stand in the middle of the sidewalk, not against the building or at the curb. Corners: stand on the named street's sidewalk, about the stated distance from the corner.
2. Look at the ground at your feet, about one step around you.
3. Record in `sheet.csv` (a spreadsheet app on the phone works):
   - `observed_time`: the phone's clock, HH:MM.
   - `observation`: `sun` (direct sunlight on the ground at your feet), `shade` (no direct sun), `edge` (a shadow edge within about one step), or `cant_tell`.
   - `shade_from`, when there is shade: `building`, `tree`, `bare branches`, `awning or scaffold`, `vehicle`, `other` (say what in the notes).
   - `photo`: optional. Photograph the ground and the source of the shade; keep people's faces out of photos.
   - `notes`: anything unusual, such as construction, a new building, or a tree that has been cut down.
4. Move on. One minute per point is enough.

Safety first: never stand in the roadway to reach a point, and skip any point you cannot reach safely (`cant_tell`, with a note).

## After the round

Save the filled sheet as `observations-<HHMM>.csv` in the same folder (keep the column names) and run `analysis/notebooks/03_field_validation.ipynb`. It recomputes the model at each observed time and reports agreement overall, by shade source and by street direction, with confidence intervals, and maps every disagreement so it can be checked against the data.

How results are scored: `sun` and `shade` are compared with the model; `edge` and `cant_tell` are reported but left out of the agreement figure (an edge within one step is closer than the 2 m grid can resolve). Shade from awnings, scaffolding or vehicles is something the model does not know about; those points are counted as disagreements but listed separately, since they point to missing data rather than a wrong method.
