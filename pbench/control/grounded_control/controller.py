"""Optional composite skills over a shared core controller."""
from __future__ import annotations


from . import interaction as _interaction
from . import movement as _movement
from . import placement as _placement
from . import portal as _portal
from . import entity_queries as _entity_queries

class GroundedController:
    """Explicit composite skills over one shared GameController.

    Core operations delegate to the wrapped controller, preserving its input
    state and overrides. Composite calls bind to this object, so helper calls
    and overrides on the extension remain local to it.
    """

    def __init__(self, controller, *, config=None):
        self.controller = controller
        self.config = config or controller.config

    def __getattr__(self, name):
        return getattr(self.controller, name)

    get_entity_classname = _entity_queries.get_entity_classname
    get_world_bbox_corners = _entity_queries.get_world_bbox_corners
    get_portal_color = _portal.get_portal_color
    get_portal_transform = _portal.get_portal_transform
    is_portal_traversable = _portal.is_portal_traversable
    probe_portal_touch = _portal.probe_portal_touch
    probe_portal_touch_at = _portal.probe_portal_touch_at
    probe_portal_traversable_at = _portal.probe_portal_traversable_at
    scan_portals = _portal.scan_portals
    fire_portal_at = _portal.fire_portal_at
    traverse_portal = _portal.traverse_portal
    _traverse_portal_entry = _portal._traverse_portal_entry
    _unit_vector = staticmethod(_portal._unit_vector)
    _floor_portal_approach_point = staticmethod(_portal._floor_portal_approach_point)
    step_on_floor_button = _interaction.step_on_floor_button
    step_on_faith_plate = _interaction.step_on_faith_plate
    approach_and_press_button = _interaction.approach_and_press_button
    approach_and_pick_up = _interaction.approach_and_pick_up
    pickup_cube = _interaction.pickup_cube
    pickup_turret = _interaction.pickup_turret
    drop_turret_from_height = _interaction.drop_turret_from_height
    place_cube_on_button = _placement.place_cube_on_button
    climb_stairs = _movement.climb_stairs
    traverse_door = _movement.traverse_door
    enter_funnel = _movement.enter_funnel
    _hold_movement_key = _movement._hold_movement_key
