using UnityEngine;
using UnityEngine.Rendering;

namespace Factory.Robots
{
    /// <summary>Builds articulated robots entirely from primitives and generated meshes. The robot faces +Z with its feet on y = 0.</summary>
    public static class RobotFactory
    {
        public static RobotRig Build(RobotRole role, Transform parent)
        {
            return new RobotBuilder(role).Build(parent);
        }

        sealed class RobotBuilder
        {
            const float ThighLength = 0.40f;
            const float ShinLength = 0.38f;
            const float UpperArmLength = 0.30f;
            const float ForearmLength = 0.28f;

            readonly RobotRole role;
            readonly Transform[] jointNodes = new Transform[RobotJoints.Count];
            readonly Material paint;
            readonly Material accent;
            readonly Material metal = RobotMaterials.Joint();
            readonly Material rubber = RobotMaterials.Rubber();
            readonly Material eyes;
            readonly bool human;
            /// <summary>Torso and upper arms: painted shell, or a blouse.</summary>
            readonly Material upperBody;
            /// <summary>Forearms and legs: painted tubes, or skin.</summary>
            readonly Material limbs;
            /// <summary>Joint covers, hands and fingers: metal, or skin.</summary>
            readonly Material jointCovers;
            readonly Material feet;

            public RobotBuilder(RobotRole role)
            {
                this.role = role;
                Color body = RobotPalette.Body(role);
                paint = RobotMaterials.Paint(body);
                accent = RobotMaterials.Paint(Color.Lerp(body, Color.white, 0.35f));
                eyes = RobotMaterials.Emissive(RobotPalette.Eyes(role));
                human = role == RobotRole.Secretary;
                Material skin = RobotMaterials.Prop(HumanPalette.Skin);
                upperBody = human ? RobotMaterials.Prop(body) : paint;
                limbs = human ? skin : paint;
                jointCovers = human ? skin : metal;
                feet = human ? RobotMaterials.Prop(HumanPalette.Shoes) : rubber;
            }

            public RobotRig Build(Transform parent)
            {
                var root = new GameObject((human ? "Person_" : "Robot_") + role).transform;
                root.SetParent(parent, false);
                jointNodes[(int)RobotJoint.Root] = root;

                if (human)
                {
                    BuildHumanPelvisAndTorso(root);
                    BuildHumanHead();
                }
                else
                {
                    BuildPelvisAndTorso(root);
                    BuildHead();
                }
                BuildArm(RobotSide.Left);
                BuildArm(RobotSide.Right);
                BuildLeg(RobotSide.Left);
                BuildLeg(RobotSide.Right);

                Transform torso = jointNodes[(int)RobotJoint.Torso];
                Transform carryAnchor = NewNode("CarryAnchor", torso, new Vector3(0f, 0.2f, 0.5f));
                Transform clipboard = role == RobotRole.Inspector ? BuildClipboard() : null;
                Transform leftGrip = jointNodes[(int)RobotJoint.WristL].Find("GripAnchor");
                Transform rightGrip = jointNodes[(int)RobotJoint.WristR].Find("GripAnchor");
                var rig = new RobotRig(role, jointNodes, carryAnchor, clipboard, leftGrip, rightGrip);
                rig.Apply(new RobotPose());
                return rig;
            }

            void BuildPelvisAndTorso(Transform root)
            {
                Transform pelvis = NewJoint(RobotJoint.Pelvis, root, new Vector3(0f, 0.91f, 0f));
                AddBox(pelvis, "PelvisShell", new Vector3(0.30f, 0.16f, 0.20f), 0.04f, Vector3.zero, metal);
                AddBox(pelvis, "PelvisBelt", new Vector3(0.31f, 0.05f, 0.21f), 0.02f, new Vector3(0f, 0.04f, 0f), accent);

                Transform torso = NewJoint(RobotJoint.Torso, pelvis, new Vector3(0f, 0.07f, 0f));
                AddCylinder(torso, "Waist", 0.09f, 0.10f, Vector3.zero, metal);
                AddBox(torso, "ChestShell", new Vector3(0.40f, 0.46f, 0.24f), 0.07f, new Vector3(0f, 0.24f, 0f), paint);
                AddBox(torso, "ChestPlate", new Vector3(0.30f, 0.22f, 0.04f), 0.015f, new Vector3(0f, 0.30f, 0.125f), accent);
                AddBox(torso, "BackPack", new Vector3(0.28f, 0.30f, 0.12f), 0.03f, new Vector3(0f, 0.28f, -0.18f), metal);
            }

            /// <summary>A person's hips in a pencil skirt and a blouse.</summary>
            void BuildHumanPelvisAndTorso(Transform root)
            {
                Transform pelvis = NewJoint(RobotJoint.Pelvis, root, new Vector3(0f, 0.91f, 0f));
                AddBox(pelvis, "Skirt", new Vector3(0.34f, 0.36f, 0.24f), 0.06f, new Vector3(0f, -0.10f, 0f), RobotMaterials.Prop(HumanPalette.Skirt));

                Transform torso = NewJoint(RobotJoint.Torso, pelvis, new Vector3(0f, 0.07f, 0f));
                AddBox(torso, "Blouse", new Vector3(0.32f, 0.44f, 0.19f), 0.08f, new Vector3(0f, 0.22f, 0f), upperBody);
            }

            /// <summary>A person's head: skin, eyes, a red mouth and a bob of hair. No visor, ears or antenna.</summary>
            void BuildHumanHead()
            {
                Material skin = limbs;
                Material hair = RobotMaterials.Prop(HumanPalette.Hair);
                Material dark = RobotMaterials.Prop(new Color(0.08f, 0.06f, 0.05f));
                Transform torso = jointNodes[(int)RobotJoint.Torso];
                Transform neck = NewJoint(RobotJoint.Neck, torso, new Vector3(0f, 0.46f, 0f));
                AddCylinder(neck, "Neck", 0.045f, 0.09f, new Vector3(0f, 0.02f, 0f), skin);

                Transform head = NewJoint(RobotJoint.Head, neck, new Vector3(0f, 0.06f, 0f));
                AddBox(head, "Face", new Vector3(0.17f, 0.22f, 0.19f), 0.07f, new Vector3(0f, 0.11f, 0f), skin);
                AddBox(head, "EyeL", new Vector3(0.025f, 0.02f, 0.01f), 0.006f, new Vector3(-0.04f, 0.13f, 0.095f), dark);
                AddBox(head, "EyeR", new Vector3(0.025f, 0.02f, 0.01f), 0.006f, new Vector3(0.04f, 0.13f, 0.095f), dark);
                AddBox(head, "Mouth", new Vector3(0.05f, 0.015f, 0.01f), 0.005f, new Vector3(0f, 0.06f, 0.095f), RobotMaterials.Prop(HumanPalette.Lips));
                AddBox(head, "Hair", new Vector3(0.20f, 0.08f, 0.21f), 0.04f, new Vector3(0f, 0.225f, -0.01f), hair);
                AddBox(head, "HairBack", new Vector3(0.20f, 0.22f, 0.07f), 0.03f, new Vector3(0f, 0.12f, -0.09f), hair);
                NewJoint(RobotJoint.Antenna, head, new Vector3(0f, 0.2f, 0f));
            }

            void BuildHead()
            {
                Transform torso = jointNodes[(int)RobotJoint.Torso];
                Transform neck = NewJoint(RobotJoint.Neck, torso, new Vector3(0f, 0.46f, 0f));
                AddCylinder(neck, "NeckColumn", 0.05f, 0.08f, new Vector3(0f, 0.02f, 0f), metal);

                Transform head = NewJoint(RobotJoint.Head, neck, new Vector3(0f, 0.05f, 0f));
                AddBox(head, "HeadShell", new Vector3(0.24f, 0.21f, 0.22f), 0.06f, new Vector3(0f, 0.105f, 0f), paint);
                AddBox(head, "Visor", new Vector3(0.19f, 0.08f, 0.04f), 0.02f, new Vector3(0f, 0.12f, 0.105f), RobotMaterials.VisorGlass());
                AddBox(head, "EyeL", new Vector3(0.04f, 0.025f, 0.012f), 0.008f, new Vector3(-0.045f, 0.12f, 0.127f), eyes);
                AddBox(head, "EyeR", new Vector3(0.04f, 0.025f, 0.012f), 0.008f, new Vector3(0.045f, 0.12f, 0.127f), eyes);
                AddCylinder(head, "EarL", 0.04f, 0.03f, new Vector3(-0.125f, 0.105f, 0f), metal, Quaternion.Euler(0f, 0f, 90f));
                AddCylinder(head, "EarR", 0.04f, 0.03f, new Vector3(0.125f, 0.105f, 0f), metal, Quaternion.Euler(0f, 0f, 90f));

                Transform antenna = NewJoint(RobotJoint.Antenna, head, new Vector3(0.06f, 0.2f, -0.02f));
                AddCylinder(antenna, "AntennaRod", 0.008f, 0.12f, new Vector3(0f, 0.06f, 0f), metal);
                AddSphere(antenna, "AntennaTip", 0.02f, new Vector3(0f, 0.125f, 0f), eyes);
            }

            void BuildArm(RobotSide side)
            {
                ArmJoints ids = RobotJoints.Arm(side);
                float x = side == RobotSide.Left ? -0.25f : 0.25f;
                Transform torso = jointNodes[(int)RobotJoint.Torso];

                Transform shoulder = NewJoint(ids.Shoulder, torso, new Vector3(x, 0.40f, 0f));
                AddSphere(shoulder, "ShoulderCover", 0.075f, Vector3.zero, human ? upperBody : metal);
                AddSphere(shoulder, "ShoulderPad", 0.085f, new Vector3(x * 0.04f, 0.02f, 0f), upperBody);

                Transform upperArm = NewJoint(UpperArmId(side), shoulder, Vector3.zero);
                AddCylinder(upperArm, "UpperArmTube", 0.045f, UpperArmLength - 0.04f, new Vector3(0f, -UpperArmLength * 0.5f - 0.01f, 0f), upperBody);

                Transform elbow = NewJoint(ids.Elbow, upperArm, new Vector3(0f, -UpperArmLength, 0f));
                AddSphere(elbow, "ElbowCover", 0.055f, Vector3.zero, jointCovers);

                Transform forearm = NewJoint(ForearmId(side), elbow, Vector3.zero);
                AddCylinder(forearm, "ForearmTube", 0.04f, ForearmLength - 0.04f, new Vector3(0f, -ForearmLength * 0.5f - 0.01f, 0f), limbs);

                Transform wrist = NewJoint(ids.Wrist, forearm, new Vector3(0f, -ForearmLength, 0f));
                AddSphere(wrist, "WristCover", 0.04f, Vector3.zero, jointCovers);
                AddBox(wrist, "Palm", new Vector3(0.07f, 0.06f, 0.07f), 0.015f, new Vector3(0f, -0.04f, 0f), jointCovers);
                NewNode("GripAnchor", wrist, new Vector3(0f, -0.1f, 0f));
                BuildFinger(ids.FingerA, wrist, -0.025f);
                BuildFinger(ids.FingerB, wrist, 0.025f);
            }

            void BuildFinger(RobotJoint id, Transform wrist, float z)
            {
                Transform finger = NewJoint(id, wrist, new Vector3(0f, -0.07f, z));
                AddBox(finger, "FingerPad", new Vector3(0.02f, 0.09f, 0.02f), 0.008f, new Vector3(0f, -0.045f, 0f), jointCovers);
            }

            void BuildLeg(RobotSide side)
            {
                LegJoints ids = RobotJoints.Leg(side);
                float x = side == RobotSide.Left ? -0.10f : 0.10f;
                Transform pelvis = jointNodes[(int)RobotJoint.Pelvis];

                Transform hip = NewJoint(ids.Hip, pelvis, new Vector3(x, -0.04f, 0f));
                AddSphere(hip, "HipCover", 0.07f, Vector3.zero, jointCovers);

                Transform thigh = NewJoint(ThighId(side), hip, Vector3.zero);
                AddCylinder(thigh, "ThighTube", 0.06f, ThighLength - 0.05f, new Vector3(0f, -ThighLength * 0.5f - 0.01f, 0f), limbs);

                Transform knee = NewJoint(ids.Knee, thigh, new Vector3(0f, -ThighLength, 0f));
                AddSphere(knee, "KneeCover", 0.065f, Vector3.zero, jointCovers);

                Transform shin = NewJoint(ShinId(side), knee, Vector3.zero);
                AddCylinder(shin, "ShinTube", 0.05f, ShinLength - 0.05f, new Vector3(0f, -ShinLength * 0.5f - 0.01f, 0f), limbs);

                Transform ankle = NewJoint(ids.Ankle, shin, new Vector3(0f, -ShinLength, 0f));
                AddSphere(ankle, "AnkleCover", 0.05f, Vector3.zero, jointCovers);

                Transform foot = NewJoint(FootId(side), ankle, Vector3.zero);
                AddBox(foot, "FootSole", new Vector3(0.11f, 0.07f, 0.26f), 0.03f, new Vector3(0f, -0.055f, 0.05f), feet);
            }

            Transform BuildClipboard()
            {
                Transform wrist = jointNodes[(int)RobotJoint.WristR];
                Transform clipboard = NewNode("Clipboard", wrist, new Vector3(0f, -0.16f, 0.04f));
                Material board = RobotMaterials.Prop(new Color(0.45f, 0.30f, 0.15f));
                Material paper = RobotMaterials.Prop(new Color(0.93f, 0.93f, 0.9f));
                AddBox(clipboard, "Board", new Vector3(0.20f, 0.28f, 0.015f), 0.004f, Vector3.zero, board);
                AddBox(clipboard, "Paper", new Vector3(0.17f, 0.24f, 0.004f), 0.001f, new Vector3(0f, -0.005f, 0.0095f), paper);
                AddBox(clipboard, "Clip", new Vector3(0.07f, 0.03f, 0.02f), 0.004f, new Vector3(0f, 0.135f, 0.004f), metal);
                return clipboard;
            }

            static RobotJoint UpperArmId(RobotSide side) { return side == RobotSide.Left ? RobotJoint.UpperArmL : RobotJoint.UpperArmR; }
            static RobotJoint ForearmId(RobotSide side) { return side == RobotSide.Left ? RobotJoint.ForearmL : RobotJoint.ForearmR; }
            static RobotJoint ThighId(RobotSide side) { return side == RobotSide.Left ? RobotJoint.ThighL : RobotJoint.ThighR; }
            static RobotJoint ShinId(RobotSide side) { return side == RobotSide.Left ? RobotJoint.ShinL : RobotJoint.ShinR; }
            static RobotJoint FootId(RobotSide side) { return side == RobotSide.Left ? RobotJoint.FootL : RobotJoint.FootR; }

            Transform NewJoint(RobotJoint id, Transform parent, Vector3 localPosition)
            {
                Transform node = NewNode(id.ToString(), parent, localPosition);
                jointNodes[(int)id] = node;
                return node;
            }

            static Transform NewNode(string name, Transform parent, Vector3 localPosition)
            {
                var node = new GameObject(name).transform;
                node.SetParent(parent, false);
                node.localPosition = localPosition;
                return node;
            }

            static void AddBox(Transform parent, string name, Vector3 size, float radius, Vector3 localPosition, Material material)
            {
                AddPart(parent, name, RobotMeshes.RoundedBox(size, radius), material, localPosition, Quaternion.identity, Vector3.one);
            }

            static void AddSphere(Transform parent, string name, float radius, Vector3 localPosition, Material material)
            {
                AddPart(parent, name, RobotMeshes.Sphere, material, localPosition, Quaternion.identity, Vector3.one * (radius * 2f));
            }

            static void AddCylinder(Transform parent, string name, float radius, float length, Vector3 localPosition, Material material)
            {
                AddCylinder(parent, name, radius, length, localPosition, material, Quaternion.identity);
            }

            static void AddCylinder(Transform parent, string name, float radius, float length, Vector3 localPosition, Material material, Quaternion localRotation)
            {
                AddPart(parent, name, RobotMeshes.Cylinder, material, localPosition, localRotation, new Vector3(radius * 2f, length * 0.5f, radius * 2f));
            }

            static void AddPart(Transform parent, string name, Mesh mesh, Material material, Vector3 localPosition, Quaternion localRotation, Vector3 localScale)
            {
                var part = new GameObject(name);
                part.transform.SetParent(parent, false);
                part.transform.localPosition = localPosition;
                part.transform.localRotation = localRotation;
                part.transform.localScale = localScale;
                part.AddComponent<MeshFilter>().sharedMesh = mesh;
                MeshRenderer renderer = part.AddComponent<MeshRenderer>();
                renderer.sharedMaterial = material;
                renderer.shadowCastingMode = ShadowCastingMode.On;
                renderer.receiveShadows = true;
            }
        }
    }

    /// <summary>Colours of the human secretary's look.</summary>
    static class HumanPalette
    {
        public static readonly Color Skin = new Color(0.93f, 0.76f, 0.64f);
        public static readonly Color Hair = new Color(0.30f, 0.17f, 0.08f);
        public static readonly Color Skirt = new Color(0.13f, 0.14f, 0.20f);
        public static readonly Color Shoes = new Color(0.55f, 0.08f, 0.10f);
        public static readonly Color Lips = new Color(0.80f, 0.12f, 0.18f);
    }

    static class RobotPalette
    {
        public static Color Body(RobotRole role)
        {
            switch (role)
            {
                case RobotRole.Worker: return new Color(0.20f, 0.45f, 0.85f);
                case RobotRole.Writer: return new Color(0.25f, 0.65f, 0.35f);
                case RobotRole.Tester: return new Color(0.95f, 0.60f, 0.15f);
                case RobotRole.Reviewer: return new Color(0.60f, 0.35f, 0.80f);
                case RobotRole.Verifier: return new Color(0.10f, 0.65f, 0.65f);
                case RobotRole.Inspector: return new Color(0.85f, 0.15f, 0.15f);
                case RobotRole.ProductOwner: return new Color(0.95f, 0.80f, 0.20f);
                case RobotRole.Driver: return new Color(0.45f, 0.52f, 0.60f);
                case RobotRole.Secretary: return new Color(0.92f, 0.55f, 0.68f);
                default: return new Color(0.15f, 0.20f, 0.40f);
            }
        }

        public static Color Eyes(RobotRole role)
        {
            switch (role)
            {
                case RobotRole.Inspector: return new Color(1f, 0.30f, 0.20f);
                case RobotRole.ProductOwner:
                case RobotRole.OfficeOwner: return new Color(1f, 0.80f, 0.20f);
                default: return new Color(0.20f, 1f, 1f);
            }
        }
    }
}
