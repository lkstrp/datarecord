# SPDX-FileCopyrightText: datarecord contributors
#
# SPDX-License-Identifier: MIT

"""Piecewise-linear values as breakpoint rows.

Notes
-----
- [wide and long rows](https://energy-models.github.io/datarecord/reference/data-model/#wide-and-long-rows)
"""

import pandas as pd

from datarecord.mutable import WorkingRecord
from datarecord.protocols import Flags
from datarecord.store.store import Revision
from tests.fixtures import (
    HandBuilt,
    empty_child,
    empty_root,
    relation,
    schema,
    write_attribute,
    write_component,
)

PROCESS = "Process"


def _curve(revision, attribute: str) -> list[tuple[float, float]]:
    """`(breakpoint, value)` pairs, in curve order - a sort on `breakpoint`."""
    df = relation(revision, attribute).order("breakpoint").df()
    return list(zip(df["breakpoint"], df["value"], strict=True))


def _flags(revision, attribute: str) -> Flags:
    flags = revision.record.flags()
    if attribute not in flags:
        raise AssertionError(f"{attribute} not in the owner map")
    return flags[attribute]


def _root_with_curve(store) -> HandBuilt:
    """A root whose `steel_dri` has a three-point `marginal_cost`."""
    layer = empty_root(store, schema())
    write_component(layer, PROCESS, [{"entity": "steel_dri"}])
    rows = [
        {"ctype": PROCESS, "entity": "steel_dri", "breakpoint": x, "value": v}
        for x, v in ((0.0, 20.0), (50.0, 35.0), (80.0, 60.0))
    ]
    write_attribute(layer, "marginal_cost", rows)
    return layer


def test_a_child_curve_replaces_the_parents_value_whole(store):
    """`breakpoint` is not in `owner_map_index`: one layer owns every breakpoint of a map row.

    So a child's curve replaces a parent's curve entirely - never a mix of the
    two.
    """
    root = _root_with_curve(store).commit()
    root.materialise()

    child_layer = empty_child(root)
    write_attribute(
        child_layer,
        "marginal_cost",
        [
            {
                "ctype": PROCESS,
                "entity": "steel_dri",
                "breakpoint": x,
                "value": v,
            }
            for x, v in ((0.0, 25.0), (90.0, 70.0))
        ],
    )
    child = child_layer.commit()

    assert _curve(child, "marginal_cost") == [(0.0, 25.0), (90.0, 70.0)], (
        "the child's breakpoints only"
    )
    assert _flags(child, "marginal_cost").breakpoints


def test_breakpoints_distinguishes_curve_from_scalar(store):
    """The owner map says which map rows are curves, without opening the file.

    Notes
    -----
    - [the owner map](https://energy-models.github.io/datarecord/reference/resolution/#the-owner-map)
    """
    layer = _root_with_curve(store)
    write_attribute(
        layer,
        "p_nom",
        [{"ctype": PROCESS, "entity": "steel_dri", "value": 100.0}],
    )
    revision = layer.commit()

    curve = _flags(revision, "marginal_cost")
    scalar = _flags(revision, "p_nom")
    # A curve and a scalar are shaped alike - both rows name the entity and
    # leave every other dim NULL - and `breakpoints` is what separates them,
    # without opening the file.
    assert curve.broadcast == scalar.broadcast
    assert curve.varies == scalar.varies
    assert "snapshot" in curve.broadcast
    assert curve.varies == {"entity"}, "only the entity is named"
    assert curve.breakpoints
    assert not scalar.breakpoints
    assert _curve(revision, "marginal_cost") == [
        (0.0, 20.0),
        (50.0, 35.0),
        (80.0, 60.0),
    ], "a curve is N rows of one coordinate, ordered by sorting on `breakpoint`"


def _staged_curve(store, *edits) -> Revision:
    """The curve of `g`'s `marginal_cost` after staging `edits` and committing.

    Each edit is a `(value, labels)` pair passed to `set`.
    """
    revision = empty_root(store, schema()).commit()
    with revision.record as base, WorkingRecord(base) as staged:
        staged.add("entity", ["g"], ctype="Generator")
        for value, labels in edits:
            staged.set("marginal_cost", value, **labels)
        return revision.store.commit(staged)


def _curve_frame(points) -> pd.DataFrame:
    xs, vs = zip(*points, strict=True)
    return pd.DataFrame({"entity": "g", "breakpoint": list(xs), "value": list(vs)})


def test_set_stages_a_curve_one_row_per_breakpoint(store):
    """A frame with `breakpoint` stages a curve on an attribute declaring `breakpoints`.

    Notes
    -----
    - [wide and long rows](https://energy-models.github.io/datarecord/reference/data-model/#wide-and-long-rows)
    """
    points = [(0.0, 0.0), (0.5, 35.0), (1.0, 100.0)]
    revision = _staged_curve(store, (_curve_frame(points), {}))

    assert _curve(revision, "marginal_cost") == points
    assert _flags(revision, "marginal_cost").breakpoints


def test_a_later_curve_replaces_a_staged_curve_whole(store):
    """One `set` owns a coordinate's whole curve: the breakpoints never mix."""
    revision = _staged_curve(
        store,
        (_curve_frame([(0.0, 0.0), (0.5, 35.0), (1.0, 100.0)]), {}),
        (_curve_frame([(0.0, 10.0), (0.8, 90.0)]), {}),
    )

    assert _curve(revision, "marginal_cost") == [(0.0, 10.0), (0.8, 90.0)]


def test_a_later_scalar_replaces_a_staged_curve(store):
    """A scalar `set` at the curve's coordinate leaves no breakpoint behind."""
    revision = _staged_curve(
        store,
        (_curve_frame([(0.0, 0.0), (0.5, 35.0), (1.0, 100.0)]), {}),
        (42.0, {"entity": "g"}),
    )

    df = relation(revision, "marginal_cost").df()
    assert df["value"].tolist() == [42.0]
    assert df["breakpoint"].isna().all()
    assert not _flags(revision, "marginal_cost").breakpoints
