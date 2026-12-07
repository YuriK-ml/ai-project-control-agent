from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional, Union


@dataclass
class ScheduleItem:
    id: str
    code: Optional[str]
    name: Optional[str]
    type: str
    parent_id: Optional[str]
    level: int
    start: Optional[datetime]
    finish: Optional[datetime]
    progress: Optional[Union[int, float]]
    status: Optional[str]
    predecessors: Optional[str]
    successors: Optional[str]
    target_start: Optional[datetime] = None
    target_finish: Optional[datetime] = None
    is_external: bool = False
    source_version_id: Optional[str] = None
    external_item_id: Optional[str] = None


class DependencyType(str, Enum):
    FINISH_TO_START = "fs"
    START_TO_START = "ss"
    FINISH_TO_FINISH = "ff"
    START_TO_FINISH = "sf"


@dataclass(frozen=True)
class ScheduleDependency:
    """The first item precedes the second when direction is confirmed."""

    first_item_id: str
    second_item_id: str
    type: DependencyType
    lag: Optional[Union[int, float]]
    version_id: Optional[str] = None
    direction_confirmed: bool = False
    first_schedule_id: Optional[str] = None
    second_schedule_id: Optional[str] = None

    def __post_init__(self):
        # Legacy six-argument construction denotes an internal dependency.
        # version_id remains the exporting schedule's compatibility identifier.
        for field_name in ("first_schedule_id", "second_schedule_id"):
            value = getattr(self, field_name)
            value = self.version_id if value is None else value
            if not isinstance(value, str) or not value.strip():
                raise ValueError("Dependency endpoints require real schedule identifiers")
            object.__setattr__(self, field_name, value)
        if any(not isinstance(value, str) or not value.strip() for value in (self.first_item_id, self.second_item_id)):
            raise ValueError("Dependency endpoints require real item identifiers")
        if self.version_id is None:
            object.__setattr__(self, "version_id", self.first_schedule_id)
        elif not isinstance(self.version_id, str) or not self.version_id.strip():
            raise ValueError("Invalid dependency compatibility identifier")


def dependency_key(dependency):
    endpoints = ((dependency.first_schedule_id, dependency.first_item_id),
                 (dependency.second_schedule_id, dependency.second_item_id))
    if not dependency.direction_confirmed:
        endpoints = tuple(sorted(endpoints))
    return (*endpoints, dependency.type, dependency.lag, dependency.direction_confirmed)


@dataclass
class ProjectSchedule:
    version_id: str
    name: str
    items: list[ScheduleItem]
    dependencies: list[ScheduleDependency]
    source_system: str = "planr"
    metadata: dict = field(default_factory=dict)
    # Only directly referenced own items of unselected schedules, not full WBS graphs.
    related_schedules: dict[str, "ProjectSchedule"] = field(default_factory=dict, repr=False)

    @property
    def own_items(self) -> list[ScheduleItem]:
        return [item for item in self.items if not item.is_external]
