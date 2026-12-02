using System;
using System.Collections;
using System.Collections.Generic;
using Factory.Audio;
using Factory.Data;
using Factory.Floor;
using UnityEngine;

namespace Factory.Choreography
{
    /// <summary>
    /// Runtime bootstrap of the 3D factory: it attaches itself to FactoryRoot, listens to the host bridge,
    /// fetches /api/factory, builds the floor and cast for the visible plan, plays the new steps and reports to the host.
    /// </summary>
    [DisallowMultipleComponent]
    public sealed class FactoryDirector : MonoBehaviour
    {
        public const string RootName = "FactoryRoot";

        [SerializeField] string editorBaseUrl = string.Empty;

        readonly FactoryPlayback playback = new FactoryPlayback();
        static readonly System.Random Dice = new System.Random();

        readonly BossKickSchedule kickSchedule = new BossKickSchedule();
        FactoryBridge bridge;
        FactoryApiClient client;
        CameraRig cameraRig;
        HoverTooltip tooltip;
        FactoryScene scene;
        FactoryPlan fullPlan;
        string appliedScopeKey = string.Empty;
        int fetchTicket;
        bool shown;
        bool refreshWhileHidden;
        bool secretaryRequested;
        bool kickRequested;
        bool buttonScene;

        bool Running => shown && bridge != null && !bridge.Paused;

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        static void Attach()
        {
            GameObject root = GameObject.Find(RootName);
            if (root != null && root.GetComponent<FactoryDirector>() == null)
            {
                root.AddComponent<FactoryDirector>();
            }
        }

        internal FactoryScene Scene => scene;
        internal FactoryPlayback Playback => playback;
        internal FactoryPlan FullPlan => fullPlan;
        internal bool Shown => shown;
        internal int FetchTicket => fetchTicket;

        /// <summary>When the secretary drops by next; tests replace it to control the wait.</summary>
        internal SecretarySchedule VisitSchedule { get; set; } = new SecretarySchedule(() => (float)Dice.NextDouble());

        /// <summary>Which of n lanes the owner kicks when the page asks; tests replace it to choose the lane.</summary>
        internal Func<int, int> PickLane { get; set; } = count => Dice.Next(count);

        /// <summary>The factory's sound switch; null until Begin, tests set one with a recording output.</summary>
        internal FactorySound Sound { get; set; }

        /// <summary>Runs a fetch routine; tests replace it to drive the routine synchronously.</summary>
        internal Action<IEnumerator> RoutineRunner { get; set; }

        void Start()
        {
            // Without a host page (Editor play mode) nobody sends SetShown, so the Editor starts shown.
            Begin(FindBridge(), new FactoryApiClient(editorBaseUrl), Application.isEditor);
        }

        internal void Begin(FactoryBridge hostBridge, FactoryApiClient apiClient, bool startShown)
        {
            bridge = hostBridge;
            client = apiClient;
            Sound = new FactorySound(new UnityAudioOutput(gameObject));
            BindCamera();
            Subscribe();

            shown = startShown || bridge.Shown;
            ApplyVisibility();
            if (shown)
            {
                BeginFetch();
            }
        }

        void OnDestroy()
        {
            Unsubscribe();
            DisposeScene();
        }

        void Update()
        {
            Tick(Time.deltaTime);
        }

        internal void Tick(float deltaSeconds)
        {
            if (scene == null)
            {
                return;
            }
            float delta = StepTiming.ChoreoDelta(deltaSeconds, bridge.Speed, Running);
            scene.Tick(delta, cameraRig != null ? cameraRig.Yaw : 0f);
            PlayRequestedScenes();
            SendBossToUnresponsiveWorkers(deltaSeconds);
            SendSecretaryToTheBoss(deltaSeconds);
        }

        bool ButtonSceneRuns => buttonScene && (scene.Boss.Busy || scene.Visit.Busy);

        /// <summary>
        /// The page's buttons: a request calls off an automatic tour or visit and starts at once, the kick before the
        /// visit; it waits only for a delivery step or for a scene an earlier click started.
        /// </summary>
        void PlayRequestedScenes()
        {
            if (scene.Replaying)
            {
                DropRequests();
                return;
            }
            buttonScene = ButtonSceneRuns;
            if (!Running || scene.Player.Busy || buttonScene || !(kickRequested || secretaryRequested))
            {
                return;
            }
            scene.Boss.Cancel();
            scene.Visit.Cancel();
            buttonScene = true;
            if (kickRequested)
            {
                kickRequested = false;
                scene.Boss.Start(new[] { KickedLaneIndex() });
            }
            else
            {
                secretaryRequested = false;
                scene.Visit.Start();
            }
        }

        /// <summary>A random unresponsive lane when there is one, otherwise a random drawn lane.</summary>
        int KickedLaneIndex()
        {
            List<string> unresponsive = UnresponsiveLaneIds(scene.Plan);
            if (unresponsive.Count > 0)
            {
                return scene.LaneIndex(unresponsive[PickLane(unresponsive.Count)]);
            }
            return PickLane(scene.Plan.Lanes.Count);
        }

        void DropRequests()
        {
            secretaryRequested = false;
            kickRequested = false;
            buttonScene = false;
        }

        void OnSecretaryRequested()
        {
            secretaryRequested = true;
        }

        void OnKickRequested()
        {
            kickRequested = true;
        }

        void OnSoundChanged(bool on)
        {
            Sound?.SetOn(on);
        }

        /// <summary>In the current state, once a minute per unresponsive lane, the office owner goes to kick its worker.</summary>
        void SendBossToUnresponsiveWorkers(float realSeconds)
        {
            if (!Running || scene.Replaying || scene.Boss == null)
            {
                return;
            }
            kickSchedule.Advance(realSeconds);
            if (scene.Boss.Busy || scene.Player.Busy || scene.Visit.Busy)
            {
                return;
            }
            List<string> due = kickSchedule.TakeDue(UnresponsiveLaneIds(scene.Plan));
            var laneIndexes = due.ConvertAll(laneId => scene.LaneIndex(laneId));
            scene.Boss.Start(laneIndexes);
        }

        /// <summary>In the current state, now and then at random, the secretary brings the office owner its machine oil.</summary>
        void SendSecretaryToTheBoss(float realSeconds)
        {
            if (!Running || scene.Replaying || scene.Visit == null)
            {
                return;
            }
            VisitSchedule.Advance(realSeconds);
            if (scene.Visit.Busy || scene.Boss.Busy || scene.Player.Busy)
            {
                return;
            }
            if (VisitSchedule.TakeDue())
            {
                scene.Visit.Start();
            }
        }

        static List<string> UnresponsiveLaneIds(FactoryPlan plan)
        {
            var laneIds = new List<string>();
            foreach (FactoryLane lane in plan.Lanes)
            {
                if (lane.Unresponsive)
                {
                    laneIds.Add(lane.SessionId);
                }
            }
            return laneIds;
        }

        static FactoryBridge FindBridge()
        {
            var found = FindAnyObjectByType<FactoryBridge>();
            if (found != null)
            {
                return found;
            }
            return new GameObject(FactoryBridge.ObjectName).AddComponent<FactoryBridge>();
        }

        void BindCamera()
        {
            GameObject holder = GameObject.Find(CameraRig.ObjectName);
            Camera camera = holder != null ? holder.GetComponent<Camera>() : Camera.main;
            if (camera == null)
            {
                Debug.LogWarning("FactoryDirector: no camera found; the floor will not be framed.");
                return;
            }
            cameraRig = camera.GetComponent<CameraRig>();
            if (cameraRig == null)
            {
                cameraRig = camera.gameObject.AddComponent<CameraRig>();
            }
            tooltip = gameObject.AddComponent<HoverTooltip>();
            tooltip.Bind(camera);
        }

        void Subscribe()
        {
            bridge.ModeChanged += OnModeChanged;
            bridge.ThemeChanged += OnThemeChanged;
            bridge.ShownChanged += OnShownChanged;
            bridge.RefreshRequested += BeginFetch;
            bridge.PauseChanged += OnClockChanged;
            bridge.SpeedChanged += OnSpeedChanged;
            bridge.ReplayRequested += OnReplayRequested;
            bridge.ScopeChanged += OnScopeChanged;
            bridge.SoundChanged += OnSoundChanged;
            bridge.SecretaryRequested += OnSecretaryRequested;
            bridge.KickRequested += OnKickRequested;
        }

        void Unsubscribe()
        {
            if (bridge == null)
            {
                return;
            }
            bridge.ModeChanged -= OnModeChanged;
            bridge.ThemeChanged -= OnThemeChanged;
            bridge.ShownChanged -= OnShownChanged;
            bridge.RefreshRequested -= BeginFetch;
            bridge.PauseChanged -= OnClockChanged;
            bridge.SpeedChanged -= OnSpeedChanged;
            bridge.ReplayRequested -= OnReplayRequested;
            bridge.ScopeChanged -= OnScopeChanged;
            bridge.SoundChanged -= OnSoundChanged;
            bridge.SecretaryRequested -= OnSecretaryRequested;
            bridge.KickRequested -= OnKickRequested;
        }

        void OnModeChanged(string mode)
        {
            BeginFetch();
        }

        void OnThemeChanged(string theme)
        {
            if (scene != null)
            {
                FloorTheme parsed = FloorLayout.ParseTheme(theme);
                scene.ApplyTheme(parsed);
                if (cameraRig != null)
                {
                    cameraRig.ApplyTheme(parsed);
                }
            }
        }

        void OnShownChanged(bool isShown)
        {
            shown = isShown;
            ApplyVisibility();
            if (shown && (scene == null || refreshWhileHidden))
            {
                BeginFetch();
            }
        }

        void OnClockChanged(bool paused)
        {
            ApplyClock();
        }

        void OnSpeedChanged(float speed)
        {
            ApplyClock();
        }

        /// <summary>A hidden view pauses every clock, stops drawing and ignores hover.</summary>
        void ApplyVisibility()
        {
            if (cameraRig != null)
            {
                cameraRig.SetRendering(shown);
            }
            if (tooltip != null)
            {
                tooltip.SetActive(shown);
            }
            ApplyClock();
        }

        void ApplyClock()
        {
            Sound?.SetRunning(Running);
            if (scene != null)
            {
                scene.ApplyClock(bridge.Speed, Running);
            }
        }

        // ---- data ----

        void BeginFetch()
        {
            if (!shown)
            {
                refreshWhileHidden = true;
                return;
            }
            refreshWhileHidden = false;
            fetchTicket++;
            Run(FetchRoutine(fetchTicket));
        }

        void Run(IEnumerator routine)
        {
            if (RoutineRunner != null)
            {
                RoutineRunner(routine);
                return;
            }
            StartCoroutine(routine);
        }

        internal IEnumerator FetchRoutine(int ticket)
        {
            if (fullPlan == null)
            {
                Report(ChoreoStatus.Loading);
            }
            FactoryFetchResult result = null;
            yield return client.Fetch(bridge.Mode, fetched => result = fetched);
            OnFetched(ticket, result);
        }

        internal void OnFetched(int ticket, FactoryFetchResult result)
        {
            if (ticket != fetchTicket)
            {
                return;
            }
            if (!shown)
            {
                refreshWhileHidden = true;
                return;
            }
            if (result == null || !result.Ok)
            {
                Report(result != null ? result.StatusKey : ChoreoStatus.Unavailable);
                return;
            }
            Adopt(result.Plan);
        }

        void Adopt(FactoryPlan full)
        {
            FactoryScope scope = bridge.Scope;
            bool firstLoad = FactoryPlayback.IsFirstLoad(fullPlan, full);
            string previousReplay = playback.ReplayId;
            if (firstLoad || (playback.Replaying && !ReplayRules.IsAvailable(full, scope, playback.ReplayId)))
            {
                playback.ShowCurrentState(full);
            }
            else if (!playback.Replaying)
            {
                playback.MarkHiddenPlayed(full, scope);
            }
            fullPlan = full;
            appliedScopeKey = scope.Key;

            FactoryPlan visible = scope.VisiblePlan(full, playback.ReplayId);
            if (firstLoad || previousReplay != playback.ReplayId || !ContinueScene(visible))
            {
                Rebuild(visible);
            }
            else
            {
                Report(ReplayRules.StatusKey(playback.Replaying));
            }
        }

        /// <summary>True when the drawn scene already shows the incoming plan; new replay steps are appended while it still plays.</summary>
        bool ContinueScene(FactoryPlan visible)
        {
            if (scene == null || !playback.IsSameScene(visible, scene.Plan))
            {
                return false;
            }
            int known = scene.Plan.Steps.Count;
            if (visible.Steps.Count > known)
            {
                if (!playback.Replaying || scene.Player.FinishedCount == known)
                {
                    return false;
                }
                scene.Player.Enqueue(Slice(visible.Steps, known));
            }
            scene.Plan = visible;
            return true;
        }

        static List<FactoryStep> Slice(IReadOnlyList<FactoryStep> steps, int from)
        {
            var tail = new List<FactoryStep>();
            for (int index = from; index < steps.Count; index++)
            {
                tail.Add(steps[index]);
            }
            return tail;
        }

        // ---- replay and scope ----

        void OnReplayRequested(string taskId)
        {
            if (fullPlan == null)
            {
                return;
            }
            if (ReplayRules.IsAvailable(fullPlan, bridge.Scope, taskId))
            {
                playback.StartReplay(taskId);
            }
            else
            {
                playback.ShowCurrentState(fullPlan);
            }
            Rebuild(bridge.Scope.VisiblePlan(fullPlan, playback.ReplayId));
        }

        void OnScopeChanged(FactoryScope scope)
        {
            if (fullPlan == null || scope.Key == appliedScopeKey)
            {
                return;
            }
            appliedScopeKey = scope.Key;
            bool keepsReplay = playback.Replaying && ReplayRules.IsAvailable(fullPlan, scope, playback.ReplayId);
            if (keepsReplay)
            {
                Report(ReplayRules.StatusKey(true));
                return;
            }
            playback.ShowCurrentState(fullPlan);
            Rebuild(scope.VisiblePlan(fullPlan, string.Empty));
        }

        // ---- scene ----

        void Rebuild(FactoryPlan visible)
        {
            DisposeScene();
            if (visible.Lanes.Count == 0)
            {
                DropRequests();
                Report(ChoreoStatus.Empty);
                return;
            }
            try
            {
                BuildScene(visible);
            }
            catch (Exception exception)
            {
                Debug.LogWarning("FactoryDirector: building the scene failed: " + exception);
                DisposeScene();
                DropRequests();
                Report(ChoreoStatus.Invalid);
                return;
            }
            ApplyClock();
            Report(ReplayRules.StatusKey(playback.Replaying));
        }

        void BuildScene(FactoryPlan visible)
        {
            FloorTheme theme = FloorLayout.ParseTheme(bridge.Theme);
            scene = FactoryScene.Build(visible, transform, theme, playback.Replaying);
            scene.Sound = (ISoundSink)Sound ?? NoSound.Instance;
            scene.StepFinished += OnStepFinished;
            FactorySplit split = playback.Split(visible);
            List<FactoryBoxState> state = FactoryAdvance.StateAfter(visible.Boxes, split.Played, split.Played.Count);
            scene.Start(state, split.Fresh, split.Played.Count);
            if (cameraRig != null)
            {
                cameraRig.ApplyTheme(theme);
                cameraRig.Frame(scene.Floor.WorkBounds, scene.Floor.Bounds);
            }
        }

        void OnStepFinished(FactoryStep step)
        {
            playback.MarkPlayed(step.Id);
        }

        void DisposeScene()
        {
            if (scene == null)
            {
                return;
            }
            scene.StepFinished -= OnStepFinished;
            scene.Dispose();
            scene = null;
        }

        void Report(string statusKey)
        {
            IReadOnlyList<FactoryTaskRef> tasks = fullPlan != null
                ? ReplayRules.Tasks(fullPlan, bridge.Scope)
                : new List<FactoryTaskRef>();
            bridge.Report(statusKey, tasks);
        }
    }
}
