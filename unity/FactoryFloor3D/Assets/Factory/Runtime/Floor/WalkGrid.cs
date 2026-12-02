using System.Collections.Generic;
using UnityEngine;

namespace Factory.Floor
{
    /// <summary>
    /// Where a robot may walk on the floor: a grid of 0.1 m cells, blocked by the floor's standing objects (inflated by a
    /// robot's body radius) and by a disc around every registered robot post. Paths keep clear of both, except of the
    /// walker's own post.
    /// </summary>
    public sealed class WalkGrid
    {
        public const float CellSize = 0.1f;
        /// <summary>Clearance a walking body keeps from every standing object.</summary>
        public const float BodyRadius = 0.35f;
        /// <summary>Clearance a walking body keeps from the post of every other robot.</summary>
        public const float PostRadius = 0.7f;
        /// <summary>Objects lower than this are flat floor markings; walkers step over them.</summary>
        public const float FloorMarkHeight = 0.1f;
        /// <summary>Objects entirely above this pass over a walker's head.</summary>
        public const float HeadHeight = 1.7f;
        const float SampleStep = 0.05f;
        const int NoPost = -1;
        const int SeveralPosts = -2;

        readonly float originX;
        readonly float originZ;
        readonly int width;
        readonly int depth;
        readonly bool[] blockedByObject;
        readonly int[] postOfCell;
        readonly List<object> postOwners = new List<object>();
        readonly List<Vector2> postCentres = new List<Vector2>();

        WalkGrid(Bounds area)
        {
            originX = area.min.x;
            originZ = area.min.z;
            width = Mathf.Max(1, Mathf.CeilToInt(area.size.x / CellSize));
            depth = Mathf.Max(1, Mathf.CeilToInt(area.size.z / CellSize));
            blockedByObject = new bool[width * depth];
            postOfCell = new int[width * depth];
            for (int cell = 0; cell < postOfCell.Length; cell++)
            {
                postOfCell[cell] = NoPost;
            }
        }

        /// <summary>A grid over the world-space area, blocked by the given world-space object bounds.</summary>
        public static WalkGrid Build(Bounds area, IEnumerable<Bounds> obstacles)
        {
            var grid = new WalkGrid(area);
            foreach (Bounds obstacle in obstacles)
            {
                grid.BlockObject(obstacle);
            }
            return grid;
        }

        /// <summary>A grid over the floor's area, blocked by every standing object the floor builder made.</summary>
        public static WalkGrid Build(FloorLayoutResult floor)
        {
            return Build(floor.Bounds, StandingObjects(floor.Container.transform));
        }

        /// <summary>
        /// World bounds of the visible renderers below the root that a walker could bump into: neither flat on the floor
        /// nor above head height. The armchair (its owner sits in it) and the office door leaves (they slide open for
        /// whoever comes) are not obstacles.
        /// </summary>
        public static IEnumerable<Bounds> StandingObjects(Transform root)
        {
            foreach (Renderer renderer in root.GetComponentsInChildren<Renderer>(false))
            {
                Bounds bounds = renderer.bounds;
                bool standing = bounds.max.y > FloorMarkHeight && bounds.min.y < HeadHeight;
                if (renderer.enabled && standing && !IsPassable(renderer.transform, root))
                {
                    yield return bounds;
                }
            }
        }

        static bool IsPassable(Transform part, Transform root)
        {
            for (Transform node = part; node != null && node != root; node = node.parent)
            {
                if (node.name == OfficeParts.Armchair || node.name == OfficeParts.DoorLeaf)
                {
                    return true;
                }
            }
            return false;
        }

        /// <summary>Registers the post of a standing robot; every other walker keeps PostRadius away from it.</summary>
        public void AddPost(object owner, Vector3 position)
        {
            int index = postOwners.Count;
            postOwners.Add(owner);
            var centre = new Vector2(position.x, position.z);
            postCentres.Add(centre);
            int reach = Mathf.CeilToInt(PostRadius / CellSize) + 1;
            Vector2Int middle = CellOf(position);
            for (int z = middle.y - reach; z <= middle.y + reach; z++)
            {
                for (int x = middle.x - reach; x <= middle.x + reach; x++)
                {
                    if (Inside(x, z) && DistanceToCell(centre, x, z) < PostRadius)
                    {
                        int cell = Index(x, z);
                        postOfCell[cell] = postOfCell[cell] == NoPost ? index : SeveralPosts;
                    }
                }
            }
        }

        /// <summary>Whether the walker may stand at the point.</summary>
        public bool IsFree(Vector3 point, object walker)
        {
            Vector2Int cell = CellOf(point);
            return Inside(cell.x, cell.y) && IsFree(Index(cell.x, cell.y), walker);
        }

        /// <summary>
        /// A walk from 'from' to the free spot nearest to 'to' that the walker can reach, around every object and every
        /// other robot's post: it starts exactly at 'from' and its last point is that spot. Without any reachable free
        /// spot the walk is the straight line.
        /// </summary>
        public Vector3[] FindPath(Vector3 from, Vector3 to, object walker)
        {
            int start = NearestFreeCell(from, walker);
            if (start < 0)
            {
                return new[] { from, to };
            }
            int goal = NearestReachableCell(start, to, walker);
            List<int> cells = AStar(start, goal, walker);
            var path = new List<Vector3> { from };
            foreach (int cell in Smooth(cells, walker))
            {
                path.Add(Centre(cell, from.y));
            }
            return path.ToArray();
        }

        void BlockObject(Bounds obstacle)
        {
            Vector2Int low = CellOf(obstacle.min - new Vector3(BodyRadius, 0f, BodyRadius));
            Vector2Int high = CellOf(obstacle.max + new Vector3(BodyRadius, 0f, BodyRadius));
            for (int z = Mathf.Max(0, low.y); z <= Mathf.Min(depth - 1, high.y); z++)
            {
                for (int x = Mathf.Max(0, low.x); x <= Mathf.Min(width - 1, high.x); x++)
                {
                    if (CellTouches(obstacle, x, z))
                    {
                        blockedByObject[Index(x, z)] = true;
                    }
                }
            }
        }

        bool CellTouches(Bounds obstacle, int x, int z)
        {
            float minX = originX + x * CellSize - BodyRadius;
            float minZ = originZ + z * CellSize - BodyRadius;
            float maxX = minX + CellSize + 2f * BodyRadius;
            float maxZ = minZ + CellSize + 2f * BodyRadius;
            return obstacle.max.x > minX && obstacle.min.x < maxX && obstacle.max.z > minZ && obstacle.min.z < maxZ;
        }

        float DistanceToCell(Vector2 point, int x, int z)
        {
            float minX = originX + x * CellSize;
            float minZ = originZ + z * CellSize;
            float dx = Mathf.Max(minX - point.x, 0f, point.x - (minX + CellSize));
            float dz = Mathf.Max(minZ - point.y, 0f, point.y - (minZ + CellSize));
            return Mathf.Sqrt(dx * dx + dz * dz);
        }

        bool IsFree(int cell, object walker)
        {
            if (blockedByObject[cell])
            {
                return false;
            }
            int post = postOfCell[cell];
            return post == NoPost || (post >= 0 && ReferenceEquals(postOwners[post], walker));
        }

        int NearestFreeCell(Vector3 point, object walker)
        {
            Vector2Int origin = CellOf(point);
            int maxRing = Mathf.Max(width, depth);
            for (int ring = 0; ring <= maxRing; ring++)
            {
                int best = -1;
                float bestDistance = float.MaxValue;
                for (int z = origin.y - ring; z <= origin.y + ring; z++)
                {
                    for (int x = origin.x - ring; x <= origin.x + ring; x++)
                    {
                        bool onRing = Mathf.Abs(x - origin.x) == ring || Mathf.Abs(z - origin.y) == ring;
                        if (!onRing || !Inside(x, z) || !IsFree(Index(x, z), walker))
                        {
                            continue;
                        }
                        float distance = FlatDistance(Centre(Index(x, z), 0f), point);
                        if (distance < bestDistance)
                        {
                            bestDistance = distance;
                            best = Index(x, z);
                        }
                    }
                }
                if (best >= 0)
                {
                    return best;
                }
            }
            return -1;
        }

        int NearestReachableCell(int start, Vector3 target, object walker)
        {
            var visited = new bool[blockedByObject.Length];
            var queue = new Queue<int>();
            queue.Enqueue(start);
            visited[start] = true;
            int best = start;
            float bestDistance = FlatDistance(Centre(start, 0f), target);
            while (queue.Count > 0)
            {
                int cell = queue.Dequeue();
                float distance = FlatDistance(Centre(cell, 0f), target);
                if (distance < bestDistance)
                {
                    bestDistance = distance;
                    best = cell;
                }
                foreach (int next in Neighbours(cell, walker))
                {
                    if (!visited[next])
                    {
                        visited[next] = true;
                        queue.Enqueue(next);
                    }
                }
            }
            return best;
        }

        List<int> AStar(int start, int goal, object walker)
        {
            var cost = new Dictionary<int, float> { [start] = 0f };
            var cameFrom = new Dictionary<int, int>();
            var open = new MinHeap();
            open.Push(start, Heuristic(start, goal));
            var closed = new HashSet<int>();
            while (open.Count > 0)
            {
                int cell = open.Pop();
                if (cell == goal)
                {
                    break;
                }
                if (!closed.Add(cell))
                {
                    continue;
                }
                foreach (int next in Neighbours(cell, walker))
                {
                    float step = Heuristic(cell, next);
                    float candidate = cost[cell] + step;
                    if (!cost.TryGetValue(next, out float known) || candidate < known)
                    {
                        cost[next] = candidate;
                        cameFrom[next] = cell;
                        open.Push(next, candidate + Heuristic(next, goal));
                    }
                }
            }
            var cells = new List<int> { goal };
            int current = goal;
            while (cameFrom.TryGetValue(current, out int previous))
            {
                cells.Add(previous);
                current = previous;
            }
            cells.Reverse();
            return cells;
        }

        /// <summary>8-neighbours that are free; a diagonal step also needs both cells beside it free, so it never cuts a corner.</summary>
        IEnumerable<int> Neighbours(int cell, object walker)
        {
            int x = cell % width;
            int z = cell / width;
            for (int dz = -1; dz <= 1; dz++)
            {
                for (int dx = -1; dx <= 1; dx++)
                {
                    if ((dx == 0 && dz == 0) || !Inside(x + dx, z + dz) || !IsFree(Index(x + dx, z + dz), walker))
                    {
                        continue;
                    }
                    bool diagonal = dx != 0 && dz != 0;
                    if (diagonal && (!IsFree(Index(x + dx, z), walker) || !IsFree(Index(x, z + dz), walker)))
                    {
                        continue;
                    }
                    yield return Index(x + dx, z + dz);
                }
            }
        }

        /// <summary>Keeps only the cells where the walk has to turn: a straight line between kept cells crosses only free cells.</summary>
        List<int> Smooth(List<int> cells, object walker)
        {
            var kept = new List<int> { cells[0] };
            int anchor = 0;
            for (int index = 2; index < cells.Count; index++)
            {
                if (!ClearLine(cells[anchor], cells[index], walker))
                {
                    anchor = index - 1;
                    kept.Add(cells[anchor]);
                }
            }
            if (cells.Count > 1)
            {
                kept.Add(cells[cells.Count - 1]);
            }
            return kept;
        }

        bool ClearLine(int fromCell, int toCell, object walker)
        {
            Vector3 from = Centre(fromCell, 0f);
            Vector3 to = Centre(toCell, 0f);
            int samples = Mathf.CeilToInt(FlatDistance(from, to) / SampleStep);
            for (int sample = 1; sample < samples; sample++)
            {
                Vector2Int cell = CellOf(Vector3.Lerp(from, to, sample / (float)samples));
                if (!Inside(cell.x, cell.y) || !IsFree(Index(cell.x, cell.y), walker))
                {
                    return false;
                }
            }
            return true;
        }

        float Heuristic(int fromCell, int toCell)
        {
            int dx = Mathf.Abs(fromCell % width - toCell % width);
            int dz = Mathf.Abs(fromCell / width - toCell / width);
            int diagonal = Mathf.Min(dx, dz);
            return CellSize * (Mathf.Max(dx, dz) - diagonal + 1.41421356f * diagonal);
        }

        Vector2Int CellOf(Vector3 point)
        {
            return new Vector2Int(Mathf.FloorToInt((point.x - originX) / CellSize), Mathf.FloorToInt((point.z - originZ) / CellSize));
        }

        Vector3 Centre(int cell, float y)
        {
            return new Vector3(originX + (cell % width + 0.5f) * CellSize, y, originZ + (cell / width + 0.5f) * CellSize);
        }

        bool Inside(int x, int z)
        {
            return x >= 0 && z >= 0 && x < width && z < depth;
        }

        int Index(int x, int z)
        {
            return z * width + x;
        }

        static float FlatDistance(Vector3 a, Vector3 b)
        {
            float dx = a.x - b.x;
            float dz = a.z - b.z;
            return Mathf.Sqrt(dx * dx + dz * dz);
        }

        /// <summary>Binary min-heap of cells by priority for the A* open set.</summary>
        sealed class MinHeap
        {
            readonly List<int> cells = new List<int>();
            readonly List<float> priorities = new List<float>();

            public int Count => cells.Count;

            public void Push(int cell, float priority)
            {
                cells.Add(cell);
                priorities.Add(priority);
                int child = cells.Count - 1;
                while (child > 0)
                {
                    int parent = (child - 1) / 2;
                    if (priorities[parent] <= priorities[child])
                    {
                        break;
                    }
                    Swap(parent, child);
                    child = parent;
                }
            }

            public int Pop()
            {
                int top = cells[0];
                int last = cells.Count - 1;
                Swap(0, last);
                cells.RemoveAt(last);
                priorities.RemoveAt(last);
                int parent = 0;
                while (true)
                {
                    int left = parent * 2 + 1;
                    int right = left + 1;
                    int smallest = parent;
                    if (left < cells.Count && priorities[left] < priorities[smallest])
                    {
                        smallest = left;
                    }
                    if (right < cells.Count && priorities[right] < priorities[smallest])
                    {
                        smallest = right;
                    }
                    if (smallest == parent)
                    {
                        return top;
                    }
                    Swap(parent, smallest);
                    parent = smallest;
                }
            }

            void Swap(int a, int b)
            {
                (cells[a], cells[b]) = (cells[b], cells[a]);
                (priorities[a], priorities[b]) = (priorities[b], priorities[a]);
            }
        }
    }
}
