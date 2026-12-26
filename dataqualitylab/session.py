"""Versioned, best-effort recovery of local workspace state."""

import json
from dataclasses import asdict, dataclass

from .filters import OPERATORS, Condition, Filter


@dataclass(frozen=True)
class Session:
    dataset: str | None = None
    view: str = ""
    offset: int = 0
    spec: Filter | None = None
    column: str = ""
    draft: str | None = None

    def serialize(self):
        return json.dumps({"version": 1, **asdict(self)}, ensure_ascii=False)

    @classmethod
    def parse(cls, raw):
        if not raw:
            return cls()
        try:
            data = json.loads(raw)
            if not isinstance(data, dict) or data.get("version") != 1:
                return cls()

            def string(key):
                value = data.get(key)
                return value if isinstance(value, str) else None

            offset = data.get("offset")
            spec = None
            decoded = data.get("spec")
            if isinstance(decoded, dict):
                columns = decoded.get("columns")
                conditions = decoded.get("conditions")
                match = decoded.get("match_all")
                if (
                    isinstance(columns, list)
                    and columns
                    and all(isinstance(c, str) for c in columns)
                    and isinstance(conditions, list)
                    and isinstance(match, bool)
                    and all(
                        isinstance(item, dict)
                        and item.keys() == {"column", "operator", "value"}
                        and all(isinstance(v, str) for v in item.values())
                        and item["operator"] in OPERATORS
                        for item in conditions
                    )
                ):
                    spec = Filter(
                        tuple(columns), tuple(Condition(**item) for item in conditions), match
                    )
            return cls(
                string("dataset"),
                string("view") or "",
                offset if type(offset) is int and 0 <= offset < 2**63 else 0,
                spec,
                string("column") or "",
                string("draft"),
            )
        except (ValueError, TypeError):
            return cls()
