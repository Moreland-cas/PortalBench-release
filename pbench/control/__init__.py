"""Game control, perception and the benchmark action API."""

from .controller import GameController
from .common.geometry import Point2, Point3
from .common.execution_context import ExecutionContext, ExecutionStopped
from .common.types import (
    ControlConfig, ControlResult, EntityRef, InstanceRef, InstanceProjectionResult,
    InstanceVisibilityMode, PlayerPose, ProjectedInstance,
)
from .perception.protocol import (
    DEFAULT_INSTANCE_CLASSNAMES, SUPPORTED_INSTANCE_CLASSNAMES,
    extract_instance_bbox_batch, select_instance_bbox_classnames,
)
from .actions import (
    Action, ActionSpec, ActionArgumentSpec, ActionDispatch, ActionExecutor,
    EGOCENTRIC_ACTION_NAMES, EGOCENTRIC_ACTION_SPECS, MAX_ROUND_SECONDS,
    ResolvedAction, declared_round_seconds, dispatch_egocentric, resolve_round,
)
from .timed_input import (
    InputSegment, InputSequence, InputSequenceResult, TimedInputExecutor,
)

__all__ = [
    "ExecutionContext", "ExecutionStopped",
    "GameController", "TimedInputExecutor", "ControlConfig", "ControlResult",
    "EntityRef", "InstanceRef", "InstanceProjectionResult", "InstanceVisibilityMode",
    "PlayerPose", "ProjectedInstance", "Point2", "Point3",
    "DEFAULT_INSTANCE_CLASSNAMES", "SUPPORTED_INSTANCE_CLASSNAMES",
    "extract_instance_bbox_batch", "select_instance_bbox_classnames",
    "Action", "ActionSpec", "ActionArgumentSpec", "ActionDispatch", "ActionExecutor",
    "EGOCENTRIC_ACTION_NAMES", "EGOCENTRIC_ACTION_SPECS", "MAX_ROUND_SECONDS",
    "ResolvedAction", "declared_round_seconds", "dispatch_egocentric", "resolve_round",
    "InputSegment", "InputSequence", "InputSequenceResult",
]
