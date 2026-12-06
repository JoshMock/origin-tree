"""Gate: every model is registered in TABLES and the table name follows the class."""

from __future__ import annotations

import re

from . import Failure


def check_tables_registered() -> None:
    """Every model is in TABLES, and every TABLES entry is a model.

    A model that exists but is not registered silently has no table, and the insert
    path iterates TABLES - so the rows vanish with no error. That is the failure this
    catches, and it happened once already.
    """
    from pydantic import BaseModel

    from genealogy import models

    declared = {
        name
        for name, obj in vars(models).items()
        if isinstance(obj, type) and issubclass(obj, BaseModel) and obj is not BaseModel
    }
    table_names = [name for name, _ in models.TABLES]

    unregistered = sorted(declared - {model.__name__ for _, model in models.TABLES})
    if unregistered:
        raise Failure(
            f"{', '.join(unregistered)}: model class declared in models.py but missing from TABLES "
            "- it would have no table and its rows would be dropped. Add it to TABLES."
        )
    if len(set(table_names)) != len(table_names):
        dupes = sorted({n for n in table_names if table_names.count(n) > 1})
        raise Failure(f"duplicate table names in TABLES: {', '.join(dupes)}")
    for name, model in models.TABLES:
        # The table name is the snake_case of the class name, so the mapping is never
        # a second thing to remember: PersonIdentifier -> person_identifier.
        expected = re.sub(r"(?<!^)(?=[A-Z])", "_", model.__name__).lower()
        if name != expected:
            raise Failure(
                f"TABLES entry {name!r} holds {model.__name__}, but the convention is "
                f"{expected!r}. Rename the entry so the table name follows the class name."
            )
