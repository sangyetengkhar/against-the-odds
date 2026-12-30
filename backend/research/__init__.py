"""Offline experiments with forecast models. Never part of the running application.

- app/ never imports this package, and production does not install its libraries (the dependency group
  `research`). Nothing here runs at startup, in a deployment or, with real data, in CI.
- The rules of every evaluation are in protocol.py and explained in docs/prediction-evaluation.md.
- dataset.py is the only module that opens the database, always read-only.
"""
