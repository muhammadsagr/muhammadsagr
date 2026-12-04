"""Org chart: roles, departments and reporting lines, loaded from org.yaml."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

DEFAULT_ORG_FILE = Path(__file__).with_name("org.yaml")
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")


@dataclass
class Role:
    id: str
    title: str
    title_ar: str
    department: str
    prompt: str
    reports_to: str | None = None
    effort: str = "medium"
    tools: list[str] = field(default_factory=list)


@dataclass
class Org:
    name: str
    name_ar: str
    mission: str
    departments: dict[str, dict]
    roles: dict[str, Role]

    @classmethod
    def load(cls, path: Path | str = DEFAULT_ORG_FILE) -> "Org":
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        company = data.get("company", {})
        roles = {
            rid: Role(
                id=rid,
                title=r["title"],
                title_ar=r.get("title_ar", r["title"]),
                department=r["department"],
                prompt=" ".join(str(r["prompt"]).split()),
                reports_to=r.get("reports_to"),
                effort=r.get("effort", "medium"),
                tools=list(r.get("tools") or []),
            )
            for rid, r in (data.get("roles") or {}).items()
        }
        org = cls(
            name=company.get("name", "AI Company"),
            name_ar=company.get("name_ar", company.get("name", "AI Company")),
            mission=" ".join(str(company.get("mission", "")).split()),
            departments=data.get("departments") or {},
            roles=roles,
        )
        org.validate()
        return org

    # -- structure -------------------------------------------------------
    def validate(self) -> None:
        roots = [r.id for r in self.roles.values() if not r.reports_to]
        if len(roots) != 1:
            raise ValueError(f"org needs exactly one top role, found {roots}")
        for r in self.roles.values():
            if r.reports_to and r.reports_to not in self.roles:
                raise ValueError(f"{r.id} reports to unknown role {r.reports_to}")
            if r.department not in self.departments:
                raise ValueError(f"{r.id} is in unknown department {r.department}")
            if r.effort not in EFFORT_LEVELS:
                raise ValueError(f"{r.id} has invalid effort {r.effort}")
            # cycle check: walk up the chain
            seen = {r.id}
            cur = r.reports_to
            while cur:
                if cur in seen:
                    raise ValueError(f"reporting cycle through {cur}")
                seen.add(cur)
                cur = self.roles[cur].reports_to

    @property
    def root(self) -> Role:
        return next(r for r in self.roles.values() if not r.reports_to)

    def direct_reports(self, role_id: str) -> list[Role]:
        return [r for r in self.roles.values() if r.reports_to == role_id]

    def chain_of_command(self, role_id: str) -> list[str]:
        chain, cur = [], self.roles[role_id].reports_to
        while cur:
            chain.append(cur)
            cur = self.roles[cur].reports_to
        return chain

    def department_name(self, dept: str, arabic: bool = True) -> str:
        d = self.departments.get(dept, {})
        return d.get("name_ar" if arabic else "name", dept)

    def render_tree(self, arabic: bool = True) -> str:
        lines: list[str] = []

        def walk(role: Role, prefix: str, last: bool, top: bool) -> None:
            label = f"{role.title_ar if arabic else role.title} [{role.id}]"
            if top:
                lines.append(label)
            else:
                lines.append(f"{prefix}{'└── ' if last else '├── '}{label}")
            kids = self.direct_reports(role.id)
            child_prefix = "" if top else prefix + ("    " if last else "│   ")
            for i, k in enumerate(kids):
                walk(k, child_prefix, i == len(kids) - 1, False)

        walk(self.root, "", True, True)
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "name_ar": self.name_ar,
            "mission": self.mission,
            "departments": self.departments,
            "roles": [
                {
                    "id": r.id, "title": r.title, "title_ar": r.title_ar,
                    "department": r.department, "reports_to": r.reports_to,
                    "effort": r.effort, "tools": r.tools,
                }
                for r in self.roles.values()
            ],
        }
