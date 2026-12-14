#!/usr/bin/env python3
"""Thin wrapper; real implementation: yantrikdb_muse.maintenance
(console entry point: yantrikdb-muse-maintenance)."""
from yantrikdb_muse.maintenance import main

if __name__ == "__main__":
    raise SystemExit(main())
