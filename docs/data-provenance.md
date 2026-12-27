# Data provenance and benchmark boundaries

## Source dataset

Primary routing source: Peng, Dongbo; Boriboonsomsin, Kanok; Barth, Matthew (2025),
*Routing short-haul trucks under the uncertainties of travel time and service time*
[Dataset], Dryad, DOI [10.5061/dryad.6hdr7srbv](https://doi.org/10.5061/dryad.6hdr7srbv).
Published on 2 July 2025. The Dryad landing page lists three downloadable files:

1. `Section_3_1_BKS_dataset_and_results.zip` — classical Toth–Vigo VRP-with-backhauls
   instances and benchmark results;
2. `Section_3_2_EVRPBTW_benchmark.zip` — 60 EVRPBTW benchmark instances;
3. `Section_3_3_Real_case_dataset_and_results.zip` — a separate real dispatch case,
   with a 47-customer problem and distance/time matrices.

The source README uses different counts in different sections (33 in the classical
Toth–Vigo subset and 36 in a separate section). LoopOps v1.0.x deliberately freezes
the classical benchmark scope to the folder named `TV_33_instances`: the solver
benchmark expects 33 CSVs, while the independent BKS route audit expects 32
parseable route sets because `eil22_50` has a malformed route cell. These are
scope-specific expectations, not claims about the total number of instances in the
entire Dryad deposit. Other archive families are handled separately and are not
silently pooled into the classical VRPB benchmark. Recheck the archive inventory
when the dataset version or selected folder changes.

## Rights and attribution

Dryad's own general reuse guidance states that Dryad datasets are published under
CC0. The National Library of Medicine catalog also displays CC0-1.0 for this DOI.
However, the U.S. Department of Transportation ROSA-P catalog record for the same
supporting dataset describes CC BY 4.0. This is a metadata discrepancy that should be
reconciled against the item-level record and archived package before any raw-data
redistribution decision.

Conservative project rule until reviewed: retain the full recommended citation,
record the metadata response and file hashes, do not modify the raw source files, and
do not redistribute raw files as part of LoopOps releases. The acquisition script
stores the metadata JSON and a manifest so that the observed source record can be
revisited.

## Benchmark boundaries

- The classical Toth–Vigo instances validate a freight VRP-with-backhauls routing
  component; they are not reusable-packaging transaction data.
- The 60 EVRPBTW instances are a separate problem family with time windows and
  charging infrastructure. They must not be silently pooled with the classical
  instances.
- The real dispatch case is a separate case study. Its distance and travel-time
  matrices must be used as supplied and not conflated with coordinate-derived
  distances.
- No routing performance result should be reported until the instance parser,
  distance convention, capacity semantics, backhaul ordering, and independent
  route-feasibility validator have all been checked.
- Synthetic reusable-asset lifecycle scenarios belong in a separate directory and
  must record scenario ID, seed, parameter source, and generation rule.

## PyVRP integration boundary

The v1.0.x adapter constructs a PyVRP `Model` directly with `add_location`,
`add_depot`, `add_client`, `add_vehicle_type`, and legal directed `add_edge` calls.
It does not currently serialize or read an intermediate VRPLIB file. Source node
IDs are retained through an explicit client-index mapping. The independent LoopOps
validator remains the final feasibility gate; the solver result alone is not proof
of feasibility or optimality.

## Source links

- Dryad dataset landing page: <https://datadryad.org/dataset/doi:10.5061/dryad.6hdr7srbv>
- Dryad API documentation: <https://github.com/datadryad/dryad-app/blob/main/documentation/apis/README.md>
- Dryad reuse guidance: <https://dev.datadryad.org/help/guides/reuse>
- NLM catalog record: <https://datasetcatalog.nlm.nih.gov/dataset?q=0000029548>
- DOT ROSA-P catalog record: <https://rosap.ntl.bts.gov/view/dot/86315>
- PyVRP VRPLIB fields: <https://pyvrp.org/stable/dev/supported_vrplib_fields.html>
