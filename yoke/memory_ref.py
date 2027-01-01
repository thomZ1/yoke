"""Canonical user-facing IDs. A bare number is manual unless explicitly under personal."""

import re
from typing import NamedTuple


class Ref(NamedTuple):
    kind: str
    number: int

    @property
    def wire(self):
        return str(self) if self.kind else self.number

    @property
    def label(self):
        return {"": "手工经验", "A": "项目自动经验", "G": "个人偏好", "T": "待办任务"}[self.kind]

    def store(self, project):
        if not self.kind:
            return project.experience
        if self.kind == "G":
            return project.learning.shared
        return project.learning.exp

    def __str__(self):
        return f"{self.kind}{self.number}"


def parse(text: str, *, personal=False) -> Ref:
    match = re.fullmatch(r"#?([AaGgTt]?)([1-9][0-9]{0,18})", text)
    if not match or int(match[2]) >= 2**63:
        raise ValueError("记忆编号应为正整数、A1、G1 或 T1，可带 #")
    kind = match[1].upper()
    if personal:
        if kind and kind != "G":
            raise ValueError("个人偏好只接受 G 编号")
        kind = "G"
    return Ref(kind, int(match[2]))


def numbers(refs, kind):
    return tuple(ref.number for ref in refs if ref.kind == kind)


# One vocabulary for slash completion, help and both management entry points.
OPERATIONS = {
    "show": "ID",
    "preview": "ID…",
    "forget": "ID…",
    "preview-source": "ID S编号",
    "forget-source": "ID S编号",
}
USAGE = "/memory " + " · ".join(f"{op} {args}" for op, args in OPERATIONS.items())
