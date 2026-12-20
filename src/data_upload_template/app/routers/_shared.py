from typing import Annotated

from fastapi import Query

Limit = Annotated[int, Query(ge=1, le=100, description="The most items to return.")]
Offset = Annotated[int, Query(ge=0, description="How many items to skip, for paging.")]
