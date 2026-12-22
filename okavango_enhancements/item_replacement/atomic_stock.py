from contextlib import contextmanager

import frappe

from frappe import _
from pymysql.err import OperationalError


# OKAVANGO_ATOMIC_CONCURRENCY_V1

@contextmanager
def posting_transaction():

    point = "replacement_" + frappe.generate_hash(
        length=12
    )

    frappe.db.savepoint(point)

    try:

        yield

    except Exception as exc:

        # MariaDB snapshot conflict. The transaction
        # may already have been invalidated.
        if (
            isinstance(exc, OperationalError)
            and exc.args
            and exc.args[0] == 1020
        ):
            frappe.db.rollback()

            frappe.throw(
                _("Replacement changed during processing. "
                  "Reload the form and check its current "
                  "status before trying again.")
            )

        # Ordinary validation errors retain normal
        # savepoint rollback behaviour.
        try:
            frappe.db.rollback(save_point=point)

        except OperationalError as rollback_error:

            if (
                not rollback_error.args
                or rollback_error.args[0] != 1305
            ):
                raise rollback_error from exc

            # The savepoint no longer exists.
            # Abort the entire transaction rather than
            # masking the original application error.
            frappe.db.rollback()

        raise

    # Never commit or automatically retry here.
    # The calling ERPNext transaction owns the commit.
