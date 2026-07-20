"""DejaView memory layer.

The only package that talks SQL. Owns connection management, the shared
SERIALIZABLE (SQLSTATE 40001) retry helper, DDL/migrations, and the repository-pattern
store modules for every table in ``dejaview.schema.sql`` (PLAN.md §3, §5).

Both Lambdas (``api/`` and ``agent/``) import this package rather than touching
``psycopg`` directly.
"""

from __future__ import annotations

__all__ = ["__version__"]

__version__ = "0.1.0"
