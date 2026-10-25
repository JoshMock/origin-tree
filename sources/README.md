# Sources

One descriptor per source dataset: where the data comes from, how to acquire it,
what it means, how to normalise it, and how it joins to everything else.

Path shape: `sources/<country>/<kind>/<source>.yaml` — for example
`sources/us/newspapers/chronicling-america.yaml`.

Two rules:

- A descriptor never vendors the data. It points at the data and records the
  licence, so the dataset stays where its licence lives.
- Nothing reaches the canonical tables except through a descriptor.