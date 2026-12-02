using System;
using System.Linq;
using System.Reflection;
using System.Runtime.ExceptionServices;
using Factory.Choreography;
using Factory.Data;
using Factory.Floor;
using UnityEngine;
using UnityEngine.Rendering;

namespace Factory.Tests
{
    /// <summary>
    /// Drives <see cref="FactoryDirector"/> without Unity's play loop: Start, the fetch coroutine and Update need a player,
    /// so the harness wires the bridge, hands the director a parsed plan and ticks the scene by explicit choreography seconds.
    /// Internal members are used directly; only the private lifecycle methods and fields are reached by reflection.
    /// </summary>
    internal sealed class DirectorHarness : IDisposable
    {
        const BindingFlags Members = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
        const float TickSeconds = 0.05f;

        readonly GameObject rootObject;
        readonly GameObject bridgeObject;
        readonly AmbientMode ambientMode;
        readonly Color ambientLight;

        public DirectorHarness()
        {
            ambientMode = RenderSettings.ambientMode;
            ambientLight = RenderSettings.ambientLight;
            rootObject = new GameObject(FactoryDirector.RootName);
            Director = rootObject.AddComponent<FactoryDirector>();
            bridgeObject = new GameObject("TestFactoryBridge");
            Bridge = bridgeObject.AddComponent<FactoryBridge>();
            Write(Director, "bridge", Bridge);
            Write(Director, "shown", true);
        }

        public FactoryDirector Director { get; private set; }
        public FactoryBridge Bridge { get; private set; }

        public Transform Root
        {
            get { return rootObject.transform; }
        }

        public FactoryScene Scene
        {
            get { return Director.Scene; }
        }

        public FloorLayoutResult Floor
        {
            get { return Scene.Floor; }
        }

        public int FinishedSteps
        {
            get { return Scene.Player.FinishedCount; }
        }

        public bool PlayerBusy
        {
            get { return Scene.Player.Busy; }
        }

        public FactoryPlayback Playback
        {
            get { return Director.Playback; }
        }

        public void Adopt(string payloadJson)
        {
            Invoke(Director, "Adopt", TestData.Plan(payloadJson));
        }

        public void Replay(string taskId)
        {
            Invoke(Director, "OnReplayRequested", taskId);
        }

        public void ApplyClock()
        {
            Invoke(Director, "ApplyClock");
        }

        public void SetShown(bool shown)
        {
            Write(Director, "shown", shown);
        }

        public BoxActor Box(string taskId)
        {
            return Scene.Box(taskId);
        }

        public Vector3 SpotFor(int laneIndex, int station, int stackIndex)
        {
            return Scene.SpotFor(laneIndex, station, stackIndex);
        }

        public Transform Find(string name)
        {
            return Root.GetComponentsInChildren<Transform>(true).FirstOrDefault(item => item.name == name);
        }

        public Transform CarryAnchorOf(string robotName)
        {
            Transform robot = Find(robotName);
            return robot.GetComponentsInChildren<Transform>(true).First(item => item.name == "CarryAnchor");
        }

        public void Tick(float seconds)
        {
            Scene.Tick(seconds, 0f);
        }

        public void Pump(float seconds)
        {
            for (float played = 0f; played < seconds - 1e-4f; played += TickSeconds)
            {
                Tick(TickSeconds);
            }
        }

        /// <summary>Ticks until the condition holds (checked after every tick) or the budget is spent; returns whether it held.</summary>
        public bool PumpUntil(Func<bool> condition, float budgetSeconds)
        {
            for (float played = 0f; played < budgetSeconds; played += TickSeconds)
            {
                Tick(TickSeconds);
                if (condition())
                {
                    return true;
                }
            }
            return false;
        }

        public void Dispose()
        {
            Invoke(Director, "DisposeScene");
            UnityEngine.Object.DestroyImmediate(bridgeObject);
            UnityEngine.Object.DestroyImmediate(rootObject);
            RenderSettings.ambientMode = ambientMode;
            RenderSettings.ambientLight = ambientLight;
        }

        public static object Read(object target, string name)
        {
            Type type = target.GetType();
            FieldInfo field = type.GetField(name, Members);
            if (field != null)
            {
                return field.GetValue(target);
            }
            PropertyInfo property = type.GetProperty(name, Members);
            if (property == null)
            {
                throw new MissingMemberException(type.Name, name);
            }
            return property.GetValue(target, null);
        }

        public static void Write(object target, string name, object value)
        {
            FieldInfo field = target.GetType().GetField(name, Members);
            if (field == null)
            {
                throw new MissingFieldException(target.GetType().Name, name);
            }
            field.SetValue(target, value);
        }

        public static object Invoke(object target, string name, params object[] arguments)
        {
            MethodInfo method = target.GetType().GetMethod(name, Members);
            if (method == null)
            {
                throw new MissingMethodException(target.GetType().Name, name);
            }
            try
            {
                return method.Invoke(target, arguments);
            }
            catch (TargetInvocationException failure)
            {
                ExceptionDispatchInfo.Capture(failure.InnerException).Throw();
                throw;
            }
        }
    }
}
