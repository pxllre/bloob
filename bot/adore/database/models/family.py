"""Marriage and parentage storage for family tree and relationships.

Only the primitive edges are stored:
- Parentage (adoptions): user_parents
- Marriages: user_family (where relation = 'spouse')

Derived relationships (siblings, cousins, in-laws) are computed dynamically
by utils/family.py on loaded snapshots.
"""

from __future__ import annotations

from utils.family import (
    DIRECT_LINE,
    MAX_CHILDREN,
    MAX_FAMILY_NODES,
    MAX_GENERATIONS,
    MAX_PARENTS,
    FamilyGraph,
    Relation,
    resolve,
)

MAX_LOAD_ROUNDS = 12

ADOPT_OK = "ok"
ADOPT_CHILD_FULL = "child_full"
ADOPT_PARENT_FULL = "parent_full"
ADOPT_EXISTS = "exists"
ADOPT_INVALID = "invalid"


class FamilyModel:
    def __init__(self, bot):
        self.bot = bot

    @property
    def pg(self):
        return self.bot.pg

    async def ensure(self, *user_ids: int) -> None:
        """Create users rows foreign keys point at."""
        wanted = {int(uid) for uid in user_ids if uid}
        if not wanted:
            return
        sorted_ids = sorted(wanted)
        await self.pg.execute(
            """INSERT INTO system_users (user_id)
               SELECT unnest($1::bigint[])
               ON CONFLICT (user_id) DO UPDATE SET last_seen = NOW()""",
            sorted_ids,
        )
        await self.pg.execute(
            """INSERT INTO users (user_id)
               SELECT unnest($1::bigint[]) ON CONFLICT DO NOTHING""",
            sorted_ids,
        )

    # ---------------------------------------------------------------- marriage
    async def get_marriage(self, user_id: int) -> dict | None:
        """The current marriage row or None."""
        row = await self.pg.fetchrow(
            """SELECT partner_id, married_at FROM user_family
               WHERE user_id = $1 AND relation = 'spouse'""",
            int(user_id),
        )
        if not row:
            return None
        return {
            "partner_id": int(row["partner_id"]),
            "married_at": row["married_at"],
        }

    async def get_partner(self, user_id: int) -> int | None:
        marriage = await self.get_marriage(user_id)
        return marriage["partner_id"] if marriage else None

    async def marriages_among(self, user_ids) -> list[dict]:
        """All married couples among the given set of users."""
        wanted = sorted({int(user_id) for user_id in user_ids if user_id})
        if len(wanted) < 2:
            return []

        rows = await self.pg.fetch(
            """SELECT user_id, partner_id, married_at FROM user_family
               WHERE relation = 'spouse'
                 AND user_id = ANY($1::bigint[])
                 AND partner_id = ANY($1::bigint[])""",
            wanted,
        )

        seen: set[tuple[int, int]] = set()
        couples: list[dict] = []
        for row in rows:
            pair = (int(row["user_id"]), int(row["partner_id"]))
            key = (min(pair), max(pair))
            if key in seen:
                continue
            seen.add(key)
            couples.append(
                {
                    "user_id": pair[0],
                    "partner_id": pair[1],
                    "married_at": row["married_at"],
                }
            )

        couples.sort(key=lambda couple: (couple["married_at"] is None, couple["married_at"]))
        return couples

    # --------------------------------------------------------------- parentage
    async def get_parents(self, user_id: int) -> list[int]:
        rows = await self.pg.fetch(
            "SELECT parent_id FROM user_parents WHERE child_id = $1 ORDER BY adopted_at ASC",
            int(user_id),
        )
        return [int(row["parent_id"]) for row in rows]

    async def get_children(self, user_id: int) -> list[int]:
        rows = await self.pg.fetch(
            "SELECT child_id FROM user_parents WHERE parent_id = $1 ORDER BY adopted_at ASC",
            int(user_id),
        )
        return [int(row["child_id"]) for row in rows]

    async def get_siblings(self, user_id: int) -> tuple[list[int], list[int]]:
        """Blood siblings and step-siblings."""
        rows = await self.pg.fetch(
            """WITH mine AS (
                   SELECT parent_id FROM user_parents WHERE child_id = $1
               ), blood AS (
                   SELECT DISTINCT link.child_id FROM user_parents link
                   JOIN mine ON link.parent_id = mine.parent_id
                   WHERE link.child_id <> $1
               ), step_parents AS (
                   SELECT DISTINCT marriage.partner_id FROM user_family marriage
                   JOIN mine ON marriage.user_id = mine.parent_id
                   WHERE marriage.relation = 'spouse'
               ), step AS (
                   SELECT DISTINCT link.child_id FROM user_parents link
                   JOIN step_parents ON link.parent_id = step_parents.partner_id
                   WHERE link.child_id <> $1
                     AND link.child_id NOT IN (SELECT child_id FROM blood)
               )
               SELECT child_id, FALSE AS is_step FROM blood
               UNION ALL
               SELECT child_id, TRUE AS is_step FROM step""",
            int(user_id),
        )

        blood = sorted({int(row["child_id"]) for row in rows if not row["is_step"]})
        step = sorted({int(row["child_id"]) for row in rows if row["is_step"]})
        return blood, step

    async def count_parents(self, user_id: int) -> int:
        return int(await self.pg.fetchval("SELECT COUNT(*) FROM user_parents WHERE child_id = $1", int(user_id)) or 0)

    async def lineage_between(self, person_a: int, person_b: int) -> str | None:
        """Returns 'ancestor' when b is above a, 'descendant' when b is below a, else None."""
        row = await self.pg.fetchrow(
            """WITH RECURSIVE up_a AS (
                   SELECT parent_id FROM user_parents WHERE child_id = $1
                   UNION
                   SELECT link.parent_id FROM user_parents link
                   JOIN up_a ON link.child_id = up_a.parent_id
               ), up_b AS (
                   SELECT parent_id FROM user_parents WHERE child_id = $2
                   UNION
                   SELECT link.parent_id FROM user_parents link
                   JOIN up_b ON link.child_id = up_b.parent_id
               )
               SELECT EXISTS (SELECT 1 FROM up_a WHERE parent_id = $2) AS b_above,
                      EXISTS (SELECT 1 FROM up_b WHERE parent_id = $1) AS b_below""",
            int(person_a),
            int(person_b),
        )

        if row["b_above"]:
            return "ancestor"
        if row["b_below"]:
            return "descendant"
        return None

    # ------------------------------------------------------- relationship loads
    async def _partners_of(self, people) -> dict[int, int]:
        ids = sorted({int(person) for person in people if person})
        if not ids:
            return {}
        rows = await self.pg.fetch(
            """SELECT user_id, partner_id FROM user_family
               WHERE relation = 'spouse' AND user_id = ANY($1::bigint[])""",
            ids,
        )
        return {int(row["user_id"]): int(row["partner_id"]) for row in rows}

    async def _ancestor_edges(self, people, depth: int = MAX_GENERATIONS) -> set:
        ids = sorted({int(person) for person in people if person})
        if not ids:
            return set()
        rows = await self.pg.fetch(
            """WITH RECURSIVE up AS (
                   SELECT parent_id, child_id, 1 AS depth FROM user_parents
                   WHERE child_id = ANY($1::bigint[])
                   UNION ALL
                   SELECT link.parent_id, link.child_id, up.depth + 1
                   FROM user_parents link
                   JOIN up ON link.child_id = up.parent_id
                   WHERE up.depth < $2
               )
               SELECT DISTINCT parent_id, child_id FROM up""",
            ids,
            int(depth),
        )
        return {(int(row["parent_id"]), int(row["child_id"])) for row in rows}

    async def _child_edges(self, people) -> set:
        ids = sorted({int(person) for person in people if person})
        if not ids:
            return set()
        rows = await self.pg.fetch(
            "SELECT parent_id, child_id FROM user_parents WHERE parent_id = ANY($1::bigint[])",
            ids,
        )
        return {(int(row["parent_id"]), int(row["child_id"])) for row in rows}

    async def load_pair_graph(self, person_a: int, person_b: int) -> FamilyGraph:
        a, b = int(person_a), int(person_b)

        partners = await self._partners_of((a, b))
        seeds = {a, b} | {partner for partner in (partners.get(a), partners.get(b)) if partner is not None}

        edges = await self._ancestor_edges(seeds)
        edges |= await self._child_edges(seeds - {a, b})

        people = set(seeds)
        for parent, child in edges:
            people.update((parent, child))

        marriages: list[tuple[int, int]] = []
        for user_id, partner_id in (await self._partners_of(people)).items():
            marriages += [(user_id, partner_id), (partner_id, user_id)]

        return FamilyGraph.build(parent_links=edges, marriages=marriages)

    async def relation_between(self, a: int, b: int) -> Relation:
        """How b relates to a, authoritatively."""
        graph = await self.load_pair_graph(a, b)
        relation = resolve(graph, a, b)

        if relation.kind in DIRECT_LINE:
            return relation

        lineage = await self.lineage_between(a, b)
        if lineage == "ancestor":
            return Relation("ancestor", "distant ancestor", blood=True)
        if lineage == "descendant":
            return Relation("descendant", "distant descendant", blood=True)

        return relation

    # ------------------------------------------------------------- adopt/modify
    async def adopt(self, parent_id: int, child_id: int) -> str:
        parent_id, child_id = int(parent_id), int(child_id)
        if parent_id == child_id:
            return ADOPT_INVALID

        await self.ensure(parent_id, child_id)

        async with self.pg.pool.acquire() as conn:
            async with conn.transaction():
                if await conn.fetchval(
                    """SELECT EXISTS (SELECT 1 FROM user_parents
                       WHERE parent_id = $1 AND child_id = $2)""",
                    parent_id,
                    child_id,
                ):
                    return ADOPT_EXISTS

                if await self._count(conn, "child_id", child_id) >= MAX_PARENTS:
                    return ADOPT_CHILD_FULL

                if await self._count(conn, "parent_id", parent_id) >= MAX_CHILDREN:
                    return ADOPT_PARENT_FULL

                result = await conn.execute(
                    """INSERT INTO user_parents (parent_id, child_id) VALUES ($1, $2)
                       ON CONFLICT DO NOTHING""",
                    parent_id,
                    child_id,
                )

        return ADOPT_OK if result != "INSERT 0 0" else ADOPT_EXISTS

    @staticmethod
    async def _count(conn, column: str, value: int) -> int:
        if column not in ("parent_id", "child_id"):
            raise ValueError(f"not a countable column: {column}")
        return int(await conn.fetchval(f"SELECT COUNT(*) FROM user_parents WHERE {column} = $1", int(value)) or 0)

    async def disown(self, parent_id: int, child_id: int) -> bool:
        result = await self.pg.execute(
            "DELETE FROM user_parents WHERE parent_id = $1 AND child_id = $2",
            int(parent_id),
            int(child_id),
        )
        return result != "DELETE 0"

    async def leave_parents(self, user_id: int) -> int:
        result = await self.pg.execute("DELETE FROM user_parents WHERE child_id = $1", int(user_id))
        return int(result.rsplit(" ", 1)[-1])

    async def abandon(self, user_id: int) -> int:
        result = await self.pg.execute(
            "DELETE FROM user_parents WHERE parent_id = $1 OR child_id = $1",
            int(user_id),
        )
        return int(result.rsplit(" ", 1)[-1])

    # ------------------------------------------------------------- graph loader
    async def load_graph(
        self,
        user_id: int,
        *,
        max_nodes: int = MAX_FAMILY_NODES,
        max_rounds: int = MAX_LOAD_ROUNDS,
    ) -> FamilyGraph:
        root = int(user_id)
        rows = await self.pg.fetch(
            """WITH RECURSIVE walk(uid, depth) AS (
                   SELECT $1::bigint, 0
                   UNION
                   SELECT e.nxt, w.depth + 1
                   FROM walk w
                   JOIN (
                       SELECT child_id AS src, parent_id AS nxt FROM user_parents
                       UNION ALL
                       SELECT parent_id AS src, child_id AS nxt FROM user_parents
                       UNION ALL
                       SELECT user_id AS src, partner_id AS nxt
                       FROM user_family
                       WHERE relation = 'spouse'
                   ) e ON e.src = w.uid
                   WHERE w.depth < $2
               ),
               ranked AS (
                   SELECT uid, MIN(depth) AS min_depth
                   FROM walk
                   GROUP BY uid
                   ORDER BY MIN(depth) ASC, uid ASC
                   LIMIT $3
               )
               SELECT 'node' AS kind, uid AS a, min_depth::bigint AS b FROM ranked
               UNION ALL
               SELECT 'parent' AS kind, p.parent_id AS a, p.child_id AS b
               FROM user_parents p
               WHERE p.parent_id IN (SELECT uid FROM ranked)
                 AND p.child_id IN (SELECT uid FROM ranked)
               UNION ALL
               SELECT 'spouse' AS kind, f.user_id AS a, f.partner_id AS b
               FROM user_family f
               WHERE f.relation = 'spouse'
                 AND f.user_id IN (SELECT uid FROM ranked)
                 AND f.partner_id IN (SELECT uid FROM ranked)""",
            root,
            int(max_rounds),
            int(max_nodes) + 1,
        )

        ordered_nodes: list[tuple[int, int]] = []
        parent_links: set[tuple[int, int]] = set()
        marriages: set[tuple[int, int]] = set()

        for row in rows:
            kind = row["kind"]
            a, b = int(row["a"]), int(row["b"])
            if kind == "node":
                ordered_nodes.append((b, a))
            elif kind == "parent":
                parent_links.add((a, b))
            elif kind == "spouse":
                marriages.update(((a, b), (b, a)))

        ordered_nodes.sort()
        truncated = len(ordered_nodes) > max_nodes
        known = {uid for _, uid in ordered_nodes[:max_nodes]} or {root}

        return FamilyGraph.build(
            parent_links=[(parent, child) for parent, child in parent_links if parent in known and child in known],
            marriages=[(left, right) for left, right in marriages if left in known and right in known],
            truncated=truncated,
        )
