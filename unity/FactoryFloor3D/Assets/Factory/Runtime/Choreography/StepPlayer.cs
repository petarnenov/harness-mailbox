using System;
using System.Collections.Generic;
using Factory.Core;
using Factory.Data;
using Factory.Floor;

namespace Factory.Choreography
{
    /// <summary>Plays the queued steps one after another, tracking the box state after every finished step.</summary>
    internal sealed class StepPlayer
    {
        readonly FactoryScene scene;
        readonly Queue<FactoryStep> queue = new Queue<FactoryStep>();
        Timeline current;
        FactoryStep currentStep;

        public StepPlayer(FactoryScene scene)
        {
            this.scene = scene;
            State = new List<FactoryBoxState>();
        }

        /// <summary>Box state after every finished step.</summary>
        public List<FactoryBoxState> State { get; private set; }

        /// <summary>Steps finished or skipped since the scene was built, plus those played before it was built.</summary>
        public int FinishedCount { get; private set; }

        public bool Busy => current != null || queue.Count > 0;

        public event Action<FactoryStep> Started;
        public event Action<FactoryStep> Finished;

        public void Reset(List<FactoryBoxState> state, int alreadyPlayed)
        {
            State = state;
            FinishedCount = alreadyPlayed;
            queue.Clear();
            current = null;
            currentStep = null;
        }

        public void Enqueue(IEnumerable<FactoryStep> steps)
        {
            foreach (FactoryStep step in steps)
            {
                queue.Enqueue(step);
            }
        }

        /// <summary>Advances by choreography seconds; a zero delta starts nothing, so a paused scene stays still.</summary>
        public void Tick(float deltaSeconds)
        {
            if (deltaSeconds <= 0f)
            {
                return;
            }
            if (current == null && !StartNext())
            {
                return;
            }
            current.Tick(deltaSeconds);
            if (current.IsComplete)
            {
                FinishCurrent();
            }
        }

        bool StartNext()
        {
            while (queue.Count > 0)
            {
                FactoryStep step = queue.Dequeue();
                StepJob job = TryBuildJob(step);
                if (job == null)
                {
                    FinishedCount++;
                    Finished?.Invoke(step);
                    continue;
                }
                currentStep = step;
                current = StepChoreographer.Build(job);
                Started?.Invoke(step);
                current.Tick(0f);
                return true;
            }
            return false;
        }

        StepJob TryBuildJob(FactoryStep step)
        {
            if (!FactoryAdvance.StepApplies(State, step) || scene.Box(step.TaskId) == null)
            {
                return null;
            }
            FactoryBoxState from = FactoryAdvance.Find(State, step.TaskId);
            FactoryBoxState to = FactoryAdvance.Find(FactoryAdvance.Apply(State, step), step.TaskId);
            int laneIndex = scene.LaneIndex(from.LaneId);
            if (laneIndex < 0 || !HasValidPlaces(step, from, to))
            {
                return null;
            }
            return new StepJob(scene, step, laneIndex, from, to);
        }

        static bool HasValidPlaces(FactoryStep step, FactoryBoxState from, FactoryBoxState to)
        {
            bool arrives = step.Kind == FactoryConstants.KindEnter || step.Kind == FactoryConstants.KindMove;
            bool leaves = step.Kind != FactoryConstants.KindEnter;
            return (!arrives || IsStation(to.Station)) && (!leaves || IsStation(from.Station));
        }

        static bool IsStation(int? station)
        {
            return station.HasValue && station.Value >= 0 && station.Value < FloorMetrics.StationCount;
        }

        void FinishCurrent()
        {
            current.Finish();
            FactoryStep step = currentStep;
            State = FactoryAdvance.Apply(State, step);
            FinishedCount++;
            current = null;
            currentStep = null;
            Finished?.Invoke(step);
        }
    }
}
