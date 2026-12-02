using UnityEngine;

namespace Factory.Robots
{
    /// <summary>Deterministic pose functions: the same time or phase always gives the same pose.</summary>
    public static class RobotPoses
    {
        public const float ReferenceWalkSpeed = 1.2f;
        public const float CarryShoulderFlexDegrees = 70f;
        public const float CarryRollInwardDegrees = 5f;

        const float Tau = Mathf.PI * 2f;
        const float HipAmplitudeDegrees = 28f;
        const float KneePeakDegrees = 60f;
        const float KneeStanceDegrees = 3f;
        const float ShoulderSwingDegrees = 20f;
        const float ElbowWalkMinDegrees = 10f;
        const float ElbowWalkMaxDegrees = 35f;

        public static RobotPose Idle(float time)
        {
            var pose = new RobotPose();
            float breath = Mathf.Sin(time * Tau / 3.2f);
            float look = Mathf.Sin(time * Tau / 6f);
            pose.TorsoOffset = new Vector3(0f, 0.008f * breath, 0f);
            pose.PelvisOffset = new Vector3(0.01f * Mathf.Sin(time * Tau / 7f), 0f, 0f);
            pose.Set(RobotJoint.Torso, Quaternion.Euler(1.5f * breath, 0f, 0f));
            pose.Set(RobotJoint.Neck, Quaternion.Euler(0f, 8f * look, 0f));
            pose.Set(RobotJoint.Head, Quaternion.Euler(2f * breath, 22f * look, 0f));
            pose.Set(RobotJoint.Antenna, Quaternion.Euler(0f, 0f, 6f * Mathf.Sin(time * Tau / 2.3f)));
            SetBothArms(pose, 4f + 2f * breath, 5f, 12f);
            SetBothGrips(pose, 15f);
            SetBothLegs(pose, 0f, KneeStanceDegrees, 0f);
            return pose;
        }

        public static RobotPose Walk(float phase, float speed)
        {
            RobotPose pose = WalkLegsAndBody(phase, speed);
            float amplitude = WalkAmplitude(speed);
            float theta = Tau * phase;
            float leftSwing = Mathf.Sin(theta);
            SetWalkArm(pose, RobotSide.Left, -leftSwing, amplitude);
            SetWalkArm(pose, RobotSide.Right, leftSwing, amplitude);
            SetBothGrips(pose, 15f);
            return pose;
        }

        public static RobotPose Carry(float phase)
        {
            return Carry(phase, ReferenceWalkSpeed);
        }

        public static RobotPose Carry(float phase, float speed)
        {
            RobotPose pose = WalkLegsAndBody(phase, speed);
            float amplitude = WalkAmplitude(speed);
            float armBob = 1.5f * amplitude * Mathf.Sin(2f * Tau * phase);
            pose.Set(RobotJoint.Torso, Quaternion.Euler(-3f, 0f, 0f));
            pose.Set(RobotJoint.Neck, Quaternion.identity);
            SetBothArms(pose, CarryShoulderFlexDegrees + armBob, -CarryRollInwardDegrees, 30f);
            SetBothGrips(pose, 0f);
            return pose;
        }

        public static RobotPose Inspect(float time)
        {
            var pose = Idle(time);
            float raise = Mathf.SmoothStep(0f, 1f, time / 0.6f);
            float scan = Mathf.Sin(time * Tau / 2.4f);
            SetArm(pose, RobotSide.Right, 50f * raise, -10f * raise, 95f * raise);
            SetGrip(pose, RobotSide.Right, 0f);
            pose.Set(RobotJoint.Torso, Quaternion.Euler(0f, 8f * scan * raise, 0f));
            pose.Set(RobotJoint.Neck, Quaternion.Euler(4f * raise, 10f * scan, 0f));
            pose.Set(RobotJoint.Head, Quaternion.Euler(6f * raise, 35f * scan, 0f));
            return pose;
        }

        public static RobotPose RefuseShake(float time)
        {
            var pose = new RobotPose();
            float ramp = Mathf.SmoothStep(0f, 1f, time / 0.25f);
            float shake = Mathf.Sin(time * Tau * 3f) * ramp;
            pose.Set(RobotJoint.Torso, Quaternion.Euler(-4f * ramp, 0f, 0f));
            pose.Set(RobotJoint.Neck, Quaternion.Euler(0f, 10f * shake, 0f));
            pose.Set(RobotJoint.Head, Quaternion.Euler(0f, 32f * shake, 0f));
            SetBothArms(pose, 35f * ramp, -25f * ramp, 105f * ramp);
            SetBothGrips(pose, 0f);
            SetBothLegs(pose, 0f, KneeStanceDegrees, 0f);
            return pose;
        }

        public static RobotPose Cheer(float time)
        {
            var pose = new RobotPose();
            float ramp = Mathf.SmoothStep(0f, 1f, time / 0.3f);
            float hop = Mathf.Abs(Mathf.Sin(time * Tau * 1.5f)) * ramp;
            float wave = Mathf.Sin(time * Tau * 2f);
            pose.PelvisOffset = new Vector3(0f, 0.05f * hop, 0f);
            pose.Set(RobotJoint.Head, Quaternion.Euler(-10f * ramp, 0f, 0f));
            SetArm(pose, RobotSide.Left, (150f + 10f * wave) * ramp, 15f * ramp, (10f + 10f * (0.5f + 0.5f * wave)) * ramp);
            SetArm(pose, RobotSide.Right, (150f - 10f * wave) * ramp, 15f * ramp, (10f + 10f * (0.5f - 0.5f * wave)) * ramp);
            SetBothGrips(pose, 25f * ramp);
            SetBothLegs(pose, 0f, KneeStanceDegrees + 15f * (1f - hop) * ramp, 0f);
            return pose;
        }

        public static RobotPose Rage(float time)
        {
            var pose = new RobotPose();
            float ramp = Mathf.SmoothStep(0f, 1f, time / 0.2f);
            float wave = Mathf.Sin(time * Tau * 4f);
            float stomp = Mathf.Max(0f, Mathf.Sin(time * Tau * 2f));
            pose.Set(RobotJoint.Torso, Quaternion.Euler(8f * ramp, 0f, 0f));
            pose.Set(RobotJoint.Head, Quaternion.Euler(0f, 15f * Mathf.Sin(time * Tau * 6f) * ramp, 0f));
            pose.Set(RobotJoint.Antenna, Quaternion.Euler(0f, 0f, 14f * Mathf.Sin(time * Tau * 9f) * ramp));
            SetArm(pose, RobotSide.Left, (130f + 35f * wave) * ramp, 25f * ramp, (40f + 25f * wave) * ramp);
            SetArm(pose, RobotSide.Right, (130f - 35f * wave) * ramp, 25f * ramp, (40f - 25f * wave) * ramp);
            SetBothGrips(pose, 0f);
            SetLeg(pose, RobotSide.Left, 0f, KneeStanceDegrees + 10f * stomp * ramp, 0f);
            SetLeg(pose, RobotSide.Right, 0f, KneeStanceDegrees + 10f * (1f - stomp) * ramp, 0f);
            return pose;
        }

        /// <summary>Seconds into Kick at which the swinging foot meets the target.</summary>
        public const float KickContactSeconds = 0.5f;
        /// <summary>Drop and backward shift of the pelvis that puts a seated robot's hips on a seat 0.45 m high.</summary>
        public static readonly Vector3 SeatedPelvisOffset = new Vector3(0f, -0.40f, -0.40f);

        /// <summary>Leaning back in an armchair: thighs level, shins down, forearms on the armrests, breathing.</summary>
        public static RobotPose Sit(float time)
        {
            var pose = Idle(time);
            float breath = Mathf.Sin(time * Tau / 3.6f);
            pose.PelvisOffset = SeatedPelvisOffset;
            pose.Set(RobotJoint.Torso, Quaternion.Euler(-8f + 1.5f * breath, 0f, 0f));
            SetBothArms(pose, 25f, 22f, 70f);
            SetBothLegs(pose, 90f, 90f, 0f);
            return pose;
        }

        /// <summary>Seated and pleased: hands rubbing together in front of the chest, head tilting, a small bounce.</summary>
        public static RobotPose SitRubHands(float time)
        {
            RobotPose pose = Sit(time);
            float rub = Mathf.Sin(time * Tau * 4f);
            float bounce = Mathf.Abs(Mathf.Sin(time * Tau * 1.2f));
            pose.TorsoOffset = new Vector3(0f, 0.015f * bounce, 0f);
            pose.Set(RobotJoint.Torso, Quaternion.Euler(4f, 0f, 0f));
            pose.Set(RobotJoint.Head, Quaternion.Euler(-6f, 0f, 12f * Mathf.Sin(time * Tau * 0.8f)));
            pose.Set(RobotJoint.Antenna, Quaternion.Euler(0f, 0f, 12f * Mathf.Sin(time * Tau * 3f)));
            SetArm(pose, RobotSide.Left, 48f + 6f * rub, -18f, 100f, 10f * rub);
            SetArm(pose, RobotSide.Right, 48f - 6f * rub, -18f, 100f, -10f * rub);
            SetBothGrips(pose, 5f);
            return pose;
        }

        /// <summary>Seconds OilJoints spends on the knee before it moves on to the elbow.</summary>
        public const float OilKneeSeconds = 1.6f;

        /// <summary>Seated, oiling its joints with a can in the right hand: dabbing the right knee, then the raised left elbow.</summary>
        public static RobotPose OilJoints(float time)
        {
            RobotPose pose = Sit(time);
            float dab = Mathf.Sin(time * Tau * 3f);
            pose.Set(RobotJoint.Torso, Quaternion.Euler(14f, 0f, 0f));
            if (time < OilKneeSeconds)
            {
                pose.Set(RobotJoint.Head, Quaternion.Euler(25f, 0f, 0f));
                SetArm(pose, RobotSide.Right, 50f + 8f * dab, -6f, 30f, 20f);
            }
            else
            {
                pose.Set(RobotJoint.Head, Quaternion.Euler(10f, -25f, 0f));
                SetArm(pose, RobotSide.Left, 75f, 15f, 105f);
                SetArm(pose, RobotSide.Right, 70f + 6f * dab, -45f, 55f, 20f);
            }
            SetGrip(pose, RobotSide.Right, 5f);
            return pose;
        }

        /// <summary>A footballer's kick with the right leg: wind-up back, swing through at KickContactSeconds, settle.</summary>
        public static RobotPose Kick(float time)
        {
            var pose = new RobotPose();
            float windUp = Mathf.SmoothStep(0f, 1f, time / 0.35f);
            float swing = Mathf.SmoothStep(0f, 1f, (time - 0.35f) / (KickContactSeconds - 0.35f));
            float settle = Mathf.SmoothStep(0f, 1f, (time - 0.7f) / 0.3f);
            float hip = Mathf.Lerp(Mathf.Lerp(0f, -35f, windUp), 75f, swing) * (1f - settle);
            float knee = Mathf.Lerp(Mathf.Lerp(KneeStanceDegrees, 75f, windUp), 8f, swing) * (1f - settle) + KneeStanceDegrees * settle;
            float effort = windUp * (1f - settle);
            pose.Set(RobotJoint.Torso, Quaternion.Euler(-10f * swing * (1f - settle) + 6f * windUp * (1f - swing), 0f, 0f));
            pose.Set(RobotJoint.Head, Quaternion.Euler(10f * effort, 0f, 0f));
            SetArm(pose, RobotSide.Left, 40f * effort, 50f * effort, 20f);
            SetArm(pose, RobotSide.Right, -30f * effort, 35f * effort, 20f);
            SetBothGrips(pose, 0f);
            SetLeg(pose, RobotSide.Right, hip, knee, 10f * swing * (1f - settle));
            SetLeg(pose, RobotSide.Left, 0f, KneeStanceDegrees + 12f * effort, 0f);
            return pose;
        }

        /// <summary>Kicked from behind: hips jolt forward and up, back arches, arms fly up, then it settles.</summary>
        public static RobotPose Kicked(float time)
        {
            var pose = new RobotPose();
            float jolt = time < 0.15f ? time / 0.15f : Mathf.Clamp01(1f - (time - 0.15f) / 1.05f);
            float flail = Mathf.Sin(time * Tau * 5f);
            pose.PelvisOffset = new Vector3(0f, 0.10f * jolt, 0.15f * jolt);
            pose.Set(RobotJoint.Torso, Quaternion.Euler(-15f * jolt, 0f, 0f));
            pose.Set(RobotJoint.Head, Quaternion.Euler(-20f * jolt, 0f, 0f));
            pose.Set(RobotJoint.Antenna, Quaternion.Euler(0f, 0f, 25f * flail * jolt));
            SetArm(pose, RobotSide.Left, (120f + 20f * flail) * jolt, 30f * jolt, 20f);
            SetArm(pose, RobotSide.Right, (120f - 20f * flail) * jolt, 30f * jolt, 20f);
            SetBothGrips(pose, 30f * jolt);
            SetBothLegs(pose, 0f, KneeStanceDegrees + 20f * jolt, 0f);
            return pose;
        }

        public const float FlightSeconds = 0.8f;
        public const float FlightMetres = 2.5f;
        public const float GetUpSeconds = 0.8f;
        const float FlightHeight = 0.5f;
        const float LyingPelvisDrop = -0.79f;

        /// <summary>Kicked off her feet: flies forward FlightMetres in an arc, tipping over, and ends lying that far ahead.</summary>
        public static RobotPose Flying(float time)
        {
            float progress = Mathf.Clamp01(time / FlightSeconds);
            float tip = Mathf.SmoothStep(0f, 1f, progress);
            RobotPose pose = RobotPose.Lerp(KickedOffFeet(time), Lying(0f), tip);
            float arc = 4f * FlightHeight * progress * (1f - progress);
            pose.PelvisOffset = new Vector3(0f, LyingPelvisDrop * tip + arc, FlightMetres * progress);
            return pose;
        }

        /// <summary>Flat on the floor, face down, arms stretched ahead, now and then a feeble kick of the feet.</summary>
        public static RobotPose Lying(float time)
        {
            var pose = new RobotPose();
            float wiggle = Mathf.Sin(time * Tau * 1.5f);
            pose.PelvisOffset = new Vector3(0f, LyingPelvisDrop, 0f);
            pose.Set(RobotJoint.Pelvis, Quaternion.Euler(90f, 0f, 0f));
            pose.Set(RobotJoint.Head, Quaternion.Euler(-25f, 0f, 0f));
            SetBothArms(pose, 160f, 10f, 10f);
            SetBothGrips(pose, 20f);
            SetLeg(pose, RobotSide.Left, 0f, 10f + 20f * Mathf.Max(0f, wiggle), 0f);
            SetLeg(pose, RobotSide.Right, 0f, 10f + 20f * Mathf.Max(0f, -wiggle), 0f);
            return pose;
        }

        /// <summary>Back up from the floor to standing over GetUpSeconds.</summary>
        public static RobotPose GettingUp(float time)
        {
            float rise = Mathf.SmoothStep(0f, 1f, time / GetUpSeconds);
            return RobotPose.Lerp(Lying(0f), Idle(0f), rise);
        }

        static RobotPose KickedOffFeet(float time)
        {
            var pose = new RobotPose();
            float flail = Mathf.Sin(time * Tau * 5f);
            pose.Set(RobotJoint.Torso, Quaternion.Euler(-15f, 0f, 0f));
            pose.Set(RobotJoint.Head, Quaternion.Euler(-20f, 0f, 0f));
            SetArm(pose, RobotSide.Left, 140f + 20f * flail, 30f, 20f);
            SetArm(pose, RobotSide.Right, 140f - 20f * flail, 30f, 20f);
            SetBothGrips(pose, 30f);
            SetBothLegs(pose, -20f, 30f, 0f);
            return pose;
        }

        public static RobotPose Work(float time, RobotStation station)
        {
            switch (station)
            {
                case RobotStation.Implementation:
                    return WorkTyping(time);
                case RobotStation.Review:
                    return WorkHammering(time);
                case RobotStation.Verification:
                    return WorkPressing(time);
                default:
                    return WorkReaching(time);
            }
        }

        public static float WalkAmplitude(float speed)
        {
            if (speed <= 0f)
            {
                return 0f;
            }
            return Mathf.Lerp(0.6f, 1f, Mathf.Clamp01(speed / ReferenceWalkSpeed));
        }

        static RobotPose WorkReaching(float time)
        {
            var pose = Idle(time);
            float reach = Mathf.Sin(time * Tau * 0.5f);
            SetArm(pose, RobotSide.Right, 55f + 25f * reach, 8f, 20f + 10f * reach);
            SetArm(pose, RobotSide.Left, 35f, 5f, 80f);
            pose.Set(RobotJoint.Torso, Quaternion.Euler(6f, 0f, 0f));
            pose.Set(RobotJoint.Head, Quaternion.Euler(12f, 20f * Mathf.Sin(time * Tau / 3f), 0f));
            return pose;
        }

        static RobotPose WorkTyping(float time)
        {
            var pose = Idle(time);
            SetArm(pose, RobotSide.Left, 40f + 3f * Mathf.Sin(time * Tau * 6f), 0f, 85f, 12f * Mathf.Sin(time * Tau * 8f));
            SetArm(pose, RobotSide.Right, 40f + 3f * Mathf.Sin(time * Tau * 6f + Mathf.PI), 0f, 85f, 12f * Mathf.Sin(time * Tau * 8f + Mathf.PI));
            SetBothGrips(pose, 8f + 6f * Mathf.Sin(time * Tau * 10f));
            pose.Set(RobotJoint.Torso, Quaternion.Euler(5f, 0f, 0f));
            pose.Set(RobotJoint.Head, Quaternion.Euler(10f, 0f, 0f));
            return pose;
        }

        static RobotPose WorkHammering(float time)
        {
            var pose = Idle(time);
            float strike = Mathf.Pow(0.5f + 0.5f * Mathf.Sin(time * Tau * 1.5f), 3f);
            SetArm(pose, RobotSide.Right, 30f + 80f * strike, 5f, 60f - 50f * strike);
            SetGrip(pose, RobotSide.Right, 0f);
            SetArm(pose, RobotSide.Left, 35f, 5f, 80f);
            pose.Set(RobotJoint.Torso, Quaternion.Euler(5f * strike, 0f, 0f));
            pose.Set(RobotJoint.Head, Quaternion.Euler(8f, 0f, 0f));
            return pose;
        }

        static RobotPose WorkPressing(float time)
        {
            var pose = Idle(time);
            float press = Mathf.Sin(time * Tau * 2f);
            SetArm(pose, RobotSide.Right, 70f, 5f, 15f + 15f * press, 8f * press);
            SetGrip(pose, RobotSide.Right, 0f);
            SetArm(pose, RobotSide.Left, 5f, 20f, 60f);
            pose.Set(RobotJoint.Torso, Quaternion.Euler(4f, 0f, 0f));
            pose.Set(RobotJoint.Head, Quaternion.Euler(8f * Mathf.Sin(time * Tau), 0f, 0f));
            return pose;
        }

        static RobotPose WalkLegsAndBody(float phase, float speed)
        {
            var pose = new RobotPose();
            float amplitude = WalkAmplitude(speed);
            float theta = Tau * phase;
            SetWalkLeg(pose, RobotSide.Left, theta, amplitude);
            SetWalkLeg(pose, RobotSide.Right, theta + Mathf.PI, amplitude);
            float leftSwing = Mathf.Sin(theta);
            pose.PelvisOffset = new Vector3(0.025f * amplitude * Mathf.Cos(theta), 0.02f * amplitude * Mathf.Cos(2f * theta), 0f);
            pose.Set(RobotJoint.Pelvis, Quaternion.Euler(0f, 6f * amplitude * leftSwing, 0f));
            pose.Set(RobotJoint.Torso, Quaternion.Euler(3f * amplitude, -10f * amplitude * leftSwing, 0f));
            pose.Set(RobotJoint.Neck, Quaternion.Euler(0f, 4f * amplitude * leftSwing, 0f));
            pose.Set(RobotJoint.Antenna, Quaternion.Euler(0f, 0f, 8f * amplitude * Mathf.Cos(2f * theta)));
            return pose;
        }

        static void SetWalkLeg(RobotPose pose, RobotSide side, float theta, float amplitude)
        {
            float hipFlex = HipAmplitudeDegrees * amplitude * Mathf.Sin(theta);
            float swing = Mathf.Max(0f, Mathf.Cos(theta));
            float knee = KneeStanceDegrees + (KneePeakDegrees - KneeStanceDegrees) * amplitude * swing * swing;
            float dorsi = amplitude * (4f * Mathf.Cos(theta) - 12f * Mathf.Max(0f, -Mathf.Sin(theta)));
            SetLeg(pose, side, hipFlex, knee, dorsi);
        }

        static void SetWalkArm(RobotPose pose, RobotSide side, float forwardSwing, float amplitude)
        {
            float elbow = ElbowWalkMinDegrees + (ElbowWalkMaxDegrees - ElbowWalkMinDegrees) * amplitude * (0.5f + 0.5f * forwardSwing);
            SetArm(pose, side, ShoulderSwingDegrees * amplitude * forwardSwing, 4f, elbow);
        }

        static float OutwardSign(RobotSide side)
        {
            return side == RobotSide.Left ? -1f : 1f;
        }

        // Positive flex swings the arm forward, positive outward roll swings it away from the body.
        static void SetArm(RobotPose pose, RobotSide side, float flexDegrees, float outwardRollDegrees, float elbowDegrees, float wristPitchDegrees = 0f)
        {
            ArmJoints arm = RobotJoints.Arm(side);
            pose.Set(arm.Shoulder, Quaternion.Euler(-flexDegrees, 0f, OutwardSign(side) * outwardRollDegrees));
            pose.Set(arm.Elbow, Quaternion.Euler(-elbowDegrees, 0f, 0f));
            pose.Set(arm.Wrist, Quaternion.Euler(wristPitchDegrees, 0f, 0f));
        }

        static void SetBothArms(RobotPose pose, float flexDegrees, float outwardRollDegrees, float elbowDegrees)
        {
            SetArm(pose, RobotSide.Left, flexDegrees, outwardRollDegrees, elbowDegrees);
            SetArm(pose, RobotSide.Right, flexDegrees, outwardRollDegrees, elbowDegrees);
        }

        // Positive hip flexion swings the leg forward, positive knee flexion bends the shin backward,
        // positive dorsiflexion lifts the toes.
        static void SetLeg(RobotPose pose, RobotSide side, float hipFlexDegrees, float kneeDegrees, float dorsiflexionDegrees)
        {
            LegJoints leg = RobotJoints.Leg(side);
            pose.Set(leg.Hip, Quaternion.Euler(-hipFlexDegrees, 0f, 0f));
            pose.Set(leg.Knee, Quaternion.Euler(kneeDegrees, 0f, 0f));
            pose.Set(leg.Ankle, Quaternion.Euler(-dorsiflexionDegrees, 0f, 0f));
        }

        static void SetBothLegs(RobotPose pose, float hipFlexDegrees, float kneeDegrees, float dorsiflexionDegrees)
        {
            SetLeg(pose, RobotSide.Left, hipFlexDegrees, kneeDegrees, dorsiflexionDegrees);
            SetLeg(pose, RobotSide.Right, hipFlexDegrees, kneeDegrees, dorsiflexionDegrees);
        }

        // The two gripper fingers sit at -Z (A) and +Z (B) of the wrist; 0 degrees means closed.
        static void SetGrip(RobotPose pose, RobotSide side, float openDegrees)
        {
            ArmJoints arm = RobotJoints.Arm(side);
            pose.Set(arm.FingerA, Quaternion.Euler(openDegrees, 0f, 0f));
            pose.Set(arm.FingerB, Quaternion.Euler(-openDegrees, 0f, 0f));
        }

        static void SetBothGrips(RobotPose pose, float openDegrees)
        {
            SetGrip(pose, RobotSide.Left, openDegrees);
            SetGrip(pose, RobotSide.Right, openDegrees);
        }
    }
}
