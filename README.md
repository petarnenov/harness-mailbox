# Harness mailbox

The dashboard is the built-in web interface for the `harness-mailbox` coordination workspace. It displays local project, Epic, issue and task snapshots at **http://localhost:17171**. It uses a Python standard-library backend, a buildless HTML/CSS/JavaScript frontend and an isolated Docker reader for managed mailboxes. It has no runtime package dependencies or Jira connection.

## Part of the mailbox workspace

The dashboard is a component of **harness-mailbox**, not a separately managed project. Do not add it to `projects.json` or create a project/session registration for it. The registry lists the projects whose work the mailbox coordinates; the dashboard displays their records.

In an existing mailbox workspace, keep the dashboard code under `dashboard/`:

```text
harness-mailbox/
├── README.md
├── projects.json
├── projects/
├── epics/
├── tasks/
├── sessions/
├── inbox/
├── outbox/
├── archive/
└── dashboard/          # this component's source checkout
    ├── server.py
    ├── static/
    ├── tests/
    ├── demo/
    ├── compose.yaml
    ├── Makefile
    ├── scripts/
    └── .env            # local configuration, ignored by Git
```

## Install and run team

From the root of a fresh checkout, run:

```sh
make setup
```

Open a new terminal and type `team` from any directory. To verify the installation, run `make doctor` from the checkout. You can also run it before setup to see what is missing.

| Platform | Where to run `make setup` and `make doctor` | Where to run `team` |
| --- | --- | --- |
| macOS | Terminal | A new terminal |
| Linux (apt or dnf) | Your shell | A new terminal |
| Windows | A WSL 2 Linux shell, in the checkout | PowerShell, Command Prompt, or the installing WSL distribution |

On Windows, clone the repository **inside the WSL distribution** (for example, under `~/src`). Keep Windows interoperability enabled. If you use Docker Desktop, enable WSL integration for that distribution. On a clean apt- or dnf-based WSL distribution, setup can install Docker Engine directly using systemd. Setup registers the Windows command for your user and binds it to the Linux account and distribution that ran setup.

For a standalone checkout, setup creates a private `mailbox-data/` directory with an empty project registry. It installs the launcher and missing runtime dependencies, including Python 3.8+ with curses and tmux, and builds the dashboard. Install and sign in to the harness CLIs you plan to use in the same environment as the mailbox. [Run a team](#run-a-team)

## System dependencies

On **macOS**, setup uses Homebrew to install missing prerequisites and starts Docker Desktop when needed. On **Linux** with apt or dnf, setup installs missing prerequisites and can install Docker Engine and the Compose plugin. On all three platforms, doctor checks the launcher, its shell PATH, the team runtime, Docker and whether the team menu can read the configured project registry. On Windows it also validates the PowerShell/Command Prompt launcher and its registered user PATH.

If Make is missing, run `sh scripts/install-system.sh` from the component directory. On macOS, make the Homebrew version available in the current shell before continuing.

```sh
export PATH="/opt/homebrew/opt/make/libexec/gnubin:/usr/local/opt/make/libexec/gnubin:$PATH"
```

Then run `make setup`.

System installation may request administrator authentication. Docker Desktop may require you to finish its first-run prompts; setup waits for readiness for up to 120 seconds and reports an actionable error if it cannot proceed. On Linux, an existing engine must be accessible to your account; setup does not change socket permissions or grant group access. The team menu uses local Python. Dashboard development tests and coverage run inside containers. `make doctor` only checks and never invokes the installer.

From an existing mailbox workspace, install the component if `dashboard/` is absent:

```sh
git clone https://github.com/petarnenov/harness-mailbox.git dashboard
cd dashboard
make setup
```

Open a new terminal after installation. Use `make doctor` to verify setup, `team` to open the menu, or `make up` to start the dashboard independently.

If the component is already present, run the same Make commands there. Setup detects the mailbox's `projects.json` in the checkout or its parent, creates `.env` only when absent, and installs a forwarding `Makefile` in the parent workspace if it has none. In a mailbox with this forwarding Makefile, the same Make targets work from the mailbox root. Existing `.env` and root `Makefile` files are preserved.

For a mailbox at another location, provide its absolute path:

```sh
MAILBOX_ROOT=/absolute/path/to/mailbox make setup
MAILBOX_ROOT=/absolute/path/to/mailbox make up
```

An explicitly supplied `MAILBOX_ROOT` overrides `.env` for that invocation. Setup saves the selected path when creating a new `.env`; it preserves any existing `.env`, so keep supplying an override or edit that file if you intend to change its saved location. Spaces, dollar signs and hashes in paths are supported; quote paths when setting environment variables.

In a dedicated data directory such as the standard `mailbox-data/`, the dashboard runs with the non-root numeric user and group of the directory owner. Start workers with that same host account. Their private directories (`0700`) and atomically replaced records (`0600`) are immediately readable by the dashboard. Keep credentials outside this data-only mount for its entire lifetime. A standalone installation can link `.env.local` to the external `../.env.local` file. Mailboxes containing the dashboard checkout, a Git checkout at the root, or a local `.env` or `.env.local` file retain the image's unprivileged reader (`65534:65534`), as do roots owned by user or group zero. In those layouts only files readable by that account are visible. These numeric permissions assume Docker maps the bind mount's UID and GID directly.

Open **http://localhost:17171**. The web service binds only to `127.0.0.1` and mounts the primary mailbox read-only. The managed mailbox reader mounts only the managed data directory read-only and has networking disabled. It communicates with the web service over a local Unix socket. Both containers run as unprivileged users with read-only root filesystems. This lets the primary mailbox retain its existing reader identity while the managed reader runs as the owner of the managed directory.

Run `make restart` after updating an existing dashboard to start the managed mailbox reader. Use **Mailbox** to switch between the primary mailbox configured by `MAILBOX_ROOT` and readable mailboxes in the managed directory used by `team`. The selection applies across dashboard tabs and is recorded in the page URL. **Explore demo** shows its own fixture. **Refresh data** also updates the list of available mailboxes. The dashboard reader needs permission to read each mailbox's registry and records. An existing mailbox outside the managed directory can be shown by setting it as the primary mailbox with `MAILBOX_ROOT`.

| Command | Purpose |
| --- | --- |
| `make` / `make help` | List commands |
| `make setup` | Install team, prepare the mailbox and build container dependencies |
| `make setup-mailbox` | Prepare an additional team mailbox selected by `MAILBOX_ROOT` |
| `make doctor` | Check team, PATH, runtime dependencies, Docker and mailbox configuration without changes |
| `make doctor-deps` | Check the Docker prerequisites without requiring mailbox configuration |
| `make up` / `make start` | Build current source, start, and wait for a healthy dashboard |
| `make down` / `make stop` | Stop the mailbox dashboard |
| `make restart` | Rebuild and recreate the dashboard, then wait for health |
| `make build` | Build the dashboard image |
| `make status` | Show container status |
| `make logs` | Follow logs; Ctrl-C detaches |
| `make health` | Check the running dashboard's HTTP health endpoint; a failed check prints `Dashboard health check failed.` |
| `make demo` | Start with synthetic data for this invocation; preserve `.env` |
| `make telemetry-up` | Start the local OpenTelemetry collector for Claude Code telemetry (opt-in; see below) |
| `make telemetry-down` | Stop and remove the telemetry collector only |
| `make test` | Build the tools image and run tests in an isolated container |
| `make lint` | Check JavaScript and shell syntax |
| `make check` | Run tests and syntax checks |
| `make coverage` | Run tests with coverage; save reports under `.coverage-output/` |

`make demo` uses the same port and replaces the running dashboard's data mount with the shipped synthetic fixture. Select **Explore demo** for its explicitly labeled demo view. Run `make up` to restore the configured live mount. It never writes or copies demo data into the mailbox.

Setup and initial image builds/downloads need internet access; Docker checks do not pull images. Tests and syntax checks run with networking disabled and the component source mounted read-only. Coverage writes only to the separate `.coverage-output/` directory, which is excluded from Git and Docker build context. Runtime project records, `.env`, session records and local evidence are never part of published source.

The dashboard refreshes the local mailbox snapshot every 30 seconds while the page is open. Use **Refresh data** to refresh immediately. A scheduled refresh skips its turn while a refresh is in progress or an issue detail dialog is open. A failed refresh keeps the last snapshot and shows `Could not refresh: <reason>.` with a fixed reason: the server could not be reached, its response could not be read, the server's own error message, or the snapshot could not be displayed. `make down` stops the dashboard without changing mailbox data. Port conflicts are reported; unrelated services are not stopped.

Dark theme is the default on a fresh visit. The header theme toggle offers light mode and remembers an explicit choice locally; a blocking head script selects it before the stylesheet paints.

The sticky header contains eight page tabs: **Overview**, **Dependencies**, **Tasks**, **Estimates**, **Sources**, **Factory**, **Health**, and **Governance**. Only the active page is displayed. The shared **Team** filter offers **All teams**, **BE**, **FE**, **QA**, and **Unassigned** on every page. It combines with Project and Epic and remains selected across tabs and data refreshes. URLs such as `/#dependencies` are shareable local deep links; browser back/forward restores the selected page. Arrow keys, Home and End navigate tabs. On narrow screens only the tab strip scrolls horizontally.

## What the dashboard shows

- Every registry project, plus unregistered projects discovered in project snapshots, task directories, issue project mappings, and aggregate per-project statistics.
- All available Epic/issue snapshots, local tasks even without Jira mapping, and aggregate-only reported statistics with provenance.
- Separate **Hierarchy** (Project → Epic → issue → subtask → local task) and **Execution prerequisites** views. Execution arrows run prerequisite → dependent across multiple levels. Cycles, unresolved dependencies and nodes outside the selected filter stay visible. Long graphs scroll within the map. Hover over a blocked card to see the recorded reason, the prerequisites it is waiting for and their recorded owners. The tooltip also indicates when a reason or blocking owner is unknown.
- Colored completion markers distinguish **Verified complete** (green with a check), work in progress, blocked work and unverified completion. Unmet prerequisites are shown separately. A completed prerequisite does not complete the dependent; no recorded prerequisites does not prove readiness to start.
- Unique verified issue progress, separate Jira/local statuses, project allocations, total modeled and remaining effort, explicit estimates and known measured time.
- The issue detail has a **Why · recorded context** section: the decisions recorded for the issue and its linked tasks with their rationale, requests with no recorded answer, the latest evidence, and the direct and inherited unmet prerequisites with their recorded owners. It is a summary of existing records; eligibility to start is decided only by the dependency gate.
- The **Factory** page shows the recorded delivery of the tasks as a 3D factory hall rendered by a Unity WebGL build (`static/unity/Build/`, loaded by `static/factory3d.js`): articulated robots with arms and legs walk the aisles around the conveyor belts and work at the stations. Every walk goes around the belts, the stands, the signs and the office walls and keeps clear of the other robots' posts, so nobody walks through another robot or an object. There is one conveyor lane per registered worker session and one box per task. The page opens on the current state: every box stands at the station its recorded events lead to, a task whose delivery is recorded complete is not on the floor, and nothing from the past is replayed. A task whose delivery record has no history gets its steps from the recorded gates, as the orchestrator protocol defines them: its dispatch (`dispatched_at`) puts the box at `investigating`, an accepted G1 moves it to `implementation`, a recorded G2 to `review`, the PR merge (the record's `merged_at` or a merge decision) to `verification`, and an accepted post-merge verification sends it out; the record's current `delivery_stage` is the last step. Boxes only move forward, so a box ends at the furthest station any of these steps reached, and a `complete` stage sends out only a box already standing at a station. A task whose stage is `uninvestigated` or `ready` is not on the floor, and the older stage names `dispatched`, `verified`, `integration_verified` and `completed` count as `investigating` and `complete`. After **Refresh data** only the events recorded since the previous load are animated. Automatic and manual refreshes preserve the animation in progress, including its paused frame, when the visible floor and its events stay the same. New events appended to a running or paused replay play after its existing events. The **Show** list replays one task, named by its title and the first eight characters of its id, with the most recently active task first. The floor then shows only that task's lane and box, and the task's recorded events play from the first one: the box enters with its first recorded delivery stage, rides through the stations `investigating`, `implementation`, `review` and `verification`, goes back from a checkpoint when a refusal is recorded (a G1 or G2 decision with the verdict `changes_requested` or `blocked`, or another decision with `changes_requested`), and leaves by car when the delivery is recorded complete. No car waits on the road: a car drives in from the south end of the road only when a box is ready to leave, stops beside the OUT door for the box and drives off north, out of sight before the far wall. A finished replay stays on its last frame until **Current state** is chosen in the list, the filters leave its task out, the data no longer contains it or **Explore demo** is switched. **Pause** works only in a replay and is disabled in the current state; the speed selector starts at 0.5× and works in both. The shared Team, Project and Task filters and **Find work** limit the boxes and the replay list to the tasks in scope, and while one of them is set only the lanes with such a task are drawn; **Hide completed tasks** does not apply to this page. In the current state a robot works on a box only while its worker's last recorded status is `working`. The office owner sits in a big leather armchair behind the OFFICE desk. The office stands west of the first lane, has twice its former floor area and a sliding glass door on the side facing the lanes, which opens when someone comes near and closes behind them. Now and then, at a random moment three to eight minutes apart while the page shows the current state and is not paused, the owner's human secretary comes with a can of machine oil from far away, at the east end of the office aisle just before the road, walks past the lanes and in through that door; the owner oils its knee and elbow for better mobility and hands the can back. She walks out onto the aisle in front of the office and stops facing away; the owner gets up, follows her out and kicks her in the bottom there: she flies a few metres ahead along the aisle, falls flat on her face, lies there for a moment and gets up, while every worker on the lanes turns to watch and then turns back to its work; she walks back to the far end, and the owner returns to its armchair and rubs its hands. No kick tour starts during her visit, and a delivery step that starts meanwhile sends her away at once. In the current state (not in a replay, and only while the page is shown and not paused), when a lane is `unresponsive`, the owner gets up, storms out of the office along the aisle to the worker at the station of that lane's box (or the first station) and kicks it from behind like a footballer, and the worker jolts forward. After visiting every unresponsive lane, the owner walks back, sits down and rubs its hands. Each unresponsive lane is kicked at most once a minute while it stays unresponsive, and a lane that recovers and stalls again is kicked at once. A delivery step that starts during the tour takes precedence: the owner is back in its armchair at once and the next kick waits for the next minute. The owner also gets up to rage at a refusal and to cheer a delivery. Two buttons beside **Show** start these scenes on demand in the current state: **Call secretary** brings the secretary for her visit at once, and **Kick a worker** sends the owner out to kick one worker (a random unresponsive lane's worker when there is one, otherwise a random lane's) and back to its armchair. Both buttons are disabled until the 3D view has started and while a replay is chosen. A click calls off an automatic kick tour or a random visit in progress (the owner is back in its armchair at once) and starts the requested scene right away. A click while a scene started by a button or a delivery step plays waits and starts as soon as it ends, the kick before the visit; each button keeps at most one such request, a replay or a floor without lanes drops it, and the clicks do not change when the next automatic kick or visit comes (lanes whose automatic kick was called off wait for their next turn). The sound button (🔇/🔊) beside them switches sound on and off; it starts off and, like the two buttons, stays disabled until the 3D view has started and after it failed to start. With sound on, the events play short sounds made in code, with no audio files: a clunk when a box is placed, a conveyor whirr when it moves, a buzzer at a refusal, the car's engine as it comes and goes, a little fanfare for a delivery, the swish of the office door (at half the loudness of the other sounds), the squirt of the oil can and a thud with a yelp for every kick. Very quiet, upbeat store-style music (soft electric piano, bass and brushes) loops underneath to keep everyone working. Sound is silent while the page is hidden or paused. The moving symbol shows what the robot is doing: a magnifying glass for investigation, `</>` for implementation, a document for review and a checklist for verification. In the current state, a letter peeking out of an envelope beside a box means its worker is waiting. A closed padlock with a jiggling shackle marks the box of the task its worker last reported as blocked (every box of that worker when the report names no task). When the report names the box's task and has an id, Factory clears the padlock once the orchestrator's recorded answer to that report (a decision whose `request_id` is the report's id) accepts it; a report that names no task cannot be cleared this way. The worker tooltip still shows the last status report. Each lane is labeled with the project name, on a sign board that is green while the lane's worker is free and red while it is busy (its last recorded status is `working`, `waiting` or `blocked`, or a replay is shown). Pointing at the label or a robot shows the worker session, project and last recorded status. Pointing at a box opens a large balloon beside the cursor (a dark rounded panel with a tail pointing at the cursor, its text growing with the view height): first, in bold, the ticket keys the task record names (its `issue_key` and `issue_keys`), or the task's title when it names none; then the full title, wrapped over several lines when long; then the lane. Robots and lane labels use the same balloon. The camera frames the belts and stations at a three-quarter angle; drag with the right mouse button to orbit all the way round, drag with the left button to move the view and use the wheel to zoom towards the point under the cursor. When the 3D view cannot start, the page shows "3D view could not start" and the rest of the dashboard keeps working. The page is computed only from existing records and changes nothing.
- Empty scope remains **unavailable**, not 0% or 100%. No live data is invented. The checkbox **Explore demo** switches to isolated fixture files shipped in `demo/`; a prominent banner distinguishes them. It never writes or copies demo data to the mailbox.

## Agent compatibility

The dashboard is independent of the agent host. Codex, Claude Code, GitHub Copilot or another local tool can produce the same JSON snapshots using the contract below; the application only reads files. The workspace skills define discovery and message delivery for each host. The displayed agent effort model is a planning convention, not a connection to an agent or billing API.

## Agent-first CLI

The separate `harness-mailbox` command works from any directory. The existing `team` command still opens the
same interactive picker. `make setup` installs both. To install the standalone command for a configured mailbox
without Docker or starting services, stop any active team and run the following. The CLI installer refreshes the
mailbox's companion scripts while it is idle; it does not replace the legacy `team` command on PATH.

```sh
make install-cli MAILBOX_ROOT=/absolute/path/to/mailbox
harness-mailbox --help
harness-mailbox capabilities
```

Open a new terminal if `~/.local/bin` was not on PATH. Use the command in the installing WSL distribution on
Windows. The existing native Windows `team` shortcut is unchanged.

```sh
harness-mailbox --json team status
harness-mailbox --json team start demo --orchestrator-harness codex --worker-harness copilot
harness-mailbox --json orchestrator task --project demo "Validate the sample build"
harness-mailbox --json orchestrator sessions inventory
harness-mailbox --json orchestrator receive --endpoint UUID --active-goal --wait 60
harness-mailbox --json orchestrator dispatch --task tasks/demo/TASK_UUID.json --worker-id WORKER_UUID
harness-mailbox --mailbox /absolute/path/to/another-mailbox --json orchestrator status
```

Place the global options before the command group. The mailbox selection order is `--mailbox`,
`HARNESS_MAILBOX_ROOT`, then the installed default. Use `capabilities` to discover command paths, argument
forms, and whether a command supports noninteractive JSON. For automation, `--json` returns one object on
stdout with `schema_version`, `ok`, and `data` or `error`; stderr from delegated programs is not copied into
that object. The process preserves the child exit status. Inspect the returned business result as well as the
exit status: an empty inbox, an ineligible task, and a successfully published assignment are different results.

`harness-mailbox team start` starts a fresh team detached by default; it refuses to replace or silently reuse
an existing team. Add `--attach` to attach after startup or `--objective TEXT` to supply initial work.
An initial objective is refused while the working-time policy is closed or unavailable. The command uses the
selected, already installed harnesses and does not sign in for the user. For manual
interaction use `team ui`, `team reconnect`, or `orchestrator start` under `harness-mailbox`. Schedule and harness
transition commands still require the appropriate existing team context. Manual `orchestrator pause` /
`resume` change the existing wake hold; they do not replace the scheduled worker suspension feature.

The CLI delegates to the existing mailbox gates and execution receipts rather than authorizing new work by
itself. Creating a task does not dispatch it; setting a goal does not grant G1/G2 approval. The existing task
transfer, approval, and Jira/AIO integration procedures and controls remain in effect.

## Run a team

1. Open a terminal and type `team`. Choose the default mailbox, a mailbox from the list, **Browse for a mailbox**, or **Create mailbox**. To create one, enter a name and confirm. The team menu opens for that mailbox.
2. Press `A` to add a local project. In the folder browser, use Up/Down to highlight a directory, Right or Enter to open it, and Left to go to its parent. Press Space to select the highlighted folder, or choose **Select this folder** for the directory shown at the top. Check the path and confirm or edit its project ID. Press `A` again to add another project. Esc goes back.
3. On **Select projects**, use Space to select existing projects. Newly added projects are already selected. Use `+` or `-` on a project to adjust its worker count, then press Enter. Each team has one orchestrator for all selected projects and one tmux window per worker. A new project can join the team immediately. Before accepting an execution task, its worker must register and identify the project’s required loop skill.
4. Choose the orchestrator’s harness, model and reasoning effort, then configure the workers and the watcher. Each role can use GitHub Copilot, Claude Code or Codex. All workers use the worker configuration. Select **Automatic selection** to use the harness default, press `R` to refresh its model catalog, or enter a model ID manually. The effort picker appears when the catalog lists reasoning levels for the model. Claude model labels show the CLI’s current display name alongside its launch ID.
5. On **Review team**, select **Start team**. Give the objective in the orchestrator window. The default tmux status bar shows the chosen orchestrator in brackets, for example `[Codex]`. For a first check, enter “Ask each selected worker to report its current branch and HEAD commit, then summarize the confirmed replies.” With the default tmux bindings, press `Ctrl-b` then `w` to visit worker windows for first-run trust or sign-in prompts.

The mailbox picker refreshes outdated launchers when the selected mailbox uses the same dashboard checkout. If your installed `team` command is an older copy, run `make setup` once to update the picker.

Starting a team opens one factory watcher in the tmux window named `watcher`. Claude Code is the default and runs `/loop 15m /mailbox-watcher`. Codex and GitHub Copilot use the selected model and reasoning effort to summarize the factory detector’s results in that window every 15 minutes. A scripted launch can set `--watcher-harness`, `--watcher-model` and `--watcher-effort`. It is not a team member, and `team stop` stops it with the team, including the background `watch_factory.py` process it started (that process carries the watcher's agent marker), so watch-runs pause until the next team start. A watcher left in a released earlier session (the team was reopened after all its members had exited) keeps watching the mailbox and blocks a second one; close its `watcher` window to stop reporting. The `watch_factory.py stop` command stops the detector, which a running watcher can restart. A held lock on `<mailbox>/.mailbox-watcher.lock` marks a running watcher, so reopening the team never adds a second one. When the selected watcher CLI is missing from PATH, the team still starts and prints which CLI is missing. If the window cannot be created, the team prints `Could not start the factory watcher window.` and continues. The Claude Code watcher session is pre-approved for `watch_factory.py`, Read, Glob, Grep and PushNotification, and, when telemetry is enabled, exports it with `mailbox.role=watcher`. The launcher starts every Claude Code session of the team (orchestrator, workers and watcher) with `CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1`, as the `ccm` shell alias does; Codex and Copilot sessions are not changed.

### Native inbox listeners

Start a new team with the updated launcher. Codex listens automatically when its private app-server is available. To enable Claude Code's local [development channel](https://code.claude.com/docs/en/channels-reference), launch with `HARNESS_MAILBOX_CLAUDE_CHANNEL=1 team` and review Claude's channel trust prompt. This opts into `--dangerously-load-development-channels server:mailbox` for one local stdio server. Use it only with a trusted installation and an account and organization that allow channels. Omit the variable to leave the custom channel off.

Codex, Claude Code and Copilot listeners check for new messages addressed to their registered endpoint every 15 seconds while the participant is running. Each listener sends message IDs for inspection. The recipient still checks the inbox at startup and validates dispatches. The separate 15-minute factory watcher continues reporting incidents. Updating the files leaves already-running sessions unchanged.

During an active objective, a status question gets a progress update and the orchestrator continues handling pending decisions. Ask explicitly for a pause, stop or status-only report to suspend that work. While awaiting a worker event, the orchestrator checks its inbox at least once every 60 seconds unless its own session can wake on that event. Registration alone leaves it idle after inventory.

The menu opens in dark mode on first use and remembers your theme. Press `T` to switch themes or Ctrl-T while editing an ID. New participants inherit the launching shell’s provider configuration directories. Each CLI handles its own trust prompts and permissions.

### Transfer an active task

Tell the orchestrator, “Transfer task <task UUID> to <claude|codex|copilot> with model <model ID> and reasoning effort <level>.” Any of the three harnesses can hand off to either of the other two. The new worker continues the same project task and worktree through a fresh gated dispatch.

If the current worker responds, the orchestrator requests a checkpoint and verifies that work has stopped. If the worker does not respond, the orchestrator must still verify that its execution processes stopped before starting the handoff. The transfer waits when the source cannot be verified stopped or when dependencies, holds or unrelated assignments prevent it. Refresh the installed mailbox scripts and skills before using the command. [Task transfer procedure](workspace/.agents/skills/mailbox-orchestrator/references/task-transfer.md)

Codex workers launched by the team receive the mailbox root and route in their shell commands. While they wait for assignments or replies, `receive_worker.py` checks their registered endpoint for new messages. When dispatch validation returns `takeover_required: true`, the destination worker runs the explicit takeover before continuing the task.

### Set the team's working time

From the orchestrator pane, run `team working-time enable` or ask the orchestrator to enable working time.
The default calendar is Bulgaria (`Europe/Sofia`), Monday through Friday excluding nationwide public holidays
and their observed weekdays. The two windows are 08:00–12:00 and 13:00–17:00 (eight hours per working day).
Start times are inclusive and end times exclusive. The setting is per mailbox and initially off so upgrading
does not unexpectedly suspend a running team.

```sh
team working-time status --month 2027-01
team working-time enable
team working-time set --windows 09:00-12:00,13:00-16:00
team working-time set --month 2027-01 --windows 09:00-12:00,13:00-15:00
team working-time set --day 2027-01-15 --windows 08:00-12:00
team working-time set --day 2027-01-18 --windows off
team working-time clear --day 2027-01-18
team working-time disable
```

A date override wins over its month, which wins over the base windows; weekends and nationwide holidays always
win. Use `off` for additional one-off closures and `clear --month YYYY-MM` to remove a monthly override.
Working minutes are derived from the windows; `status` returns the daily windows and monthly total in minutes.
`disable` keeps the selections and removes only the schedule hold.

The Linux/WSL team launcher uses the same working-time policy for Claude Code, Codex CLI, and GitHub Copilot CLI.
When closed, the team blocks new dispatches and worker validation, defers automated wake and receive work, and
temporarily suspends verified local worker processes and their descendants, without releasing task locks or replacing
CLI sessions. It resumes the same processes at opening; pre-existing OS suspensions and manual wake controls stay in
place. The orchestrator remains available for calendar commands. The monitor polls once per second; a local freeze
does not cancel a provider request or an external action that was already sent. Externally started workers are not
process-suspended by this launcher. Existing installations must refresh the team scripts before using this command.

### Switch the orchestrator and watcher

Ask the orchestrator to switch both roles and give each role a harness, model ID and reasoning effort. Supported harnesses are Claude Code, Codex and GitHub Copilot. The command runs from the orchestrator pane of a team started by `team`. Verified live workers keep their panes and assignments, including workers added after the team started. Original worker slots may be empty. The new orchestrator continues the active goal and the watcher reports in Bulgarian in its tmux pane.

The launcher matches the live orchestrator's native session to its mailbox registration before switching. Historical registrations remain in place.

Run `team transition-status` from another terminal to read the operation ID and phase. If the transition remains held after an interruption, run `team transition-resume <operation-id>` from that terminal. Use `team --mailbox <path> transition-status` or `team --mailbox <path> transition-resume <operation-id>` for a mailbox other than the installed default. Refresh the installed mailbox scripts and skills before using the command. [Orchestrator and watcher transition procedure](workspace/.agents/skills/mailbox-orchestrator/references/harness-transition.md)

### Manage projects and sessions

Keep mailbox data in dedicated private directories on a local filesystem. New mailboxes created by `team` live under `~/.local/share/harness-mailbox/mailboxes/`, or under `$XDG_DATA_HOME/harness-mailbox/mailboxes/` when `XDG_DATA_HOME` is an absolute path. Keep these directories outside project checkouts and keep credentials outside the mailbox data directory. On Windows, use the installing WSL distribution’s filesystem.

The chooser lists the installation's default mailbox and the mailboxes in that data directory. Use **Browse for a mailbox** to open a directory elsewhere that contains its own `projects.json`. The launcher prepares the team runtime there when needed. Existing standalone installations can keep using their `mailbox-data/` directory.

To run teams for several mailboxes at once, open `team` in separate terminals and choose a different mailbox in each. On the dashboard at port 17171, select the mailbox to view from **Mailbox**.

You can also prepare an existing directory from the dashboard checkout and open it directly. On Windows, run these commands inside the installing WSL distribution.

```sh
MAILBOX_ROOT="/absolute/path/to/another mailbox" make setup-mailbox
team --mailbox "/absolute/path/to/another mailbox"
```

`make setup-mailbox` validates the selected mailbox's project registry before writing runtime files. If its status round runner is active, setup stops it before replacing scripts and restarts it for the same endpoint after deployment.

- **Add or remove a project.** Adding the same working directory reuses its ID. Selecting the containing Git checkout also reuses the registration when it maps unambiguously to one project. The menu groups old duplicate registrations. Press `D` or Delete on a project to review the IDs to remove. Removal also works after the project's folder was deleted or replaced; a removed ID stays bound to its original folder, so only that folder can be registered under it again. Stop its workers first. Confirmation removes the registration and preserves the project files, messages and task history. A renamed directory can reclaim its ID when the filesystem confirms its identity. If ownership cannot be verified or the directory belongs to a different project, choose a new ID.
- **Reconnect or stop workers.** Open a second terminal and repeat the same `team` command with the same mailbox selection. This also works when the team uses a named tmux server. Select the orchestrator to reconnect, an individual worker to stop it, or **Stop entire team**. The same stop is available from inside the team: type `/mailbox-team-stop` (Claude Code, GitHub Copilot CLI) or `$mailbox-team-stop` (Codex) in the orchestrator's prompt. It runs `copilot-mailbox/team_stop.py`, which is refused outside the orchestrator of the launcher-started team of that mailbox, for an older team without recorded pane ownership and when the team changed after the command named it. It first names what it stops, stops the status round runner and the factory watch loop, then stops the team as **Stop entire team** does, the orchestrator last; the stop continues in a separate process after the orchestrator's own pane closes. Claude Code asks for permission to run the command; Codex must run it with escalated permission, outside its sandbox. Review the affected sessions before confirming. **Stop entire team** also closes the windows of mailbox agents that were added to the team's tmux session, such as workers the orchestrator opened, and ends the processes those agents and the team's panes started, with a graceful stop first and a forced stop after a short wait (processes that left their pane's process tree are found only on Linux, where `/proc` exposes their environment); if a process cannot be stopped, the menu says so and refreshes the team; if the team's processes cannot be checked, the menu asks you to check for remaining agent processes. Other tmux windows stay open. Agents started before this version carry no team marker, so restart the team once to make this apply to them. Workers sharing a project have separate mailbox endpoints. Reconnection checks the original coordinator so a replacement tmux session cannot receive the connection. Older teams without recorded pane ownership offer reconnection only. A past mailbox registration can remain on disk after the process exits. Confirm that the endpoint is reachable before assigning more work.
- **Leave the team running.** Press `Q` in the management menu or `Ctrl-b` then `d` to detach from tmux. Projects added while the team is running are available for its next launch.
- **View the dashboard.** Opening `team` starts or resumes the Docker Compose dashboard for the selected mailbox at **http://localhost:17171**. Reopening the menu reuses the running container when its reader identity matches the selected mailbox. An older container with a different identity is recreated once, briefly interrupting dashboard requests. If Docker is unavailable or an existing container belongs to another checkout or mailbox, the menu displays a warning and team management remains available.

Setup refreshes the launchers and Copilot mailbox extension. It supplies missing agent profiles and mailbox skills and preserves existing workspace instructions and profiles. It replaces every mailbox skill script and updates the orchestrator's `SKILL.md` and references while keeping their local edits (see [Update an existing mailbox](#update-an-existing-mailbox)). A Copilot worker started by the launcher offers its own session for registration. The orchestrator confirms it through a correlated request and reply. Native Codex and Claude Code sessions use the mailbox and the session tools available to their host. The host adapter reference covers mixed teams, manual sessions and delivery verification. [Host adapters in the source checkout](workspace/.agents/skills/mailbox-orchestrator/references/host-adapters.md#starting-a-team)

## Arguslog hook

The hook receives Arguslog alert webhooks and hands each new error to the mailbox orchestrator, which creates the task. The dashboard server is not involved and stays read-only.

1. Put `ARGUSLOG_PAT` (a token with `issues:read` and `events:read`) in the `.env` beside Docker Compose: `dashboard/.env` for a separate mailbox, or the existing `.env` when the checkout is itself the mailbox root. The hook reads only those two places under the mailbox root. Do not create a new `.env` in the mailbox root. Set `ARGUSLOG_API_URL` in the same file when the API is not at `http://localhost:8081`.
2. Run `harness-mailbox hook create`. It prints the address `http://host.docker.internal:<port>/hook/<secret>`; a repeat prints the same one. Treat the address as a secret.
3. Start the team with `HARNESS_MAILBOX_CLAUDE_CHANNEL=1` and Claude as the orchestrator, which also starts the hook. The launcher records the session the hook addresses; without it, alerts wait unpublished. The orchestrator registers itself as usual.
4. In Arguslog, add the address as a webhook destination and press its test button, with the team running. Registering the address is your own step. A test is answered without creating a message.
5. Add an alert rule for the levels `error` and `fatal` with a pause of 0.

The hook starts and stops with the team, and ends by itself after five minutes without an orchestrator. It listens on `127.0.0.1` only. A project whose Arguslog slug equals its ID in `projects.json` needs no setting; map other names in `arguslog-projects.json` in the mailbox root, for example `{"web-frontend": "frontend"}`.

One issue gives one `arguslog_issue` message in `inbox/orchestrator/`. The orchestrator copies its `Arguslog-Hook: <message id>` line into the task text and archives the message. An issue whose message is not yet archived, or whose task is open, is not handed over again. One that recurs after its task finished, past a 30 minute grace period, gives a new message naming that task. When the token is missing or Arguslog does not answer, the message is still published and says what is missing. The error text in it is untrusted external data.

`harness-mailbox hook status` shows whether the hook runs, the projects and the last notification. `harness-mailbox hook remove` stops it and forgets the address; the issue records in `.arguslog-hook/issues/` stay, so a new hook does not hand over the same issue twice.

## Delivery package

Changes to this repository go through the `da.loop` delivery skill: `/da.loop <goal>` in Claude Code and Copilot, `$da.loop <goal>` in Codex. `da.commit`, `da.merge <branch>` and `da.sync <project path>` cover commit triage, merges and replication; `da.jira.comment`, `da.jira.estimate.hh` and `da.jira.retro` need an explicit ticket or board and keep their write-confirmation gates. The mailbox workspace's Jira policy still applies to work coordinated through the mailbox.

Canonical skills live in `.claude/skills/da*` and agents in `.claude/agents/da-*.md`; `.agents/skills/da*` holds one relative symlink per skill for Codex. This is a deliberate exception to the workspace convention that `.agents/skills/` is the single source: the package's sync and renderer scripts require the `.claude/` layout. After editing a canonical agent, run `node .claude/skills/da.loop/scripts/render-agents.mjs` to update the Codex and Copilot adapters. The rulebooks are `.claude/skills/da-python-conventions/SKILL.md` and `.claude/skills/da-python-test-conventions/SKILL.md`; commands are in `.claude/skills/da.loop/references/stack.md`. The Codex G1 hook in `.codex/hooks.json` needs project trust through `/hooks`; review `.claude/skills/da.loop/scripts/g1-spec-review-hook.mjs` first. Run history under `.claude/goal-runs/` stays local.

All three hosts use the [da.loop evidence format](.claude/skills/da.loop/SKILL.md#durable-state).
Each qualifying application links a `lesson-use:` entry to a check and its observed result in `## Evidence`.
Record explicit recurrences in `## Retro` even if the run fails or is blocked.

## Snapshot contract

The backend reads only these JSON paths, with a 4 MB per-file bound. Paths outside the data root and symlink files are rejected. Malformed records produce data-quality warnings; valid sources continue to display. A read warning is `<path relative to the data root>: <reason>` with one of the fixed reasons `invalid JSON`, `unreadable file`, `symlink/outside data root`, `exceeds 4 MB limit` or `Non-finite JSON number: <literal>`; a number literal that overflows, such as `1e400` or an integer too large for a floating-point value, counts as non-finite. A `scope.json` that was read and is not a JSON object is reported as `epics/<folder>/scope.json: scope is not a JSON object`; one that could not be read gets only its read warning. In both cases that Epic's scope stays incomplete. Unknown fields are not used to infer completion. Writers should publish snapshots atomically as required by the mailbox protocol.

`projects.json`:

```json
{"projects":[{"id":"backend","name":"Backend"}]}
```

`projects/<id>.json`: project metadata plus optional `statistics`, `metrics`, `progress`, `totals`, `counts`, `agent_estimate_hours` (`low`, `likely`, `high`; `codex_estimate_hours` is accepted as its original name) and `actual_machine_hours`. Aggregate stats are displayed as **reported**, never substituted for evidence-based issue metrics. `generated_at` or `updated_at` supplies provenance time.

`epics/<key>/scope.json`:

```json
{
  "epic_key":"EXAMPLE-1",
  "title":"An imported Epic",
  "enumeration_complete":true,
  "issue_keys":["EXAMPLE-2"],
  "external_dependencies":["OUTSIDE-1"],
  "latest_sync_at":"2026-11-15T00:00:00Z"
}
```

`epics/<key>/issues.json` accepts an array, `{"issues": [...]}`, or an object keyed by issue key. An issue:

```json
{
  "key":"EXAMPLE-2", "title":"Work item", "projects":["backend"],
  "source_status":"In Progress", "local_status":"in_progress",
  "task_ids":["task-uuid"], "depends_on":["OUTSIDE-1"],
  "verification":{"outcome":"passed"}, "evidence":["local/artifact/path"],
  "agent_estimate_hours":{"low":1,"likely":2,"high":4},
  "actual_machine_hours":1.3,
  "estimate":{"value":8,"unit":"hours"}
}
```

`estimate` is the Jira original estimate. Each task card shows it for the task's linked issues, next to the hours the agents worked on the issue so far; the issue cards, the issue table, the issue detail panel and the dependency map nodes show the same two numbers. Those hours come from `jira-sync/worked-so-far.json`, which the orchestrator writes with `jira_sync.py worked` on its own machine; the dashboard cannot read session transcripts, so the card also shows when they were measured. A parent issue has no worked hours of its own.

Aliases: `issue_key`, `summary`, `affected_projects`, `local_task_ids`, `jira_status`, `verification_outcome`, `acceptance_criterion_evidence` / `acceptance_criteria_evidence`. `dependencies` is accepted as a string array equivalent to `depends_on`. Scope aliases: `key`, `scope_complete`, `in_scope_issue_keys`. External dependencies can also be objects with a `key`; these are Epic-level relationships, not automatically in-scope issues.

Issue hierarchy uses `parent_key` or `parent: {"key":"STORY-1"}`. Keep the immediate story parent for subtasks. Jira `issuelinks` or normalized `jira_links` preserve **Blocks** direction: an inward issue is a prerequisite of the current issue; an outward issue is its dependent. Normalized links use `{"type":"Blocks","inward":"OTHER-1"}` or `{"type":"Blocks","outward":"OTHER-1"}`. Split and relates links never become prerequisites. Epic external objects may include `relationship: {"name":"Blocks"}` and `direction: "inward" | "outward"`; missing direction is contextual, not an inferred blocking arrow.

Optional `epics/<key>/dependencies.json` records explicitly reviewed delivery milestones without editing worker-owned tasks:

```json
{
  "nodes": [{
    "id":"milestone:approved-release", "kind":"milestone", "label":"Approved library release",
    "projects":["producer"], "teams":["BE"], "status":"unknown",
    "verification":"not_verified", "evidence":["reports/release-readiness.json"]
  }],
  "edges": [{
    "from":"milestone:approved-release", "to":"task:consumer-task-id", "kind":"requires",
    "condition":"Use an approved immutable release with compatibility evidence.",
    "evidence":["decisions/release-gate.json"]
  }]
}
```

Graph IDs are prefixed `project:`, `epic:`, `issue:`, `task:` or `milestone:`. Extra node declarations are milestones and cannot overwrite native records. Milestone completion requires `status: "verified"`, `verification: "passed"` and nonempty evidence; an evidence reference describing a blocker alone is insufficient. The dashboard displays recorded assertions; it does not open evidence or verify artifacts itself. Task completion still requires Done plus evidence; issue completion still requires passing local acceptance verification. Jira Closed never proves local completion. Blocker prose and task titles do not automatically create dependencies.

Local tasks display a distinct short local ID, their own title and a separate Epic scope or linked Jira association. Jira records retain their actual key and issue type. The default compact map folds local work into expandable Current local work, Local work history and Other local work / audit panels. Current work requires a recorded active owning Jira status; History requires verified local completion evidence and exposes full IDs, sources and results. Unverified prerequisite context remains visible in the compact map. Show all local work restores all selected local nodes. Completing a local task does not establish completion of its Jira owner.

Project, Epic and Team filters combine in both views. Prerequisite ancestors and immediate downstream neighbors outside the selection appear as labeled context and do not affect totals. Full conditions, completion status, sources and evidence remain readable below the graph. A production build configuration is not evidence that a feature has been deployed to production.

`tasks/<project>/<uuid>.json`: `id`, `project` (defaults to directory name), `title`, `status`, optional `issue_key`, `epic_key`, `depends_on` task IDs, `evidence`, `updated_at`. Task `done` plus nonempty evidence marks evidenced completion. A task alone does not establish an issue's acceptance criteria.

`epics/<key>/progress.json`: preserved reported fields `metrics`, `statistics`, `progress`, `totals`, `counts`, `percent`, status counts, scope completeness, `estimate`, `machine_hours`. Nested project aggregates may use `per_project`, `project_metrics`, or `projects` as an object keyed by project ID, or a list of objects with `project` / `id`. Project snapshots support the same fields. No estimate is inferred from story points or ordinary Jira hours.

### Team classification and filtering

Projects, issues and tasks may declare `"team":"FE"` or `"teams":["BE","FE"]`. Accepted aliases include backend/back-end, frontend/front-end and quality assurance (case-insensitive). Explicit metadata overrides inferred classification; an explicit empty list remains unassigned. Duplicate issue snapshots combine team membership.

Without metadata, titles mentioning test, tests, testing, QA or quality assurance belong to **QA**, including development test tasks. Otherwise prefixes UI/FE/Frontend/Front-end belong to **FE** and DEV/BE/Backend/Back-end to **BE**. Testing takes precedence over development prefixes. Tasks with no title classification inherit their linked issue team. Remaining records use the built-in project ownership mapping. Projects outside that mapping remain unassigned unless configured with explicit team metadata. This is a display inference, not an update to source snapshots or Jira.

Team selection filters issues, tasks, related Epics, project cards, graph and modeled estimates together. QA work remains visible within a BE-owned project. Cross-team issues count once in the selected total; project estimate allocation retains its original membership split. Dependencies outside the selection remain labeled boundary nodes. Whole-project reported estimates/actuals on project cards are hidden under a team filter. Aggregate snapshots are also hidden unless a snapshot explicitly declares matching team metadata. Data-quality warnings cover all sources, and the hypothetical calculator remains an independent all-team scenario.

### Verification and scope

An issue is verified only if:

1. `local_status` is `verified_done`;
2. verification is `passed`, `pass` or `verified` and evidence is nonempty;
3. every linked required local task exists, is `done`, and has evidence.

Otherwise `verified_done` is displayed as awaiting verification. An issue with `local_status` `deferred` stays in scope and in the completion denominator, but its process stage is `deferred` instead of being derived from linked tasks, and it is not listed as upcoming work. Evidence references are treated as recorded assertions, not opened or executed by the dashboard; the orchestrator owns validating the underlying artifacts. Contradictory duplicate statuses, estimates or measurements produce a warning and suppress verified completion/explicit estimates/measurements until reconciled. Duplicate issues merge memberships and dependencies and count only once overall.

Progress = verified unique issues / known unique issues, only when scope enumeration is explicitly complete. Missing declared issue records remain visible as placeholders and invalidate scope completeness. Zero issues has no percentage. Overall completeness requires all imported Epics complete; unknown or unimported future scope is not invented. Reported aggregate figures are never merged into this denominator. Project memberships may overlap; do not add project issue counts into the portfolio total.

### Local execution and issue reconciliation

The Tasks page shows **Epic work & issue links** above **Issues & verification**. The summary and task execution counts follow Team/Project/Epic filters. Expand an issue's **Verification & linked work** for required task records, issue-wide verification reason, missing records, timestamp and source path. Recorded issue status and filtered task execution are distinct: activity can exist while the recorded status remains Pending. Verification always evaluates all required tasks, including those outside the current filter.

Links are resolved in both directions before checking completion: issue `task_ids` and `local_task_ids` are combined with task `issue_key` and optional `issue_keys` (a string array for work spanning several issues). Duplicate issue snapshots contribute all their links. A task is counted once per issue and once in the local task summary. Reverse-only unfinished tasks prevent verified completion. Forward-only issue links are also displayed on the task.

Writer contract: set `epic_key` to the Epic; use `issue_key` or `issue_keys` only for the actual issues whose requirements the task contributes to. Record concrete task IDs on those issues when known. Epic preparation without a specific issue allocation must remain Epic-level; the dashboard recognizes legacy `issue_key` equal to a known Epic as Epic-level work, unless that key is also an imported issue. Epic work is never assigned to every child. Unknown keys appear as unresolved mappings and source warnings. Tasks without mappings remain visible separately. A task `issue_key` that is neither a string nor a list, or an `epic_key` that is neither a string nor null, is ignored with the warning `<task source>: invalid issue_key ignored` or `<task source>: invalid epic_key ignored` and displayed as empty; a task `status` that is not a string is displayed as `unknown` with `<task source>: invalid task status ignored`. When several task records share one task ID, the warning `<task id>: duplicate task identity in <sources>; completion evidence ignored` is raised and none of those records counts as completion evidence. The dashboard does not infer mappings from titles/project membership or modify mailbox files.

A completed analysis/design/setup task proves only its stated scope. Update issue `local_status`, criterion evidence and verification only after the orchestrator assesses the work; task completion alone never promotes an issue to Verified done. Source warnings expose missing referenced tasks and unknown keys, while issue rows explicitly show zero task links. Refresh reads these current local records; it does not fetch Jira or accept verification.

### Agent estimates

The editable model uses **low / likely / high hours per issue × review multiplier** (defaults 0.5 / 1.5 / 4 × 1.25). These are illustrative assumptions, not benchmark measurements or calibrated forecasts. Explicit `agent_estimate_hours` (or its original name `codex_estimate_hours`) override the model for an issue. Shared issue estimates are allocated equally across affected projects; unmapped issues remain in the overall total. Low/likely/high are scenario bounds, not statistical confidence intervals.

Only known enumerated scope is modeled. Incomplete scope is labeled a known subset; task-only and aggregate-only projects have no inferred whole-project estimate. Explicit reported project estimates are displayed separately and are not added to issue estimates. The hypothetical issue-count calculator works before scope import and is clearly excluded from live statistics. Remaining estimates omit verified issues. Blocked/in-progress issues retain full modeled effort; there is no invented fractional completion.

`actual_machine_hours` must be explicitly recorded measurements. Unknown values remain unknown; a known subset sum includes a measurement coverage count and is never described as total actual time. Machine-hours sum agent execution time, so multiple parallel agents can exceed elapsed wall-clock hours. No token-to-time, message timestamp, or Jira-hour conversion is used. The Jira worklog the orchestrator writes when an issue closes (user instruction, 2026-11-22) is computed separately by `jira_sync.py` from the agents' session transcripts between its applied In Progress and Closed updates; the dashboard neither reads nor writes it.

The context route additionally reads `decisions/**/*.json`, `inbox/<route>/*.json`, `outbox/<route>/*.json`, `archive/<route>/*.json`, `reports/**/*.json`, `dispatch-gates/<task>/*.json` and `sessions/*.json` under the same guards. These directories are read only for `/api/context`; a symlinked directory is not followed. Nothing is written, and message bodies are never returned.

The factory route reads `sessions/*.json`, `deliveries/<task-id>.json`, `decisions/<task-id>/*.json` and the `status_report` messages in `inbox/<route>/*.json`, `outbox/<route>/*.json` and `archive/<route>/*.json` under the same guards. It uses a session record's `role`, `session_id`, `agent_id`, `project`, `session_name`, `status` and `last_seen_at`, a delivery record's `history`, and for a record without a history its `delivery_stage`, `dispatched_at`, `merged_at`, `updated_at` and `created_at`, a decision's `decision_type` or `type`, `verdict`, `decision` or `result`, `request_id`, `decided_at` and `created_at`, and a status report's `id`, `from_session_id`, `task_id`, `status` and `created_at`. Nothing is written.

## API

- `GET /healthz` → `{"status":"ok"}` (process health, not a claim that mailbox data is valid).
- `GET /readyz` → `{"status":"ready"}` when the live mailbox root (`MAILBOX_ROOT`, `/data` in the container) is a readable directory, otherwise `503` `{"status":"not_ready"}`; it takes no `mode` parameter. The Docker health check, `make health` and the watcher probe keep using `/healthz`.
- `GET /metrics` → Prometheus text (`text/plain; version=0.0.4`): `dashboard_requests_total{route,status}` and `dashboard_request_duration_seconds_sum`/`_count{route}`, counted since the process started. `route` is one of `healthz`, `readyz`, `metrics`, `dashboard`, `context`, `factory`, `governance`, `static`, `not_found` and `invalid`, never the raw path.
- Every response carries an `X-Request-Id` (a new UUID per request). The server logs one JSON line per request to stderr (`level`, `event`, `method`, `path` without the query, `status`, `duration_ms`, `request_id`), a `warning` line for rejected requests and the traceback of an internal error; a client only ever sees the fixed response texts.
- `GET /api/dashboard?mode=live` → `generated_at`, `mode`, `warnings`, `projects`, `epics`, `issues`, `tasks`, `dependencies`, `task_dependencies`, `external_dependencies`, `graph`, `reported_statistics`, `totals`, `estimate_method`. `graph.nodes` holds typed identities, filter metadata, recorded status, completion `ready` boolean, sources and `unmet_prerequisites`. Here `ready` means verified completion evidence, **not** readiness to start. `graph.edges` separates `membership` from `requires` and retains direction, conditions and evidence. Each task carries `orphan_risk`: `{"reason": "orphaned"}` when `orphans/<task-id>.json` is a readable record; `{"reason": "owner_unresponsive", "missed_rounds": n}` when the task is not terminal and its owner (the `owner_session_id` of its `.lock/owner.json`, otherwise the task's `owner_session_id` or `owner`, matched to a current worker registration by `session_id` or `agent_id`) is listed under `collect.missing` in at least 4 consecutive collected slots of `status-rounds/*.json` (counted back from the newest, at most 96) while the newest collected slot is at most 30 minutes older than the current slot; otherwise `null`. The Tasks view shows a badge for either reason. `factory_health` summarizes the factory as a whole and ignores the Project, Epic and Team filters: `status_runner` and `watcher` are each `{"state": "fresh"|"stale"|"absent", "newest_slot": "YYYY-MM-DDTHH:MM:00Z"|null}`, read from the collected slots of `status-rounds/*.json` and from the `slot` of the records in `watch-runs/*.json` (written by `watch_factory.py`; `absent` until it has run). `absent` means no valid slot is recorded and `fresh` uses the same 30-minute rule as `orphan_risk`; otherwise `stale`. `unresponsive_workers` lists `{"project", "session_id", "missed_rounds"}` for each current worker registration missing in at least 4 consecutive collected slots, and stays empty unless `status_runner` is `fresh`. `orphaned_tasks` lists `{"task_id", "project"}` for each task whose `orphan_risk` is `orphaned`. A banner on **Overview** appears when the status round runner or the watcher is stale, or a worker is unresponsive, or a task is orphaned, and links to **Health**, whose **Heartbeats** panel shows each of these states, `absent` included. `factory_health.incidents` holds `open` (incidents with an `opened.json` and no `resolved.json`, newest `first_seen` first) and `resolved` (the 50 newest by `resolved_at`) from `incidents/<UUID>/`; each item has `id`, `detector`, `subject`, `first_seen`, `anomaly_since`, `cause` and `evidence`, and resolved items also `last_seen`, `resolved_at` and `duration_minutes`; a resolved item takes `cause` and `evidence` from `opened.json` when `resolved.json` does not carry them. A record whose `id` differs from its folder name, whose `type` or slots are wrong, or a `resolved.json` without `opened.json` is skipped with a fixed warning. The banner also counts open incidents, and **Health** lists **Active incidents** and **Resolved — temporary problems**. In `/api/factory` each lane carries `incidents`, the ids of open `worker_unresponsive` and `worker_blocked` incidents whose subject is that lane's `<project>/<session_id>` or `<project>/<agent_id>`; the Factory tab marks such a lane. Each lane also carries `unresponsive`, a boolean that is `true` exactly when one of those incidents has the detector `worker_unresponsive`; older payloads without it count as `false`. `factory_health.telemetry` is `{"state": "absent"|"present", "window": {"from", "to"}|null, "sessions": [...]}`, read from `telemetry/claude-code.jsonl` and the 7 newest rotated `telemetry/claude-code-<timestamp>.jsonl` files (each at most 4 MB, read line by line, lines over 1 MiB skipped; a symlinked or outside file is skipped with a fixed warning, unreadable lines give one fixed warning per file, and the unfinished last line of the active file is ignored; a line whose numbers are outside 0 to 10^15 or whose event time cannot be read counts as unreadable). Each session item has `session_id`, `project`, `role`, `worker` (from the resource attributes the team launcher sets), `api_requests`, `api_errors`, `tool_results`, `tool_failures`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cost_usd`, `active_seconds` and `last_event`; at most 50, newest first. **Health** shows them under **Claude Code telemetry**.
- `GET /api/governance?mode=live` → `generated_at`, `mode`, `warnings`, `decisions` and `dispatch_audit`; factory-wide, it ignores the Project, Epic and Team filters. `decisions` reads `decisions/<folder>/<name>.json` (one folder level; folder and file names must match `[A-Za-z0-9][A-Za-z0-9._-]*` with at most 128 characters, other names are skipped with one count warning that does not repeat them; a symlinked or unreadable folder keeps the existing warning that names it): `counts` (`accepted`, `changes_requested`, `blocked`, `other`), `total`, `partial` and `items`, the 200 newest by decision time, each with `id`, `task` (the record's `task_id`, otherwise the folder), `folder`, `kind` (the first of `decision_type`, `gate` or `type` that is a short lower-case code; the plan's "gate"), `verdict` (`accepted`, `changes_requested`, `blocked` or `other`, from `verdict` or else `decision`), `verdict_label` (the recorded code when it is a short lower-case code), `decided_by` (`user` when the record says so, otherwise `orchestrator`, because only the orchestrator publishes `decisions/`), `decided_at` (`decided_at`, else `created_at`, in UTC; `null` when missing, naive or out of range) and `path`. `dispatch_audit` reads `dispatch-gates/<task>/<id>.json`: `counts` (`allowed`, `denied`), `partial`, `by_project` and `by_task` (`allowed`, `denied`, and for tasks also `project` and `last_at`; at most 200 tasks, with `by_task_total`), `denial_reasons` (count per reason) and `items`, the 200 newest, each with `id`, `task_id`, `project`, `operation` (`dispatch`, `validate`, `check` or `other`), `allowed`, `created_at`, `reasons` and `path`. Reasons are fixed labels from a table of the texts the gate writes (`Other gate reason` otherwise); the identifiers after a reason, rationale, evidence, bindings, conditions, endpoints, fingerprints and `input_error` are never returned. Each folder reads at most 5000 records, newest first by file time; above that `partial` is `true` with a fixed warning. Guarded reads, fixed warnings and the 405/400/500 behaviour are those of the other routes. The **Governance** tab shows **Orchestrator decisions** (labelled as recorded by the orchestrator, not human approval) and **Dispatch gate audit**.
- `GET /api/context?node=task:<id>|issue:<key>&mode=live` → the recorded context of one task or issue as a bounded pack: `generated_at`, `mode`, `node`, `ancestors`, `unmet_prerequisites`, `decisions`, `open_requests`, `evidence`, `omitted` and `warnings`. It layers decision, message, evidence (report, gate receipt, commit) and session records on the dashboard graph through the links the records already carry (`task_id`, `issue_key`, `in_reply_to`, `request_id`, `owner_session_id`, `g1_decision`, `g2_decision`, `supersedes`, `supersedes_report`, commit SHAs and record paths in a task's `evidence`). A reference that names no readable record becomes a warning; nothing is inferred. An issue pack also covers the tasks linked to the issue. `unmet_prerequisites` holds the node's own prerequisites and those inherited from its membership ancestors (`inherited_from`), exactly as the graph records them, with the recorded owners; it does **not** list the prerequisites of prerequisites, which the dependency gate also checks, so only `dispatch_task.py check` decides eligibility. `open_requests` are messages whose `type` contains `request` and that have no recorded reply, no decision naming them and, for an `execution_request`, no allowed `validate` receipt; this reflects recorded answers only. Each list is limited (ancestors 20, unmet prerequisites 20, decisions 10, open requests 10, evidence 10, warnings 50; rationale 600 characters) and `omitted` counts what was left out. A missing, repeated or malformed `node` returns `400 invalid_request`, an id absent from the graph `404 not_found`, and a pack that cannot be produced `500 internal_error` with `Context data could not be read`.
- `GET /api/factory?mode=live` → the factory animation as `generated_at`, `mode`, `warnings`, `stations`, `lanes`, `boxes` and `events`. `stations` are the four delivery stages `investigating`, `implementation`, `review` and `verification`. A lane is a session record with `role` `worker`, a `session_id` and a `project`; its `last_status` is the newest `status_report` of that session, or `null`. A box is a task owned by a lane's session that has at least one event; besides `task_id`, `title`, `project`, `session_id` and `stage` it carries `issue_keys`, the sorted ticket keys the task record names (its `issue_key` and `issue_keys`, whether or not an Epic snapshot resolves them; an empty list when it names none), and the Factory view reads a box without `issue_keys` from an older payload as having none; a task whose record has a terminal status (`done`, `completed`, `cancelled`, `canceled`, `stopped`, `closed`, `retired` or `verified_done`) and whose events never reached `complete` gets no box and no events. A box also carries `reported_blocked: true` when its lane's newest status report is `blocked` and names its task (or names none), and `block_resolved: true` when that report names this task and has an `id`, the task is not itself `blocked`, and the latest decisions answering that report (`request_id` equal to the report's `id`, decided after it) are all `accepted`. Each lane also carries `agent_id` (`""` when the session record has none). A delivery record whose `history` is absent or `null` gets its stage steps from the recorded gates: `dispatched_at` → `investigating`; a decision whose `decision_type` or `type` starts with `g1` (or is `intake_and_g1`) with the verdict `accepted` → `implementation`; one starting with `g2` → `review`; `merged_at` or a `pr_merge`/`merge` decision with `merged` → `verification`; an accepted `post_merge`, `postmerge`, `post_merge_verification`, `post_merge_acceptance` or `completion_accepted` decision → `complete`; and last its `delivery_stage`, timed at `updated_at`, else `created_at`, but never earlier than the record's steps at a lower stage (steps at its own or a higher stage do not move it), or, with neither time valid, at the latest of the record's other step times (`dispatched` read as `investigating`; `verified`, `integration_verified` and `completed` as `complete`). Type and verdict are compared without case, a decision's time is `decided_at`, else `created_at`, and steps only move forward, so the box ends at the furthest station reached by any of these steps, `delivery_stage` included, and a `complete` stage exits only a box already at a station. A `delivery_stage` that is neither a station nor `complete` gives no box and no warning; a station or `complete` stage without any valid time gives no box and is reported once as `<path>: malformed factory event`. A `dispatched_at` or `merged_at` that is present but not a valid time, and a decision that would give a step but has no valid time, are left out and reported the same way, once per record. Events are ordered by recorded time: `enter` (first station stage), `move` (a later station), `refuse` (a decision with the verdict `changes_requested`, or `blocked` on a G1 or G2 decision, while the box is in the factory, with `gate` `g1`, `g2` or `report`) and `exit` (the first `complete` after the box entered). Each event has a stable `id`. Every `at` is the recorded time in UTC. A history entry or refusal with a malformed time is left out and reported once per record as `<path>: malformed factory event`; a `history` that is not a list is reported the same way. A task id found in more than one task record gets no box, and each of its records owned by a lane session is reported as `<path>: duplicate task identity`. A projection that cannot be produced returns `500 internal_error` with `Factory data could not be read`.
- Optional numeric query fields: `low`, `likely`, `high`, `review_multiplier`. Require `0 ≤ low ≤ likely ≤ high ≤ 1000` and `1 ≤ review_multiplier ≤ 1000`.
- `mode=demo` selects the isolated demo fixture. Team/Project/Epic filtering is browser-local; API returns the full snapshot.
- Errors: `{"error":{"code":"...","message":"..."}}` with fixed, code-written messages; exception text is written only to the server log. An invalid model value or mode returns `400 invalid_request`; a snapshot that cannot be produced returns `500 internal_error` with `Dashboard data could not be read`. Mutations return `405 read_only`. Requests the HTTP layer itself rejects (unsupported methods, malformed or over-long requests) carry the same body shape and security headers with `unsupported_method`, `bad_request` or `internal_error`; a `HEAD` reply has no body. Static assets are allowlisted. No arbitrary file-serving endpoint.


## Claude Code telemetry (opt-in)

`make telemetry-up` starts a local OpenTelemetry Collector (`otel/opentelemetry-collector-contrib:0.166.0`, pinned by digest; configuration `otel/collector.yaml`) in its own hardened container: port `127.0.0.1:4318` only, read-only root file system, all capabilities dropped, `no-new-privileges`, running as the dashboard's user. Its only writable mount is `<MAILBOX_ROOT>/telemetry/`, which `make telemetry-up` creates; the dashboard keeps its read-only mount. It refuses with `Telemetry needs a mailbox the dashboard can run as your user for; see README.` when the dashboard would run as the fallback user: the mailbox is owned by root or group 0, holds `.env` or `.env.local` (other than the standalone link), contains `.git`, holds this checkout, or has a `dashboard` directory outside it.

When `<MAILBOX_ROOT>/telemetry` is a real directory, the team launcher starts Claude Code sessions with `CLAUDE_CODE_ENABLE_TELEMETRY=1`, OTLP `http/json` logs and metrics to `http://127.0.0.1:4318`, `OTEL_METRICS_INCLUDE_ACCOUNT_UUID=false`, delta metrics temporality and `OTEL_RESOURCE_ATTRIBUTES` with `mailbox.project`, `mailbox.role` and, for workers, `mailbox.worker`. It removes inherited content flags (`OTEL_LOG_USER_PROMPTS`, `OTEL_LOG_ASSISTANT_RESPONSES`, `OTEL_LOG_TOOL_DETAILS`, `OTEL_LOG_TOOL_CONTENT`, `OTEL_LOG_RAW_API_BODIES` and similar) and per-signal exporter overrides. Codex and Copilot sessions are not changed. Telemetry is best effort: a session starts and runs normally when no collector listens. The collector keeps only `api_request`, `api_error` and `tool_result` events and the `claude_code.active_time.total` metric, and only an allow-list of attributes (session id, the mailbox attributes, token counts, cost, tool success); prompts, responses, tool parameters, e-mail and account attributes never reach the files, even when a content flag is set in Claude Code settings. Files rotate at 3 MB and are kept for at most 7 days and 40 backups. Existing mailboxes get the launcher change with `make setup`; sessions started before `telemetry/` existed report nothing until they are relaunched.

`make down` leaves the collector running; `make telemetry-down` stops and removes it. To roll back fully, run `make telemetry-down` and delete `<MAILBOX_ROOT>/telemetry/`; the launcher then leaves the environment unchanged and **Health** shows "No telemetry".

## Validation

The mailbox orchestrator's optional local CLI `dispatch_gate.py` reuses this graph projection for dependency eligibility and immutable execution receipts. It is not an HTTP mutation endpoint and is not invoked by the read-only web server. Its wrapper and mandatory worker protocol live in the containing mailbox workspace; no mailbox snapshots are packaged into the application repository. Run its tests with the normal test/coverage workflow. Its denial reasons are fixed texts: a record that cannot be parsed or read is reported as `Invalid JSON: <relative path>` or `Unreadable file: <relative path>`, a `scope.json` that is not a JSON object as `Malformed scope record: <relative path>`, any other unexpected record shape as `Mailbox record structure is malformed`, and a malformed UUID is denied with the same reason as a non-canonical one.

The workspace script `context_pack.py [--root <mailbox>] <node>` prints the same context pack for the orchestrator and for workers; it writes nothing and authorizes nothing. `receive.py` and `status_round.py collect` attach that pack themselves: every result carries `context` with `available`, `packs` keyed by `task:<id>` for the first 10 distinct tasks the run points at and `omitted` for the rest, and each request or `decisions_needed` entry whose task has a pack names it in `context_node`. When the context cannot be built they report `"available": false` and otherwise behave as before. `context_pack.py` and `dispatch_task.py` refuse to run without `--root` when no `projects.json` is found above them, so a copy inside an application checkout never treats `workspace/` as a mailbox; both report a failure with one fixed line on standard error.

The workspace scripts `new_task.py`, `reconcile_sessions.py`, `jira_sync.py`, `record_issue.py`, `aio_sync.py`, `ensure_structure.py`, `status_round.py` and `status_round_runner.py` end an anticipated failure with one fixed line and a non-zero exit status, without a traceback, library or service response text, or absolute paths. They publish records through a uniquely named temporary file that is synced before it is linked or renamed into place and never replace an existing record. `jira_sync.py` and `record_issue.py` read every documented `issues.json` format, write it back in the format they found and serialize updates of one Epic with a lock on its folder; `--epic` must be a single folder name under `epics/`, and `epics/` itself must not be a symbolic link. `jira_sync.py done` needs the canonical UUID of a pending request and refuses one that is already completed; it writes the applied status or estimate to the snapshots before it completes the request, so a failed snapshot update leaves the request pending. `estimate` needs a finite number of hours. A worklog for an issue whose start was applied is refused while another issue of one of its projects has an overlapping closed stay whose start was skipped and whose worklog is not queued yet, because that worklog is the only record of the neighbour's real In Progress time; queue the neighbour's worklog first. Two issues whose starts were both skipped do not block each other: until its worklog is queued, each counts for the other from the time its start was skipped, which can overstate the shared hours. A neighbour that is still In Progress after a skipped start does not block a worklog either and counts from the time its start was skipped, so when its real start was earlier the two worklogs together can exceed the working time. While `epics/` is a symbolic link, every `jira_sync.py` command that reads or writes the snapshots is refused. `reconcile_sessions.py retire` archives the messages addressed to either ID of the retired session. A takeover in `reconcile_sessions.py` keeps an earlier archived orphan record: the archive file gets a unique name when `archive/orphans-resolved/<task>.json` is taken, and the succession entry records it as `orphan_archive`. `retire` also records as orphaned each unfinished task of the retired project that has no lock while its task record's `owner_session_id` or `owner` names the retired session (`lock: null`, `owner_source: "task_record"`); a `takeover` of such a task creates its lock directory without replacing one and removes only that new empty directory when its owner record cannot be written. `reconcile_sessions.py sweep` records the same orphans for sessions retired earlier whose IDs are no longer registered and lists them in one `orphan_sweep` decision. Orphan records are published by linking, so an existing record is kept and listed as `already_orphaned`; unreadable records are listed under `skipped`. `aio_sync.py` takes the case folder from the manifest, either `epic_folder` and `story_folder` or `folder_path`, a non-empty list of folder names of any depth, and refuses an invalid `folder_path` with one fixed line; it accepts only an issue key such as `GEO-123` and a numeric `--sprint`, and uploads evidence, coverage and JUnit files only when each is a regular file, not a symbolic link, not named `.env*` in any letter case, and inside the mailbox root, a registered project's repository or a linked Git worktree of one (the worktree's `.git` file and the repository's `worktrees/<name>/gitdir` file must point at each other); its ledger records the revision of each run and the cycle it created, so another revision is recorded as a new run and a later rerun reuses the recorded cycle. `status_round.py request` publishes one non-executable `status_request` per registered worker and 15-minute UTC slot under a UUID derived from the slot, project and endpoint, so a repeated run in the same slot publishes nothing, and it archives each worker's older unanswered `status_request` (`superseded`, or `supersede_conflicts` when the archive name is taken; it needs `inbox/orchestrator/` to tell answered requests apart and otherwise ends with its mailbox line and archives nothing); `status_round.py collect` only reads the replies and lists missing workers, blocked workers' context and question, and incomplete blocked reports, and under `unresponsive` each worker that missed at least 4 consecutive collected rounds (by `collect.slot` in `status-rounds/`, at most 96 counted) while it owns an unfinished task, with `missed_rounds` and `task_ids`.

The workspace script `status_round_runner.py [--root <mailbox>] start --endpoint <orchestrator endpoint>` runs the orchestrator's 15-minute status round without an agent. It starts one detached runner process for the mailbox root, which runs `status_round.py request` for the current slot at once and then at every 15-minute UTC boundary, together with `collect` for the previous slot. `start` is idempotent: while a runner for the same endpoint runs, it starts no second one and changes no file; for another endpoint it is refused. `stop` ends the runner and prints `stopped`, or `not_running` when none runs. `status` only reads and prints `running`, `pid`, `endpoint`, `started_at`, `current_slot`, `last_slot`, `current_slot_recorded`, `last_tick_path`, `last_tick` and `last_tick_problem`, with paths relative to the mailbox root. The runner holds `.status-round-runner.lock` in the mailbox root for its whole life; that file is also its state (pid, endpoint, start time). The runner is bound to the orchestrator: `start` is refused while no orchestrator started by the team launcher holds `.copilot-mailbox-orchestrator.lock`, and the runner ends by itself at the first slot boundary where no process holds it. Each tick publishes one immutable record `status-rounds/<YYYYMMDDTHHMM00Z>.json` with `id`, `type` (`status_round_tick`), `slot`, `recorded_at`, `orchestrator_endpoint`, `request` (the result of `request`: `published`, `existing`, `skipped`, `superseded`, `supersede_conflicts`), `previous_slot`, `not_requested` (the workers that had no request in the previous slot; `collect` still lists them under `missing`), `collect` (the unfiltered result of `collect` with its context: `workers`, `missing`, `decisions_needed`, `incomplete`, `context`), `collect_omitted` (set, with `collect` null, when no worker was asked in the previous slot) and `errors` (each failed step with its fixed line; the field of that step is then null). A tick repeated in one slot touches no file. `current_slot_recorded` is false from a slot boundary until the runner has ticked (at most about 30 seconds plus the tick) and stays false when the record could not be published. Slots missed while the machine sleeps are not replayed, the runner is not restarted after a reboot or logout, and a running runner keeps the code it was started with, so run `stop` and `start` after updating an existing installation. Invalid arguments end with the fixed line and exit status 2.

The workspace script `watch_factory.py [--root <mailbox>] scan|tick|start [--dashboard-url http://127.0.0.1:<port>]` and `watch_factory.py [--root <mailbox>] stop|status` watch the factory; the URL may also use `localhost`, any other URL ends with `watch_factory: invalid arguments` and exit status 2. `scan` only reads and prints the current anomalies as JSON (`slot`, `status`, `anomalies` with `detector`, `subject`, `cause`, `evidence`); it takes `factory_health` from the dashboard code, so it uses the same freshness rule and thresholds. `start` starts one detached watcher for the mailbox root that is bound to no orchestrator and holds `.watch-factory.lock` for its whole life (pid, start time and dashboard URL, emptied when it ends); the first `start` prints `started`, a second one changes nothing and prints `running`; `stop` prints `stopped` or `not_running`; `status` only reads and prints JSON with `running`, `pid`, `started_at` and `last_slot`. A running watcher keeps the code it was started with, so run `stop` and `start` after updating an installation; it is not restarted after a reboot or logout. The watcher runs `tick` at once and at every 15-minute UTC slot: it prints `published`, or `existing` when the slot is already recorded, and publishes one immutable `watch-runs/<YYYYMMDDTHHMM00Z>.json` per slot (`id` = uuid5 of `watch-run|<slot>`, `type` `watch_run`, `slot`, `recorded_at`, `status` `ok` or `unknown`, `anomalies`, `counters` per `<detector>|<subject>` with `seen`, `clear`, `since` and `last_present`, and the `opened` and `resolved` incident ids); a repeated tick in one slot changes nothing. An incident opens after a detector has reported the same subject in N consecutive ticks and resolves after M consecutive ticks without it: `status_runner_stale` 2/2, `worker_unresponsive` 1/1, `task_orphaned` 1/1, `worker_blocked` 2/1 (only undecided `decisions_needed` of the newest collected slot), `dispatch_refused` 1/1 (the newest `dispatch` or `validate` audit of a task is a refusal), `dashboard_unreachable` 2/1 (the `/healthz` probe on the local loopback fails), `gate_request_waiting` 1/1 (a `g1_request`, `g2_request`, `baseline_report_and_g1_request` or `gate_request` in `inbox/orchestrator/`, not archived and with a UUID `task_id`, has no matching decision under `decisions/` 60 minutes after its `created_at`; subject `<task-id>/<request-id>`) and `telemetry_errors` 1/1 (a session in `factory_health.telemetry` with a project, active in the last 30 minutes, has at least 5 `api_errors` plus `tool_failures`, at least half of its `api_requests` plus `tool_results`; subject `<project>/<session-id>`). When the orchestrator's decision records cannot be read, only `gate_request_waiting` keeps its state for that tick. While the status round runner is not fresh, the two worker detectors keep their state. When the dashboard code cannot be loaded or computed, `scan` prints `{"status": "unknown", "reason": "code_not_loaded"}` and `tick` records the slot with `status` `unknown` and unchanged counters; both then end with `watch_factory: the dashboard code could not be loaded` and exit status 1. Opening publishes `incidents/<id>/opened.json` (`id` = uuid5 of detector, subject and `first_seen`, `type` `incident_opened`, `detector`, `subject`, `first_seen`, `anomaly_since`, `cause`, `evidence`, `recorded_at`); resolving publishes `incidents/<id>/resolved.json` (`type` `incident_resolved`, the same identity fields, `last_seen`, `resolved_at` and `duration_minutes` from `anomaly_since` to `resolved_at`). Records are published by linking under a lock on `incidents/.lock`, so none is ever replaced. The demo data holds no incidents or watch-runs. The `mailbox-watcher` skill reports these incidents to the user and is installed with the other skills.

`receive.py` also returns `incidents`: each open incident (a canonical UUID folder under `incidents/` that is not a symlink, whose `opened.json` has `type` `incident_opened` and the folder's `id`, and that has no `resolved.json`) as `{"id", "path", "detector", "subject", "first_seen", "step": "review_incident"}`, with and without `--active-goal` and without changing `state`; an absent or unreadable `incidents/` gives an empty list. The same cycle checks for concrete pending work. Each open incident also becomes a coordinator reminder of kind `incident` and step `review_incident` for `incidents/<id>/opened.json`, repeated each slot until the orchestrator records `wake-ack`. When the dispatch gate code cannot be loaded, the tick record lists `{"step": "dispatch_gate", "reason": "dispatch gate could not be loaded"}` under `errors`. It finds addressed worker or coordinator records, validated archived assignments that still need reconciliation, unfinished effects of accepted decisions, and pending Jira operations owned by the active coordinator. It preserves the status requests and previous-slot collection. A reminder points to the existing record and carries no execution or Jira authority.

In `status_round_runner.py status`, read `last_tick.wake` when present. A row names `route` and `endpoint`, `task_id` or `issue_key`, and the exact `record_id` and `record_path`. `publication` records whether the reminder was written, `notification` whether the host accepted delivery, and `wake` whether a turn was confirmed. A fixed `reason` explains unconfirmed or skipped delivery, and a correlated participant acknowledgment appears as `acknowledged_at`. Host acceptance can precede a confirmed turn. The status command includes receipt evidence that arrived after the immutable tick. The same action is claimed at most once per endpoint and slot. A later slot can remind again while the action is still pending without correlated progress.

Use `status_round_runner.py wake-control --endpoint <UUID> --state active|paused|stopped|status-only` to record an explicit instruction. The coordinator's hold suspends reminders for its goal. A worker's hold applies to that worker. Restarting the status runner preserves those controls. After a reminder actually begins processing, its addressed recipient can record progress with `wake-ack --route <project-or-orchestrator> --endpoint <UUID> --id <reminder UUID>`. The gate and Jira procedures continue in the addressed participant's session. [Host delivery and fallbacks](workspace/.agents/skills/mailbox-orchestrator/references/host-adapters.md#scheduled-work-reminders)

### Continue the active goal after accepting completion

At intake, the coordinator records its endpoint, a goal UUID and the ordered issue or task scope, and in the same turn dispatches every dependency-eligible scope entry whose phase is already authorized, without waiting for a completion. The coordinator passes its reviewed completion decision to `next_work.py accept`, which records acceptance, checks the released worker and dispatches eligible work in the same turn. The next 15-minute tick runs the same inspection. An existing implementation assignment requires an accepted G1 for the same worker, plan and branch. A scoped issue without a prepared task can produce a bounded investigation/G1 or verification assignment. In runner status, `last_tick.next_work` contains the reason, eligible opportunities and blocked candidates. A next-work reminder identifies the accepted completion, released endpoint, candidate and phase. Inspect its `notification` and `wake` fields separately. A later tick can retry while the opportunity is outstanding, including after a wake acknowledgment. The coordinator dispatches through the dependency gate and the worker validates the published message. The commands and phase restrictions are in the [next-work protocol](workspace/.agents/skills/mailbox-orchestrator/references/next-work.md).

### Update an existing mailbox

After pulling the dashboard checkout, run setup with `mailbox` set to the absolute mailbox directory:

```sh
make setup MAILBOX_ROOT="$mailbox"
```

Setup upgrades the mailbox in this order:

1. When the status round runner is running, setup records its endpoint and stops it before any mailbox file is replaced. When its status cannot be read or it cannot be stopped, setup ends with `Cannot check or stop the status round runner. …` before changing the mailbox: stop the orchestrator, wait for the next 15-minute boundary, when the runner ends by itself, and run setup again. If that line repeats, run `status_round_runner.py --root "$mailbox" status` and fix what it reports.
2. It replaces every mailbox skill script (`.agents/skills/mailbox-*/scripts/*.py`) that differs from the checkout, so the runner and its sibling modules always match.
3. It updates the orchestrator's `SKILL.md` and `references/*.md` and keeps their local edits: a three-way merge against the published version the installed copy came from, found in the checkout's Git history. Where a local edit overlaps a changed part, the new text wins and setup prints `NOTE: Local edits in <file> could not all be kept; review the backup in <directory>.` The same note appears when the checkout has no Git history to merge with, and the new version is installed.
4. It runs `reconcile_sessions.py sweep --by setup` once, which records orphans of sessions retired earlier and prints its result. A repeated sweep records nothing.
5. It starts the runner again for the recorded endpoint, before the images are built. If setup stops between steps 1 and 5, including when interrupted, it prints `The status round runner was stopped for the update and is not running. Start it from the orchestrator.`
6. It rebuilds the images and recreates a running dashboard with the new code. A stopped dashboard is left for `team` to start.

Every replaced script or document is first saved in a new private directory under `.team-runtime-backups/`. Repeating setup on an up-to-date mailbox creates no further backup. Local instructions (`AGENTS.md`, `CLAUDE.md`), templates, agent profiles and the other skills' documents are preserved; merge changes to them by hand. The changed dependency gate invalidates pre-upgrade receipt fingerprints. Reconcile outstanding envelopes through the existing stale-dispatch procedure before issuing fresh work.

Include the receiving procedure of `references/next-work.md` in the local worker instructions. For installations predating wake controls, also merge the wake-control instructions from the workspace template. Restart running participants to load the updated host listener and instructions. When no runner was running during setup, start it after registering the current coordinator and recording the active goal, with `orchestrator` set to the coordinator endpoint:

```sh
scripts=.agents/skills/mailbox-orchestrator/scripts
python3 "$mailbox/$scripts/status_round_runner.py" --root "$mailbox" start --endpoint "$orchestrator"
python3 "$mailbox/$scripts/status_round_runner.py" --root "$mailbox" status
```


```sh
make setup
make doctor
make check
make coverage
make up
make health
```

Tests use temporary directories and synthetic data; they never mutate live mailbox state. Workflow tests cover dependency/configuration failures, environment precedence, configuration preservation, setup repeatability and demo isolation. Browser verification covers filters, model edits, cycles, unresolved nodes, narrow viewport, source warnings and safe text rendering. Local development evidence is excluded from the public repository.

The Team setup workflow runs installation and diagnosis regressions on macOS and Ubuntu. Its Windows job exercises the PowerShell command registration and diagnostics on a Windows runner. Interactive sessions inside WSL 2 require a separate end-to-end check. [Team setup workflow](.github/workflows/team-setup.yml)

## License

[MIT](LICENSE) — copyright 2026 Petar Nenov.

### Third-party libraries

The Factory page is built with Unity 6000.6.11f1 (Universal Render Pipeline 17.6.0) under the Unity Personal licence (<https://unity.com/legal/editor-terms-of-service/software>); the Unity runtime in `static/unity/Build/` is not covered by this repository's licence, and the view starts with the Unity splash screen. The build is served by the dashboard itself and the page loads nothing from the network; the Content-Security-Policy adds only `'wasm-unsafe-eval'` to `script-src` for it. The Unity project is in `unity/FactoryFloor3D/`. Its EditMode tests and the WebGL build run on a host with that Unity version installed, in batch mode: `Unity -batchmode -nographics -projectPath unity/FactoryFloor3D -runTests -testPlatform EditMode` and `Unity -batchmode -nographics -projectPath unity/FactoryFloor3D -executeMethod Factory.Editor.FactoryBuild.BuildWebGL`, which writes `static/unity/Build/`.


### Implementation process orientation

The Overview adds process-stage counts, Now / Blocked / Next triage, a verification queue and changes since the previous comparable browser snapshot. Jira keys open a shared detail panel with the recorded baseline, remaining work, explicit owner, original acceptance criteria, per-criterion evidence and revision trace. Missing ownership, criterion coverage and revision evidence remain unknown. The source Jira status stays independent from the local process stage and blockers.

Process stages are `uninvestigated`, `investigating`, `ready`, `implementation`, `review`, `verification`, `complete` and `unknown`. The workspace protocol records them in one field, `delivery_stage` of `deliveries/<task-id>.json`, at each gate: dispatch → `investigating`, baseline accepted for an implementation-bound task or an execution task created after G1 → `ready`, G1 accepted or that task's gated dispatch → `implementation`, G2 submitted → `review`, PR merged → `verification`, accepted post-merge verification → `complete`. A legacy `delivery_phase` is not read by the dashboard. A partial baseline means an initial assessment exists and investigation is incomplete; a reported complete baseline is a verification candidate. Only the existing strict issue verification permits Complete. Ready and Next are recorded stages/suggestions, not permission to execute: dependency, ownership, loop and quota checks still apply.

Search combines with Project / Epic / Team. The URL retains filters, search, view, graph mode and focused issue; unavailable values must be explicitly reported. Graph focus uses canonical relationships and keeps external context separate from scoped totals. Freshness labels distinguish source Jira updates, worker reports (or explicitly labeled linked-task update proxies), evidence times and dashboard read time; missing, invalid and future timestamps do not imply freshness or worker availability.

Changes are browser-local comparisons, separated by live/demo mode and comparable filter/search scope. They report observed completion, stage, blocker and scope changes with previous metadata for removals. The first visit has no comparison baseline. **Hide completed** changes only what is displayed: project cards, membership and the comparison snapshot are computed from the selected scope before completed items are hidden. Comparison baselines stored by an earlier version are discarded once. Storage failures and incompatible data are explicit; opening details or changing graph presentation does not consume a comparison. The server and mailbox stay read-only.


Issue records may provide an explicit `delivery` object. Supported fields include `stage`, `existing_work`, `remainder`, `owner`, `next_action`, `criteria` (`text`, `status`, `evidence`), `verification` (`verifier`, `evidence`, `reason`), `trace` and `freshness`. Trace is keyed by `written`, `reviewed`, `integrated` and `tested_integrated`; each entry supplies `revision`, `evidence` and optional `at`. Integrated verification requires a recorded integrated revision and a matching tested revision, both with evidence. A trace claim never changes issue verification or proves deployment. Structured criterion results require their own evidence to be displayed as passed; original acceptance text remains available when structured coverage is absent.

The projection also preserves existing `baseline_status`, `baseline_assessment`, `acceptance_criteria` and explicit ownership/verification timestamps. Source metadata conflicts remain visible instead of selecting the most advanced claim. Producers should record actual outcomes and artifact references in their owned coordination records; the dashboard does not invent or write those records.

Process-data conflicts, and read failures of `deliveries/<task>.json` or `jira-sync/worked-so-far.json`, are returned in `delivery_warnings`, separately from authoritative graph warnings; they do not grant or remove dispatch eligibility. Changes to the display helper still invalidate old dispatch receipts through the code fingerprint. A total whose individually valid values sum beyond the floating-point range is returned as `null`: `estimate`, `remaining_estimate` and `actual_machine_hours` of `totals` and of each Epic and project `progress`, and a project's `allocated_estimate`. A low/likely/high range is `null` as a whole when any of its three sums overflows, and each field is decided on its own. `delivery_warnings` then carries `Estimate or measured-hour totals exceed the supported number range; the affected totals are unavailable` once per response.


### Ownership roles

Jira assignee, implementation owner and recorded execution owner are separate roles. An explicitly fetched `jira_assignee: null` means **Unassigned in Jira**; an absent assignee field means **Not loaded**, while malformed or contradictory ownership metadata means **Conflicting records**. The assignee retrieval timestamp and source describe this field snapshot independently from the issue status/acceptance snapshot. Jira ownership is never inferred from an Epic parent, a local agent or affected projects.

`implementation_owner` identifies the explicitly recorded implementation responsibility. Execution ownership comes from linked local tasks' `owner` or `owner_session_id`, with task/project/source context. Multiple recorded workers remain inspectable; a recorded session ID is not proof that the worker is currently active. Missing local responsibility is **Not recorded**, rather than a claim that nobody owns the Jira issue. Legacy local `owner` records remain local ownership and never become a Jira assignee.

Local enrichment may fetch only ownership fields read-only from Jira and preserve the imported issue scope, statuses, parents and acceptance criteria. Such a partial refresh does not make the full Jira snapshot newer and never changes Jira assignment.

Issue detail prioritizes the process summary, next action and compact ownership cards. Recorded sources, observations and full worker identities remain available in expandable audit sections. Existing and remaining work are visually separated; presentation does not change recorded stages, assignments or completion evidence.

### Acceptance criteria presentation

Issue details display acceptance criteria as numbered cards with explicit recorded outcomes and expandable evidence references. The coverage counter counts criteria with recorded evidence, independently of their outcomes; it is not a completion percentage. Green outcome styling requires a recorded passing outcome and evidence. Failed or blocked outcomes receive warning styling; other outcomes remain neutral.

When structured criteria are unavailable, the original text is displayed as source scenarios split at numbered headings (including `1:`, `1.` and `1)`), with blank-line or bullet boundaries as a fallback. These excerpts are labeled **Not assessed** and do not establish criterion coverage. When structured criteria exist, the original acceptance text remains available in an expandable section. Missing criteria and missing evidence are explicit. The cards support light/dark themes and narrow screens, and preserve the dashboard's read-only verification semantics.

Scenario cards distinguish the title and Given / When / Then / And / But steps with compact labeled rows. Source preambles and other text remain visible; textual splitting is presentation only and does not create structured verification records.
