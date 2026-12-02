using UnityEngine;

namespace Factory.Floor
{
    /// <summary>
    /// A procedural car on the road beyond the OUT door, long axis along Z. It is away (hidden) until a box is ready to
    /// leave: then it comes from the road's south end, stops beside the OUT door and drives off north.
    /// </summary>
    internal static class CarBuilder
    {
        /// <summary>How far beyond the floor's south edge the car starts, out of sight.</summary>
        const float ArriveBeyondFloor = 3f;
        /// <summary>How far short of the north wall the car disappears.</summary>
        const float DepartShortOfWall = 2f;

        public static CarAnchors Build(LaneContext lane, Bounds floorLocal)
        {
            FloorMaterials materials = lane.Materials;
            Transform car = new GameObject("Car").transform;
            car.SetParent(lane.Root, false);
            car.localPosition = new Vector3(FloorMetrics.RoadX, 0f, 0f);

            Shapes.Box(car, "Body", new Vector3(0f, 0.55f, 0f), new Vector3(1.3f, 0.45f, 2.6f), materials.CarPaint);
            Shapes.Box(car, "Cabin", new Vector3(0f, 0.98f, -0.1f), new Vector3(1.15f, 0.42f, 1.4f), materials.CarPaint);
            BuildWindows(car, materials);
            BuildWheels(car, materials);
            car.gameObject.SetActive(false);

            return new CarAnchors
            {
                Car = car,
                Parked = lane.Anchor(FloorMetrics.RoadX, 0f, 0f),
                Arrive = lane.Space.Anchor(new Vector3(FloorMetrics.RoadX, 0f, floorLocal.min.z - ArriveBeyondFloor), 0f),
                Depart = lane.Space.Anchor(new Vector3(FloorMetrics.RoadX, 0f, floorLocal.max.z - DepartShortOfWall), 0f)
            };
        }

        static void BuildWindows(Transform car, FloorMaterials materials)
        {
            foreach (int sign in new[] { -1, 1 })
            {
                Transform side = Shapes.Box(car, "SideWindow", new Vector3(sign * 0.585f, 1.0f, -0.1f), new Vector3(0.02f, 0.28f, 1.1f), materials.TintedGlass);
                Shapes.DisableShadows(side);
            }
            Transform front = Shapes.Box(car, "FrontWindow", new Vector3(0f, 1.0f, 0.61f), new Vector3(0.95f, 0.28f, 0.02f), materials.TintedGlass);
            Transform rear = Shapes.Box(car, "RearWindow", new Vector3(0f, 1.0f, -0.81f), new Vector3(0.95f, 0.28f, 0.02f), materials.TintedGlass);
            Shapes.DisableShadows(front);
            Shapes.DisableShadows(rear);
        }

        static void BuildWheels(Transform car, FloorMaterials materials)
        {
            foreach (int signX in new[] { -1, 1 })
            {
                foreach (int signZ in new[] { -1, 1 })
                {
                    var centre = new Vector3(signX * 0.62f, 0.25f, signZ * 0.85f);
                    Shapes.Cylinder(car, "Tire", centre, 0.5f, 0.2f, CylinderAxis.X, materials.Rubber);
                    Shapes.Cylinder(car, "Hub", centre + new Vector3(signX * 0.01f, 0f, 0f), 0.24f, 0.21f, CylinderAxis.X, materials.Steel);
                }
            }
        }
    }
}
