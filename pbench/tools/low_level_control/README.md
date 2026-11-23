# Low-level control panel

Start Portal 2 with `-netconport 2000`, load a map, then start the panel:

On Windows, run the server in a normal PowerShell session on the same interactive
desktop as the game. An agent sandbox can access localhost netconsole while
still being unable to enumerate, focus or capture desktop windows. The server
checks desktop visibility at startup and rejects that isolated environment.

```powershell
python -m pbench.tools.low_level_control --port 8767 --netconport 2000
```

Open http://127.0.0.1:8767/. Generate creates a short random JSON action;
the JSON remains editable. Execute validates it and calls the actual
`TimedInputExecutor`. It focuses Portal, resumes it, releases inputs on exit,
pauses, captures a frame and attempts to return focus to the browser. Stop
cancels an active sequence. Refreshing the page restores the last submitted
action and result. Generation alone never connects to the game.

Portal shots are optional. Generated sequences hold W across the first two
segments, apply a mouse delta at the second boundary and end with a wait.
This makes cross-segment holding and relative view changes easy to inspect.
Results and screenshots are saved under `data/run_data/low_level_control/<run_id>/`
in the invocation directory. Use `--output-dir` to select another directory.

This is a free-play manual input test, not a benchmark run. It does not load or
reset maps, install VScript, evaluate completion or initialize high-level skills.
If the active map emits death/map-ready events, those interrupt execution.
Change `--window-title` when using a game window title other than
`PORTAL 2 - Direct3D 9`. Timing retains the controller's wall-clock semantics.
