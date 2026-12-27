#
# What the route modules share: canonical configs, version refs, and shape errors as 422.
#

from __future__ import annotations

from typing import Annotated

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import Field, ValidationError

from .. import store

# A version number as stored (SQLite INTEGER); larger values would overflow the query.
MAX_VERSION = 2**31
VersionNumber = Annotated[int, Field(ge=1, le=MAX_VERSION)]


def shape_error(e: ValidationError) -> HTTPException:
    return HTTPException(status_code=422, detail=jsonable_encoder(e.errors(include_url=False)))


def canonical_or_422(config: dict) -> dict:
    try:
        return store.canonical(config)
    except ValidationError as e:
        raise shape_error(e) from None


def version_ref(ref: str) -> str | int:
    """ "draft" or a version number (ASCII digits, in range). 422 otherwise.

    str.isdigit() is True for '²', which int() refuses, so check isascii() too.
    """
    if ref == "draft":
        return ref
    if ref.isascii() and ref.isdigit() and len(ref) <= 10 and 1 <= int(ref) <= MAX_VERSION:
        return int(ref)
    raise HTTPException(status_code=422, detail=f"'{ref[:20]}' is not a version number or 'draft'")
