"""Parts the routers share: query parameters, and the organization tree they nest
organizations and their members into.

Routers import from here, never from each other.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from functools import cached_property
from typing import Annotated, cast

from fastapi import Query
from pydantic import computed_field

from ...db import Organization, OrganizationRead

Limit = Annotated[int, Query(ge=1, le=100, description="The most items to return.")]
Offset = Annotated[int, Query(ge=0, description="How many items to skip, for paging.")]
MaxDepth = Annotated[
    int | None, Query(ge=1, description="How many levels to go; all if omitted.")
]


class OrganizationTree(OrganizationRead):
    """An organization with the organizations below it, nested level by level.

    Every node describes its own subtree, so a frontend can, for example, show
    a count next to a collapsed branch without walking it. The counts cover only
    what was returned: with a ``max_depth``, deeper organizations are left out.

    Attributes:
        depth: How far below the requested organization it is; 0 for that one.
        children: The organizations directly below it, oldest first.
    """

    depth: int
    children: list[OrganizationTree] = []

    @computed_field
    @cached_property
    def child_count(self) -> int:
        """How many organizations are directly below it."""
        return len(self.children)

    @computed_field
    @cached_property
    def descendant_count(self) -> int:
        """How many organizations are below it, on all levels."""
        return sum(1 + child.descendant_count for child in self.children)

    @computed_field
    @cached_property
    def height(self) -> int:
        """How many levels lie below it; 0 if nothing does."""
        return max((1 + child.height for child in self.children), default=0)


def build_organization_tree[N: OrganizationTree](
    top: Organization,
    below: Sequence[Organization],
    make_node: Callable[[Organization, int], N],
) -> N:
    """Nests organizations into a tree of nodes.

    Args:
        top: The organization at the top of the tree.
        below: The organizations below it, parents before their children, as
            :meth:`OrganizationsDB.list_children` returns them.
        make_node: Builds a node without children from an organization and its
            depth below ``top``; children are added as they are found.

    Returns:
        The node of ``top``, with every other node below its parent.
    """
    root = make_node(top, 0)
    nodes: dict[uuid.UUID, N] = {top.id: root}
    for organization in below:
        parent = nodes[cast(uuid.UUID, organization.parent_id)]
        node = make_node(organization, parent.depth + 1)
        parent.children.append(node)
        nodes[organization.id] = node
    return root
