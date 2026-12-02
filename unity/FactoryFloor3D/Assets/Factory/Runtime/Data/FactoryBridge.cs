using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using Factory.Core;
using UnityEngine;

namespace Factory.Data
{
    public readonly struct FactoryTaskRef
    {
        public readonly string TaskId;
        public readonly string Title;

        public FactoryTaskRef(string taskId, string title)
        {
            TaskId = taskId;
            Title = title;
        }
    }

    /// <summary>
    /// Host bridge. The page calls unityInstance.SendMessage("FactoryBridge", method, string);
    /// valid input updates the current state and raises an event; invalid input is ignored with a warning.
    /// </summary>
    public sealed class FactoryBridge : MonoBehaviour
    {
        public const string ObjectName = "FactoryBridge";

#if UNITY_WEBGL && !UNITY_EDITOR
        [DllImport("__Internal")]
        private static extern void FactoryBridge_Report(string json);
#endif

        public string Mode { get; private set; } = FactoryConstants.ModeLive;
        public string Theme { get; private set; } = FactoryConstants.ThemeLight;
        public bool Shown { get; private set; }
        public bool Paused { get; private set; }
        public float Speed { get; private set; } = FactorySpeed.Default;
        public string ReplayTaskId { get; private set; } = string.Empty;
        public FactoryScope Scope { get; private set; } = FactoryScope.Open;
        public bool SoundOn { get; private set; }

        public event Action<string> ModeChanged;
        public event Action<string> ThemeChanged;
        public event Action<bool> ShownChanged;
        public event Action RefreshRequested;
        public event Action<bool> PauseChanged;
        public event Action<float> SpeedChanged;
        public event Action<string> ReplayRequested;
        public event Action<FactoryScope> ScopeChanged;
        public event Action<bool> SoundChanged;
        public event Action SecretaryRequested;
        public event Action KickRequested;

        private void Awake()
        {
            gameObject.name = ObjectName;
        }

        public void SetMode(string mode)
        {
            if (mode != FactoryConstants.ModeLive && mode != FactoryConstants.ModeDemo) { Ignore("SetMode"); return; }
            Mode = mode;
            ModeChanged?.Invoke(mode);
        }

        public void SetTheme(string theme)
        {
            if (theme != FactoryConstants.ThemeLight && theme != FactoryConstants.ThemeDark) { Ignore("SetTheme"); return; }
            Theme = theme;
            ThemeChanged?.Invoke(theme);
        }

        public void SetShown(string flag)
        {
            if (!TryParseFlag(flag, out bool shown)) { Ignore("SetShown"); return; }
            Shown = shown;
            ShownChanged?.Invoke(shown);
        }

        public void Refresh(string unused)
        {
            RefreshRequested?.Invoke();
        }

        public void Pause(string flag)
        {
            if (!TryParseFlag(flag, out bool paused)) { Ignore("Pause"); return; }
            Paused = paused;
            PauseChanged?.Invoke(paused);
        }

        public void SetSpeed(string value)
        {
            Speed = FactorySpeed.Parse(value);
            SpeedChanged?.Invoke(Speed);
        }

        /// <summary>An empty id returns to the current-state view.</summary>
        public void Replay(string taskId)
        {
            ReplayTaskId = taskId ?? string.Empty;
            ReplayRequested?.Invoke(ReplayTaskId);
        }

        public void SetScope(string json)
        {
            if (!FactoryScope.TryParse(json, out FactoryScope scope)) { Ignore("SetScope"); return; }
            Scope = scope;
            ScopeChanged?.Invoke(scope);
        }

        public void SetSound(string flag)
        {
            if (!TryParseFlag(flag, out bool on)) { Ignore("SetSound"); return; }
            SoundOn = on;
            SoundChanged?.Invoke(on);
        }

        /// <summary>The page's "Call secretary" button; the argument is unused.</summary>
        public void CallSecretary(string unused)
        {
            SecretaryRequested?.Invoke();
        }

        /// <summary>The page's "Kick a worker" button; the argument is unused.</summary>
        public void KickWorker(string unused)
        {
            KickRequested?.Invoke();
        }

        /// <summary>Sends {"status":key,"tasks":[{"task_id","title"}]} to the page; a no-op outside WebGL players.</summary>
        public void Report(string statusKey, IReadOnlyList<FactoryTaskRef> tasks)
        {
#if UNITY_WEBGL && !UNITY_EDITOR
            FactoryBridge_Report(ReportJson(statusKey, tasks));
#endif
        }

        public static string ReportJson(string statusKey, IReadOnlyList<FactoryTaskRef> tasks)
        {
            var items = new List<string>();
            foreach (FactoryTaskRef task in tasks ?? Array.Empty<FactoryTaskRef>())
            {
                items.Add("{\"task_id\":" + MiniJson.Quote(task.TaskId) + ",\"title\":" + MiniJson.Quote(task.Title) + "}");
            }
            return "{\"status\":" + MiniJson.Quote(statusKey) + ",\"tasks\":[" + string.Join(",", items) + "]}";
        }

        public static bool TryParseFlag(string flag, out bool value)
        {
            value = flag == "1";
            return flag == "1" || flag == "0";
        }

        private static void Ignore(string method)
        {
            Debug.LogWarning("FactoryBridge." + method + " ignored an invalid argument.");
        }
    }
}
