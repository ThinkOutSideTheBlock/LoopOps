# Next engineering step

After acquiring the dataset, run `loopops inspect-csvs --root data/raw/dryad_6hdr7srbv`.

Then review the manifest and inspection report and create a checked-in, human-reviewed
benchmark inventory that records for every source instance:

- source archive and relative file path;
- source instance identifier;
- node count and depot count;
- linehaul and backhaul counts;
- vehicle capacity and fleet-size fields, if present;
- coordinate precision and distance convention;
- any time-window or charging fields;
- corresponding published BKS row, if present.

Only after these values reconcile should we implement CSV-to-VRPLIB conversion and
run PyVRP. The first solver experiment should use a small, documented subset and
compare against the published BKS using matching objective and distance rounding.
