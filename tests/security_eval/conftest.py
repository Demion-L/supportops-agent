"""PostgreSQL fixtures for the INTEGRATED SEC-004 suites (re-exported from the integration harness).

Importing the fixtures does not make non-PG tests depend on a database: ``pool`` is requested only
by tests marked ``postgres``. Without PG those tests skip, unless ``HERMES_REQUIRE_PG=1`` (then the
absence is a hard failure: a skipped run is not a verification).
"""

from tests.integration.conftest import admin_dsn, database, make_pool, pg, pool  # noqa: F401
