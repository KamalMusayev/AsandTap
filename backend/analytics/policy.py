"""Role -> table/column authorisation for SQL analytics (same access philosophy as document retrieval).

Roles per department mirror the manifest used by the PDFs. The role itself comes from a trusted
service boundary; in this demo it is NOT an authenticated identity (see backend/api/identity.py)."""
from __future__ import annotations

DEPT_ROLES: dict[str, frozenset[str]] = {
    "production": frozenset("admin manager production quality maintenance".split()),
    "maintenance": frozenset("admin manager maintenance".split()),
    "quality": frozenset("admin manager quality".split()),
    "shift": frozenset("admin manager production maintenance".split()),
    "warehouse": frozenset("admin manager warehouse production".split()),
    "sales": frozenset("admin manager sales".split()),
    "safety": frozenset("admin manager hse maintenance".split()),
    "management": frozenset("admin manager".split()),
}

# table -> department owning it
TABLE_DEPT = {
    "production_daily": "production", "downtime_events": "production", "maintenance_work_orders": "maintenance",
    "quality_samples": "quality", "shift_handover": "shift", "inventory_movements": "warehouse",
    "sales_dispatch": "sales", "safety_observations": "safety", "management_daily": "management",
    "business_case_notes": "management",
}
# columns of downtime_events that come from the maintenance record, not the production log
COLUMN_DEPT = {("downtime_events", c): "maintenance" for c in (
    "work_order_id", "equipment_id", "failure_class", "root_cause", "corrective_action", "spare_part",
    "symptom", "preventive_action", "cause_status")}

KNOWN_ROLES = frozenset().union(*DEPT_ROLES.values())


def dept_of(table: str, column: str | None = None) -> str | None:
    return COLUMN_DEPT.get((table, column)) or TABLE_DEPT.get(table)


def can_read(role: str, table: str, column: str | None = None) -> bool:
    d = dept_of(table, column)
    return d is not None and role in DEPT_ROLES[d]


def missing_access(role: str, columns: set[tuple[str, str]]) -> list[str]:
    """Departments the role lacks for the requested (table, column) pairs."""
    return sorted({dept_of(t, c) for t, c in columns if not can_read(role, t, c)})
