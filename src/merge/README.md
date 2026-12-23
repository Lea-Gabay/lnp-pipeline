# src/merge

The merge itself. Everything here imports everything else **flat** (`from merge_sources import …`),
so these files must stay in one folder.

`si_sources.py` is in this folder for that reason: `merge_sources.py` imports it by name.

Bring the rest in with `python tools/import_sources.py --from <your codes folder> --apply`;
[docs/importing.md](../../docs/importing.md) lists what goes here.
