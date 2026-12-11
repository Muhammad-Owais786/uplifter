from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from ..domain.errors import RuleError


@dataclass
class Rule:
    id: str
    description: str
    applies_to: list[str]
    file_glob: str
    pattern: str
    replacement: str | None
    required_packages: list[str]
    blocking: bool


@dataclass
class RuleResult:
    changed_files: list[str] = field(default_factory=list)
    required_packages: set[str] = field(default_factory=set)
    blockers: list[dict[str, str]] = field(default_factory=list)
    applied_rules: list[str] = field(default_factory=list)


class RuleEngine:
    def __init__(self, rules_path: Path) -> None:
        self.rules_path = rules_path
        self.rules = self._load_rules()

    def apply(self, root: Path, *, app_models: list[str]) -> RuleResult:
        result = RuleResult()
        for rule in self.rules:
            if not set(rule.applies_to).intersection(app_models):
                continue
            try:
                pattern = re.compile(rule.pattern, re.MULTILINE)
            except re.error as exc:
                raise RuleError(f"Invalid regex in rule {rule.id}") from exc
            matched = False
            for path in sorted(root.rglob(rule.file_glob)):
                if _is_ignored(path, root):
                    continue
                original = path.read_text(encoding="utf-8-sig", errors="replace")
                if not pattern.search(original):
                    continue
                matched = True
                if rule.blocking:
                    result.blockers.append(
                        {
                            "code": rule.id,
                            "message": rule.description,
                            "path": path.relative_to(root).as_posix(),
                        }
                    )
                    continue
                if rule.replacement is None:
                    continue
                updated = pattern.sub(rule.replacement, original)
                if updated != original:
                    path.write_text(updated, encoding="utf-8", newline="")
                    if path.relative_to(root).as_posix() not in result.changed_files:
                        result.changed_files.append(path.relative_to(root).as_posix())
                    result.applied_rules.append(rule.id)
            if matched:
                result.required_packages.update(rule.required_packages)
        return result

    def _load_rules(self) -> list[Rule]:
        try:
            payload = json.loads(self.rules_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuleError(f"Unable to load ruleset: {self.rules_path}") from exc
        rules: list[Rule] = []
        for item in payload.get("rules", []):
            rules.append(
                Rule(
                    id=item["id"],
                    description=item["description"],
                    applies_to=item["applies_to"],
                    file_glob=item["file_glob"],
                    pattern=item["pattern"],
                    replacement=item.get("replacement"),
                    required_packages=item.get("required_packages", []),
                    blocking=item.get("blocking", False),
                )
            )
        if not rules:
            raise RuleError("Ruleset is empty")
        return rules


def _is_ignored(path: Path, root: Path) -> bool:
    return any(
        part in {".git", "bin", "obj", "packages", ".vs", "node_modules"}
        for part in path.relative_to(root).parts[:-1]
    )
