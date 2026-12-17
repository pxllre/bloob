"""Family relationships, derived rather than stored.

The database records two kinds of edge and nothing else: who is married to whom,
and who is whose parent. Every label this module produces -- sibling, cousin,
step-sibling, grandparent, parent-in-law -- is computed by walking those edges.

Keeping derived relations out of the database is the whole point. A stored
"sibling" row has to be rewritten every time somebody is adopted or disowned,
and the first missed case leaves the stored answer disagreeing with the edges
forever, with no way to tell which one is wrong. A walk costs one pass over a
small graph and cannot go stale.

Nothing here performs I/O or touches discord.py. ``FamilyGraph`` is a plain
snapshot the caller loads first, so the rules stay directly testable and the
number of queries a command makes stays visible at the call site.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

# How many generations a walk climbs or descends. Six is past the point where
# anyone can name the relationship, and it stops a malformed graph (a cycle that
# slipped past the adoption guard) from walking forever.
MAX_GENERATIONS = 6

# Ceiling on how many people a single tree render or graph load will pull in.
# Past this the image is unreadable anyway, and the load stops being one small
# query per generation.
MAX_FAMILY_NODES = 60

# ---------------------------------------------------------------------------
# Hard limits. Fixed values rather than per-guild settings: family spans guilds,
# so there is no single guild whose configuration should decide whether a
# marriage or an adoption is allowed.
# ---------------------------------------------------------------------------

# A person may have at most this many parents.
#
# One, not two. A second parent slot only makes sense if adopting is something a
# couple does together, and here it is not: `,adopt` links the single person who
# ran it, which is what makes the tree hang children off one specific parent box.
# With one parent the "who is the co-parent" question stops existing.
#
# Consequences worth knowing. Half-siblings become unreachable, because sharing
# "one of two" parents is no longer a thing anybody can do. Adopting your
# partner's child is refused by this cap rather than by a relationship rule: they
# already have their parent, so they have to leave first.
MAX_PARENTS = 1

# A person may adopt at most this many children.
#
# Enforced inside the adopt transaction rather than by a constraint: Postgres
# cannot express "at most five rows sharing this column" without a trigger or a
# counter column, and both are heavier than a counted insert.
MAX_CHILDREN = 5

# One partner at a time.
#
# Not checked by counting anywhere, because it does not need to be: user_id is
# the primary key of user_marriages, so a second marriage for an already married
# user is rejected by the database itself. Named here so all three limits read
# together, and so the number is findable when somebody asks where it lives.
MAX_PARTNERS = 1


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------

# Everything up to the end of Latin Extended-B: ASCII, Latin-1 Supplement and
# the accented ranges. Enough for Jose, Zoe and Muller, and it excludes emoji,
# CJK, Cyrillic, enclosed alphanumerics and the styled maths alphabets that
# render as empty boxes in the tree image.
_MAX_LATIN_CODEPOINT = 0x24F

_WHITESPACE = re.compile(r"\s+")

NAME_LIMIT = 32


def _usable(value: str | None) -> str | None:
    """Normalize a candidate name, or None if it will not render.

    NFKC runs first so the styled variants of ordinary text survive: the maths
    alphabets fold to plain letters, and fullwidth forms fold to ASCII. Only
    what is still outside Latin after that is genuinely unrenderable.
    """
    if not value:
        return None

    text = _WHITESPACE.sub(" ", unicodedata.normalize("NFKC", str(value))).strip()
    if len(text) < 2:
        return None

    if any(ord(char) > _MAX_LATIN_CODEPOINT or not char.isprintable() for char in text):
        return None

    return text[:NAME_LIMIT]


def readable_name(user) -> str:
    """The username for this user that will actually render.

    Username first, rather than display or nickname. Discord constrains
    usernames to a safe character set, so it is guaranteed to work cleanly.
    """
    for candidate in (
        getattr(user, "name", None),
        getattr(user, "global_name", None),
        getattr(user, "display_name", None),
    ):
        usable = _usable(candidate)
        if usable:
            return usable

    return f"User {getattr(user, 'id', 0)}"


# ---------------------------------------------------------------------------
# Graph
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FamilyGraph:
    """An immutable snapshot of one region of the family graph.

    ``truncated`` records that the loader hit MAX_FAMILY_NODES, so a caller can
    say so instead of quietly presenting a partial family as the whole one.
    """

    parents: Mapping[int, frozenset[int]] = field(default_factory=dict)
    children: Mapping[int, frozenset[int]] = field(default_factory=dict)
    partners: Mapping[int, int] = field(default_factory=dict)
    truncated: bool = False

    @classmethod
    def build(
        cls,
        *,
        parent_links: Iterable[tuple[int, int]] = (),
        marriages: Iterable[tuple[int, int]] = (),
        truncated: bool = False,
    ) -> FamilyGraph:
        parents: dict[int, set[int]] = {}
        children: dict[int, set[int]] = {}
        partners: dict[int, int] = {}

        for parent_id, child_id in parent_links:
            parent_id, child_id = int(parent_id), int(child_id)
            if parent_id == child_id:
                continue
            parents.setdefault(child_id, set()).add(parent_id)
            children.setdefault(parent_id, set()).add(child_id)

        for user_id, partner_id in marriages:
            user_id, partner_id = int(user_id), int(partner_id)
            if user_id != partner_id:
                partners[user_id] = partner_id

        return cls(
            parents={key: frozenset(value) for key, value in parents.items()},
            children={key: frozenset(value) for key, value in children.items()},
            partners=partners,
            truncated=truncated,
        )

    # -------------------------------------------------------------- accessors
    def parents_of(self, person: int) -> frozenset[int]:
        return self.parents.get(int(person), frozenset())

    def children_of(self, person: int) -> frozenset[int]:
        return self.children.get(int(person), frozenset())

    def partner_of(self, person: int) -> int | None:
        return self.partners.get(int(person))

    @property
    def people(self) -> frozenset[int]:
        everyone: set[int] = set(self.parents) | set(self.children) | set(self.partners)
        for group in self.parents.values():
            everyone |= group
        for group in self.children.values():
            everyone |= group
        everyone |= set(self.partners.values())
        return frozenset(everyone)

    def has_family(self, person: int) -> bool:
        person = int(person)
        return bool(self.parents_of(person) or self.children_of(person) or self.partner_of(person) is not None)

    # ------------------------------------------------------------------ walks
    def ancestors(self, person: int, depth: int = MAX_GENERATIONS) -> dict[int, int]:
        """Every ancestor mapped to its distance, where a parent is 1."""
        return self._climb(person, depth, self.parents_of)

    def descendants(self, person: int, depth: int = MAX_GENERATIONS) -> dict[int, int]:
        """Every descendant mapped to its distance, where a child is 1."""
        return self._climb(person, depth, self.children_of)

    def _climb(self, person: int, depth: int, step) -> dict[int, int]:
        # Breadth first, so the recorded distance is the shortest one. The
        # visited set is what makes a cycle terminate rather than recurse.
        found: dict[int, int] = {}
        frontier = {int(person)}
        seen = {int(person)}

        for distance in range(1, depth + 1):
            following: set[int] = set()
            for current in frontier:
                for neighbour in step(current):
                    if neighbour in seen:
                        continue
                    seen.add(neighbour)
                    found[neighbour] = distance
                    following.add(neighbour)
            if not following:
                break
            frontier = following

        return found

    def relatives_of(self, person: int) -> frozenset[int]:
        """Everyone reachable from this person by any family edge."""
        person = int(person)
        seen = {person}
        frontier = [person]

        while frontier:
            current = frontier.pop()
            neighbours = set(self.parents_of(current)) | set(self.children_of(current))
            partner = self.partner_of(current)
            if partner is not None:
                neighbours.add(partner)
            for neighbour in neighbours - seen:
                seen.add(neighbour)
                frontier.append(neighbour)

        seen.discard(person)
        return frozenset(seen)

    def root_of(self, person: int) -> int:
        """The topmost ancestor to draw a tree from.

        Falls back to the partner's parents when this person has none of their
        own. Without that, asking for the tree as somebody who married into a
        family roots it at yourself and cuts off everything above your partner,
        so the same family looks different depending on who typed the command.

        Ties break on the numeric id, so a family always renders with the same
        person at the top rather than shuffling as a set iterates differently.
        """
        current = int(person)

        for _ in range(MAX_GENERATIONS + 1):
            parents = self.parents_of(current)
            if not parents:
                partner = self.partner_of(current)
                parents = self.parents_of(partner) if partner is not None else frozenset()
            if not parents:
                break
            current = min(parents)

        return current

    def co_parents_of(self, person: int) -> frozenset[int]:
        """Anyone sharing a child with this person, married to them or not."""
        person = int(person)
        found: set[int] = set()
        for child in self.children_of(person):
            found |= self.parents_of(child)
        found.discard(person)
        return frozenset(found)


# ---------------------------------------------------------------------------
# Relationship resolution
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Relation:
    """How one person relates to another.

    ``kind`` is the stable machine name the marriage and adoption guards test
    against. ``label`` is what a user reads, and may vary within one kind
    ("great-great-grandparent" is kind ``ancestor``).
    """

    kind: str
    label: str
    blood: bool = False

    def __bool__(self) -> bool:
        return self.kind != "none"


NO_RELATION = Relation("none", "", blood=False)

# The direct blood line, up and down. Callers use this to tell whether a walk
# already named the lineage precisely: if it did, its label is better than the
# generic one, and if it did not, the relation may still exist further back than
# MAX_GENERATIONS and has to be asked of the database instead.
DIRECT_LINE = frozenset(
    {
        "parent",
        "grandparent",
        "great-grandparent",
        "ancestor",
        "child",
        "grandchild",
        "great-grandchild",
        "descendant",
    }
)

# Every blood relation, every step relation, and the two in-law relations that
# cross a generation. First cousins are included; "distant-cousin" (second
# cousins and anything "removed") is not, and neither is sibling-in-law or the
# generic in-law kinds, which are all people reached only through somebody
# else's marriage.
BLOCKED_FOR_MARRIAGE = frozenset(
    {
        "self",
        "partner",
        "parent",
        "grandparent",
        "great-grandparent",
        "ancestor",
        "child",
        "grandchild",
        "great-grandchild",
        "descendant",
        "sibling",
        "half-sibling",
        "step-sibling",
        "aunt-uncle",
        "great-aunt-uncle",
        "niece-nephew",
        "great-niece-nephew",
        "cousin",
        "step-parent",
        "step-child",
        "step-grandparent",
        "parent-in-law",
        "child-in-law",
    }
)

# Adopting somebody already related this way is refused: it would invert a
# generation, close a loop, or duplicate a link that already exists.
#
# Absent on purpose: nieces, nephews and cousins, where adopting is an ordinary
# thing to do, and step-child. That last one is no longer reachable anyway --
# your partner's child already has their one parent, so MAX_PARENTS refuses it
# before any relationship rule is consulted -- but it is left out because the
# reason to refuse is "they already have a parent", not "they are your relative",
# and those two produce very different advice.
BLOCKED_FOR_ADOPTION = frozenset(
    {
        "self",
        "partner",
        "parent",
        "grandparent",
        "great-grandparent",
        "ancestor",
        "child",
        "grandchild",
        "great-grandchild",
        "descendant",
        "sibling",
        "half-sibling",
        "step-sibling",
        "aunt-uncle",
        "great-aunt-uncle",
        "step-parent",
        "parent-in-law",
        "child-in-law",
    }
)

_COUSIN_DEGREES = {1: "", 2: "second ", 3: "third ", 4: "fourth ", 5: "fifth "}
_REMOVALS = {1: "once", 2: "twice", 3: "three times", 4: "four times"}


def _ancestor_relation(distance: int) -> Relation:
    if distance == 1:
        return Relation("parent", "parent", blood=True)
    if distance == 2:
        return Relation("grandparent", "grandparent", blood=True)
    if distance == 3:
        return Relation("great-grandparent", "great-grandparent", blood=True)
    return Relation("ancestor", f"{'great-' * (distance - 2)}grandparent", blood=True)


def _descendant_relation(distance: int) -> Relation:
    if distance == 1:
        return Relation("child", "child", blood=True)
    if distance == 2:
        return Relation("grandchild", "grandchild", blood=True)
    if distance == 3:
        return Relation("great-grandchild", "great-grandchild", blood=True)
    return Relation("descendant", f"{'great-' * (distance - 2)}grandchild", blood=True)


def _cousin_relation(generation: int, removed: int) -> Relation:
    """First cousins get their own kind; everything further out shares one.

    The split exists so the marriage guard can refuse first cousins while
    leaving second cousins and "once removed" alone. Without it every cousin
    carries the same kind and the rule has to be all or nothing.
    """
    degree = generation - 1
    word = _COUSIN_DEGREES.get(degree)
    label = f"{word}cousin" if word is not None else "distant cousin"
    if removed:
        label = f"{label} {_REMOVALS.get(removed, f'{removed} times')} removed"

    kind = "cousin" if degree == 1 and removed == 0 else "distant-cousin"
    return Relation(kind, label, blood=True)


def _sibling_relation(graph: FamilyGraph, viewer: int, other: int) -> Relation:
    shared = graph.parents_of(viewer) & graph.parents_of(other)

    # Half only when both sides have a second parent on record and it differs.
    # With one parent known for either person there is nothing to distinguish,
    # and guessing "half" from missing data would be worse than saying sibling.
    #
    # Unreachable while MAX_PARENTS is 1, and kept anyway: rows written before
    # that limit existed still have two parents until the audit script trims
    # them, and until then this is the correct thing to say about them.
    if len(shared) == 1 and len(graph.parents_of(viewer)) > 1 and len(graph.parents_of(other)) > 1:
        return Relation("half-sibling", "half-sibling", blood=True)

    return Relation("sibling", "sibling", blood=True)


def _blood_relation(graph: FamilyGraph, viewer: int, other: int) -> Relation:
    """Relation through parentage alone, ignoring every marriage.

    Reads both people's ancestor chains and nothing else. "``other`` is my
    descendant" is asked as "am I in their ancestors" rather than by walking my
    own descendants, which is the same answer and means a caller only has to load
    two ancestor chains to get a complete result.

    That matters: descending needs the whole family below you, which is unbounded
    and was previously loaded with a node cap. A capped graph made a real
    relative look like a stranger, and every guard built on it failed open.
    """
    if viewer == other:
        return Relation("self", "yourself")

    up_viewer = graph.ancestors(viewer)
    up_other = graph.ancestors(other)

    if other in up_viewer:
        return _ancestor_relation(up_viewer[other])

    # Checked before the shared-ancestor branch below. A grandchild also shares
    # every ancestor above you, and that branch would call them a great-niece.
    if viewer in up_other:
        return _descendant_relation(up_other[viewer])

    shared = set(up_viewer) & set(up_other)
    if not shared:
        return NO_RELATION

    # Nearest common ancestor: smallest combined distance, with the viewer's own
    # distance breaking ties so the choice is deterministic.
    common = min(shared, key=lambda person: (up_viewer[person] + up_other[person], up_viewer[person]))
    up, down = up_viewer[common], up_other[common]
    generation, removed = min(up, down), abs(up - down)

    if generation == 1:
        if removed == 0:
            return _sibling_relation(graph, viewer, other)

        greats = "great-" * (removed - 1)
        if up < down:
            # The common ancestor is nearer to the viewer, so the other person
            # sits a generation further down: a niece or nephew.
            kind = "niece-nephew" if removed == 1 else "great-niece-nephew"
            return Relation(kind, f"{greats}niece/nephew", blood=True)

        kind = "aunt-uncle" if removed == 1 else "great-aunt-uncle"
        return Relation(kind, f"{greats}aunt/uncle", blood=True)

    return _cousin_relation(generation, removed)


# Relation to somebody who married into the viewer's family: keyed by how the
# viewer relates to that person's partner. Everything not listed falls through
# to "your <label>'s partner", which stays correct without needing a name.
_MARRIED_IN = {
    "parent": ("step-parent", "step-parent"),
    "child": ("child-in-law", "child-in-law"),
    "sibling": ("sibling-in-law", "sibling-in-law"),
    "half-sibling": ("sibling-in-law", "sibling-in-law"),
    "grandparent": ("step-grandparent", "step-grandparent"),
    "aunt-uncle": ("in-law", "aunt/uncle by marriage"),
}

# Relation to the viewer's partner's family, keyed by how the partner relates.
_PARTNERS_FAMILY = {
    "parent": ("parent-in-law", "parent-in-law"),
    "child": ("step-child", "step-child"),
    "sibling": ("sibling-in-law", "sibling-in-law"),
    "half-sibling": ("sibling-in-law", "sibling-in-law"),
    "grandparent": ("in-law", "partner's grandparent"),
    "grandchild": ("in-law", "partner's grandchild"),
}


def _married_in(inner: Relation) -> Relation:
    kind, label = _MARRIED_IN.get(inner.kind, ("in-law", f"{inner.label}'s partner"))
    return Relation(kind, label, blood=False)


def _partners_family(inner: Relation) -> Relation:
    kind, label = _PARTNERS_FAMILY.get(inner.kind, ("in-law", f"partner's {inner.label}"))
    return Relation(kind, label, blood=False)


def _step_relation(graph: FamilyGraph, viewer: int, other: int) -> Relation:
    """Step relations, which no amount of blood walking will find.

    Checked before the generic marriage fallbacks below, because those would
    describe a step-sibling as nothing at all: there is no single person the
    viewer is related to whose partner they are.
    """
    # A parent's partner who is not also a parent.
    if any(graph.partner_of(parent) == other for parent in graph.parents_of(viewer)):
        return Relation("step-parent", "step-parent")

    # The partner's child who is not also the viewer's child.
    partner = graph.partner_of(viewer)
    if partner is not None and other in graph.children_of(partner):
        return Relation("step-child", "step-child")

    # A parent married a parent of theirs. No shared parent, or the blood walk
    # would already have called them siblings.
    for parent in graph.parents_of(viewer):
        partner_of_parent = graph.partner_of(parent)
        if partner_of_parent is not None and partner_of_parent in graph.parents_of(other):
            return Relation("step-sibling", "step-sibling")

    # A grandparent's partner, one generation up from the step-parent case.
    for grandparent, distance in graph.ancestors(viewer, depth=2).items():
        if distance == 2 and graph.partner_of(grandparent) == other:
            return Relation("step-grandparent", "step-grandparent")

    return NO_RELATION


def resolve(graph: FamilyGraph, viewer: int, other: int) -> Relation:
    """How ``other`` relates to ``viewer``, from the viewer's point of view.

    Resolution order is deliberate: the closest and least ambiguous answer
    first. Blood before marriage, because a stepbrother you are also blood
    related to is a brother. Explicit step relations before the generic
    marriage fallbacks, because those produce nicer wording for the cases people
    actually run into.
    """
    viewer, other = int(viewer), int(other)

    if viewer == other:
        return Relation("self", "yourself")

    if graph.partner_of(viewer) == other:
        return Relation("partner", "partner")

    blood = _blood_relation(graph, viewer, other)
    if blood:
        return blood

    step = _step_relation(graph, viewer, other)
    if step:
        return step

    # Somebody who married into the viewer's family.
    other_partner = graph.partner_of(other)
    if other_partner is not None and other_partner != viewer:
        inner = _blood_relation(graph, viewer, other_partner)
        if inner:
            return _married_in(inner)

    # Somebody in the partner's family.
    viewer_partner = graph.partner_of(viewer)
    if viewer_partner is not None and viewer_partner != other:
        inner = _blood_relation(graph, viewer_partner, other)
        if inner:
            return _partners_family(inner)

    # Reachable, but only through a chain of other people's marriages: the
    # partner of a sibling-in-law, say. English has no word anybody uses for
    # these, and claiming no relation at all would be wrong when both names
    # appear in the same tree.
    if other in graph.relatives_of(viewer):
        return Relation("family", "distant relative")

    return NO_RELATION


def with_article(label: str) -> str:
    """``sibling`` -> ``a sibling``, ``aunt/uncle`` -> ``an aunt/uncle``."""
    if not label:
        return label
    return f"{'an' if label[0].lower() in 'aeiou' else 'a'} {label}"


SEVERABLE = {
    "child": ("family disown", True),
    "parent": ("family runaway", True),
    "partner": ("divorce", False),
}


__all__ = [
    "BLOCKED_FOR_ADOPTION",
    "BLOCKED_FOR_MARRIAGE",
    "DIRECT_LINE",
    "MAX_CHILDREN",
    "MAX_FAMILY_NODES",
    "MAX_GENERATIONS",
    "MAX_PARENTS",
    "MAX_PARTNERS",
    "NO_RELATION",
    "SEVERABLE",
    "FamilyGraph",
    "Relation",
    "readable_name",
    "resolve",
    "with_article",
]
