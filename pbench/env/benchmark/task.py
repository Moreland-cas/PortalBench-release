"""Shared task specification; message organization is a harness choice."""

ENV_PROTOCOL_VERSION = 109

DEFAULT_GOAL = "Open the exit and complete the current chamber."


GAME_INTRODUCTION = """You control a player in Portal 2 through PortalBench, using portals and chamber devices to solve physics puzzles."""


GAME_MOTION_REFERENCE = """# Spatial and motion reference

These are approximate planning references, not guaranteed reachability or motion outcomes. Collisions, posture, surface geometry, portals and external forces can change the result. Use current observations and available instantaneous speed to check your estimates.

## Scale and eye-height conventions

- Lengths use Source units (unit), time uses seconds (s). A standard Puzzle Maker grid block is 128 unit on each side. Black walls and floors often have clear square tile/panel divisions that help recognize this building grid; decorative seams can subdivide a block, so not every visible tile is 128 unit. Call this a grid block, distinct from a carryable cube. A one-block-high platform is 128 unit above its supporting floor; two blocks are 256 unit. Ordinary stair treads need not be one block high.
- The observation viewpoint and reported camera position are at your eyes, not your feet. Above the surface supporting your feet, eye height is about 64 unit while fully standing and 28 unit while fully crouched; the offset varies during posture transitions. For a surface at world height F, standing eye height is F+64. Estimate feet height as eye height minus the current posture offset. These offsets are not the full collision-hull height.
- To assess a platform top at height H, compare H with estimated feet height. Standing eye height H+64 puts your feet at approximately H; getting onto the platform also requires the right horizontal position and clearance. Edge collisions and step-up behavior affect the outcome. Use height above the relevant floor, not an assumed world floor of zero.

## Normal movement and jumping

- On ordinary flat ground without gel or external forces, standing speed reaches 175 unit/s after roughly 0.1-0.2 s from rest. From that speed, releasing movement without reverse input takes about 0.4 s and 29 unit (roughly a quarter grid block) to stop. Release early for precision. Crouching reduces walking speed to roughly a third of standing speed, implying about three times the travel time.
- A normal standing jump raises your eyes about 43 unit above their starting height: over a floor at F, from F+64 to about F+107. Returning to the same floor takes about 0.76 s of flight. Gravity is approximately 600 unit/s^2 along -Z during free flight. Jumping normally preserves existing horizontal speed; airborne WASD input can make limited changes to horizontal velocity and direction, with effectiveness depending on speed and other forces.

## Gel movement

- Propulsion Gel: on a continuous flat runway, standing speed can reach about 800 unit/s. A measured start from rest needed about 1.25 s and 600 unit (roughly five grid blocks) to reach that speed. Initial acceleration is not uniform; short runways may not reach top speed. Ordinary-ground stopping estimates do not apply on gel.
- Repulsion Gel: measured low-speed standing bounces on a horizontal coated floor at F reached eye heights around F+272 on the first bounce and F+325 on subsequent bounces, starting from F+64. These correspond to feet heights around F+208 and F+261. A two-block platform at F+256 has standing eye height F+320; the later bounce has little vertical margin, so horizontal placement and airborne correction matter. These are typical measured examples, not fixed bounce heights: incoming velocity, fall height, surface orientation and jump input can change the rebound. Falling from higher can produce a higher bounce; hold crouch on contact to suppress bouncing."""


GAME_ELEMENTS = """# Game mechanics

Entries use observation semantic_class names and describe typical appearance and behavior. Chambers contain only a subset; infer actual connections from observations. Device effects may be momentary, timed, sustained, or latched. Removing an input may undo its effect; several inputs may need to remain satisfied simultaneously.

## Portals

- A portal is a blue or orange ellipsoid on a portal-compatible surface: an original white surface or one coated with Conversion Gel. At most one portal of each color exists; shooting the same color relocates it. A linked pair provides a passage in either direction for you and carryable objects, and a view through to the other side.
- Portals preserve speed relative to their orientations: falling fast into a floor portal launches you from its partner; objects behave likewise. Lasers, gel, Hard Light Bridges, and Excursion Funnels also pass through linked portals. Relocating either portal reroutes these flows and may remove support or a passage you were using.
- active_blue_portal / active_orange_portal: confirmed present and linked in the latest portal sample. Merely placing both colors does not guarantee a working pair.
- inactive_blue_portal / inactive_orange_portal: confirmed present but unlinked. They cannot be traversed or seen through; placing or restoring the other color can link them. Losing one portal does not imply its partner disappeared.
- uncertain_portal: an annotation when color, presence, or connectivity is unconfirmed. It does not confirm a usable passage or prove the portal is absent. Confirmed absent portals are omitted from object annotations; absence from a visible object list alone can also mean the portal is out of view or occluded.
- Portal labels reflect recent samples; a change during observation preparation or action execution can make them stale. Check current images and feedback when a portal or its supporting surface changes.
- shootable_plane: a portal-compatible white surface, including surfaces coated with Conversion Gel.

## Objects, buttons, and droppers

- weighted_cube: a light-blue cube or pink Companion Cube with the same behavior. Pick it up, carry it, drop it, stand on it, block turret fire with it, or use it to hold a compatible floor button. Fizzlers and Deadly Goo destroy it.
- sphere_cube: a ball that activates sphere buttons and ordinary floor buttons, but not cube buttons. It can roll away after placement.
- reflection_cube: behaves like weighted_cube and redirects a laser only when the beam strikes the cube itself. The outgoing direction depends on its orientation. Adjust your view and position while carrying it; after placing it, verify that the reflected beam remains aligned.
- franken_cube: a cube fused with a non-attacking turret that moves it back and forth; otherwise behaves like a weighted cube.
- floor_button: a flat red button held active by suitable weight: you, a cube, or a sphere. Removing the weight releases it. cube_button and sphere_button variants accept only the matching object. Connected devices may activate or deactivate while it is pressed.
- pedestal_button: a waist-high pedestal with a red button. Pressing it triggers a connected mechanism, often a dropper or timed device.
- cube_dropper: releases a cube when triggered. Triggering it again may replace the previous cube.

## Lasers

- laser_emitter: a wall- or ceiling-mounted source of a continuous red beam. The beam powers catchers and relays, passes through portals, and can kill turrets. Ordinary cubes block it; reflection cubes redirect it. The beam has no separate semantic_class; laser_field is a different hazard.
- laser_catcher: a wall-mounted receiver whose sensor glows when struck by a laser; it typically powers connected devices.
- laser_relay: activates while a laser passes through its sensor and typically controls connected devices. It does not itself redirect the beam.

## Gels

- gel_dropper: a fixture dispensing gel that coats surfaces and objects. Its semantic_class does not identify the gel type. Droplets and coatings have no separate semantic_class; identify them visually. Gel can pass through portals and be carried by Excursion Funnels.
- Repulsion Gel (Bounce Gel), blue: bounces you higher and causes repeated bounces on landing; hold crouch on landing to absorb the bounce. Coated cubes and turrets bounce too.
- Propulsion Gel (Speed Gel), orange: builds speed as you move along it.
- Conversion Gel, white: makes coated surfaces portal-compatible.
- Cleansing Gel, transparent: washes other gels off surfaces and objects.

## Transport and geometry

- test_chamber_door: a round door marked with a running-person pictogram. pre_entrance_door is the airlock after the elevator; pass it first, then pass entrance_door to enter the chamber. Finish by passing through exit_door. Observe again after each door crossing. Crossing pre_entrance_door can cause an abrupt change in position and orientation; this is normal. Within one life, pose otherwise evolves continuously except when traversing a portal or undergoing another teleportation mechanic.
- faith_plate: an Aerial Faith Plate, a long, narrow black launcher. It launches you, cubes, or gel along a fixed direction.
- bridge_emitter: projects a blue translucent Hard Light Bridge when active.
- light_bridge: supports you and objects and can shield you from turret fire and lasers. It extends through linked portals.
- beam_emitter: a black disc emitting an Excursion Funnel. Some can be switched on/off; others reverse direction and color.
- tractor_beam: an Excursion Funnel carrying you, cubes, turrets, or gel along its axis. Blue pushes away from its emitter; orange pulls toward it. It passes through portals. Walk sideways out of the funnel to leave it.
- moving_platform: travels along a fixed path and carries whatever stands on it; time crossings to its position.
- flip_panel: a rotating panel, typically with one portal-compatible face and one incompatible black face, controlled by other devices.
- stair: walkable geometry connecting floor levels; you can climb it while carrying a cube.
- glass_panel: a rotating glass panel that blocks you, objects, and portal shots; activation can open a passage.
- dynamic_prop / brush: generic categories for props or geometry without a specific gameplay class; infer their role from observations. player identifies your entity.

## Hazards and barriers

- laser_field: a shimmering red barrier that kills you on contact. Cubes can pass through it.
- fizzler: an Emancipation Grill, a translucent blue field. Crossing it clears both portals and destroys carried puzzle objects. It blocks portal shots aimed at surfaces behind it.
- turret: a white ovoid on three legs with a red eye. It fires at you in its line of sight; approaching from behind avoids its fire. Disable it by toppling it, crushing it with a cube, throwing it, or directing a laser onto it.
- barrier: a shared category for glass and metal grating; distinguish them visually. Glass blocks you, objects, and portal shots, but may transmit lasers. Grating blocks you and cubes, but can transmit portal shots, lasers, and gel. Neither accepts portals. Use openings and verify interactions."""
